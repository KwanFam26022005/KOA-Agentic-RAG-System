"""Versioned transport remediation after the locked v1 429 incident.

The v1 study remains intact. Exact successfully decoded stage responses are
replayed, and only 429 failures without a valid result or unattempted stages can be
dispatched. The original cap and all unknown-usage reservations remain binding.
"""
import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from decimal import Decimal
import json
import os
import sqlite3
from threading import Lock, Semaphore
import time

from ev_arag.__main__ import load_env_file
from ev_arag.common import Failure, digest, file_hash, read_jsonl, write_json, write_jsonl
from ev_arag.harness import writer_lock
from ev_arag.openrouter import Journal, NANO, OpenRouter, active_key

from .execution import _auth, _case_blocker, _planned, validate
from .infra import (ADMISSION_FAILURES, ENGINEERING, LEDGER, PHASE_LOCKS, RUN, TASK, Checkpoints,
                    LockedRetriever, cap_from_env, ledger_summary, now, phase_for, read)
from .reporting import ledger


DIRECTORY = RUN.parent / "KOA-T21-transport-v2"
RECEIPT = DIRECTORY / "protocol.transport.lock.json"
GAPS = {"hydrogen": 4.0, "neon": 2.0, "decision": .4}
IN_FLIGHT = {"hydrogen": 2, "neon": 2, "decision": 2}
COOLDOWN = 65.0


class Pacer:
    def __init__(self):
        self.slots = {name: Semaphore(bound) for name, bound in IN_FLIGHT.items()}
        self.next = dict.fromkeys(GAPS, 0.0)
        self.lock = Lock()

    def enter(self, profile):
        self.slots[profile].acquire()
        while True:
            with self.lock:
                mark = time.monotonic()
                delay = self.next[profile] - mark
                if delay <= 0:
                    self.next[profile] = mark + GAPS[profile]
                    return
            time.sleep(min(delay, 4.0))

    def leave(self, profile, rate_limited=False):
        if rate_limited:
            with self.lock:
                self.next[profile] = max(self.next[profile], time.monotonic() + COOLDOWN)
        self.slots[profile].release()


def _spend_phase(cell):
    return cell.split("/", 1)[0] if cell.startswith(("transport_external/", "transport_koa/")) else None


def _spent_units(rows):
    return sum(int(Decimal(str(r["accounted_usd"])) * NANO) for r in rows)


