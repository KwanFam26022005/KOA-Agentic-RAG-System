"""Seal analysis, reproduction and spend receipts for the frozen fresh run."""
import argparse
from collections import Counter, defaultdict
from difflib import unified_diff
import json
import os

from ev_arag.__main__ import load_env_file
from ev_arag.common import atomic_write, digest, file_hash, read_jsonl, write_json
from ev_arag.harness import writer_lock
from ev_arag.openrouter import active_key
from evaluation import koa_score
from evaluation.infra import now, read

from . import comparison, historical_audit, reproduce, semantic_audit
from .runner import ORIGINAL, RUN, T21, TASK, RUN_ID


RESULT_FILES = {"external": "external_results.json", "koa": "koa_results.json"}


def _evaluation_status(judges):
    semantic_disagreements = {"claims disagree with answer mode", "CORRECT conflicts with detailed ratings"}
    contract_failures, unresolved = [], []
    for row in judges:
        packet = row["id"]
        if row["status"] != "OK":
            contract_failures.append({"packet_id": packet, "issues": [row["error"]]})
            continue
        rating = row["rating"]
        issues = list(rating["unassigned_response_issues"])
        for aid, answer in rating["answers"].items():
            issues.extend(f"{aid}: {x}" for x in answer["issues"] if x not in semantic_disagreements)
            score = answer.get("rating") or {}
            disputes = [x for x in answer["issues"] if x in semantic_disagreements]
            if score.get("correctness") == "UNCERTAIN" or disputes:
                unresolved.append({"packet_id": packet, "answer_id": aid, "reason": disputes or ["UNCERTAIN"]})
        for bid, bundle in rating["bundles"].items():
            if bundle.get("rationale") == "Missing or invalid exact bundle judgment":
                issues.append(f"{bid}: {bundle['rationale']}")
        if issues:
            contract_failures.append({"packet_id": packet, "issues": issues})
    return {"terminal_judge_contract_failures": contract_failures, "unresolved_semantic_judgments": unresolved}


def _execution_status(run, med, koa, offline_checks):
    run_reports = {phase: read(run / f"{phase}_execution.json") for phase in ("external", "koa", "koa-judge")}
    eval_state = _evaluation_status(read_jsonl(run / "koa-judge_predictions.jsonl"))
    ext_technical = {arm: r["mapped_three_class_planned"]["technical_failure"]
                     for arm, r in med["arms"].items()}
    ext_missing = {arm: r["mapped_three_class_planned"]["not_executed"]
                   for arm, r in med["arms"].items()}
    koa_technical = {arm: r["technical_failure"] for arm, r in koa["arms"].items()}
    koa_rows = read_jsonl(run / "koa_predictions.jsonl")
    withheld = [{"id": r["id"], "arm": arm, "cause": out["failure"]}
                for r in koa_rows for arm, out in r["outputs"].items() if out.get("execution_status") == "NOT_EXECUTED"]
    inherited_replay_failures = [r["id"] for r in koa_rows if r["outputs"]["E2"].get("failure")]
    independent_replay_failures = [r["id"] for r in koa_rows if r["outputs"]["E2-D"].get("failure")
                                   and not r["outputs"]["E2"].get("failure")]
    incomplete = (med["completed_rows"] != med["planned"] or koa["observed_intents"] != koa["planned_intents"]
                  or any(x["numerator"] for x in ext_missing.values()) or withheld
                  or any(report["missing_ids"] for report in run_reports.values()))
    residual = (any(r["numerator"] for r in [*ext_technical.values(), *koa_technical.values()])
                or eval_state["terminal_judge_contract_failures"]
                or koa["judge_packets"] != koa["planned_intents"] or offline_checks["status"] != "passed")
    status = "REPLICATION_INCOMPLETE" if incomplete else "RESIDUAL_FAILURES_REMAIN" if residual else "CLEAN_REPLICATION_ACHIEVED"
    return {
        "status": status, "receipts": run_reports, "external_technical": ext_technical, "external_not_executed": ext_missing,
        "koa_technical": koa_technical, "koa_admission_withheld_cells": withheld,
        "e2d_inherited_failure_samples": inherited_replay_failures,
        "e2d_independent_replay_failure_samples": independent_replay_failures,
        "e2d_observed_valid_replays": len(koa_rows) - len(inherited_replay_failures) - len(independent_replay_failures),
        "judge_packets": koa["judge_packets"], "judge_decoded_packets": koa["judge_responses"], **eval_state,
    }


