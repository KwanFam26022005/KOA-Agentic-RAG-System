"""Reconcile historical logical incidents with physical Task 21 attempts."""
from collections import Counter, defaultdict
import csv
import json

from ev_arag.common import digest, file_hash, read_jsonl, write_json
from ev_arag.openrouter import CHAT, DECISIONS, ROUTES
from evaluation.infra import read

from .runner import HISTORICAL_DB, ORIGINAL, ROOT, T21, TASK, historical_calls


def _origin(cell):
    return "transport_v2" if cell.startswith("transport_") else "v1"


def logical_cell(cell):
    return cell.split("/", 1)[1] if cell.startswith("transport_") else cell


def _links():
    return {
        row["blind_id"]: sample
        for directory in (T21 / "runs" / "KOA-T21-v1", ORIGINAL)
        for sample, row in read(directory / "koa_blind_mapping.json").items()
    }


def _arms(cell, stage):
    if cell.startswith("koa-judge/") or stage == "koa_blinded_rubric_v1":
        return []
    if cell.startswith(("external/", "calibration/")):
        return {"external_v0": ["V0"], "external_v1": ["V1", "V2"], "external_neon": ["V2"]}[stage]
    if cell.startswith("koa/"):
        group = stage.split("_", 1)[0]
        return {"initial": ["E0", "E1", "E2", "E2-D"], "draft01": ["E0", "E1"],
                "e1": ["E1"], "e2": ["E2", "E2-D"]}[group]
    return []


def _historical_cap(stage, cell):
    if "calibration/" in cell and "token-cap-v2" not in cell:
        return {"external_v0": 384, "external_v1": 0, "external_neon": 512}[stage]
    return {"external_v0": 1200, "external_v1": 0, "external_neon": 1500, "planner": 1700,
            "draft": 1800, "decompose": 4300, "pre": 0, "pre_corrected": 0, "post": 0,
            "deep": 3600}.get(stage.removeprefix("initial_").removeprefix("e1_").removeprefix("e2_")
                             .removeprefix("draft01_"))


def _attempt(row):
    meta = json.loads(row["metadata"])
    cell, stage, profile = row["cell"], row["stage"], row["profile"]
    route = ROUTES[profile]
    size = meta["input_ceiling"] - 1024 if "input_ceiling" in meta and profile != "decision" else None
    error = meta.get("error")
    inferred_reason = ("REACHED_OUTPUT_CAP" if error == "CHAT_COMPLETION_INCOMPLETE" and
                       meta.get("output_ceiling") == meta.get("output_tokens") else None)
    return {
        "request_record_id": f"{cell}/{stage}/{row['attempt']}",
        "physical_cell": cell, "attempt_index": row["attempt"], "version": _origin(cell),
        "started_at": row["at"], "logical_stage": stage, "status": row["status"],
        "request_sha256": row["identity"], "provider_request_id": meta.get("response_id"),
        "model": route["model"], "model_catalog_revision": route["canonical_slug"],
        "pinned_provider": route["provider"], "observed_provider": meta.get("provider"),
        "endpoint": DECISIONS if profile == "decision" else CHAT,
        "schema_version": "Task 20 native Decisions" if profile == "decision" else "Task 20 closed JSON structured output",
        "input_wire_bytes": size, "input_tokens": meta.get("input_tokens"),
        "configured_output_limit": meta.get("output_ceiling", _historical_cap(stage, cell)),
        "output_tokens": meta.get("output_tokens"), "reasoning_tokens": meta.get("reasoning_tokens"),
        "finish_reason_recorded": meta.get("finish_reason"), "finish_reason_evidence": inferred_reason,
        "http_status": meta.get("http_status"), "error": error, "provider_hint": meta.get("provider_hint"),
        "provider_error_code": meta.get("provider_error_code"), "sanitized_error_body": meta.get("sanitized_error_body"),
        "retry_after_seconds": meta.get("retry_after_seconds"), "service_latency_ms": meta.get("latency_ms"),
        "validation": "decoded" if row["status"] == "ok" else
                      "chat_decode_rejected" if error == "CHAT_COMPLETION_INCOMPLETE" else "no_accepted_response",
        "cost_metadata": "provider_reported" if meta.get("billed_usd") is not None else "unresolved",
        "reported_usd": meta.get("billed_usd"),
        "reserved_usd": row["reserve"] / 1e9, "accounted_usd": row["charged"] / 1e9,
    }


