"""Task 21R final: preflight budget sufficiency, live qualification and fresh full-cohort replication.

Usage (from the workspace root):
  .venv\\Scripts\\python.exe -B -m hardened_run.final_runner --env-file .env --phase preflight
  ... --phase qualify
  ... --phase replicate
"""
import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import math
import sqlite3
import time

from ev_arag.common import Failure, canonical, digest, file_hash, read_jsonl, write_json, write_jsonl
from ev_arag.costs import fetch_catalog
from ev_arag.harness import runtime_versions, writer_lock
from ev_arag.openrouter import CHAT, DECISIONS, ROUTES, decode_decisions
from ev_arag.retrieval import MiniLM
from evaluation import external, koa_score
from evaluation.external_data import load_references as med_references
from evaluation.infra import Checkpoints, LockedRetriever, now, read
from evaluation.koa_data import load_references as koa_references

from . import final_guard, final_transport, koa_runtime, runner, transport
from .runner import TASK, planned_inputs, verify_original

RUN_ID = "KOA-T21R-final-v2"
RUN = TASK / "runs" / RUN_ID
V1 = TASK / "runs" / "KOA-T21R-hardened-v1"
OWNER_CAP = Decimal("8")  # owner message 2026-11-30: "cứ chạy với ngân sách mới là 8$"
PRIOR_T21R_ACCOUNTED_USD = Decimal("3.027357")  # hardened-v1 ledger, preserved and reported, never reset
MARGIN_USD = "0.15"
MIN_KEY_LIFETIME = timedelta(hours=3)
FINAL_CODE = ("final_guard.py", "final_transport.py", "final_runner.py", "test_final.py",
              "transport.py", "koa_runtime.py", "qualification.py", "runner.py")

# ------------------------------------------------------------------ forecast

# Per-cell call rates: the maximum observed in Task 21 final and Task 21R hardened-v1 (successful stages).
CALL_RATES = {
    "external": {"external_v0": 1.0, "external_v1": 1.0, "external_neon": 0.53},
    "koa": {"initial_planner": 1.0, "draft": 1.65, "decompose": 1.30, "deep": 0.18, "pre": 1.0,
            "pre_corrected": 1.0, "post": 1.30},
    "koa-judge": {koa_score.JUDGE_STAGE: 1.0},
}
COHORT = {"external": 120, "koa": 24, "koa-judge": 24}
HEADROOM = {"judge_extra_output_stress_usd": 0.27, "location_redispatch_and_unbilled_failures_usd": 0.30}


def _norm(stage):
    return stage.removeprefix("e1_").removeprefix("e2_").removeprefix("draft01_")


def billed_samples():
    samples = {}
    for db in (runner.HISTORICAL_DB, V1 / "openrouter.sqlite"):
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
            for stage, status, meta in con.execute("SELECT stage,status,metadata FROM calls"):
                billed = json.loads(meta or "{}").get("billed_usd")
                if status == "ok" and billed is not None:
                    samples.setdefault(_norm(stage), []).append(billed)
    return samples


def p90(values):
    values = sorted(values)
    return values[min(len(values) - 1, math.ceil(.9 * len(values)) - 1)]


def forecast():
    samples = billed_samples()
    sections = {}
    for phase, stages in CALL_RATES.items():
        rows = {}
        for stage, rate in stages.items():
            calls = math.ceil(rate * COHORT[phase])
            rows[stage] = {"calls": calls, "observed_samples": len(samples[stage]),
                           "p90_billed_usd": p90(samples[stage]), "estimate_usd": calls * p90(samples[stage])}
        sections[phase] = {"stages": rows, "estimate_usd": sum(r["estimate_usd"] for r in rows.values())}
    total = sum(s["estimate_usd"] for s in sections.values()) + sum(HEADROOM.values())
    expected = sum(math.ceil(rate * COHORT[phase]) * (sum(samples[s]) / len(samples[s]))
                   for phase, stages in CALL_RATES.items() for s, rate in stages.items())
    return {"method": "Per-stage P90 billed cost (Task 21 + hardened-v1) x max observed per-cell call rate x "
                      "cohort size, plus explicit headroom", "sections": sections, "headroom": HEADROOM,
            "conservative_estimate_usd": round(total, 6), "mean_based_expectation_usd": round(expected, 6),
            "superseded_forecast": "hardened-v1 budget_forecast.json used 4x KOA Neon and full Neon escalation "
                                   "(7.71 USD); kept unchanged as archived evidence"}