def _fresh_failure_details(run, calls, execution):
    indexed = defaultdict(list)
    for row in calls:
        indexed[(row["cell"], row["stage"])].append(row)
    errors = []
    for key, attempts in indexed.items():
        if all(row["status"] == "ok" for row in attempts):
            continue
        first = next(row for row in attempts if row["status"] != "ok")
        serialized = json.dumps(first.get("sanitized_error_body", ""), ensure_ascii=True).casefold()
        if "user location is not supported" in serialized:
            category = "provider_geo_eligibility"
            root_status, root = "CONFIRMED", "Provider-reported location precondition"
        elif "key limit exceeded (total limit)" in serialized:
            category = "credential_lifetime_limit"
            root_status, root = "CONFIRMED", "OpenRouter denied dispatch because the API key reached its cumulative spending limit"
        elif first.get("error") == "CHAT_OUTPUT_TRUNCATED":
            category, root_status, root = "response_token_limit", "CONFIRMED", "Total output reached budget"
        elif first.get("error") == "HTTP_429":
            category, root_status, root = "transport_rate_limit", "CONFIRMED", "HTTP 429; exact upstream bucket unresolved"
        else:
            category, root_status, root = "refer_to_attempt_evidence", "UNRESOLVED", "Refer to attempt metadata"
        cell = key[0]
        errors.append({
            "id": "T21R-" + digest(list(key))[:16], "physical_cell": cell,
            "stage": key[1], "first_failed_attempt_error": first.get("error"), "category": category,
            "root_cause_status": root_status, "root_cause_evidence": root,
            "requested_profile": first["profile"], "requested_route": "google-ai-studio",
            "recovered_in_run": attempts[-1]["status"] == "ok", "terminal_status": attempts[-1]["status"],
            "affected_runtime_arms": historical_audit._arms(cell, key[1]),
            "attempts": attempts,
        })
    source_out = []
    for row in read_jsonl(run / "koa_predictions.jsonl"):
        for branch, trace in row["traces"].items():
            fail = trace.get("failure")
            if not fail:
                continue
            name = f'{branch.lower()}_{fail["stage"]}'
            paid_fail = any(u["stage"] == name and u["status"] == "error" for u in row["usage"])
            if not paid_fail:
                source_out.append({"id": row["id"], "branch": branch, **fail,
                                   "affected_arms": [k for k, v in row["failure_source_by_arm"].items() if v == branch]})
    return {
        "unique_failed_requests": len(errors), "failed_request_categories": dict(Counter(r["category"] for r in errors)),
        "requests": errors, "local_application_or_replay_failures": source_out,
        "engineering_control_failures": [{
            "phase": "qualification", "case": "control_neon_deep", "status": "CONFIRMED",
            "root_cause": "Archived PRE-Neon counter_ids were JSON lists; the merge concatenates tuples.",
            "remediation": "Restore tuple-valued fields from the archive and run the same merge on the already accepted response.",
            "extra_paid_redispatches": 0, "valid_provider_response_preserved": True,
            "receipt": "live_qualification.v1-interrupted.json",
        }] if (run / "live_qualification.v1-interrupted.json").exists() else [],
        "offline_evaluation_contract_failures": execution["terminal_judge_contract_failures"],
        "notes": "Provider-reported geographic preconditions identify the immediate rejection. Key or route eligibility "
                 "internals are unavailable. A fixed route was kept throughout and HTTP 400 remained a terminal outcome.",
    }


def _emit_patch():
    names = ("transport.py", "koa_runtime.py", "qualification.py", "runner.py", "test_runtime.py", "regression.py")
    pieces = []
    for name in names:
        path = TASK / name
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        pieces.extend(unified_diff([], lines, fromfile="/dev/null", tofile=f"b/{TASK.name}/{name}"))
    atomic_write(TASK / "runtime_changes.patch", "".join(pieces))


