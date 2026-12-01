"""Seal Task 21R final-v2: scores, offline reproduction, spend, failures and preservation checks.

All task-level outputs go to hardened_run/final_v2/ so that the sealed hardened-v1
task-level artifacts (run_manifest.json, cost_latency_ledger.json, ...) are never overwritten.
"""
import argparse
from collections import Counter, defaultdict
import json

from ev_arag.common import file_hash, write_json
from ev_arag.harness import writer_lock
from evaluation.infra import now, read

from . import comparison, delivery, final_guard, final_runner, reproduce, semantic_audit
from .runner import ORIGINAL, TASK

RUN, V1 = final_runner.RUN, final_runner.V1
OUT = TASK / "final_v2"


def preservation():
    manifest = read(TASK / "run_manifest.json")
    if manifest["run_id"] != "KOA-T21R-hardened-v1":
        return {"status": "failed", "reason": "hardened-v1 manifest replaced"}
    changed = [p for p, sha in manifest["artifacts_sha256"].items()
               if not (TASK / p).exists() or file_hash(TASK / p) != sha]
    return {"status": "passed" if not changed else "failed", "checked": len(manifest["artifacts_sha256"]),
            "changed_or_missing": changed}


def incident_summary(calls):
    groups = defaultdict(list)
    for row in calls:
        groups[(row["cell"], row["stage"])].append(row)
    out = Counter()
    for (cell, _), attempts in groups.items():
        scope = "qualification" if cell.startswith("qualification/") else "primary"
        first = attempts[0]
        text = json.dumps(first.get("sanitized_error_body") or "", ensure_ascii=True).casefold()
        if first["status"] != "ok":
            out[f"{scope}.first_attempt_errors"] += 1
            if "user location is not supported" in text:
                out[f"{scope}.provider_location_incidents"] += 1
            if "key limit exceeded" in text:
                out[f"{scope}.key_limit_incidents"] += 1
            if first.get("error") == "HTTP_429" or first.get("underlying_error") == "HTTP_429":
                out[f"{scope}.http_429"] += 1
            if first.get("error") == "CHAT_OUTPUT_TRUNCATED":
                out[f"{scope}.output_truncation"] += 1
            if attempts[-1]["status"] == "ok":
                out[f"{scope}.recovered"] += 1
            else:
                out[f"{scope}.terminal_or_open"] += 1
        out[f"{scope}.request_stages"] += 1
        out[f"{scope}.physical_requests"] += len(attempts)
        out[f"{scope}.provider_reported_usd_nano"] += round(1e9 * sum(a.get("billed_usd") or 0 for a in attempts))
        out[f"{scope}.accounted_usd_nano"] += round(1e9 * sum(a["accounted_usd"] for a in attempts))
    return {k: (v / 1e9 if k.endswith("_nano") else v) for k, v in sorted(out.items())}


