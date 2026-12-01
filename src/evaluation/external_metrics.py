"""Deterministic paired analysis of MedAESQA verifier outcomes and incurred API usage."""
from __future__ import annotations

from collections import Counter, defaultdict
import math
import random
from statistics import mean

from .external import ARMS, STAGES
from .external_data import MAP, RELATIONS


SEED = 2104
DRAWS = 10_000
BIN_LABELS = ("SUPPORT", "CONTRADICT", "NEI")
UNAVAILABLE = ("TECHNICAL_FAILURE", "NOT_EXECUTED")
COLS = (*BIN_LABELS, *UNAVAILABLE)


def ratio(num, den):
    return {"numerator": num, "denominator": den, "rate": num / den if den else None}


def percentile(ordered, q):
    if not ordered:
        return None
    offset = q * (len(ordered) - 1)
    lo, hi = math.floor(offset), math.ceil(offset)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (offset - lo)


def distribution(values):
    ordered = sorted(values)
    return {"n": len(ordered), "sum": sum(ordered) if ordered else None,
            "mean": mean(ordered) if ordered else None, "p50": percentile(ordered, .50),
            "p95": percentile(ordered, .95), "max": ordered[-1] if ordered else None}


def classification(records, labels, support_label="SUPPORT"):
    columns = (*labels, *UNAVAILABLE)
    confusion = {g: {p: 0 for p in columns} for g in labels}
    for gold, predicted in records:
        confusion[gold][predicted] += 1
    classes = {}
    correct = 0
    for label in labels:
        tp = confusion[label][label]
        reference_n = sum(confusion[label].values())
        predicted_n = sum(confusion[gold][label] for gold in labels)
        classes[label] = {"precision": ratio(tp, predicted_n), "recall": ratio(tp, reference_n),
                          "f1": ratio(2 * tp, reference_n + predicted_n),
                          "reference_n": reference_n, "predicted_n": predicted_n}
        correct += tp
    negatives = sum(gold != support_label for gold, _ in records)
    positives = len(records) - negatives
    acceptance = sum(gold != support_label and pred == support_label for gold, pred in records)
    rejection = sum(gold == support_label and pred not in (support_label, *UNAVAILABLE) for gold, pred in records)
    return {"accuracy": ratio(correct, len(records)),
            "macro_f1": mean(entry["f1"]["rate"] or 0.0 for entry in classes.values()) if records else None,
            "confusion_matrix": confusion, "per_class": classes,
            "false_acceptance": ratio(acceptance, negatives), "false_rejection": ratio(rejection, positives),
            "technical_failure": ratio(sum(pred == "TECHNICAL_FAILURE" for _, pred in records), len(records)),
            "not_executed": ratio(sum(pred == "NOT_EXECUTED" for _, pred in records), len(records))}


def record_prediction(row, arm):
    verdict = row.get("arms", {}).get(arm)
    if verdict is None:
        return "NOT_EXECUTED"
    status = verdict["status"]
    if status == "OK" and verdict["label"] in MAP:
        return verdict["label"]
    if status not in UNAVAILABLE or verdict.get("label") is not None:
        raise ValueError("Invalid saved verifier verdict/status")
    return status


def _small_confusion(records, arm):
    matrix = [0] * (len(BIN_LABELS) * len(COLS))
    for row in records:
        index = BIN_LABELS.index(row["mapped_label"]) * len(COLS) + COLS.index(row["mapped"][arm])
        matrix[index] += 1
    return matrix


def _small_scores(matrix):
    n = sum(matrix)
    if not n:
        return (None, None)
    correct, f1 = 0, 0.0
    for i in range(len(BIN_LABELS)):
        tp = matrix[i * (len(COLS) + 1)]
        denom = sum(matrix[i * len(COLS):(i + 1) * len(COLS)]) + sum(matrix[i::len(COLS)])
        correct += tp
        f1 += 2 * tp / denom if denom else 0.0
    return correct / n, f1 / len(BIN_LABELS)


