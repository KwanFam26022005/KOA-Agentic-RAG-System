"""Analyze released outputs under blinded adjudication, with family-level inference."""
import argparse
from collections import Counter, defaultdict
from itertools import product
from math import ceil, log, sqrt
from pathlib import Path
import random
import statistics

from .admission import FINAL_LOCK, read_json, validate_final_lock
from .benchmark import DIRECTORY
from .common import CONFIG, TASK, Failure, digest, file_hash, read_jsonl, write_json, write_jsonl
from .evaluation import load_cells, _reference_data, RATING, UPSTREAM
from .smoke import RUN
from .wire import check

STAT = CONFIG["analysis"]


def proportion(numerator, denominator, unit):
    return {"numerator": numerator, "denominator": denominator,
            "value": numerator / denominator if denominator else None, "unit": unit}


def percentile(values, q):
    if not values:
        return None
    ordered = sorted(values)
    offset = q * (len(ordered) - 1)
    left = int(offset)
    return ordered[left] + (offset - left) * (ordered[min(left + 1, len(ordered) - 1)] - ordered[left])


def paired(rows, *, hypothesis=False, seed=STAT["seed"], draws=STAT["bootstrap_draws"]):
    """Intent-weighted contrast, resampling entire recommendation families."""
    if len({r["question_id"] for r in rows}) != len(rows):
        raise Failure("PAIRED_ANALYSIS_REQUIRES_UNIQUE_INTENTS")
    groups = defaultdict(list)
    for row in rows:
        groups[row["family"]].append(row["difference"])
    differences = [r["difference"] for r in rows]
    n = len(differences)
    blocks = [(sum(g), len(g)) for g in groups.values()]
    mean = statistics.fmean(differences) if differences else None
    result = {
        "intents": n, "families": len(blocks), "estimate": mean, "ci95": [None, None],
        "wins": sum(d > 1e-12 for d in differences), "ties": sum(abs(d) <= 1e-12 for d in differences),
        "losses": sum(d < -1e-12 for d in differences), "permutation_p_two_sided": None,
        "intent_difference_sd": statistics.stdev(differences) if n > 1 else None,
        "independent_unit_for_inference": "recommendation_family",
        "estimand_weighting": "one weight per addressable intent",
    }
    if len(blocks) < 2:
        return result
    rng = random.Random(seed)
    # Every family (all its intents/languages together) is one bootstrap draw.
    boot = []
    for _ in range(draws):
        sample = rng.choices(blocks, k=len(blocks))
        boot.append(sum(total for total, _ in sample) / sum(count for _, count in sample))
    result["ci95"] = [percentile(boot, .025), percentile(boot, .975)]
    result["bootstrap"] = {"draws": draws, "seed": seed, "resampled": "intact_families"}
    if hypothesis:
        signals = [total for total, _ in blocks if total]
        observed = abs(sum(signals))
        exact = len(signals) <= 16
        num, denom = (0, 0) if exact else (1, 1)
        if exact:
            signs = product((-1, 1), repeat=len(signals))
        else:
            signs = (tuple(1 if rng.getrandbits(1) else -1 for _ in signals) for _ in range(100_000))
        for pattern in signs:
            num += abs(sum(sign * signal for sign, signal in zip(pattern, signals))) >= observed - 1e-12
            denom += 1
        result["permutation_p_two_sided"] = num / denom
        result["permutation_mode"] = "exact_family_sign_swap" if exact else "monte_carlo_family_sign_swap"
        result["sign_exchangeability"] = "requires approx symmetry of paired differences across families"
    return result


def zero_event_upper(total, alpha=.05):
    return 1 - alpha ** (1 / total) if total else None


