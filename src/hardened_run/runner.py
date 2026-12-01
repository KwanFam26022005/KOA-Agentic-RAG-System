"""Run the latest frozen Task 21R protocol with one spend ledger."""
import argparse
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import closing
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import sqlite3
import time

from ev_arag.__main__ import load_env_file
from ev_arag.common import Failure, canonical, digest, file_hash, read_jsonl, write_json, write_jsonl
from ev_arag.costs import fetch_catalog
from ev_arag.harness import runtime_versions, writer_lock
from ev_arag.openrouter import ROUTES, OpenRouter, active_key
from ev_arag.retrieval import MiniLM
from evaluation import external, external_metrics, koa_score
from evaluation.external_data import load_references as med_references, load_split
from evaluation.infra import Checkpoints, LockedRetriever, now, read
from evaluation.koa_data import load_questions, load_references as koa_references
from evaluation.recovery import DIRECTORY as ORIGINAL

from . import koa_runtime, qualification, transport

TASK = Path(__file__).resolve().parent
ROOT = TASK.parent
T21 = ORIGINAL.parent.parent
HISTORICAL_DB = T21 / "runs" / "KOA-T21-v1" / "openrouter.sqlite"
RUN_ID = "KOA-T21R-hardened-v1"
RUN = TASK / "runs" / RUN_ID
OWNER_CAP = Decimal("8")
QUALIFICATION_RESERVE = .45
RETRY_RESERVE = .65
IN_FLIGHT_RESERVE = .20
PRIMARY_WORKERS = {"external": 4, "koa": 4, "koa-judge": 3}


