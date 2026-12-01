"""Deterministic cost projections, evaluation aggregation, and run inventory."""
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict
import argparse
from hashlib import sha256
import json
import platform
import sqlite3
from statistics import median

from ev_arag.common import Failure, file_hash, read_jsonl, write_json
from ev_arag.harness import runtime_versions

from .infra import ENGINEERING, LEDGER, LOCK, PHASE_LOCKS, ROOT, RUN, TASK, ledger_summary, now, phase_for, read


def percentile(values, fraction):
    if not values:
        return None
    values = sorted(values)
    offset = fraction * (len(values) - 1)
    lo = int(offset)
    hi = min(lo + 1, len(values) - 1)
    return values[lo] + (offset - lo) * (values[hi] - values[lo])


def ledger():
    if not LEDGER.exists():
        return []
    with closing(sqlite3.connect(LEDGER.as_uri() + "?mode=ro", uri=True, timeout=15)) as db:
        db.row_factory = sqlite3.Row
        return [{"cell": r["cell"], "stage": r["stage"], "attempt": r["attempt"], "profile": r["profile"],
                 "started_at": r["at"], "status": r["status"], "reserved_usd": r["reserve"] / 1e9,
                 "accounted_usd": r["charged"] / 1e9, **json.loads(r["metadata"])}
                for r in db.execute("SELECT * FROM calls ORDER BY rowid")]


def _units(rows):
    by_stage = defaultdict(list)
    for r in rows:
        if r["status"] == "ok" and r.get("billed_usd") is not None:
            by_stage[r["stage"]].append(r)
    return {
        name: {"count": len(items), "billed_median": median(i["billed_usd"] for i in items),
               "billed_p95": percentile([i["billed_usd"] for i in items], .95),
               "median_input_tokens": median(i["input_tokens"] for i in items),
               "median_output_tokens_including_reasoning": median(i["output_tokens"] for i in items),
               "observed_http_failure_count": sum(r["stage"] == name and r["status"] != "ok" for r in rows)}
        for name, items in sorted(by_stage.items())
        if all(i.get("input_tokens") is not None and i.get("output_tokens") is not None for i in items)
    }


def cost_forecast():
    from .external_data import load_split

    path = TASK / "cost_forecast.json"
    if any(p.exists() for p in PHASE_LOCKS.values()):
        return read(path)
    t20 = ROOT / "ev_arag/runs/KOA-T20-dev-v2/usage.json"
    worksheet = ROOT / "ev_arag/cost_worksheet.json"
    t20_ledger = ROOT / "ev_arag/runs/openrouter_dev.sqlite"
    historical = read(t20)
    with closing(sqlite3.connect(t20_ledger.as_uri() + "?mode=ro", uri=True)) as db:
        historical.extend({"stage": "offline_review", "status": status, **json.loads(metadata)}
                          for status, metadata in db.execute("SELECT status,metadata FROM calls WHERE stage='offline_review'"))
    cal = [r for r in ledger() if r["cell"].startswith("calibration/token-cap-v2/")]
    external = load_split("evaluation")
    prior = _units(historical)
    observed = _units(cal)
    stages = ("external_v0", "external_v1", "external_neon")
    if any(stage not in observed for stage in stages):
        raise Failure("TASK21_FORECAST_NEEDS_CALIBRATION_METERING")
    cases = 24
    contract_total = ledger_summary([r for r in ledger() if phase_for(r["cell"]) == "contract"])
    # Scenario assumptions concern cost only. The stopping rules and cohorts do
    # not depend on an observed semantic accuracy, escalation or cost trend.
    e_costs = {}
    k_costs = {}
    for level, field, e_deep, e_boost, counts, judge_multiple, retry_reserve in (
        ("expected", "billed_median", .60, 1.20,
         {"planner": 24, "draft": 38, "decompose": 37, "pre": 24, "pre_corrected": 18, "post": 37, "deep": 13},
         2.5, .25),
        ("high", "billed_p95", .80, 1.45,
         {"planner": 24, "draft": 44, "decompose": 43, "pre": 24, "pre_corrected": 22, "post": 43, "deep": 19},
         3.0, .38),
    ):
        ext_base = len(external) * (observed[stages[0]][field] + observed[stages[1]][field]
                                    + e_deep * observed[stages[2]][field]) * e_boost
        e_reserve = min(retry_reserve, .30)
        e_costs[level] = {"neon_fraction": e_deep, "external_token_cost_multiplier": e_boost,
                          "retry_reserve_usd": e_reserve, "estimated_bill_usd": round(ext_base, 6),
                          "estimated_with_retry_reserve_usd": round(ext_base + e_reserve, 6)}
        runtime_bill = sum(prior[name][field] * count for name, count in counts.items())
        judge_bill = cases * judge_multiple * prior["offline_review"][field]
        k_costs[level] = {"stage_calls": counts, "blinded_evaluator_calls": cases,
                          "review_cost_multiple_to_task20_single_output": judge_multiple,
                          "estimated_runtime_bill_usd": round(runtime_bill, 6),
                          "estimated_judge_bill_usd": round(judge_bill, 6),
                          "estimated_with_retry_reserve_usd": round(runtime_bill + judge_bill + retry_reserve, 6)}
    result = {
        "calculated_utc": now(), "estimate_scope": "Pricing estimates are distinct from later usage and dispatch ceilings.",
        "pricing_receipt": {"artifact": ENGINEERING.relative_to(ROOT).as_posix(), "sha256": file_hash(ENGINEERING),
                            "catalog": read(ENGINEERING)["catalog"]},
        "task20_actual_sources": {p.relative_to(ROOT).as_posix(): file_hash(p) for p in (t20, worksheet, t20_ledger)},
        "task20_stage_usage": prior, "calibration_v2_usage": observed, "contract_to_date": contract_total,
        "phase_caps_usd": {"contract": .45, "external": 2.70, "koa": 4.85, "total": 8.00},
        "external_pairs": len(external), "koa_intents": cases, "koa_planned_runtime_cells": cases * 3,
        "koa_replays": cases, "external": e_costs, "koa": k_costs,
        "execution_bounds": "Expected and stress forecasts are not guarantees. Reservations are per request and checked against phase and global caps. Cohort sizes were frozen before paid evaluation. If a phase exhausts its cap, retain and analyze checkpointed results.",
    }
    write_json(path, result)
    return result


