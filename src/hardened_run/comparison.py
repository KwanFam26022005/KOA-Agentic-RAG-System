"""Task 21 versus Task 21R case-aligned operational and statistical comparisons."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta
from decimal import Decimal
import json
import re
import sqlite3

from ev_arag.analysis import paired
from ev_arag.common import digest, read_jsonl
from evaluation import external_metrics, koa_score
from evaluation.infra import read

from .historical_audit import logical_cell
from .runner import ORIGINAL, historical_calls, med_references, koa_references, planned_inputs


def redact_management_references(value):
    if isinstance(value, str):
        return re.sub(r"https://openrouter\.ai/(?:workspaces/[^/\s]+/)?keys/[^\s\\\"']+",
                      "[redacted OpenRouter key-management URL]", value)
    if isinstance(value, dict):
        return {k: redact_management_references(val) for k, val in value.items()}
    if isinstance(value, list):
        return [redact_management_references(val) for val in value]
    return value


def ledger_records(run=None):
    if run is None:
        raw = historical_calls()
    else:
        uri = (run / "openrouter.sqlite").as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.row_factory = sqlite3.Row
            raw = [dict(row) for row in db.execute("SELECT * FROM calls ORDER BY rowid")]
    return [{
        "cell": r["cell"], "stage": r["stage"], "attempt": r["attempt"], "profile": r["profile"],
        "started_at": r["at"], "status": r["status"], "identity": r["identity"],
        "reserved_usd": r["reserve"] / 1e9, "accounted_usd": r["charged"] / 1e9,
        **redact_management_references(json.loads(r["metadata"])),
    } for r in raw]


def _sum(calls, field):
    return float(sum((Decimal(str(call[field])) for call in calls if call.get(field) is not None), Decimal(0)))


def _usage(calls):
    initial = [row for row in calls if row["attempt"] == 0]
    retries = [row for row in calls if row["attempt"] > 0]
    failures = [row for row in calls if row["status"] in {"error", "retryable"}]
    groups = defaultdict(list)
    for row in calls:
        groups[(logical_cell(row["cell"]), row["stage"])].append(row)
    first_failed = [group for group in groups.values() if group[0]["status"] != "ok"]
    recovered = [group for group in first_failed if group[-1]["status"] == "ok"]
    valid = sum(group[-1]["status"] == "ok" for group in groups.values())
    starts = [datetime.fromisoformat(row["started_at"]) for row in calls]
    finished = [start + timedelta(milliseconds=row.get("latency_ms", 0)) for start, row in zip(starts, calls)]
    return {
        "physical_attempts": len(calls), "logical_request_stages": len(groups),
        "logical_first_attempt_failures": external_metrics.ratio(len(first_failed), len(groups)),
        "physical_version_first_attempt_failures": external_metrics.ratio(
            sum(r["status"] != "ok" for r in initial), len(initial)),
        "recovered_logical_requests": len(recovered),
        "unrecovered_logical_stages": sum(group[-1]["status"] in {"error", "retryable"} for group in groups.values()),
        "failed_physical_attempts": len(failures), "terminal_successful_logical_requests": valid,
        "live_reserved_pending": sum(r["status"] == "reserved" for r in calls),
        "retry_attempts": len(retries), "retry_service_latency_ms": _sum(retries, "latency_ms"),
        "observed_calendar_elapsed_seconds": (max(finished) - min(starts)).total_seconds() if starts else None,
        "retry_backoff_seconds_logged": _sum(calls, "retry_delay_seconds"),
        "failed_attempt_service_latency_ms": _sum(failures, "latency_ms"),
        "original_v2_redispatches_for_prior_requests": sum(
            sum(a["cell"].startswith("transport_") for a in g) for g in groups.values()
            if g[0]["cell"] != g[-1]["cell"]),
        "input_tokens_reported": int(_sum(calls, "input_tokens")),
        "output_tokens_reported": int(_sum(calls, "output_tokens")),
        "reasoning_tokens_reported_subset_of_output": int(_sum(calls, "reasoning_tokens")),
        "requests_without_token_counts": sum(r.get("input_tokens") is None for r in calls),
        "cost_receipts": sum(r.get("billed_usd") is not None for r in calls),
        "cost_unresolved_attempts": sum(r.get("billed_usd") is None for r in calls),
        "provider_reported_total_usd": _sum(calls, "billed_usd"),
        "local_token_price_estimate_when_available_usd": _sum(calls, "locally_estimated_usd"),
        "sum_of_initial_reservations_usd": _sum(calls, "reserved_usd"),
        "sum_of_unsettled_charges_held_usd": _sum([r for r in calls if r.get("billed_usd") is None], "accounted_usd"),
        "conservative_total_usd": _sum(calls, "accounted_usd"),
        "provider_reported_failed_attempts_usd": _sum(failures, "billed_usd"),
        "conservative_failed_attempts_usd": _sum(failures, "accounted_usd"),
        "provider_reported_retry_attempts_usd": _sum(retries, "billed_usd"),
        "conservative_retry_attempts_usd": _sum(retries, "accounted_usd"),
        "provider_reported_usd_per_successful_stage": _sum(calls, "billed_usd") / valid if valid else None,
        "accounted_usd_per_successful_stage": _sum(calls, "accounted_usd") / valid if valid else None,
        "failure_codes": dict(Counter(r.get("error", "none") for r in failures)),
        "service_latency_ms": external_metrics.distribution(r["latency_ms"] for r in calls if "latency_ms" in r),
        "valid_service_latency_ms": external_metrics.distribution(r["latency_ms"] for r in calls
                                                                  if r["status"] == "ok" and "latency_ms" in r),
    }


def _phase(row):
    return logical_cell(row["cell"]).split("/", 1)[0]


def metering(original, hardened, run=None):
    def summarize(calls):
        groups = defaultdict(list)
        stages = defaultdict(list)
        for row in calls:
            groups[_phase(row)].append(row)
            stages[(_phase(row), row["stage"])].append(row)
        return {"total": _usage(calls), "by_phase": {key: _usage(group) for key, group in sorted(groups.items())},
                "by_phase_stage": {f"{phase}/{stage}": _usage(group) for (phase, stage), group in sorted(stages.items())}}

    result = {
        "actual_physical": {"original": summarize(original), "hardened": summarize(hardened)},
        "primary_physical": {name: _usage([c for c in calls if _phase(c) in {"external", "koa", "koa-judge"}])
                             for name, calls in (("original", original), ("hardened", hardened))},
        "fresh_attempts": hardened,
        "definitions": {
            "reported_amount": "Provider-reported usage cost after validation; it is only the known component when receipts are missing.",
            "recovery_cost": "A retry is a separate physical request. Both attempts of recovered stages stay in the ledger.",
            "reserve": "The sum of original per-call ceilings is gross throughput. The conservative cumulative exposure is "
                "provider-reported costs plus the retained ceiling for each unresolved attempt.",
            "latency": "API service time excludes queuing/backoff. Logical service latency and matched wall time appear in the cohort metrics.",
            "standalone": "Arm projections in the cohort results assign reused work to each standalone comparator. "
                "Actual expenditure counts each paid request exactly once and excludes no failed attempts.",
        },
    }
    if run is not None:
        result["fresh_logical_wall"] = {phase: external_metrics.distribution(
            row["wall_ms"] for row in read_jsonl(run / f"{phase}_predictions.jsonl")) for phase in ("external", "koa", "koa-judge")}
        efficiencies = {}
        for name, directory, actual in (("original", ORIGINAL, original), ("hardened", run, hardened)):
            efficiencies[name] = {}
            for phase in ("external", "koa"):
                rows = read_jsonl(directory / f"{phase}_predictions.jsonl")
                valid = (sum(all(v["status"] == "OK" for v in r["arms"].values()) for r in rows) if phase == "external"
                         else sum(all(v["disposition"] != "TECHNICAL_FAILURE" for v in r["outputs"].values()) for r in rows))
                calls = [r for r in actual if _phase(r) == phase]
                efficiencies[name][phase] = {
                    "completed_matched_jobs": len(rows), "jobs_with_all_runtime_arms_valid": valid,
                    "provider_reported_usd_per_all_valid_job": _sum(calls, "billed_usd") / valid if valid else None,
                    "conservative_usd_per_all_valid_job": _sum(calls, "accounted_usd") / valid if valid else None,
                }
        result["shared_expenditure_per_completed_valid_job"] = efficiencies
    return result


def fresh_scores(run):
    planned = planned_inputs()
    external = read_jsonl(run / "external_predictions.jsonl")
    koa = read_jsonl(run / "koa_predictions.jsonl")
    packets = read_jsonl(run / "koa_blinded_packets.jsonl")
    mapping = read(run / "koa_blind_mapping.json")
    judge = read_jsonl(run / "koa-judge_predictions.jsonl")
    calls = ledger_records(run)
    ext_result = external_metrics.analyze(external, planned["external"], med_references("evaluation"), [])
    koa_result = koa_score.analyze(koa, planned["koa"], koa_references(), packets, mapping, judge, calls)
    return ext_result, koa_result


def compare_external(old, new):
    prior, fresh = [{r["id"]: r for r in version["scored_pairs"]} for version in (old, new)]
    if prior.keys() != fresh.keys():
        raise ValueError("MedAESQA comparison requires the frozen roster in both runs")
    changes, effects, results = {}, {}, {}
    for arm in ("V0", "V1", "V2"):
        records = []
        changed, invalid = [], []
        for key, a in prior.items():
            b = fresh[key]
            gold = a["mapped_label"]
            if (a["group_id"], gold, a["four_class_label"]) != (b["group_id"], b["mapped_label"], b["four_class_label"]):
                raise ValueError("Frozen MedAESQA labels/groups changed")
            left, right = a["mapped"][arm], b["mapped"][arm]
            records.append({"id": key, "group_id": a["group_id"], "mapped_label": gold,
                            "mapped": {"original": left, "hardened": right}})
            row = {"id": key, "group_id": a["group_id"], "reference": gold, "original": left, "hardened": right,
                   "original_four": a["four"][arm], "hardened_four": b["four"][arm],
                   "original_error": a["errors"].get(arm), "hardened_error": b["errors"].get(arm),
                   "original_correct": left == gold, "hardened_correct": right == gold}
            if left in external_metrics.UNAVAILABLE or right in external_metrics.UNAVAILABLE:
                invalid.append(row)
            elif a["four"][arm] != b["four"][arm]:
                changed.append(row)
        both = [r for r in records if all(x not in external_metrics.UNAVAILABLE for x in r["mapped"].values())]
        effects[arm] = {"planned": external_metrics.contrast(records, "original", "hardened"),
                        "both_valid": external_metrics.contrast(both, "original", "hardened") if invalid else None}
        changes[arm] = {"with_technical_or_missing_outcomes": invalid, "valid_four_class_changes": changed,
                        "additional_correct_technically_recovered": sum(
                            r["original"] in external_metrics.UNAVAILABLE and r["hardened_correct"] for r in invalid)}
        results[arm] = {name: measured["arms"][arm]["mapped_three_class_planned"]
                        for name, measured in (("Task21", old), ("Task21R", new))}
    return {"planned_pairs": len(fresh), "groups": new["group_count"], "arms": results, "paired_across_runs": effects,
            "case_changes": changes, "within_original": old["contrasts"], "within_hardened": new["contrasts"],
            "neon": {"Task21": old["transitions"], "Task21R": new["transitions"]}}


def _cluster_effect(rows):
    summary = paired(rows, seed=2104, draws=10_000)
    if summary["families"] < 8:
        summary["descriptive_group_bootstrap_percentiles"] = summary["ci95"]
        summary["ci95"] = [None, None]
        summary["uncertainty_note"] = "The recommendation-family count is too small for a nominal 95% interpretation."
    return summary


def _case_rows(run):
    name = "koa_predictions.jsonl"
    return {r["id"]: r for r in read_jsonl(run / name)}


def compare_koa(old, new, run):
    prior, fresh = [{r["E0"]["id"]: r for r in version["scoring_rows"]} for version in (old, new)]
    raw_old, raw_new = _case_rows(ORIGINAL), _case_rows(run)
    all_refs = koa_references()
    ids = list(all_refs)
    disputed = {"SC001", "SC014", "SC020", "SC030", "SC049", "SC060"}

    metrics = ("correct", "appropriate", "release", "unjustified", "unsupported_release")
    effects, changes = {}, {}
    for arm in koa_score.ARMS:
        effects[arm] = {}
        for metric in metrics:
            relevant = [k for k in ids if metric != "correct" or all_refs[k]["answerability"] != "NOT_ADDRESSED_IN_CORPUS"]
            observed = [{"question_id": k, "family": all_refs[k]["family"],
                         "difference": fresh[k][arm][metric] - prior[k][arm][metric]}
                        for k in relevant if k in prior and k in fresh]
            effects[arm][metric] = {**_cluster_effect(observed), "planned_pairs": len(relevant),
                                     "missing_pairs": len(relevant) - len(observed)}
        changes[arm] = []
        for key in ids:
            a = prior.get(key, {}).get(arm)
            b = fresh.get(key, {}).get(arm)
            if a is None or b is None:
                changes[arm].append({"id": key, "original_present": a is not None, "hardened_present": b is not None})
                continue
            fields = ("correct", "disposition", "runtime_disposition", "failure", "judged_correctness",
                      "alternative_correctness", "correct_bounds")
            old_out, new_out = [data[key]["outputs"][arm] for data in (raw_old, raw_new)]
            text_a, text_b = digest(old_out["text"]), digest(new_out["text"])
            changes[arm].append({
                "id": key, "cluster": a["cluster"], "family": a["family"],
                "original": {k: a[k] for k in fields}, "hardened": {k: b[k] for k in fields},
                "original_output_text_sha256": text_a, "hardened_output_text_sha256": text_b,
                "output_text_changed": text_a != text_b,
                "technical_recovery": a["runtime_disposition"] == "TECHNICAL_FAILURE" and b["runtime_disposition"] != "TECHNICAL_FAILURE",
            })
    planned = [key for key in ids if all_refs[key]["answerability"] != "NOT_ADDRESSED_IN_CORPUS"]
    sensitivity = {}
    for version, data in (("Task21", prior), ("Task21R", fresh)):
        values = {}
        for comparison, arms in {"E1_minus_E0": ("E1", "E0"), "E2_minus_E1": ("E2", "E1"),
                                 "E2_minus_E0": ("E2", "E0"), "E2-D_minus_E2": ("E2-D", "E2")}.items():
            better, base = arms
            cases = {}
            for exclusion in ((), ("SC049",), ("SC014",), ("SC030",), ("SC049", "SC014", "SC030")):
                use = [x for x in planned if x in data and all_refs[x]["cluster"] not in exclusion]
                vals = [data[k][better]["correct"] - data[k][base]["correct"] for k in use]
                cases["plus".join(exclusion) if exclusion else "none"] = {
                    "pairs": len(use), "correctness_count_difference": sum(vals),
                    "paired_delta": sum(vals) / len(use) if use else None,
                }
            valid = [x for x in planned if x in data and not (
                data[x][better]["failure"] or data[x][base]["failure"])]
            vals = [data[k][better]["correct"] - data[k][base]["correct"] for k in valid]
            cases["both_runtime_valid_only"] = {"pairs": len(valid), "correctness_count_difference": sum(vals),
                                                "paired_delta": sum(vals) / len(valid) if valid else None}
            values[comparison] = cases
        sensitivity[version] = values
    return {
        "paired_across_runs": effects, "changes": changes, "within_original": old["paired_contrasts"],
        "within_hardened": new["paired_contrasts"],
        "sensitivity_exploratory": sensitivity,
        "disputed_or_historically_informative_cases": {arm: [
            r for r in rows if r.get("cluster") in disputed] for arm, rows in changes.items()},
        "metrics_original": old["arms"], "metrics_hardened": new["arms"],
        "interpretation": "These repeated measurements share the same intent families. Differences include provider/runtime "
            "effects, sampling variation of fresh LLM outputs and scoring variation. The data cannot isolate their causal shares.",
    }