def freeze(cap):
    if RECEIPT.exists():
        receipt = read(RECEIPT)
        if receipt["recovery_source_sha256"] != file_hash(__file__):
            raise Failure("TRANSPORT_VERSION_SOURCE_CHANGED")
        return receipt
    for phase in PHASE_LOCKS:
        validate(phase)
    probe = RUN / "transport_probe.json"
    if any(read(probe)[name]["status"] != "passed" for name in ("hydrogen", "neon")):
        raise Failure("TRANSPORT_ROUTE_UNAVAILABLE_AFTER_COOLDOWN")
    existing = ledger()
    old_units = _spent_units(existing)
    left = int(cap * NANO) - old_units
    if left < 1_000_000_000:
        raise Failure("TRANSPORT_INSUFFICIENT_REMAINING_BUDGET")
    # Preserve both studies under the single $8 authorization. The external
    # replay has many short responses, while KOA includes full E2E and judging.
    ext = min(750_000_000, left // 3)
    target = {"transport_external": ext, "transport_koa": left - ext}
    bound = [*PHASE_LOCKS.values(), ENGINEERING, probe, *[RUN / name for name in (
        "external_predictions.jsonl", "koa_predictions.jsonl", "koa_judgments.jsonl",
        "external_execution.json", "koa_execution.json", "koa-judge_execution.json")],
        TASK / "external_results.json", TASK / "koa_results.json"]
    receipt = {"locked_utc": now(), "reason": "Version 1 experienced HTTP 429 on the pinned shared route and short retries exhausted. Synthetic probes passed after cooldown.",
               "bound_v1_files": {p.relative_to(TASK).as_posix(): file_hash(p) for p in bound},
               "recovery_source_sha256": file_hash(__file__), "v1_accounted_usd_before_remediation": old_units / 1e9,
               "recovery_phase_nano_usd": target, "caps_total_usd": float(cap),
               "schedule": {"stage_start_min_gap_seconds": GAPS, "max_in_flight_by_model": IN_FLIGHT,
                            "cooldown_after_429_seconds": COOLDOWN, "max_429_redispatches_in_this_version_per_stage": 1},
               "versions": "v1 is preserved. v2 is a first-valid-observation transport recovery, not a rerun using changed model, prompts, inputs, reference or cohort. Successful v1 decoded data is copied only for exact request identity. v1 429s are rejected transport attempts, all individually accounted. Terminal conditions other than HTTP 429 stay frozen. Only v2 dispatch/latency is affected by pacing; logical service estimates exclude wait and the rejected v1 transport attempts. Report each version separately without pooling."}
    write_json(RECEIPT, receipt)
    return receipt


class RecoveryJournal(Journal):
    def __init__(self, cap, pacer):
        super().__init__(LEDGER, cap, "KOA-T21-owner-8USD")
        self.db.create_function("task21_phase", 1, phase_for, deterministic=True)
        self.pacer = pacer
        self.replayed = {}
        self.active = {}

    @staticmethod
    def original(cell):
        return cell.split("/", 1)[1]

    def settled_stage(self, cell, stage, identity):
        new = self.db.execute("SELECT 1 FROM calls WHERE cell=? AND stage=? LIMIT 1", (cell, stage)).fetchone()
        if new:
            return super().settled_stage(cell, stage, identity)
        original = self.original(cell)
        rows = self.db.execute("SELECT * FROM calls WHERE cell=? AND stage=? ORDER BY attempt",
                               (original, stage)).fetchall()
        if not rows:
            return None
        if any(row["identity"] != identity for row in rows):
            raise Failure("OBSERVATION_INPUT_CHANGED")
        last = rows[-1]
        metadata = json.loads(last["metadata"])
        if metadata.get("error") == "HTTP_429":
            return None
        self.replayed[(original, stage)] = next(row for row in self.telemetry(original)
                                                if row["stage"] == stage and row["attempt"] == last["attempt"])
        if last["status"] == "retryable":
            raise Failure(metadata["error"], status=metadata.get("http_status"))
        return super().settled_stage(original, stage, identity)

    def reserve(self, cell, stage, identity, profile, usd):
        if _spend_phase(cell) is None:
            raise Failure("TRANSPORT_UNKNOWN_PHASE")
        self.pacer.enter(profile)
        try:
            attempt = super().reserve(cell, stage, identity, profile, usd)
        except sqlite3.IntegrityError as exc:
            self.pacer.leave(profile)
            if exc.args == ("TRANSPORT_PHASE_CAP",):
                raise Failure("PHASE_BUDGET_EXHAUSTED") from None
            raise
        except BaseException:
            self.pacer.leave(profile)
            raise
        if attempt is None:
            self.pacer.leave(profile)
        else:
            self.active[(cell, stage, attempt)] = profile
        return attempt

    def finish(self, cell, stage, attempt, status, metadata, result=None):
        try:
            super().finish(cell, stage, attempt, status, metadata, result)
        finally:
            self.pacer.leave(self.active.pop((cell, stage, attempt)), metadata.get("error") == "HTTP_429")

    def close(self):
        for profile in self.active.values():
            self.pacer.leave(profile)
        self.active.clear()
        super().close()


def initialize(phase_caps):
    with sqlite3.connect(LEDGER, timeout=15) as db:
        db.execute("CREATE TABLE IF NOT EXISTS task21_transport_caps (phase TEXT PRIMARY KEY, cap INTEGER)")
        db.executemany("INSERT OR IGNORE INTO task21_transport_caps VALUES (?,?)", phase_caps.items())
        if dict(db.execute("SELECT phase,cap FROM task21_transport_caps")) != phase_caps:
            raise Failure("TRANSPORT_PHASE_CAP_CHANGED")
        db.execute("""
            CREATE TRIGGER IF NOT EXISTS task21_transport_budget BEFORE INSERT ON calls
            WHEN NEW.cell LIKE 'transport!_%/%' ESCAPE '!'
            BEGIN
                SELECT CASE WHEN
                   (SELECT COALESCE(SUM(charged),0) FROM calls
                    WHERE substr(cell,1,instr(cell,'/')-1) = substr(NEW.cell,1,instr(NEW.cell,'/')-1))
                   + NEW.reserve > (SELECT cap FROM task21_transport_caps
                       WHERE phase = substr(NEW.cell,1,instr(NEW.cell,'/')-1))
                THEN RAISE(ABORT, 'TRANSPORT_PHASE_CAP') END;
            END
        """)


class RecoveryRouter(OpenRouter):
    def __init__(self, journal, prefix):
        super().__init__(journal, timeout=60)
        self.prefix = prefix

    def for_cell(self, cell):
        return super().for_cell(self.prefix + "/" + cell)

    def _http(self, path, body=None):
        try:
            return super()._http(path, body)
        except Failure as exc:
            if exc.status == 429:
                # Mark local cooldown over the inherited retry window so no
                # rapid second re-dispatch is attempted after a transport 429.
                exc.retry_after = int(COOLDOWN)
            raise


def _dispatch(namespace, job, evaluate, cap, pacer):
    key = job.get("id") or job["blind_id"]
    logical = namespace + "/" + key
    phase = "transport_external" if namespace == "external" else "transport_koa"
    journal = RecoveryJournal(cap, pacer)
    api = RecoveryRouter(journal, phase)
    mark = time.perf_counter()
    try:
        try:
            row = evaluate(api, logical, job)
        except Failure as exc:
            row = {"status": "TECHNICAL_FAILURE", "error": exc.code,
                   "blocker": exc.code if exc.code in ADMISSION_FAILURES else None}
        if "blind_id" in job:
            row["blind_id"] = job["blind_id"]
        physical = phase + "/" + logical
        scope = [r for r in journal.telemetry() if r["cell"] == physical or r["cell"].startswith(physical + "/")]
        used = [{**r, "cell": journal.original(r["cell"]), "physical_cell": r["cell"], "origin": "transport_v2"}
                for r in scope]
        used += [{**r, "origin": "v1_exact_replay"} for r in journal.replayed.values()]
        return {**row, "id": key, "usage": used, "recovery_wall_ms": round(1000 * (time.perf_counter() - mark), 3)}
    finally:
        journal.close()


def _jobs(namespace, jobs, evaluate, cap, pacer, identity, workers):
    checkpoints = Checkpoints(DIRECTORY / "checkpoints" / namespace, identity)
    ids = [row.get("id") or row["blind_id"] for row in jobs]
    rows = {key: row for key in ids if (row := checkpoints.get(key)) is not None}
    queued = iter(job for key, job in zip(ids, jobs) if key not in rows)
    blocker = None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = set()

        def submit():
            job = next(queued, None)
            if job is not None:
                pending.add(pool.submit(_dispatch, namespace, job, evaluate, cap, pacer))

        for _ in range(workers):
            submit()
        while pending:
            completed, pending = wait(pending, return_when=FIRST_COMPLETED)
            for result in completed:
                row = result.result()
                rows[row["id"]] = row
                checkpoints.put(row["id"], row)
                blocker = blocker or _case_blocker(row)
            if len(rows) % 6 == 0 or blocker:
                print(f"transport-v2 {namespace}: {len(rows)}/{len(ids)} checkpointed", flush=True)
            if blocker is None:
                for _ in completed:
                    submit()
    ready = [rows[key] for key in ids if key in rows]
    write_jsonl(DIRECTORY / f"{namespace}_predictions.jsonl", ready)
    write_json(DIRECTORY / f"{namespace}_execution.json", {
        "checkpointed": len(ready), "planned": len(ids), "blocker": blocker,
        "missing_ids": [key for key in ids if key not in rows],
        "protocol_lock_sha256": file_hash(RECEIPT), "recorded_utc": now()})
    return ready


def _score_external(rows):
    from .external_data import load_references
    from .external_metrics import analyze

    result = analyze(rows, _planned("external"), load_references("evaluation"), [])
    result["logical_stage_usage"] = result.pop("actual_shared_expenditure")
    result["physical_expenditure_v1_plus_v2"] = ledger_summary([
        x for x in ledger() if x["cell"].startswith(("external/", "transport_external/"))])
    write_json(DIRECTORY / "external_results.json", {"transport_lock_sha256": file_hash(RECEIPT), "results": result})


def _koa_phase(cap, pacer, identity):
    from ev_arag.retrieval import MiniLM
    from .koa import run_case
    from .koa_data import load_references
    from .koa_score import analyze, build_packets, judge

    retriever = LockedRetriever(MiniLM())
    rows = _jobs("koa", _planned("koa"), lambda api, _cell, job: run_case(api, retriever, job),
                 cap, pacer, identity, 4)
    refs = load_references()
    packets, mapping = build_packets(rows, refs)
    write_jsonl(DIRECTORY / "koa_blinded_packets.jsonl", packets)
    write_json(DIRECTORY / "koa_blind_mapping.json", mapping)
    checks = _jobs("koa-judge", packets,
                   lambda api, cell, packet: {"rating": judge(api.for_cell(cell), packet), "status": "OK"},
                   cap, pacer, digest([identity, packets, mapping]), 3)
    logical = [usage for row in rows + checks for usage in row["usage"]]
    result = analyze(rows, _planned("koa"), refs, packets, mapping, checks, logical)
    result["logical_stage_usage"] = result.pop("actual_shared_run_usage")
    result["physical_expenditure_v1_plus_v2"] = ledger_summary([
        x for x in ledger() if x["cell"].startswith(("koa/", "koa-judge/", "transport_koa/"))])
    write_json(DIRECTORY / "koa_results.json", {"transport_lock_sha256": file_hash(RECEIPT), "results": result})


def main():
    from .execution import external_case

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file")
    args = parser.parse_args()
    if args.env_file and not os.environ.get("OPENROUTER_API_KEY"):
        load_env_file(args.env_file)
    try:
        cap = cap_from_env()
        active_key()
        with writer_lock(DIRECTORY):
            receipt = freeze(cap)
            for name, sha in receipt["bound_v1_files"].items():
                if file_hash(TASK / name) != sha:
                    raise Failure("TRANSPORT_V1_SNAPSHOT_CHANGED")
            initialize(receipt["recovery_phase_nano_usd"])
            control = RecoveryJournal(cap, Pacer())
            try:
                _auth(OpenRouter(control))
            finally:
                control.close()
            identity = file_hash(RECEIPT)
            pacer = Pacer()
            with ThreadPoolExecutor(max_workers=2) as pool:
                def external_phase():
                    rows = _jobs("external", _planned("external"), external_case, cap, pacer, identity, 4)
                    _score_external(rows)

                external = pool.submit(external_phase)
                koa = pool.submit(_koa_phase, cap, pacer, identity)
                external.result()
                koa.result()
    except Failure as exc:
        print(exc.code, flush=True)
        return 2
    print("Transport v2 results sealed.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