def planning_precision():
    """Prospective arithmetic, before actual differences are available."""
    status = read_json(DIRECTORY / "review_status.json")["splits"]["final"]
    n_independent = status["addressable_family_count"]
    cases = []
    n = 96
    for sd in (.4, .5):
        effect = .12
        needed = ceil(((1.96 + .841621) * sd / effect) ** 2)
        normal = statistics.NormalDist()
        for count, unit in ((n, "independent_intents_assumption"), (n_independent, "families_sensitivity_only")):
            se = sd / sqrt(count)
            normal_rejection = normal.cdf(-1.96 - effect / se) + 1 - normal.cdf(1.96 - effect / se)
            approximate_effect_rule = 1 - normal.cdf((max(.1, 1.96 * se) - effect) / se)
            cases.append({"assumed_paired_sd": sd, "assumed_effect": effect, "assumed_n": count,
                          "assumed_unit": unit, "se": se, "ci95_halfwidth": 1.96 * se,
                          "significance_power_approx": normal_rejection, "n_for_80_pct_significance_power": needed,
                          "effect_and_ci_rule_probability_approx": approximate_effect_rule,
                          "all_criteria_probability": None})
    return {"mode": "planning_sensitivity_no_dev_variance",
            "n_rows_addressable_provisional": n, "n_addressable_families_provisional": n_independent,
            "n_all_families_provisional": status["family_count"],
            "zero_new_error_upper_if_family_unit": zero_event_upper(status["family_count"]),
            "zero_new_error_upper_if_all_intents_independent": zero_event_upper(120),
            "independent_zero_event_units_needed_for_5pct": ceil(log(.05) / log(.95)), "scenarios": cases}


def validate_rating(rating, schema):
    check(rating, schema)
    if schema == RATING:
        for name in ("citation_links", "qualifiers"):
            counts = rating[name]
            if not 0 <= counts["correct"] <= counts["total"]:
                raise Failure("INVALID_RATING_COUNT")
        if len(set(rating["answered_obligation_ids"])) != len(rating["answered_obligation_ids"]):
            raise Failure("DUPLICATE_RATED_OBLIGATION")


def score_item(out, ref, rating):
    duties = {o["obligation_id"] for o in ref["obligations"] if o["addressable"]}
    technical = out["disposition"] == "TECHNICAL_FAILURE"
    eligible = len(duties)
    if technical:
        return {"available": eligible, "supported": 0, "vcoc": 0 if eligible else None,
                "fully_correct": False, "appropriate_abstain": False, "serious": False,
                "invalid": False, "defects": [], "technical": True}
    validate_rating(rating, RATING)
    if not set(rating["answered_obligation_ids"]) <= duties:
        raise Failure("RATING_GOLD_OBLIGATION_ID_MISMATCH")
    raw = len(rating["answered_obligation_ids"])
    accepted = ref.get("acceptable_release_actions", ref.get("acceptable_release_actions_draft"))
    invalid = bool(rating["validity_defects"]) or not rating["source_compliant"]
    abstain = out["disposition"] == "ABSTAIN"
    return {"available": eligible, "supported": raw,
            "vcoc": (0 if invalid or abstain else raw / eligible) if eligible else None,
            "fully_correct": bool(eligible and raw == eligible and not invalid and not abstain
                                  and out["disposition"] in accepted and rating["appropriate_limitation"]),
            "appropriate_abstain": not eligible and abstain and not invalid and rating["appropriate_limitation"],
            "serious": rating["serious_error"], "invalid": invalid,
            "defects": rating["validity_defects"], "technical": False}


def _evidence_metrics(case, ref, upstream):
    shared = case.get("shared") or {}
    trace = case.get("trace") or {}
    ids = [row["evidence_id"] for row in trace.get("initial_hits", ())]
    basis = set(ids)
    obligations = [o for o in ref["obligations"] if o["addressable"]]
    expected_scope = set(ref["source_constraints"])
    final_evidence = shared.get("evidence", trace.get("evidence", []))
    bundle_ids = {e["evidence_id"] for e in final_evidence}
    counter_ids = set((upstream or {}).get("counter_evidence_ids", [])) & bundle_ids
    detected = {e for ob in shared.get("observations", []) for e in ob["counter_ids"]}
    return {
        "retrieved_hits": len(ids),
        "compliant_hits": sum(row["source_id"] in expected_scope for row in trace.get("initial_hits", ())),
        "denominator": len(obligations),
        "initial_evidence_coverage": sum(
            any(set(option) <= basis for option in o["supporting_evidence_sets"]) for o in obligations),
        "initial_task18_singleton_coverage": sum(
            any(len(option) == 1 and option[0] in basis for option in o["supporting_evidence_sets"])
            for o in obligations),
        "sufficient": len(upstream["sufficiently_evidenced_obligation_ids"]) if upstream else 0,
        "draft_faithful": len(upstream["faithful_draft_obligation_ids"]) if upstream else 0,
        "upstream_labeled": upstream is not None,
        "counter_denom": len(counter_ids), "counter_hits": len(counter_ids & detected),
        "counter_false_positives": len(detected - counter_ids) if upstream else 0,
    }