def historical_calls():
    with closing(sqlite3.connect(HISTORICAL_DB.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute("SELECT * FROM calls ORDER BY rowid")]


def authorized_cap():
    try:
        cap = Decimal(os.environ.get("TASK21R_MAX_SPEND_USD", ""))
    except InvalidOperation:
        raise Failure("TASK21R_MAX_SPEND_USD_ABSENT_OR_INVALID") from None
    if not cap.is_finite() or not 0 < cap <= OWNER_CAP:
        raise Failure("TASK21R_CAP_OUTSIDE_OWNER_AUTHORIZATION")
    return cap


def planned_inputs():
    return {"external": load_split("evaluation"), "koa": load_questions()}


def verify_original(planned):
    pinned = {}
    for phase, expected in (("external", 120), ("koa", 24)):
        path = T21 / f"protocol.{phase}.lock.json"
        lock = read(path)
        if ([r["id"] for r in planned[phase]] != lock["planned_order"] or
                digest(planned[phase]) != lock["runtime_inputs_sha256"] or len(planned[phase]) != expected):
            raise Failure("FIXED_COHORT_MISMATCH")
        if lock["interpreter"] != runtime_versions():
            raise Failure("FROZEN_MINILM_RUNTIME_MISMATCH")
        pinned.update(lock["bound_files"])
        pinned[path.relative_to(ROOT).as_posix()] = file_hash(path)
    for relative, expected in pinned.items():
        if file_hash(ROOT / relative) != expected:
            raise Failure("ORIGINAL_PROTOCOL_INPUT_CHANGED")
    for name, expected in read(ORIGINAL / "protocol.transport.lock.json")["bound_v1_files"].items():
        if file_hash(T21 / name) != expected:
            raise Failure("ORIGINAL_TRANSPORT_INPUT_CHANGED")
    if file_hash(HISTORICAL_DB) != read(T21 / "run_manifest.json")["openrouter_ledger_sha256"]:
        raise Failure("ORIGINAL_LEDGER_CHANGED")
    for name in ("external/evaluation_runtime.jsonl", "external/evaluation_reference.jsonl",
                 "external/manifest.json", "koa/cohort_manifest.json", "method_freeze.json",
                 "cost_latency_ledger.json", "reproduction_checks.json", "research_decision.md",
                 "historical/reconciliation.json", "run_manifest.json"):
        p = T21 / name
        pinned[p.relative_to(ROOT).as_posix()] = file_hash(p)
    for path in ORIGINAL.glob("*.json*"):
        pinned[path.relative_to(ROOT).as_posix()] = file_hash(path)
    for relative, expected in read(T21 / "koa" / "cohort_manifest.json")["inputs"].items():
        if file_hash(ROOT / relative) != expected:
            raise Failure("ORIGINAL_KOA_REFERENCE_CHANGED")
        pinned[relative] = expected
    pinned[HISTORICAL_DB.relative_to(ROOT).as_posix()] = file_hash(HISTORICAL_DB)
    return dict(sorted(pinned.items()))


def deployment_fingerprint(pinned, planned):
    code = {name: file_hash(TASK / name) for name in (
        "transport.py", "koa_runtime.py", "qualification.py", "runner.py")}
    return {
        "run_id": RUN_ID, "transport_revision": transport.REVISION,
        "schema": "Task 20 closed wire schema with local cardinalities; Task 21 judging schema and prompts",
        "source_scope": "Task 21 and Task 20 source policies, pinned primitive code and MiniLM archive",
        "task21_inputs": pinned, "t21r_code": code,
        "planned": {phase: {"ids": [r["id"] for r in rows], "sha256": digest(rows)}
                    for phase, rows in planned.items()},
        "counts": {"external_groups": 39, "external_prediction_cells": 360, "koa_intents": 24,
                   "koa_addressable": 20, "koa_end_to_end_cells": 72, "dependence_replays": 24},
        "configuration": {
            "routes": ROUTES, "fallback": False, "pacing_gap_seconds": transport.GAPS,
            "max_in_flight_by_route": transport.SLOTS, "cooldown_429_seconds": transport.COOLDOWN,
            "socket_timeout_seconds": transport.TIMEOUT, "max_retry_after_seconds": transport.MAX_RETRY_AFTER,
            "max_retry_per_matched_job": 1, "max_primary_attempts": 1,
            "max_qualification_versions": 2, "workers": PRIMARY_WORKERS,
            "prompt_temperature": 0, "reasoning_effort": "low",
            "judge_max_tokens": "min(16384, Task21 input-shape cap + 3500)",
            "semantic_retries": 0, "planned_seed": 2104, "planned_bootstrap_draws": 10000,
            "live_qualification_is_excluded_from_primary": True,
        },
        "interpreter": runtime_versions(),
    }


def _stage(call):
    return call["stage"].removeprefix("e1_").removeprefix("e2_").removeprefix("draft01_")


def forecast(catalog):
    samples = defaultdict(list)
    for phase in ("external", "koa", "koa-judge"):
        for row in read_jsonl(ORIGINAL / f"{phase}_predictions.jsonl"):
            for call in row["usage"]:
                if call["status"] != "ok" or call.get("input_tokens") is None:
                    continue
                p = catalog[call["profile"]]["pricing_per_token"]
                cost = call["input_tokens"] * float(p["prompt"]) + (call.get("output_tokens") or 0) * float(p["completion"])
                samples[_stage(call)].append(cost)
    # Use full MedAESQA escalation, nearly all permitted KOA stages, and four
    # times the historical KOA Neon count. Reprice task-specific token usage.
    sizes = {
        "MedAESQA": {"external_v0": 120, "external_v1": 120, "external_neon": 120},
        "KOA_runtime": {"initial_planner": 24, "draft": 48, "decompose": 48, "pre": 24,
                        "pre_corrected": 24, "post": 48, "deep": 12},
        "KOA_blinded_evaluation": {koa_score.JUDGE_STAGE: 24},
    }
    sections = {}
    for phase, stages in sizes.items():
        metrics = {}
        for name, upper in stages.items():
            data = sorted(samples[name])
            p90 = external_metrics.percentile(data, .9)
            metrics[name] = {"historical_valid_calls": len(data), "stress_calls": upper,
                             "historical_repriced_p90_usd": p90, "estimate_usd": upper * p90}
        sections[phase] = {"stages": metrics, "estimated_usd": sum(v["estimate_usd"] for v in metrics.values())}
    headroom = {
        "judge_extra_output_stress_usd": 24 * 1500 * float(catalog["hydrogen"]["pricing_per_token"]["completion"]),
        "qualification_usd": QUALIFICATION_RESERVE,
        "retry_and_missing_metadata_usd": RETRY_RESERVE,
        "concurrent_dispatch_reserve_usd": IN_FLIGHT_RESERVE,
        "deterministic_local_aggregation_usd": 0,
    }
    return {
        "historical_source": "Task 21 final logical first-valid observations with reported token usage",
        "method": "P90 repriced per stage times stress call counts, plus explicit headroom",
        "sections": sections, "headroom": headroom,
        "conservative_estimate_usd": round(sum(s["estimated_usd"] for s in sections.values()) + sum(headroom.values()), 9),
        "limitation": "Empirical upper scenario. A global cumulative and in-flight hard spend gate applies to every request.",
    }


def _assert_auth():
    auth = OpenRouter(None).auth_smoke()
    if auth["is_management_key"] or auth["is_provisioning_key"]:
        raise Failure("INFERENCE_KEY_REQUIRED")
    if auth["limit_exhausted"]:
        raise Failure("OPENROUTER_KEY_CAP_EXHAUSTED")
    return auth


def freeze(run, fingerprint, catalog, estimate, cap, receipt):
    path = run / "protocol.json"
    protocol = {**fingerprint, "authorized_cap_usd": str(cap), "catalog_sha256": digest(catalog),
                "forecast_sha256": digest(estimate), "qualification_receipt_sha256": file_hash(receipt)}
    if path.exists():
        previous = read(path)
        if {k: v for k, v in previous.items() if k != "locked_utc"} != protocol:
            raise Failure("PRIMARY_PROTOCOL_ALREADY_FROZEN_DIFFERENTLY")
    else:
        write_json(path, {**protocol, "locked_utc": now()})
    return file_hash(path)


def _scope_telemetry(journal, prefix):
    return [item for item in journal.telemetry() if item["cell"] == prefix or item["cell"].startswith(prefix + "/")]


def dispatch(run, cap, pacer, namespace, job, operation):
    key = job.get("id") or job["blind_id"]
    cell = f"{namespace}/{key}"
    start = time.perf_counter()
    with closing(transport.EvidenceJournal(run / "openrouter.sqlite", cap)) as journal:
        api = transport.HardenedRouter(journal, pacer)
        try:
            core = operation(api, cell, job)
        except Failure as exc:
            core = {"status": "TECHNICAL_FAILURE", "error": exc.code}
            if exc.code in koa_runtime.STOP:
                core["blocker"] = exc.code
        return {**core, **({"blind_id": key} if "blind_id" in job else {}), "id": key,
                "wall_ms": round((time.perf_counter() - start) * 1000, 3), "usage": _scope_telemetry(journal, cell)}


def _blocker(row):
    return row.get("blocker") or next((arm.get("error") for arm in row.get("arms", {}).values()
                                      if arm.get("error") in koa_runtime.STOP), None)


def jobs(run, cap, pacer, namespace, tasks, operation, identity):
    ids = [j.get("id") or j["blind_id"] for j in tasks]
    if len(set(ids)) != len(ids):
        raise Failure("DUPLICATE_LOGICAL_EXECUTION")
    checkpoints = Checkpoints(run / "checkpoints" / namespace, identity)
    rows = {key: row for key in ids if (row := checkpoints.get(key)) is not None}
    remaining = iter(job for key, job in zip(ids, tasks) if key not in rows)
    blocker = next((reason for row in rows.values() if (reason := _blocker(row))), None)
    with ThreadPoolExecutor(max_workers=PRIMARY_WORKERS[namespace]) as pool:
        pending = set()

        def submit():
            job = next(remaining, None)
            if job is not None:
                pending.add(pool.submit(dispatch, run, cap, pacer, namespace, job, operation))

        if blocker is None:
            for _ in range(PRIMARY_WORKERS[namespace]):
                submit()
        while pending:
            completed, pending = wait(pending, return_when=FIRST_COMPLETED)
            for future in completed:
                row = future.result()
                checkpoints.put(row["id"], row)
                rows[row["id"]] = row
                blocker = blocker or _blocker(row)
            if len(rows) % (12 if namespace == "external" else 4) <= len(completed) - 1 or len(rows) == len(ids) or blocker:
                print(f"{namespace}: {len(rows)}/{len(ids)} checkpointed", flush=True)
            if blocker is None:
                for _ in completed:
                    submit()
    ready = [rows[key] for key in ids if key in rows]
    missing = [key for key in ids if key not in rows]
    write_jsonl(run / f"{namespace}_predictions.jsonl", ready)
    write_json(run / f"{namespace}_execution.json", {
        "planned": len(ids), "checkpointed": len(ready), "missing_ids": missing, "blocker": blocker,
        "protocol_lock_sha256": identity, "predictions_sha256": file_hash(run / f"{namespace}_predictions.jsonl"),
    })
    return ready


def _med(api, cell, public):
    return external.run_case(api.for_cell(cell), public)


def _judge(api, cell, packet):
    return {"status": "OK", "rating": koa_score.judge(api.for_cell(cell), packet)}


def replicate(run, cap, pacer, planned, retriever, identity):
    def koa_branch():
        rows = jobs(run, cap, pacer, "koa", planned["koa"],
                    lambda api, _cell, public: koa_runtime.run_case(api, retriever, public), identity)
        packets, mapping = koa_score.build_packets(rows, koa_references())
        write_jsonl(run / "koa_blinded_packets.jsonl", packets)
        write_json(run / "koa_blind_mapping.json", mapping)
        jobs(run, cap, pacer, "koa-judge", packets, _judge, digest([identity, packets, mapping]))

    with ThreadPoolExecutor(max_workers=2) as pool:
        med = pool.submit(jobs, run, cap, pacer, "external", planned["external"], _med, identity)
        koa = pool.submit(koa_branch)
        med.result()
        koa.result()


def run_workload(cap, *, qualification_only=False, resume_interrupted_qualification=False, run=RUN):
    active_key()
    regression = read(TASK / "regression_results.json")
    if regression["status"] != "passed" or any(
            file_hash(TASK / source) != sha for source, sha in regression["runtime_under_test"].items()):
        raise Failure("LOCAL_REGRESSION_NOT_PASSED")
    with writer_lock(run):
        planned = planned_inputs()
        pinned = verify_original(planned)
        if len({row["group_id"] for row in med_references("evaluation")}) != 39:
            raise Failure("FROZEN_EXTERNAL_GROUPS_MISMATCH")
        if set(koa_references()) != {q["id"] for q in planned["koa"]}:
            raise Failure("FROZEN_KOA_REFERENCES_MISMATCH")
        fingerprint = deployment_fingerprint(pinned, planned)
        fingerprint["regression_sha256"] = file_hash(TASK / "regression_results.json")
        live_catalog = fetch_catalog()
        catalog_path, estimate_path = run / "catalog.json", run / "budget_forecast.json"
        if catalog_path.exists() and read(catalog_path) != live_catalog:
            raise Failure("PINNED_CATALOG_CHANGED")
        write_json(catalog_path, live_catalog)
        estimate = forecast(live_catalog)
        write_json(estimate_path, estimate)
        if Decimal(str(estimate["conservative_estimate_usd"])) > cap:
            raise Failure("INSUFFICIENT_CAP_FOR_FULL_FROZEN_WORKLOAD")
        auth = _assert_auth()
        # Load the unchanged local encoder before spending on primary cells.
        retriever = None if qualification_only else LockedRetriever(MiniLM())
        pacer = transport.Pacer()
        actual_cap = float(cap)
        qualification_path = run / "live_qualification.json"
        with closing(transport.EvidenceJournal(run / "openrouter.sqlite", cap)) as journal:
            journal.reconcile_interrupted()
            if not qualification_path.exists():
                write_json(qualification_path, {"status": "in_progress", "authorization_usd": actual_cap,
                                                "runtime_sha256": digest(fingerprint), "auth": auth, "cases": []})
            previous = read(qualification_path)
            if previous["runtime_sha256"] != digest(fingerprint):
                archived = run / "live_qualification.v1-interrupted.json"
                if (not resume_interrupted_qualification or previous["status"] != "in_progress"
                        or archived.exists() or (run / "protocol.json").exists()):
                    raise Failure("QUALIFICATION_RUNTIME_CHANGED")
                write_json(archived, previous)
                previous = {**previous, "runtime_sha256": digest(fingerprint),
                            "resume": {"prior_receipt_sha256": file_hash(archived),
                                       "reason": "Local tuple reconstruction for archived Neon control; "
                                                 "the journal enforces exact request identity and reuses accepted results."}}
                write_json(qualification_path, previous)
            if previous["status"] == "in_progress":
                historical = {(r["cell"], r["stage"]): r for r in historical_calls()}
                checks = []
                for row in qualification.qualify(transport.HardenedRouter(journal, pacer), historical):
                    checks.append(row)
                    write_json(qualification_path, {**previous, "cases": checks})
                passed = len(checks) == len(qualification.cases()) and all(c["status"] == "passed" for c in checks)
                write_json(qualification_path, {**previous, "cases": checks, "status": "passed" if passed else "failed"})
            if read(qualification_path)["status"] != "passed":
                raise Failure("LIVE_CONTRACT_QUALIFICATION_FAILED")
        identity = freeze(run, fingerprint, live_catalog, estimate, cap, qualification_path)
        if not qualification_only:
            replicate(run, cap, pacer, planned, retriever, identity)
    return identity


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", help="Read only OPENROUTER_API_KEY into the child process")
    parser.add_argument("--qualification-only", action="store_true")
    parser.add_argument("--resume-interrupted-qualification", action="store_true")
    args = parser.parse_args()
    try:
        if args.env_file and not os.environ.get("OPENROUTER_API_KEY"):
            load_env_file(args.env_file)
        identity = run_workload(authorized_cap(), qualification_only=args.qualification_only,
                                resume_interrupted_qualification=args.resume_interrupted_qualification)
    except Failure as exc:
        print(exc.code, flush=True)
        return 2
    print(f"Frozen run {RUN_ID}, protocol {identity}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