def inventory():
    attempts_by_stage = defaultdict(list)
    calls = historical_calls()
    blind = _links()
    for row in calls:
        attempts_by_stage[(logical_cell(row["cell"]), row["stage"])].append(_attempt(row))
    incidents = []
    for (cell, stage), rows in attempts_by_stage.items():
        failed = [item for item in rows if item["status"] != "ok"]
        if not failed:
            continue
        namespace = cell.split("/")[0]
        sample = cell.split("/")[-2 if namespace == "koa" else -1]
        kind = str(failed[0]["error"])
        root = {"HTTP_400": "T21-400", "HTTP_429": "T21-429",
                "CHAT_COMPLETION_INCOMPLETE": "T21-OUTPUT-LIMIT"}[kind]
        recovery = [item for item in rows if item["status"] == "ok"]
        recovered_revised_calibration = (namespace == "calibration" and not recovery and
                                         any(x["status"] == "ok" for x in attempts_by_stage.get(
                                             ("calibration/token-cap-v2/" + sample, stage), ())))
        phase = "offline_evaluation" if namespace == "koa-judge" else namespace
        if recovery:
            final = "RECOVERED_SAME_REQUEST_IDENTITY"
        elif recovered_revised_calibration:
            final = "RECOVERED_ON_SEPARATE_CALIBRATION_CAP_VERSION"
        elif namespace == "koa-judge" and cell.split("/")[1] not in {
                row["blind_id"] for row in read_jsonl(ORIGINAL / "koa_blinded_packets.jsonl")}:
            final = "SUPERSEDED_BY_NEW_BLIND_PACKET_WITH_DIFFERENT_INPUT"
        else:
            final = "TERMINAL_UNRECOVERED"
        incidents.append({
            "incident_id": "T21-" + digest([cell, stage])[:16], "scope": phase,
            "logical_cell": cell, "sample_id": blind.get(sample, sample),
            "blind_packet_id": sample if phase == "offline_evaluation" else None,
            "stage": stage, "failure": kind, "root_cause": root, "affected_arms": _arms(cell, stage),
            "downstream_impact": ("blinded rubric coverage or scoring uncertainty" if phase == "offline_evaluation"
                                  else "shared dependency propagated once per arm where applicable"),
            "failed_attempt_count": len(failed), "retry_indices_greater_than_zero": sum(a["attempt_index"] > 0 for a in rows),
            "redispatches_in_transport_v2": sum(a["version"] == "transport_v2" for a in rows)
            if failed[0]["version"] == "v1" else 0,
            "final_status": final, "attempts": rows,
        })
    initial = T21 / "runs" / "KOA-T21-v1"
    early_external = read(initial / "external_execution.json")
    early_rows = read_jsonl(initial / "external_predictions.jsonl")
    not_executed = [{"sample_id": row["id"], "arm": arm, "cause": value["error"]}
                    for row in early_rows for arm, value in row["arms"].items() if value["status"] == "NOT_EXECUTED"]
    return {
        "scope": "Task 21 calibration, engineering, original primary execution and transport-v2 recovery",
        "deduplication": "One incident per logical request stage and unchanged input across original and transport-v2. "
                         "Every physical attempt remains visible. KOA judge packets with changed input keep separate keys.",
        "ledger_sha256": file_hash(HISTORICAL_DB), "physical_attempts": len(calls),
        "failed_physical_attempts": sum(r["failed_attempt_count"] for r in incidents),
        "unique_failed_logical_requests": len(incidents),
        "unique_incidents_by_category": dict(Counter(r["failure"] for r in incidents)),
        "failed_attempts_by_category": dict(Counter(a["error"] for r in incidents for a in r["attempts"]
                                                   if a["status"] != "ok")),
        "incident_final_statuses": dict(Counter(r["final_status"] for r in incidents)),
        "calibration_deviation": "Four cutoff failures preceded the frozen evaluation caps. These contribute to engineering incidents only.",
        "v1_external_budget": {
            "blocker": early_external["blocker"], "checkpointed_rows": early_external["checkpointed"],
            "planned_rows": early_external["planned"], "missing_sample_ids": early_external["missing_ids"],
            "not_executed_cells_in_checkpointed_rows": not_executed,
            "origin": "Task 21 v1 external_execution.json and v1 predictions",
        },
        "incidents": incidents,
    }