def _latency(rows):
    ms = [r["latency_ms"] for r in rows if r.get("latency_ms") is not None]
    return {"n": len(ms), "p50_ms": percentile(ms, .5), "p95_ms": percentile(ms, .95)}


def usage_report(rows):
    def study_phase(row):
        cell = row["cell"]
        return {"transport_external": "external", "transport_koa": "koa"}.get(cell.split("/", 1)[0], phase_for(cell))

    return {"scope": "Actual shared-run expenditure. Model-reported charges exclude unknown request costs. Conservatively accounted usage reserves their ceilings; latency is per API call. Reasoning tokens are a subset of output.",
            "total": {**ledger_summary(rows), "latency": _latency(rows)},
            "by_phase": {
                phase: {**ledger_summary(items), "latency": _latency(items)}
                for phase in ("contract", "external", "koa")
                if (items := [r for r in rows if study_phase(r) == phase])},
            "by_transport_version": {
                version: {**ledger_summary(items), "latency": _latency(items)}
                for version in ("v1", "v2")
                if (items := [r for r in rows if r["cell"].startswith("transport_") == (version == "v2")])},
            "by_model": {model: {**ledger_summary(items), "latency": _latency(items)}
                         for model in sorted({r["profile"] for r in rows})
                         if (items := [r for r in rows if r["profile"] == model])},
            "failure_counts": dict(Counter(r.get("error", "OPEN_RESERVATION") for r in rows if r["status"] != "ok")),
            "calls": rows}


def _read_optional(path):
    return read(path) if path.is_file() else None


def _rows(path):
    return read_jsonl(path) if path.is_file() else []


def analyze(phase):
    from .execution import _planned, validate

    files = PHASE_LOCKS[phase]
    validate(phase)
    planned = _planned(phase)
    predictions = RUN / f"{phase}_predictions.jsonl"
    rows = _rows(predictions)
    calls = ledger()
    if phase == "external":
        from .external_data import load_references
        from .external_metrics import analyze as aggregate

        result = aggregate(rows, planned, load_references("evaluation"), calls)
    else:
        from .koa_data import load_references
        from .koa_score import analyze as aggregate

        packets = _rows(RUN / "koa_blinded_packets.jsonl")
        mapping = _read_optional(RUN / "koa_blind_mapping.json") or {}
        judgments = _rows(RUN / "koa_judgments.jsonl")
        result = aggregate(rows, planned, load_references(), packets, mapping, judgments, calls)
    target = TASK / f"{phase}_results.json"
    write_json(target, {"phase_lock_sha256": file_hash(files), "results": result})
    return {"phase": phase, "recorded_case_rows": len(rows), "planned": len(planned),
            "artifact": target.relative_to(ROOT).as_posix(), "sha256": file_hash(target)}