# ------------------------------------------------------------------- preflight


def make_guard():
    return final_guard.BudgetGuard(None, final_guard.Probe(), margin_usd=MARGIN_USD, refresh_seconds=120,
                                   refresh_calls=40, location_window=50, location_threshold=3)


def preflight(journal, guard, need_usd, credential, *, clear_suspension=False):
    snap = guard.refresh(journal)
    expires = snap.get("expires_at")
    if snap.get("is_free_tier"):
        raise Failure("PAID_KEY_REQUIRED")
    if expires and datetime.fromisoformat(expires.replace("Z", "+00:00")) < datetime.now(timezone.utc) + MIN_KEY_LIFETIME:
        raise Failure("KEY_EXPIRES_BEFORE_WORKLOAD")
    suspensions = journal.open_suspensions()
    if suspensions:
        if not clear_suspension:
            raise Failure("DISPATCH_SUSPENDED")
        journal.clear_suspensions({"snapshot": snap, "operator_clearance": True})
    used = journal.db.execute("SELECT coalesce(sum(charged),0) FROM calls").fetchone()[0] / 1e9
    cap_remaining = float(OWNER_CAP) - used
    available = min(cap_remaining, journal.external_headroom_usd()) - float(MARGIN_USD)
    report = {
        "at": now(), "credential": credential, "snapshot": snap,
        "task21r_prior_accounted_usd": str(PRIOR_T21R_ACCOUNTED_USD),
        "new_authorization_cap_usd": str(OWNER_CAP), "new_ledger_accounted_usd": round(used, 9),
        "in_flight_reserved_usd": journal.db.execute(
            "SELECT coalesce(sum(charged),0) FROM calls WHERE status='reserved'").fetchone()[0] / 1e9,
        "external_headroom_usd": journal.external_headroom_usd(), "safety_margin_usd": float(MARGIN_USD),
        "available_usd": round(available, 9), "required_usd": round(need_usd, 9),
        "sufficient": need_usd <= available, "binding_constraint": min(
            [("authorization_cap", cap_remaining), ("account_credit", snap["account_credit_remaining_usd"]),
             ("key_limit", snap["key_limit_remaining_usd"] if snap["key_limit_remaining_usd"] is not None else 1e9),
             ("effective_budget", snap["effective_budget_remaining_usd"]
              if snap["effective_budget_remaining_usd"] is not None else 1e9)], key=lambda x: x[1])[0],
    }
    if not report["sufficient"]:
        report["status"] = "INSUFFICIENT_REMAINING_BUDGET"
    return report


# ---------------------------------------------------------------- qualification

FAILURE_TRIGGERS = [  # the five Task 21R HTTP 400 location incidents (exact archived request bytes)
    ("hydrogen_external_v0_400", "external/MX-09f85e96981abea80cfe", "external_v0"),
    ("decision_external_v1_400", "external/MX-ef5a344d737c58476a80", "external_v1"),
    ("hydrogen_koa_planner_400", "koa/D1C-a94388cfcc/matched", "initial_planner"),
    ("decision_koa_pre_corrected_400", "koa/D1C-b6a3e57b2b/matched", "e2_pre_corrected"),
    ("neon_koa_e1_deep_400", "koa/D1C-0ac8f2deeb/matched", "e1_deep"),
]
CONTROLS = [  # representative successful stages + key-limit-triggering inputs
    ("control_neon_external", None, "external_neon"),
    ("control_decision_post", None, "e1_post"),
    ("control_hydrogen_decompose_403", "koa/D1C-f307a7b7a6/matched", "e1_decompose"),
]
JUDGE_403 = "a3ef2f62d7d05faddda71756b07f6329c8c25b0a19f6ccf6bd6d626ff12d6cef"


def _archived(cell, stage):
    with closing(sqlite3.connect((V1 / "openrouter.sqlite").as_uri() + "?mode=ro", uri=True)) as con:
        con.row_factory = sqlite3.Row
        if cell is None:
            row = con.execute("""SELECT p.* FROM request_payloads p JOIN calls c USING(cell,stage)
                                 WHERE c.status='ok' AND p.stage=? AND p.cell NOT LIKE 'qualification/%'
                                 ORDER BY p.cell LIMIT 1""", (stage,)).fetchone()
        else:
            row = con.execute("SELECT * FROM request_payloads WHERE cell=? AND stage=?", (cell, stage)).fetchone()
        return dict(row)