def finalize(run=RUN, *, check_secret=False):
    with writer_lock(run):
        med, koa = comparison.fresh_scores(run)
        original_med = read(ORIGINAL / "external_results.json")["results"]
        original_koa = read(ORIGINAL / "koa_results.json")["results"]
        for phase, result in (("external", med), ("koa", koa)):
            write_json(run / RESULT_FILES[phase], result)
        checks = reproduce.replay(run)
        repeated = comparison.fresh_scores(run)
        checks["fresh_aggregate_sha256s"] = {phase: file_hash(run / path) for phase, path in RESULT_FILES.items()}
        checks["fresh_aggregates_repeat_byte_for_byte"] = all(
            (run / RESULT_FILES[phase]).read_bytes()
            == (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
            for phase, value in zip(RESULT_FILES, repeated))
        if not checks["fresh_aggregates_repeat_byte_for_byte"]:
            checks["status"] = "failed"
        execution = _execution_status(run, med, koa, checks)
        calls_orig, calls_new = comparison.ledger_records(), comparison.ledger_records(run)
        costs = comparison.metering(calls_orig, calls_new, run)
        write_json(TASK / "cost_latency_ledger.json", costs)
        write_json(run / "execution_status.json", execution)
        write_json(run / "failure_inventory.json", _fresh_failure_details(run, calls_new, execution))
        write_json(TASK / "original_vs_hardened.json", {
            "acceptance": execution, "MedAESQA": comparison.compare_external(original_med, med),
            "KOA": comparison.compare_koa(original_koa, koa, run),
            "operations": {"original": costs["primary_physical"]["original"],
                           "hardened": costs["primary_physical"]["hardened"]},
            "comparison_scope": "Fixed planned cohorts, paired repeat observations. Task 21 consolidated transport-v2 "
                "carried prior accepted responses. Task 21R primary inference uses a new empty ledger scope.",
        })
        write_json(TASK / "semantic_bottlenecks.json", semantic_audit.build(
            med, koa, run, calls_new=calls_new, calls_orig=calls_orig))
        _emit_patch()
        if check_secret:
            token = active_key().encode("utf-8")
            scanned = 0
            for artifact in TASK.rglob("*"):
                if artifact.is_file() and artifact.suffix in {".py", ".json", ".jsonl", ".sqlite", ".patch", ".md"}:
                    if token in artifact.read_bytes():
                        checks["errors"].append({"error": "CREDENTIAL_FOUND_IN_ARTIFACT", "file": artifact.name})
                        checks["status"] = "failed"
                    scanned += 1
            checks["isolated_artifacts_scanned_for_key"] = scanned
        write_json(TASK / "reproduction_checks.json", checks)
        manifest(run, execution, checks)
        return execution


def manifest(run, execution, checks):
    paths = [p for p in TASK.glob("*") if p.is_file() and p.name != "run_manifest.json"]
    paths.extend(p for p in run.glob("*") if p.is_file() and p.name != ".writer")
    paths.extend(p for p in (run / "checkpoints").rglob("*.json") if p.is_file())
    hashes = {p.relative_to(TASK).as_posix(): file_hash(p) for p in sorted(paths)}
    costs = read(TASK / "cost_latency_ledger.json")["actual_physical"]["hardened"]["total"]
    write_json(TASK / "run_manifest.json", {
        "run_id": RUN_ID, "status": execution["status"], "sealed_utc": now(),
        "original_run": str(ORIGINAL.relative_to(T21.parent)).replace("\\", "/"),
        "isolation": "Task 21 artifacts opened read-only. One new Task 21R authorization, ledger and primary run.",
        "protocol_hash": file_hash(run / "protocol.json"), "model_stack": read(run / "protocol.json")["configuration"]["routes"],
        "primary_execution": execution["receipts"], "risks_and_limits": checks["limits"],
        "known_provider_fees_usd": costs["provider_reported_total_usd"],
        "conservative_total_usd": costs["conservative_total_usd"],
        "authorized_cap_usd": read(run / "protocol.json")["authorized_cap_usd"],
        "artifacts_sha256": hashes,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", help="Optionally scan the artifacts for the configured key")
    args = parser.parse_args()
    if args.env_file and not os.environ.get("OPENROUTER_API_KEY"):
        load_env_file(args.env_file)
    result = finalize(check_secret=bool(args.env_file))
    print(json.dumps({"status": result["status"], "external": result["external_technical"],
                      "koa": result["koa_technical"], "judge": result["judge_decoded_packets"]}))


if __name__ == "__main__":
    main()