def contrast(records, first, second):
    grouped = defaultdict(list)
    for row in records:
        grouped[row["group_id"]].append(row)
    group_sizes = sorted(map(len, grouped.values()))
    first_metrics = _small_scores(_small_confusion(records, first))
    second_metrics = _small_scores(_small_confusion(records, second))
    metrics = ("accuracy", "macro_f1")
    observed_groups = {row["group_id"] for row in records if
                       any(row["mapped"][arm] not in UNAVAILABLE for arm in (first, second))}
    effects = {metric: {"delta": None if left is None else right - left, "ci95_percentile": None}
               for metric, left, right in zip(metrics, first_metrics, second_metrics)}
    improved = sum(row["mapped"][first] != row["mapped_label"] and row["mapped"][second] == row["mapped_label"]
                   for row in records)
    worsened = sum(row["mapped"][first] == row["mapped_label"] and row["mapped"][second] != row["mapped_label"]
                   for row in records)
    result = {"n": len(records), "groups": len(grouped), "groups_with_at_least_one_valid_outcome": len(observed_groups),
              "group_sizes": group_sizes, "improved": improved, "worsened": worsened, "effects": effects}
    if len(observed_groups) < 8:
        return {**result, "uncertainty": "descriptive only; fewer than eight observed groups"}
    clusters = [(_small_confusion(grouped[key], first), _small_confusion(grouped[key], second))
                for key in sorted(grouped)]
    n_groups = len(clusters)
    rng = random.Random(SEED)
    bootstrap = {metric: [] for metric in metrics}
    for _ in range(DRAWS):
        sampled = rng.choices(clusters, k=n_groups)
        left = _small_scores([sum(c[0][i] for c in sampled) for i in range(len(COLS) * len(BIN_LABELS))])
        right = _small_scores([sum(c[1][i] for c in sampled) for i in range(len(COLS) * len(BIN_LABELS))])
        for metric, l_val, r_val in zip(metrics, left, right):
            bootstrap[metric].append(r_val - l_val)
    for metric, values in bootstrap.items():
        values.sort()
        effects[metric]["ci95_percentile"] = [percentile(values, .025), percentile(values, .975)]
    return {**result, "uncertainty": "paired percentile bootstrap of complete question/PMID/assertion groups",
            "seed": SEED, "draws": DRAWS}


def _id_from_ledger(entry, expected_ids):
    explicit = entry.get("id") or entry.get("case_id")
    if explicit in expected_ids:
        return explicit
    cell = entry.get("cell", "")
    tail = cell.rsplit(":", 1)[-1].rsplit("/", 1)[-1]
    return tail if tail in expected_ids else None


def _usage(predictions, expected_ids, ledger_rows):
    by_case = defaultdict(list)
    seen = set()
    stages = {stage for group in STAGES.values() for stage in group}
    for entry, fallback_id in ([(entry, None) for entry in ledger_rows] +
                               [(entry, case_id) for case_id, row in predictions.items()
                                for entry in row.get("usage", [])]):
        if entry.get("stage") not in stages:
            continue
        case_id = _id_from_ledger(entry, expected_ids) or fallback_id
        if case_id is None:
            continue
        key = (case_id, entry["stage"], entry.get("attempt", 0))
        if key not in seen:
            by_case[case_id].append(entry)
            seen.add(key)
    return by_case


def _cost(entries):
    known = [entry["billed_usd"] for entry in entries if entry.get("billed_usd") is not None]
    return {"requests": len(entries), "billed_usd": sum(known) if len(known) == len(entries) else None,
            "known_billed_usd": sum(known), "missing_billed_usage_count": len(entries) - len(known),
            "conservatively_accounted_usd": sum(entry.get("accounted_usd", 0) for entry in entries),
            "input_tokens": distribution([entry["input_tokens"] for entry in entries if entry.get("input_tokens") is not None]),
            "output_tokens": distribution([entry["output_tokens"] for entry in entries if entry.get("output_tokens") is not None]),
            "reasoning_tokens": distribution([entry["reasoning_tokens"] for entry in entries if entry.get("reasoning_tokens") is not None]),
            "request_latency_ms": distribution([entry["latency_ms"] for entry in entries if entry.get("latency_ms") is not None])}


def _case_efficiency(arm, by_case, records):
    requests = []
    latencies, totals = [], []
    for row in records:
        subset = [entry for entry in by_case[row["id"]] if entry["stage"] in STAGES[arm]]
        requests.extend(subset)
        if subset and all(entry.get("latency_ms") is not None for entry in subset):
            latencies.append(sum(entry["latency_ms"] for entry in subset))
        if subset and all(entry.get("billed_usd") is not None for entry in subset):
            totals.append(sum(entry["billed_usd"] for entry in subset))
    return {**_cost(requests), "logical_latency_ms": distribution(latencies),
            "logical_billed_usd": distribution(totals),
            "logical_latency_definition": "Sum of metered API elapsed times for stages on the arm path, including recorded retries. Counterfactual standalone API path; excludes local scheduling and retry sleep.",
            "cost_definition": "Metered observed stage costs allocated to a logical arm. V2 reuses V1, so do not sum arm costs to reconstruct the physical expenditure."}


def transitions(records):
    corrected, new_errors, still_wrong, unchanged_correct, unavailable = [], [], [], [], []
    corrected_four, introduced_four = [], []
    for row in records:
        if not row["escalated"]:
            continue
        before, after = row["mapped"]["V1"], row["mapped"]["V2"]
        target = row["mapped_label"]
        if before in UNAVAILABLE or after in UNAVAILABLE:
            unavailable.append(row["id"])
            continue
        four_before, four_after = row["four"]["V1"], row["four"]["V2"]
        four_target = row["four_class_label"]
        if four_before != four_target and four_after == four_target:
            corrected_four.append(row["id"])
        elif four_before == four_target and four_after != four_target:
            introduced_four.append(row["id"])
        if before != target and after == target:
            corrected.append(row["id"])
        elif before == target and after != target:
            new_errors.append(row["id"])
        elif after != target:
            still_wrong.append(row["id"])
        else:
            unchanged_correct.append(row["id"])
    return {key: {"n": len(ids), "ids": ids} for key, ids in
            (("corrected_mapped_verdicts", corrected), ("new_mapped_errors", new_errors),
             ("still_wrong_mapped_verdict", still_wrong), ("retained_mapped_correctness", unchanged_correct),
             ("corrected_original_category_verdicts", corrected_four), ("new_original_category_errors", introduced_four),
             ("unavailable_escalated_comparison", unavailable))}