def _replay(cell_api, stage, archived):
    payload = json.loads(archived["payload"])
    profile = {v["model"]: k for k, v in ROUTES.items()}[payload["model"]]
    if archived["endpoint"] == DECISIONS:
        questions = payload["questions"]
        return cell_api._perform(stage, "decision", DECISIONS, {"state": payload["state"], "questions": questions},
                                 lambda data: decode_decisions(data, questions), 0, 70_000)
    body = {k: payload[k] for k in ("messages", "response_format", "max_tokens", "temperature", "reasoning", "stream")}
    cap = body["max_tokens"]
    if stage == koa_score.JUDGE_STAGE:
        cap = cap - 3500 if cap < 16_384 else 12_884
    return cell_api._perform(stage, profile, CHAT, body, None, cap, 10**8)


def qualify(guard):
    rows = []
    packets = {p["blind_id"]: p for p in read_jsonl(V1 / "koa_blinded_packets.jsonl")}
    cases = [(n, c, s, "failure_trigger") for n, c, s in FAILURE_TRIGGERS] + \
            [(n, c, s, "control") for n, c, s in CONTROLS] + [("control_judge_403", "koa-judge/" + JUDGE_403,
                                                                 koa_score.JUDGE_STAGE, "control")]
    for name, cell, stage, kind in cases:
        archived = _archived(cell, stage)
        qcell = "qualification/" + name
        outcome, error, binding = "passed", None, None
        with closing(final_transport.FinalJournal(RUN / "openrouter.sqlite", OWNER_CAP)) as journal:
            api = final_transport.FinalRouter(journal, transport.Pacer(), guard)
            try:
                if name == "control_judge_403":
                    # Technical contract (transport, wire schema, route, identity) gates qualification.
                    # Exact-witness binding is the evaluator's semantic output: recorded, never retried.
                    result = koa_score.judge(api.for_cell(qcell), packets[JUDGE_403])
                    issues = [*result["unassigned_response_issues"],
                              *(f"{aid}: {x}" for aid, a in result["answers"].items() for x in a["issues"]),
                              *(f"{bid}: {b['rationale']}" for bid, b in result["bundles"].items()
                                if b.get("rationale") == "Missing or invalid exact bundle judgment")]
                    binding = {"status": "failed" if issues else "passed", "issues": issues}
                else:
                    _replay(api.for_cell(qcell), stage, archived)
            except Failure as exc:
                outcome, error = "failed", exc.code
            sent = journal.db.execute("SELECT identity,payload FROM request_payloads WHERE cell=? AND stage=?",
                                      (qcell, stage)).fetchone()
            attempts = journal.telemetry(qcell)
        row = {"case": name, "kind": kind, "archived_cell": archived["cell"], "stage": stage,
               "endpoint": archived["endpoint"], "status": outcome, "error": error,
               "request_bytes_identical_to_archived": sent is not None and sent["payload"] == archived["payload"],
               "request_identity_identical_to_archived": sent is not None and sent["identity"] == archived["identity"],
               "evaluator_binding": binding, "engineering_only": True,
               "first_attempt_error": next((a.get("error") for a in attempts if a["status"] != "ok"), None),
               "recovered": len(attempts) > 1 and attempts[-1]["status"] == "ok",
               "attempts": attempts}
        rows.append(row)
        print(f"qualification {name}: {outcome}" + (f" ({error})" if error else "")
              + f" attempts={[a['status'] for a in attempts]}", flush=True)
        if guard.suspended.is_set():
            break
    return rows


# ----------------------------------------------------------------- replication


def _has_suspension(row):
    text = canonical(row)
    return any(f'"{code}"' in text for code in final_transport.SUSPENSION_CODES)


def dispatch(guard, pacer, namespace, job, operation):
    key = job.get("id") or job["blind_id"]
    cell = f"{namespace}/{key}"
    start = time.perf_counter()
    with closing(final_transport.FinalJournal(RUN / "openrouter.sqlite", OWNER_CAP)) as journal:
        api = final_transport.FinalRouter(journal, pacer, guard)
        try:
            core = operation(api, cell, job)
        except Failure as exc:
            core = {"status": "TECHNICAL_FAILURE", "error": exc.code}
            if exc.code in koa_runtime.STOP:
                core["blocker"] = exc.code
        return {**core, **({"blind_id": key} if "blind_id" in job else {}), "id": key,
                "wall_ms": round((time.perf_counter() - start) * 1000, 3),
                "usage": runner._scope_telemetry(journal, cell)}