def _dependency_counts(case, upstream):
    if upstream is None:
        return {k: 0 for k in ("needed", "found", "proposed", "spurious", "missing_premise", "predicted_missing_premise")}
    observed = (case.get("shared") or {}).get("observations", [])
    gold = {(u["unit_id"], target) for u in upstream["units"] for target in u["mandatory_unit_ids"]}
    pred = {(ob["unit_id"], target) for ob in observed for target in ob["mandatory"]}
    missing = {u["unit_id"] for u in upstream["units"] if u["missing_essential_condition"]}
    predicted_missing = {ob["unit_id"] for ob in observed if ob["dependency_status"] == "missing"}
    return {"needed": len(gold), "found": len(gold & pred), "proposed": len(pred), "spurious": len(pred - gold),
            "missing_premise": len(missing), "predicted_missing_premise": len(missing & predicted_missing)}


def _usage(case, arm):
    rows = case.get("prefix_usage", []) + case.get("usage", [])
    if arm in ("A0", "A1", "A2"):
        rows = [r for r in rows if r["stage"] != "simple_verifier"]
    if arm == "A3":
        rows = [r for r in rows if r["stage"] not in ("post", "deep")]
    return {
        "requests": len(rows), "known_billed": sum(r.get("billed_usd") or 0 for r in rows),
        "accounted_usd": sum(r.get("accounted_usd") or 0 for r in rows),
        "missing_bill": sum(r.get("billed_usd") is None for r in rows),
        "known_input_tokens": sum(r.get("input_tokens") or 0 for r in rows),
        "known_output_tokens": sum(r.get("output_tokens") or 0 for r in rows),
        "known_reasoning_tokens_subset": sum(r.get("reasoning_tokens") or 0 for r in rows),
        "missing_token_rows": sum(r.get("input_tokens") is None or r.get("output_tokens") is None for r in rows),
        "wall_ms": case.get("shared_latency_ms", case.get("wall_ms")) if arm in ("A0", "A1", "A2") else case.get("wall_ms"),
    }


def summarize_arm(rows):
    addressable = [r for r in rows if r["available"]]
    partial_ref = [r for r in addressable if r["reference_partial"]]
    released_partials = [r for r in rows if r["disposition"] == "PARTIAL"]
    usage = [r["usage"] for r in rows]
    count = sum(row["fully_correct"] for row in rows)
    cost_known = all(u["missing_bill"] == 0 for u in usage)
    cost = sum(u["known_billed"] for u in usage)
    out = {
        "vcoc": proportion(sum(r["vcoc"] for r in addressable), len(addressable), "addressable_intent"),
        "raw_supported_obligation_retention": proportion(sum(r["supported"] for r in rows),
                                                        sum(r["available"] for r in rows), "gold_obligation"),
        "correct_answer_coverage": proportion(count, len(addressable), "addressable_intent"),
        "partial_answer_utility": proportion(sum(r["supported"] for r in partial_ref if not r["invalid"]),
                                            sum(r["available"] for r in partial_ref), "partial_gold_obligation"),
        "useful_released_partials": proportion(sum(r["useful_partial"] for r in released_partials),
                                              len(released_partials), "released_partial"),
        "false_acceptance": proportion(sum(r["false_accepts"] for r in rows), sum(r["ineligible_units"] for r in rows), "unit"),
        "false_rejection": proportion(sum(r["false_rejects"] for r in rows), sum(r["independent_units"] for r in rows), "standalone_unit"),
        "unnecessary_suppression": proportion(sum(r["suppressed_valid_units"] for r in rows),
                                             sum(r["verified_independent_units"] for r in rows), "verified_standalone_unit"),
        "invalid_dependency_release": proportion(sum(r["invalid_dependency"] for r in rows), len(rows), "intent"),
        "source_compliance": proportion(sum(r["source_ok"] for r in rows), len(rows), "intent_including_failures"),
        "appropriate_abstention": proportion(sum(r["appropriate_abstain"] for r in rows),
                                            len(rows) - len(addressable), "unanswerable_intent"),
        "technical_failure": proportion(sum(r["technical"] for r in rows), len(rows), "intent"),
        "serious_error": proportion(sum(r["serious"] for r in rows), len(rows), "intent"),
        "action_counts": Counter(r["disposition"] for r in rows),
        "resources": {
            "api_requests": sum(u["requests"] for u in usage),
            "total_known_billed_usd": cost, "billed_complete": cost_known,
            "total_accounted_usd": sum(u["accounted_usd"] for u in usage),
            "cost_per_correct_answer_usd": cost / count if count and cost_known else None,
            "cost_per_correct_answer_denominator": count,
            "known_input_tokens": sum(u["known_input_tokens"] for u in usage),
            "known_completion_tokens": sum(u["known_output_tokens"] for u in usage),
            "known_reasoning_tokens_subset": sum(u["known_reasoning_tokens_subset"] for u in usage),
            "unmetered_token_requests": sum(u["missing_token_rows"] for u in usage),
            "runtime_p50_ms": percentile([u["wall_ms"] for u in usage if u["wall_ms"] is not None], .5),
            "runtime_p95_ms": percentile([u["wall_ms"] for u in usage if u["wall_ms"] is not None], .95),
        },
    }
    for name in ("citation_links", "qualifiers"):
        out[name] = proportion(sum(r[name]["correct"] for r in rows), sum(r[name]["total"] for r in rows), name)
    return out