def status():
    from .recovery import DIRECTORY, RECEIPT

    rows = ledger()
    cost = TASK / "cost_latency_ledger.json"
    write_json(cost, usage_report(rows))
    names = [LOCK, ENGINEERING, *PHASE_LOCKS.values(), TASK / "cost_forecast.json",
             TASK / "historical/reconciliation.json", TASK / "external/manifest.json", TASK / "koa/cohort_manifest.json",
             RUN / "calibration_summary.json", RUN / "koa_judge_smoke.json", RUN / "external_predictions.jsonl",
             RUN / "koa_predictions.jsonl", RUN / "koa_blinded_packets.jsonl", RUN / "koa_blind_mapping.json",
             RUN / "koa_judgments.jsonl", cost, TASK / "external_results.json", TASK / "koa_results.json",
             TASK / "method_freeze.json", TASK / "research_decision.md", TASK / "local_verification.json",
             TASK / "reproduction_checks.json", TASK / "reporting.py", TASK / "verify_reproduction.py",
             RUN / "transport_probe.json", RECEIPT]
    for name in ("external", "koa", "koa-judge"):
        names.extend(DIRECTORY / f"{name}_{kind}" for kind in ("execution.json", "predictions.jsonl"))
    names.extend(DIRECTORY / name for name in ("external_results.json", "koa_results.json",
                 "koa_blinded_packets.jsonl", "koa_blind_mapping.json"))
    phase_reports = {name: _read_optional(RUN / f"{name}_execution.json")
                     for name in ("external", "koa", "koa-judge")}
    transport_reports = {name: _read_optional(DIRECTORY / f"{name}_execution.json")
                         for name in ("external", "koa", "koa-judge")}
    method = _read_optional(TASK / "method_freeze.json")
    manifest = {"run_id": RUN.name, "updated_utc": now(), "protocol_id": read(LOCK)["id"],
                "status": method["execution_status"] if method else "in_progress",
                "execution_platform": platform.platform(), "dependency_versions": runtime_versions(),
                "authorization_usd": read(LOCK)["budget"]["authorized_max_usd"],
                "phase_reports": phase_reports, "transport_recovery_reports": transport_reports,
                "ledger": ledger_summary(rows), "openrouter_ledger_sha256": file_hash(LEDGER) if LEDGER.exists() else None,
                "artifacts": {p.relative_to(ROOT).as_posix(): file_hash(p) for p in names if p.is_file()}}
    write_json(TASK / "run_manifest.json", manifest)
    return {"status": manifest["status"], "ledger": manifest["ledger"], "phases": {
        name: {key: report[key] for key in ("planned", "checkpointed", "blocker")} if report else None
        for name, report in (transport_reports if RECEIPT.exists() else phase_reports).items()}}


def reproduce_transport():
    """Aggregate sealed transport outputs without credentials or inference."""
    from ev_arag.retrieval import Scope

    from .execution import _planned, validate
    from .external_data import load_references as external_references
    from .external_metrics import analyze as external_analyze
    from .koa_data import load_references
    from .koa_score import analyze as koa_analyze
    from .recovery import DIRECTORY, RECEIPT

    validate("external")
    validate("koa")
    for path, sha in read(RECEIPT)["bound_v1_files"].items():
        if file_hash(TASK / path) != sha:
            raise Failure("TRANSPORT_V1_SNAPSHOT_CHANGED")
    calls = ledger()
    ext_rows = read_jsonl(DIRECTORY / "external_predictions.jsonl")
    ext = external_analyze(ext_rows, _planned("external"), external_references("evaluation"), [])
    ext["logical_stage_usage"] = ext.pop("actual_shared_expenditure")
    ext["physical_expenditure_v1_plus_v2"] = ledger_summary([
        x for x in calls if x["cell"].startswith(("external/", "transport_external/"))])
    rows = read_jsonl(DIRECTORY / "koa_predictions.jsonl")
    for row in rows:
        initial = row["traces"]["initial"]
        if initial.get("scope"):
            # JSONL sorts keys. The sealed live summary used the Scope field order.
            initial["scope"] = asdict(Scope(**initial["scope"]))
    packets = read_jsonl(DIRECTORY / "koa_blinded_packets.jsonl")
    mapping = read(DIRECTORY / "koa_blind_mapping.json")
    judges = read_jsonl(DIRECTORY / "koa-judge_predictions.jsonl")
    logical = [entry for row in rows + judges for entry in row["usage"]]
    result = koa_analyze(rows, _planned("koa"), load_references(), packets, mapping, judges, logical)
    result["logical_stage_usage"] = result.pop("actual_shared_run_usage")
    result["physical_expenditure_v1_plus_v2"] = ledger_summary([
        x for x in calls if x["cell"].startswith(("koa/", "koa-judge/", "transport_koa/"))])
    hashes = {}
    for phase, data in (("external", ext), ("koa", result)):
        value = {"transport_lock_sha256": file_hash(RECEIPT), "results": data}
        body = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        expected = sha256(body.encode("utf-8")).hexdigest()
        path = DIRECTORY / f"{phase}_results.json"
        if path.is_file() and file_hash(path) != expected:
            raise Failure("TASK21_OFFLINE_REPRODUCTION_HASH_MISMATCH")
        if not path.exists():
            write_json(path, value)
        hashes[phase] = expected
    return hashes


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transport", required=True, action="store_true")
    parser.parse_args()
    print(json.dumps(reproduce_transport(), ensure_ascii=True))