def finalize(check_secret_file=None):
    OUT.mkdir(exist_ok=True)
    with writer_lock(RUN):
        med, koa = comparison.fresh_scores(RUN)
        for phase, result in (("external", med), ("koa", koa)):
            write_json(RUN / delivery.RESULT_FILES[phase], result)
        checks = reproduce.replay(RUN)
        repeated = comparison.fresh_scores(RUN)
        checks["fresh_aggregate_sha256s"] = {p: file_hash(RUN / f) for p, f in delivery.RESULT_FILES.items()}
        checks["fresh_aggregates_repeat_byte_for_byte"] = all(
            (RUN / delivery.RESULT_FILES[p]).read_bytes()
            == (json.dumps(v, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
            for p, v in zip(delivery.RESULT_FILES, repeated))
        if not checks["fresh_aggregates_repeat_byte_for_byte"]:
            checks["status"] = "failed"
        execution = delivery._execution_status(RUN, med, koa, checks)
        calls_orig, calls_v1, calls_new = (comparison.ledger_records(), comparison.ledger_records(V1),
                                           comparison.ledger_records(RUN))
        costs = comparison.metering(calls_orig, calls_new, RUN)
        write_json(OUT / "cost_latency_ledger.json", costs)
        write_json(RUN / "execution_status.json", execution)
        failures = delivery._fresh_failure_details(RUN, calls_new, execution)
        failures["engineering_control_failures"] = []
        failures["notes"] = ("Body-based classes. Provider location preconditions get one identical same-route "
                             "re-dispatch; quota/credential exhaustion suspends dispatch and is never retried.")
        write_json(RUN / "failure_inventory.json", failures)
        write_json(OUT / "original_vs_final.json", {
            "acceptance": execution, "MedAESQA": comparison.compare_external(read(ORIGINAL / "external_results.json")["results"], med),
            "KOA": comparison.compare_koa(read(ORIGINAL / "koa_results.json")["results"], koa, RUN),
            "operations": {"task21_original": incident_summary(calls_orig), "task21r_hardened_v1": incident_summary(calls_v1),
                           "task21r_final_v2": incident_summary(calls_new)},
        })
        write_json(OUT / "semantic_bottlenecks.json", semantic_audit.build(med, koa, RUN, calls_new=calls_new,
                                                                           calls_orig=calls_orig))
        checks["hardened_v1_preservation"] = preservation()
        if check_secret_file:
            final_guard.bind_credential(check_secret_file)
            token = final_guard.os.environ["OPENROUTER_API_KEY"].encode()
            hits, scanned = [], 0
            for artifact in TASK.rglob("*"):
                if artifact.is_file() and artifact.suffix in {".py", ".json", ".jsonl", ".sqlite", ".patch", ".md"}:
                    scanned += 1
                    if token in artifact.read_bytes():
                        hits.append(artifact.relative_to(TASK).as_posix())
            checks["artifacts_scanned_for_key"] = scanned
            checks["credential_hits"] = hits
            if hits:
                checks["status"] = "failed"
        write_json(OUT / "reproduction_checks.json", checks)
        paths = [p for p in OUT.glob("*") if p.is_file() and p.name != "run_manifest.json"]
        paths += [p for p in RUN.rglob("*") if p.is_file() and p.name != ".writer"]
        paths += [TASK / n for n in (*final_runner.FINAL_CODE, "final_delivery.py", "final_regression.py",
                                     "final_regression_results.json")]
        write_json(OUT / "run_manifest.json", {
            "run_id": final_runner.RUN_ID, "status": execution["status"], "sealed_utc": now(),
            "replication_kind": "fresh full-cohort (new empty ledger and checkpoints)",
            "preserved_runs": ["evaluation/runs/KOA-T21-transport-v2",
                               "hardened_run/runs/KOA-T21R-hardened-v1"],
            "protocol_hash": file_hash(RUN / "protocol.json"),
            "authorization": {"cap_usd": str(final_runner.OWNER_CAP),
                              "prior_task21r_accounted_usd": str(final_runner.PRIOR_T21R_ACCOUNTED_USD)},
            "spend": {"provider_reported_usd": costs["actual_physical"]["hardened"]["total"]["provider_reported_total_usd"],
                      "conservative_usd": costs["actual_physical"]["hardened"]["total"]["conservative_total_usd"]},
            "artifacts_sha256": {p.relative_to(TASK).as_posix(): file_hash(p) for p in sorted(set(paths))},
        })
        return execution, checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file")
    args = parser.parse_args()
    execution, checks = finalize(args.env_file)
    print(json.dumps({"status": execution["status"], "reproduction": checks["status"],
                      "preservation": checks["hardened_v1_preservation"]["status"],
                      "external": execution["external_technical"], "koa": execution["koa_technical"],
                      "judge_packets": execution["judge_packets"], "judge_decoded": execution["judge_decoded_packets"],
                      "judge_contract_failures": len(execution["terminal_judge_contract_failures"])}, indent=1))


if __name__ == "__main__":
    main()