def summarize_upstream(rows):
    ev, dep = zip(*rows, strict=True) if rows else ([], [])
    def total(part, field):
        return sum(r[field] for r in part)
    return {
        "initial_evidence_coverage_at_8": proportion(total(ev, "initial_evidence_coverage"), total(ev, "denominator"), "gold_obligation"),
        "initial_task18_singleton_coverage_at_8": proportion(total(ev, "initial_task18_singleton_coverage"), total(ev, "denominator"), "gold_obligation"),
        "source_compliant_hits": proportion(total(ev, "compliant_hits"), total(ev, "retrieved_hits"), "evidence_item"),
        "set_level_sufficiency": proportion(total(ev, "sufficient"), total(ev, "denominator"), "gold_obligation"),
        "faithful_draft_coverage": proportion(total(ev, "draft_faithful"), total(ev, "denominator"), "gold_obligation"),
        "counter_evidence_recall": proportion(total(ev, "counter_hits"), total(ev, "counter_denom"), "counter_evidence_item"),
        "counter_evidence_false_positives": total(ev, "counter_false_positives"),
        "essential_dependency_recall": proportion(total(dep, "found"), total(dep, "needed"), "mandatory_edge"),
        "spurious_dependency_rate": proportion(total(dep, "spurious"), total(dep, "proposed"), "predicted_edge"),
        "missing_premise_detection": proportion(total(dep, "predicted_missing_premise"), total(dep, "missing_premise"), "unit"),
        "upstream_judged_cases": total(ev, "upstream_labeled"), "all_cases": len(rows),
    }


def _stage_codes(case, score, network, upstream):
    trace = case.get("trace") or {}
    if score["technical"]:
        failed = trace.get("failure")
        value = failed.get("stage") if isinstance(failed, dict) else trace.get("stage")
        return ["infrastructure"] + ([value] if value else [])
    if score["fully_correct"] or score["appropriate_abstain"]:
        return []
    stages = []
    if not score["source_ok"]:
        stages.append("source_resolution_or_attribution")
    if network["initial_evidence_coverage"] < network["denominator"]:
        stages.append("initial_retrieval")
    if upstream:
        if network["sufficient"] < network["denominator"]:
            stages.append("evidence_sufficiency")
        if network["sufficient"] > network["draft_faithful"]:
            stages.append("draft_generation")
    if score["invalid_dependency"] and score["arm"] in ("A0", "A1", "A2"):
        stages.append("dependency_or_release_policy")
    if score["false_accepts"]:
        stages.append("semantic_verification_or_release")
    if score["false_rejects"]:
        stages.append("semantic_verification_or_suppression")
    return stages or ["needs_trace_adjudication"]