def roots(inventory_report):
    t16 = ROOT / ("research_execution_task16/continuation_package_b/final_evaluation/"
                  "final_semantic_evaluation/failure_mechanism_summary.csv")
    t18 = ROOT / "retrieval/docs/operations/CURRENT_TECHNICAL_BLOCKERS.md"
    t20 = ROOT / "ev_arag/runs/decomposition_wire_smoke.json"
    with t16.open(encoding="utf-8-sig", newline="") as src:
        old = [row for row in csv.DictReader(src) if row["disposition"] == "TECHNICAL_METHOD_FAILURE"]
    return {
        "task21_unique_logical_incidents": inventory_report["unique_failed_logical_requests"],
        "causes": [
            {"id": "T21-429", "category": "transport", "status": "CONFIRMED",
             "observed": "HTTP 429 was concentrated in the original chat workloads; Decision 1 had zero 429.",
             "root_mechanism": {"status": "PROBABLE",
                                "detail": "Concurrent chat dispatch and immediate retry exceeded the shared route allowance. "
                                          "Exact provider or account limit bucket is unresolved because bodies and rate headers were absent."},
             "evidence": ["SQLite ordered call times and statuses", "Task 21 exact-identity transport-v2 429 redispatch",
                          "Task 21 unchanged provider probes after cooldown"],
             "fix": "One shared per-route pacer, bounded retry and cooldown, quota classification and explicit Retry-After.",
             "prior_tests_gap": "Local HTTP doubles lacked production burst and shared route rate limits.",
             "prevent_before_dispatch": "Reduce bursts within measured pacing limits; actual provider availability is external."},
            {"id": "T21-400", "category": "transport/request_contract", "status": "UNRESOLVED",
             "observed": "Four physical 400s, across external Hydrogen, native Decisions, KOA planner and shared initial draft.",
             "evidence": ["SQLite HTTP_400 with null provider_hint; no error body or provider code",
                          "All four archived requests independently reconstruct the original request identity"],
             "fix": "Preflight endpoint/model/contracts and retain redacted error envelopes. Replay the reconstructed inputs once as qualification.",
             "no_inference": "Task 20 reproduced array-bound schema rejection; Task 21 used the local-only bounds path. "
                             "Those 400s cannot be assigned the same root cause from status alone.",
             "prevent_before_dispatch": "Detect supported deterministic schema violations; the four recorded responses cannot be classified further.",
             "retry": "HTTP 400 is terminal within a run; an engineering qualification can replay a frozen reference input."},
            {"id": "T21-OUTPUT-LIMIT", "category": "response_contract", "status": "CONFIRMED",
             "observed": "Four calibration responses and one Q23 judge response were rejected; every failed response met its configured total output limit.",
             "evidence": ["output_tokens equals output_ceiling on each of five rejects",
                          "Calibration used 381/384 or 510/512 reasoning tokens; Q23 used 4784/8450 reasoning tokens."],
             "remaining": "The literal finish reason was discarded by original transport; token exhaustion is supported by measured metering.",
             "fix": "Keep the qualified post-calibration external caps and raise only the frozen blinded judge shape-based cap. Capture both finish reasons.",
             "prior_tests_gap": "Short synthetic packets checked JSON binding but lacked a large real judge packet."},
            {"id": "T21-BUDGET", "category": "execution_infrastructure", "status": "CONFIRMED",
             "observed": "Unpriced original 429/400 attempts were reserved conservatively and the original external phase cap stopped at 86/120.",
             "evidence": ["v1 external execution receipt", "SQLite reserves and reported vs unknown settlement"],
             "fix": "Separate Task 21R authorization, pre-admission stress forecast and one atomic hard cap. "
                    "Maintain unknown-cost reservations; fix request pacing to avoid wasting reserve.",
             "prior_tests_gap": "Per-request budget tests preserved the hard cap but did not simulate route-wide rejection overhead."},
            {"id": "T21-TRACE", "category": "execution_infrastructure", "status": "CONFIRMED",
             "observed": "Inherited error handling retained coarse hints, omitted actual body/code/finish reason, "
                         "and an interrupted reserved attempt could permanently block a resumed cell.",
             "evidence": ["Task 20 OpenRouter._http and Journal.settled_stage", "Task 21 persisted metadata fields"],
             "fix": "Durable raw success envelopes, sanitized error excerpts, request bytes, hash, retry history and safe interrupted-reservation reconciliation."},
            {"id": "T21-PARSER", "category": "response_contract", "status": "CONFIRMED",
             "observed": "The inherited strict JSON parser raised Failure for duplicate keys then caught it as ValueError, "
                         "obscuring the precise cause. No duplicate was recorded in Task 21.",
             "evidence": ["Duplicate-key response fixture for both chat and Decisions", "Task 20 strict_json implementation"],
             "fix": "Keep explicit duplicate-key/nonfinite diagnostics and validate native IDs before stage checkpoint."},
            {"id": "T21-REPLAY-PROPAGATION", "category": "execution_infrastructure", "status": "CONFIRMED",
             "observed": "The original E2 try block included E2-D replay, so a hypothetical replay failure could replace a completed E2 output. "
                         "No independent E2-D replay failure was recorded in Task 21.",
             "evidence": ["Task 21 koa.run_case E2 try block", "Regression forcing a failure after validated E2"],
             "fix": "Seal validated E2 before deterministic E2-D, isolating downstream failure."},
        ],
        "targeted_history": {
            "task16": {"source": t16.relative_to(ROOT).as_posix(), "technical_cells_by_stage": old,
                       "transport_fixture": "research_execution_task16/continuation_package_b/final_evaluation/replicate3_recovery/test_transport_recovery.py",
                       "implication": "Existing local Retry-After and decomposer/POST binding regressions could not qualify a later pinned provider."},
            "task18": {"source": t18.relative_to(ROOT).as_posix(),
                       "implication": "Previous multi-item evaluator paths also hit total output caps and omitted interrupted trajectories. "
                                      "Source-scope and retrieval qualification are distinct from provider-response completeness."},
            "task20": {"source": t20.relative_to(ROOT).as_posix(), "schema_ablation": read(t20),
                       "partial_decomposition_source": "ev_arag/runs/dev_feasibility_metrics.json",
                       "implication": "Task 20 removed array bounds on the wire while retaining local cardinality and exact span checks. "
                                      "Current runtime preserves that fix and existing partial-decomposition rejection."},
        },
        "discrepancies": [
            "Task 21 KOA summary counts 24 dependency replays; one was inherited planner failure propagation. "
            "There were 23 valid same-state release checks and one propagated technical state.",
            "The three terminal MedAESQA cells reflect two failed API stages. The six KOA arm cells reflect two failed API stages. "
            "The Q23 judge cutoff was an additional offline-evaluator incident rather than a KOA runtime failure.",
            "Task 21 transport-v2 combined fresh redispatch and earlier accepted outputs. Artifact checksums certify local reproduction only.",
        ],
    }


def main():
    result = inventory()
    write_json(TASK / "failure_inventory.json", result)
    write_json(TASK / "root_causes.json", roots(result))
    print(json.dumps({k: v for k, v in result.items() if k not in {"incidents", "v1_external_budget"}}, indent=2))


if __name__ == "__main__":
    main()