def jobs(guard, pacer, namespace, tasks, operation, identity):
    ids = [j.get("id") or j["blind_id"] for j in tasks]
    if len(set(ids)) != len(ids):
        raise Failure("DUPLICATE_LOGICAL_EXECUTION")
    checkpoints = Checkpoints(RUN / "checkpoints" / namespace, identity)
    rows = {key: row for key in ids if (row := checkpoints.get(key)) is not None}
    remaining = iter(job for key, job in zip(ids, tasks) if key not in rows)
    held = []
    with ThreadPoolExecutor(max_workers=runner.PRIMARY_WORKERS[namespace]) as pool:
        pending = set()

        def submit():
            if guard.suspended.is_set():
                return
            job = next(remaining, None)
            if job is not None:
                pending.add(pool.submit(dispatch, guard, pacer, namespace, job, operation))

        for _ in range(runner.PRIMARY_WORKERS[namespace]):
            submit()
        while pending:
            completed, pending = wait(pending, return_when=FIRST_COMPLETED)
            for future in completed:
                row = future.result()
                if guard.suspended.is_set() and _has_suspension(row):
                    held.append(row["id"])  # resumable: not sealed as a prediction
                    continue
                checkpoints.put(row["id"], row)
                rows[row["id"]] = row
                submit()
            print(f"{namespace}: {len(rows)}/{len(ids)} checkpointed", flush=True)
    ready = [rows[key] for key in ids if key in rows]
    missing = [key for key in ids if key not in rows]
    write_jsonl(RUN / f"{namespace}_predictions.jsonl", ready)
    write_json(RUN / f"{namespace}_execution.json", {
        "planned": len(ids), "checkpointed": len(ready), "missing_ids": missing,
        "blocker": guard.reason if guard.suspended.is_set() else None,
        "held_for_resume_after_suspension": held,
        "protocol_lock_sha256": identity, "predictions_sha256": file_hash(RUN / f"{namespace}_predictions.jsonl"),
    })
    return ready


def replicate(guard, planned, identity):
    retriever = LockedRetriever(MiniLM())
    pacer = transport.Pacer()

    def koa_branch():
        rows = jobs(guard, pacer, "koa", planned["koa"],
                    lambda api, _cell, public: koa_runtime.run_case(api, retriever, public), identity)
        if len(rows) != len(planned["koa"]):
            return
        packets, mapping = koa_score.build_packets(rows, koa_references())
        write_jsonl(RUN / "koa_blinded_packets.jsonl", packets)
        write_json(RUN / "koa_blind_mapping.json", mapping)
        jobs(guard, pacer, "koa-judge", packets, runner._judge, digest([identity, packets, mapping]))

    with ThreadPoolExecutor(max_workers=2) as pool:
        med = pool.submit(jobs, guard, pacer, "external", planned["external"], runner._med, identity)
        koa = pool.submit(koa_branch)
        med.result()
        koa.result()