def _trace_diagnostics(case, upstream):
    shared = case.get("shared") or {}
    trace = case.get("trace") or {}
    final = {r["unit_id"]: r for r in shared.get("observations", ())}
    pre_deep = trace.get("decision_post", {}).get("observations", ())
    needed = {(u["unit_id"], target) for u in (upstream or {}).get("units", ())
              for target in u["mandatory_unit_ids"]}
    observed = {(uid, target) for uid, row in final.items() for target in row["mandatory"]}
    changed = []
    for row in pre_deep:
        uid = row["unit_id"]
        current = final.get(uid)
        fields = ("support", "citations", "qualifiers", "scope", "counter", "dependency_status", "mandatory")
        if current and any(current[f] != row[f] for f in fields):
            changed.append({"unit_id": uid, "before": {f: row[f] for f in fields},
                            "after": {f: current[f] for f in fields},
                            "reviewer_unit_label": next((u["eligibility"] for u in (upstream or {}).get("units", ())
                                                         if u["unit_id"] == uid), None)})
    correction = trace.get("corrective", {})
    return {
        "scope_status": trace.get("scope", {}).get("status"),
        "corrective_attempted": correction.get("ran", False),
        "corrective_bundle_changed": correction.get("pre_changed", False),
        "remaining_pre_gaps": [oid for oid, ob in trace.get("resolved_pre", {}).items() if ob["verdict"] != "full"],
        "missing_dependency_edges": sorted(needed - observed) if upstream is not None else None,
        "spurious_dependency_edges": sorted(observed - needed) if upstream is not None else None,
        "deep_changes": changed,
    }


def compare(by_id, first, other, metric, *, hypothesis=False, selector=lambda r: True):
    rows = []
    for qid, arms in sorted(by_id.items()):
        if first not in arms or other not in arms:
            raise Failure("INCOMPLETE_MATCHED_PAIR")
        a, b = arms[first], arms[other]
        if selector(a):
            if a[metric] is None or b[metric] is None:
                raise Failure("MISSING_PAIRED_OUTCOME")
            rows.append({"question_id": qid, "family": a["family"], "difference": a[metric] - b[metric]})
    return paired(rows, hypothesis=hypothesis), rows


def _primary_decision(first, aggregate, rows, final):
    families = {r["family"] for r in rows}
    pivots = {r["question_id"]: r for r in rows if r["arm"] == "A1"}
    novel = [r for r in rows if r["arm"] == "A2" and r["serious"] and not pivots[r["question_id"]]["serious"]]
    guardrail = zero_event_upper(len(families)) if not novel else None
    ratio = None
    a2, a1 = aggregate["A2"]["resources"], aggregate["A1"]["resources"]
    if a2["billed_complete"] and a1["billed_complete"] and a1["total_known_billed_usd"]:
        ratio = a2["total_known_billed_usd"] / a1["total_known_billed_usd"]
    first.update(new_serious_intents=[r["question_id"] for r in novel], guardrail_family_count=len(families),
                 guardrail_zero_event_upper=guardrail, cost_ratio=ratio, decision="inconclusive")
    lo, hi = first["ci95"]
    if not final:
        first["decision"] = "exploratory"
    elif novel or (hi is not None and hi < 0) or (ratio is not None and ratio > STAT["max_runtime_cost_ratio"]):
        first["decision"] = "negative"
    elif (lo is not None and lo > 0 and first["estimate"] >= STAT["min_mean_vcoc_delta"]
          and guardrail is not None and guardrail <= STAT["new_serious_error_upper_bound"] and ratio is not None):
        first["decision"] = "positive"
    return first