def analyze(rows, planned, references, ledger_rows):
    expected = {row["id"] for row in planned}
    predictions = {row["id"]: row for row in rows}
    truth = {row["id"]: row for row in references}
    if len(expected) != len(planned) or len(predictions) != len(rows) or len(truth) != len(references):
        raise ValueError("Duplicate external sample IDs")
    if set(truth) != expected or not predictions.keys() <= expected:
        raise ValueError("External prediction/reference IDs differ from the locked cohort")
    expected_datasets = {row["dataset"] for row in references}
    if expected_datasets != {"MedAESQA"}:
        raise ValueError("External evaluation expects one compatible relation dataset")
    records = []
    for case in planned:
        case_id = case["id"]
        row = predictions.get(case_id, {})
        ref = truth[case_id]
        four = {arm: record_prediction(row, arm) for arm in ARMS}
        records.append({"id": case_id, "group_id": ref["group_id"], "original_label": ref["original_label"],
                        "four_class_label": ref["four_class_label"], "mapped_label": ref["mapped_label"],
                        "four": four, "mapped": {arm: MAP.get(label, label) for arm, label in four.items()},
                        "escalated": bool(row.get("escalated")), "escalation_reason": row.get("escalation_reason"),
                        "errors": {arm: value.get("error") for arm, value in row.get("arms", {}).items()}})
    results = {}
    usage = _usage(predictions, expected, ledger_rows)
    original_labels = {v: k for k, v in RELATIONS.items()}
    for arm in ARMS:
        pairs = [(row["mapped_label"], row["mapped"][arm]) for row in records]
        original = [(row["original_label"], original_labels.get(row["four"][arm], row["four"][arm]))
                    for row in records]
        results[arm] = {
            "mapped_three_class_planned": classification(pairs, BIN_LABELS),
            "mapped_three_class_valid": classification([pair for pair in pairs if pair[1] not in UNAVAILABLE], BIN_LABELS),
            "original_four_class_planned": classification(original, tuple(RELATIONS), "supporting"),
            "original_four_class_valid": classification([pair for pair in original if pair[1] not in UNAVAILABLE],
                                                        tuple(RELATIONS), "supporting"),
            "efficiency": _case_efficiency(arm, usage, records),
            "error_codes": dict(Counter(row["errors"][arm] for row in records if row["errors"].get(arm))),
        }
    contrasts = {}
    for base, candidate in (("V0", "V1"), ("V1", "V2")):
        key = candidate + "−" + base
        both = [row for row in records if row["mapped"][base] not in UNAVAILABLE
                and row["mapped"][candidate] not in UNAVAILABLE]
        complete = contrast(records, base, candidate)
        contrasts[key] = {"planned": complete,
                          "both_valid": complete if len(both) == len(records) else contrast(both, base, candidate),
                          "missing_paired": len(records) - len(both)}
    escalated = sum(row["escalated"] for row in records)
    called = sum(any(entry["stage"] == "external_neon" for entry in usage[row["id"]]) for row in records)
    flags = {"definition": "False acceptance = positive attribution to a non-SUPPORT reference. False rejection = resolved non-SUPPORT prediction for a SUPPORT reference. Planned denominators include missing/technical in the eligible reference class and separately report them. Neither event measures clinical harm.",
             "primary_denominator": "All planned pairs. Failure/missing counts are wrong for accuracy and false negatives for their true class for macro-F1. No class is inferred from a technical error.",
             "f1_convention": "Macro across the fixed label set. Undefined per-label F1 contributes zero for a non-empty subset, and an entirely empty subset reports NA.",
             "interpretation": "Stratified, exposed-public-dataset abstract replay of published human evidence relations; dependent groups may reflect multiple paraphrases, and no scores are calibrated."}
    return {"dataset": "MedAESQA", "planned": len(expected), "completed_rows": len(predictions),
            "group_count": len({row["group_id"] for row in records}), "arms": results, "contrasts": contrasts,
            "escalation_rate_planned": ratio(escalated, len(expected)),
            "escalation_rate_valid_v1": ratio(escalated, sum(row["four"]["V1"] not in UNAVAILABLE for row in records)),
            "neon_called_for_pairs": called, "transitions": transitions(records),
            "actual_shared_expenditure": _cost([entry for subset in usage.values() for entry in subset]),
            "contract": flags, "scored_pairs": records}