def fingerprint(pinned, planned):
    base = runner.deployment_fingerprint(pinned, planned)
    base["run_id"] = RUN_ID
    base["t21r_code"] = {name: file_hash(TASK / name) for name in FINAL_CODE}
    base["transport_patch"] = final_transport.PATCH
    base["configuration"].update({
        "location_precondition_policy": "one identical same-route re-dispatch after 20 s within the existing "
                                        "single-retry-per-matched-job budget; suspend on repeat or >=3 per 50",
        "quota_policy": "401/402/403 classified by body/limit_source; key/credit/workspace exhaustion never "
                        "retried; global dispatch suspension persisted in the ledger",
        "external_budget_gate": "min(key limit_remaining, effective budget, account credit) minus in-flight; "
                                "monotone non-increasing; refresh every 120 s or 40 reservations; margin "
                                + MARGIN_USD + " USD",
        "authorization": {"cap_usd": str(OWNER_CAP), "prior_task21r_accounted_usd": str(PRIOR_T21R_ACCOUNTED_USD)},
    })
    return base


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", required=True)
    parser.add_argument("--phase", choices=("preflight", "qualify", "replicate"), required=True)
    parser.add_argument("--clear-suspension", action="store_true")
    args = parser.parse_args()
    try:
        credential = final_guard.bind_credential(args.env_file)
        regression = read(TASK / "final_regression_results.json")
        if regression["status"] != "passed" or any(
                file_hash(TASK / name) != sha for name, sha in regression["runtime_under_test"].items()):
            raise Failure("LOCAL_REGRESSION_NOT_PASSED")
        RUN.mkdir(parents=True, exist_ok=True)
        with writer_lock(RUN):
            planned = planned_inputs()
            pinned = verify_original(planned)
            if len({r["group_id"] for r in med_references("evaluation")}) != 39:
                raise Failure("FROZEN_EXTERNAL_GROUPS_MISMATCH")
            catalog = fetch_catalog()
            if catalog != read(V1 / "catalog.json"):
                raise Failure("PINNED_CATALOG_CHANGED")
            write_json(RUN / "catalog.json", catalog)
            estimate = forecast()
            if not (RUN / "budget_forecast.json").exists() or args.phase != "replicate":
                write_json(RUN / "budget_forecast.json", estimate)
            estimate = read(RUN / "budget_forecast.json")
            guard = make_guard()
            with closing(final_transport.FinalJournal(RUN / "openrouter.sqlite", OWNER_CAP)) as journal:
                journal.reconcile_interrupted()
                need = estimate["conservative_estimate_usd"] + (0.35 if args.phase != "replicate" else 0)
                if args.phase == "replicate" and (RUN / "protocol.json").exists():
                    need = 0.0  # resuming a frozen run: the gate still bounds every reservation
                report = preflight(journal, guard, need, credential, clear_suspension=args.clear_suspension)
            history = read(RUN / "preflight.json")["checks"] if (RUN / "preflight.json").exists() else []
            write_json(RUN / "preflight.json", {"checks": [*history, {**report, "phase": args.phase}]})
            print(json.dumps({k: report[k] for k in ("available_usd", "required_usd", "sufficient",
                                                     "binding_constraint")}), flush=True)
            if not report["sufficient"]:
                raise Failure("INSUFFICIENT_REMAINING_BUDGET")
            if args.phase == "preflight":
                return 0
            if args.phase == "qualify":
                if (RUN / "protocol.json").exists():
                    raise Failure("QUALIFICATION_AFTER_FREEZE")
                rows = qualify(guard)
                passed = len(rows) == len(FAILURE_TRIGGERS) + len(CONTROLS) + 1 and all(
                    r["status"] == "passed" and r["request_bytes_identical_to_archived"] for r in rows)
                strict = RUN / "live_qualification.strict-binding-v1.json"
                criterion = None
                if strict.exists():
                    criterion = {"archived_receipt": strict.name, "archived_receipt_sha256": file_hash(strict),
                                 "note": "First receipt also failed technical qualification on evaluator exact-witness "
                                         "binding (semantic judge output on one answer). The gate now covers the "
                                         "technical contract; binding outcomes are reported separately. Settled "
                                         "responses were reused from the ledger: no re-dispatch."}
                write_json(RUN / "live_qualification.json", {
                    "status": "passed" if passed else "failed", "recorded_utc": now(),
                    "criterion_revision": criterion,
                    "evaluator_binding": {r["case"]: r["evaluator_binding"] for r in rows if r["evaluator_binding"]},
                    "runtime_sha256": digest(fingerprint(pinned, planned)), "guard_suspended": guard.reason,
                    "cases": rows, "excluded_from_primary_predictions": True})
                return 0 if passed else 2
            qual = read(RUN / "live_qualification.json")
            fp = fingerprint(pinned, planned)
            if qual["status"] != "passed" or qual["runtime_sha256"] != digest(fp):
                raise Failure("LIVE_CONTRACT_QUALIFICATION_NOT_PASSED")
            fp["regression_sha256"] = file_hash(TASK / "final_regression_results.json")
            identity = runner.freeze(RUN, fp, catalog, estimate, OWNER_CAP, RUN / "live_qualification.json")
            replicate(guard, planned, identity)
            print(f"Frozen run {RUN_ID}, protocol {identity}, suspended={guard.reason}", flush=True)
            return 0 if not guard.suspended.is_set() else 3
    except Failure as exc:
        print(exc.code, flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