def analyze(manifest, cells, refs, review_rows, coordinator, final=False):
    if manifest["pending"]:
        raise Failure("UNEXECUTED_CELLS_CANNOT_ENTER_FINAL_DENOMINATOR" if final else "DEV_COHORT_STILL_PENDING")
    packet = {r["blind_id"]: r["rating"] for r in review_rows if r["status"] != "technical_failure"}
    key = {(r["cell_key"], r["arm"]): r for r in coordinator["release_rows"] + coordinator["technical_failures"]}
    by_id, metrics, detail, flips, diagnostics = defaultdict(dict), {}, [], [], {}
    upstream_by_group = defaultdict(list)
    for case in cells:
        ref = refs[case["question_id"]]
        group = ("replay" if case["scheduled_kind"] == "replay" else
                 case.get("stress", {}).get("kind", "stress") if case["scheduled_kind"] == "stress" else "E2E-R" + str(case["repeat"]))
        bucket = by_id[group]
        rated_case = bucket.setdefault(case["question_id"], {})
        upstream_added = set()
        for arm, out in case["outputs"].items():
            links = key[(case["cell_key"], arm)]
            upstream_id = links.get("upstream_id")
            up = packet.get(upstream_id)
            if upstream_id and up is None:
                raise Failure("UPSTREAM_REVIEW_ADJUDICATION_MISSING")
            if up is not None:
                validate_rating(up, UPSTREAM)
            rating = packet.get(links.get("blind_id"))
            if rating is None and out["disposition"] != "TECHNICAL_FAILURE":
                raise Failure("OUTPUT_REVIEW_ADJUDICATION_MISSING")
            score = score_item(out, ref, rating)
            rating = rating or {}
            selected = set(out["unit_ids"])
            independent = {r["unit_id"] for r in (up or {}).get("units", []) if r["eligibility"] == "independent"}
            ineligible = {r["unit_id"] for r in (up or {}).get("units", []) if r["eligibility"] == "ineligible"}
            verified = independent & set(out.get("eligible_unit_ids", []))
            score.update(question_id=case["question_id"], case=case["cell_key"], arm=arm, group=group,
                         family=ref["recommendation_family"], usage=_usage(case, arm),
                         disposition=out["disposition"], reference_partial=any(not o["addressable"] for o in ref["obligations"]),
                         useful_partial=rating.get("useful_partial", False),
                         source_ok=rating.get("source_compliant", False),
                         citation_links=rating.get("citation_links", {"correct": 0, "total": 0}),
                         qualifiers=rating.get("qualifiers", {"correct": 0, "total": 0}),
                         invalid_dependency="material_dependency_violation" in score["defects"],
                         independent_units=len(independent), ineligible_units=len(ineligible),
                         false_accepts=len(ineligible & selected), false_rejects=len(independent - selected),
                         verified_independent_units=len(verified), suppressed_valid_units=len(verified - selected))
            ev = _evidence_metrics(case, ref, up)
            deps = _dependency_counts(case, up)
            upstream_label = "shared" if group == "replay" or case["scheduled_kind"] == "stress" else arm
            if upstream_label not in upstream_added:
                upstream_by_group[f"{group}/{upstream_label}"].append((ev, deps))
                diagnostics[case["cell_key"]] = _trace_diagnostics(case, up)
                upstream_added.add(upstream_label)
            score["error_layers"] = _stage_codes(case, score, ev, up)
            rated_case[arm] = score
            detail.append(score)
    contrasts = {}
    for group, qgroups in by_id.items():
        arm_info = defaultdict(list)
        for qid, arms in qgroups.items():
            for arm, row in arms.items():
                arm_info[arm].append(row)
        metrics[group] = {arm: summarize_arm(value) for arm, value in arm_info.items()}
        comparisons = [("E2", "E1"), ("E2", "E0")] if group.startswith("E2E") else [("A2", "A1"), ("A2", "A0"), ("A1", "A3")]
        for first, other in comparisons:
            name = group + "/" + first + "-" + other
            contrast, _ = compare(qgroups, first, other, "vcoc", hypothesis=group == "replay" and (first, other) == ("A2", "A1"),
                                       selector=lambda row: bool(row["available"]))
            contrasts[name] = contrast
            if group.startswith("E2E"):
                contrast["correct_answer_coverage"], _ = compare(qgroups, first, other, "fully_correct",
                                                                 selector=lambda row: bool(row["available"]))
                current, comparator = (metrics[group][arm]["resources"]["cost_per_correct_answer_usd"]
                                       for arm in (first, other))
                contrast["cost_per_correct_answer_delta_usd"] = (
                    current - comparator if current is not None and comparator is not None else None)
            for qid, arms in qgroups.items():
                left, right = arms[first], arms[other]
                flips.append({"group": group, "contrast": first + "-" + other, "question_id": qid,
                              "case_left": left["case"], "case_right": right["case"], "from": right["disposition"],
                              "to": left["disposition"], "delta_vcoc": None if left["vcoc"] is None
                              else left["vcoc"] - right["vcoc"], "left_errors": left["defects"],
                              "right_errors": right["defects"], "left_layers": left["error_layers"],
                              "right_layers": right["error_layers"], "new_serious": left["serious"] and not right["serious"]})
    primary = None
    if "replay/A2-A1" in contrasts:
        primary = _primary_decision(contrasts["replay/A2-A1"], metrics["replay"],
                                    [r for r in detail if r["group"] == "replay"], final)
    stability = {}
    if "E2E-R2" in by_id:
        for arm in ("E0", "E1", "E2"):
            ids = sorted(by_id["E2E-R2"])
            left = [by_id["E2E-R1"][qid][arm] for qid in ids]
            right = [by_id["E2E-R2"][qid][arm] for qid in ids]
            changes = [abs(a["vcoc"] - b["vcoc"]) for a, b in zip(left, right) if a["vcoc"] is not None]
            stability[arm] = {
                "disposition_agreement": proportion(sum(a["disposition"] == b["disposition"] for a, b in zip(left, right)), len(ids), "repeated_intent"),
                "correctness_agreement": proportion(sum(a["fully_correct"] == b["fully_correct"] for a, b in zip(left, right)), len(ids), "repeated_intent"),
                "mean_absolute_vcoc_change": statistics.fmean(changes) if changes else None,
            }
    result = {"run_identity": manifest["identity"], "calibration_only": not final,
              "result_scope": ("adjudicated_final_matched_input" if primary else "adjudicated_follow_on") if final else "dev_exploratory",
              "final_lock_sha256": file_hash(FINAL_LOCK) if final else None, "primary": primary, "contrasts": contrasts,
              "per_arm": metrics, "stability": stability,
              "upstream": {key: summarize_upstream(value) for key, value in upstream_by_group.items()},
              "case_trace_diagnostics": diagnostics,
              "case_error_layers": Counter(e for row in detail for e in row["error_layers"]),
              "notes": ["Arm resource totals charge all shared calls to each arm for fair comparisons.",
                        "Provider costs are incomplete when billed usage is missing.",
                        "Stress and repeated executions are separate and add no independent intents."]}
    return result, detail, flips


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", nargs="?")
    parser.add_argument("--adjudicated")
    parser.add_argument("--planning-precision", action="store_true")
    args = parser.parse_args()
    if args.planning_precision:
        write_json(TASK / "runs/design_precision.json", planning_precision())
        return
    directory = RUN / args.run_id
    manifest, cells = load_cells(directory)
    final = manifest["identity"]["mode"] in ("final", "extended")
    lock = validate_final_lock() if final else None
    file = Path(args.adjudicated)
    coordinator = read_json(directory / "coordinator_key.json")
    if (coordinator["run_sha256"] != digest(manifest["identity"])
            or file_hash(directory / "blinded_packets.jsonl") != coordinator["packet_file_sha256"]):
        raise Failure("BLINDED_EVALUATION_PACKET_CHANGED")
    if final:
        receipt = read_json(file.with_suffix(".receipt.json"))
        if (receipt.get("adjudication_status") != "independent_human_adjudicated"
                or len(set(receipt.get("reviewer_ids", ()))) < 2
                or not receipt.get("clinical_reviewer_id") or receipt["labels_sha256"] != file_hash(file)
                or receipt["packet_sha256"] != coordinator["packet_file_sha256"]):
            raise Failure("FINAL_OUTPUT_ADJUDICATION_NOT_ELIGIBLE")
    result, rows, flips = analyze(manifest, cells, _reference_data(manifest["identity"]["mode"], lock),
                                  read_jsonl(file), coordinator, final=final)
    write_json(directory / "analysis.json", result)
    write_jsonl(directory / "paired_scores_and_errors.jsonl", rows)
    write_jsonl(directory / "decision_flips.jsonl", flips)
    overview = {k: result[k] for k in ("result_scope", "primary")}
    print(overview)


if __name__ == "__main__":
    main()
