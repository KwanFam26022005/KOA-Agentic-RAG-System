"""Resume Task 20 runs without redispatching sealed cells."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
import re
import sqlite3
import time
import platform
from importlib.metadata import PackageNotFoundError, version

from .admission import FINAL_LOCK, code_identity, read_json, require_extended, spending_approval, validate_final_lock
from .baselines import run_baseline
from .benchmark import DIRECTORY, BENCH_ID
from .common import CONFIG, TASK, Failure, canonical, digest, file_hash, read_jsonl, write_json
from .method import execute, initial_context, pack_evidence
from .openrouter import Journal, OpenRouter, active_key
from .release import technical
from .retrieval import MiniLM, Scope
from .smoke import RUN

BLOCKING = {"OPENROUTER_KEY_ABSENT", "BUDGET_EXHAUSTED", "PROVIDER_CHARGE_EXCEEDS_RESERVATION",
            "MODEL_PROVIDER_CONTRACT_MISMATCH", "DECISION_USAGE_SCHEMA_MISMATCH",
            "HTTP_400", "HTTP_401", "HTTP_402", "HTTP_403", "HTTP_404", "HTTP_429"}


def runtime_versions():
    versions = {"python": platform.python_version()}
    for name in ("numpy", "torch", "transformers", "tokenizers", "safetensors"):
        try:
            versions[name] = version(name)
        except PackageNotFoundError:
            versions[name] = None
    return versions


@contextmanager
def writer_lock(directory):
    """One owner per run; OS releases the lock when the process exits."""
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".writer").open("a+b") as file:
        if file.tell() == 0:
            file.write(b"\0")
            file.flush()
        file.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise Failure("RUN_ALREADY_HAS_A_WRITER") from None
        else:
            import fcntl
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise Failure("RUN_ALREADY_HAS_A_WRITER") from None
        yield


class RunStore:
    def __init__(self, run_id, mode, questions_file, jobs):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,72}", run_id):
            raise Failure("INVALID_RUN_ID")
        self.run_id = run_id
        self.mode = mode
        self.directory = RUN / run_id
        self.jobs = jobs
        self.identity = {"run_id": run_id, "mode": mode, "dataset_id": BENCH_ID,
                         "questions_sha256": file_hash(questions_file), "protocol_id": CONFIG["protocol_id"],
                         "code_sha256": digest(code_identity()), "schedule_sha256": digest(jobs),
                         "interpreter": runtime_versions(),
                         "final_lock_sha256": file_hash(FINAL_LOCK) if mode in ("final", "extended") else None}
        self.signature = digest(self.identity)

    def path(self, key):
        return self.directory / (digest(key) + ".json")

    def read(self, key):
        path = self.path(key)
        if not path.exists():
            return None
        record = read_json(path)
        if (record.get("run_sha256") != self.signature or record.get("cell_key") != key
                or digest(record["result"]) != record["result_sha256"]):
            raise Failure("SEALED_CELL_IDENTITY_MISMATCH")
        return record["result"]

    def seal(self, key, result):
        if self.path(key).exists():
            raise Failure("CELL_ALREADY_SEALED")
        write_json(self.path(key), {"run_sha256": self.signature, "cell_key": key,
                                    "result_sha256": digest(result), "result": result})

    def manifest(self, journal=None, blocker=None):
        counts = {"completed": [], "failed": [], "pending": []}
        for job in self.jobs:
            key = job["key"]
            row = self.read(key)
            if row is None:
                counts["pending"].append(key)
            else:
                has_failure = any(o["disposition"] == "TECHNICAL_FAILURE" for o in row["outputs"].values())
                counts["failed" if has_failure else "completed"].append(key)
        path = self.directory / "manifest.json"
        if path.exists() and read_json(path)["identity"] != self.identity:
            raise Failure("RUN_ID_BOUND_TO_DIFFERENT_INPUTS")
        rows = [row for row in journal.telemetry() if row["cell"].startswith(self.run_id + "/")] if journal else []
        if journal:
            write_json(self.directory / "usage.json", rows)
        usage = {
            "requests": len(rows), "known_billed_usd": sum(r.get("billed_usd") or 0 for r in rows),
            "requests_without_billed_usage": sum(r.get("billed_usd") is None for r in rows),
            "accounted_usd": sum(r["accounted_usd"] for r in rows),
        } if journal else (read_json(path).get("usage") if path.exists() else None)
        value = {"identity": self.identity, "updated_utc": datetime.now(timezone.utc).isoformat(),
                 "scheduled_executions": len(self.jobs), **counts,
                 "blocker": blocker, "usage": usage,
                 "next": "resolve " + blocker if blocker else (counts["pending"][0] if counts["pending"] else "blind_evaluation"),
                 "artifact_directory": f"runs/{self.run_id}", "complete": not counts["pending"]}
        write_json(path, value)
        return value


def _public_questions(path):
    rows = read_jsonl(path)
    ids = {r["question_id"] for r in rows}
    if len(ids) != len(rows) or any(set(r) != {"question_id", "question_text"} for r in rows):
        raise Failure("RUNTIME_INPUT_MUST_BE_PUBLIC_QUESTION_ONLY")
    return {r["question_id"]: r["question_text"] for r in rows}


def _jobs(mode, questions, stress):
    if mode in ("dev", "final"):
        return [{"key": f"{qid}/A", "question_id": qid, "kind": "replay"} for qid in questions]
    jobs = [{"key": f"{qid}/R{rep}/{arm}", "question_id": qid, "kind": "e2e", "arm": arm, "repeat": rep}
            for rep, cohort in ((1, questions), (2, [row["question_id"] for row in stress]))
            for qid in cohort for arm in ("E0", "E1", "E2")]
    return jobs + [{"key": f"{row['question_id']}/{row['variant_id']}", "question_id": row["question_id"],
                    "kind": "stress", "variant": row} for row in stress]


def _smoke_receipt():
    path = RUN / "smoke.json"
    return path.exists() and read_json(path).get("status") == "passed"


def _sec():
    return time.perf_counter()


def _e2e_prefix(store, api, retriever, job, question):
    key = f"{job['question_id']}/R{job['repeat']}/prefix"
    cell = api.for_cell(f"{store.run_id}/{key}")
    prior = store.read(key)
    if prior is None:
        started = _sec()
        try:
            plan, scope, bundle, hits = initial_context(cell, retriever, question)
            prior = {"plan": plan, "scope": {"ids": scope.ids, "status": scope.status,
                                             "comparison": scope.comparison},
                     "evidence_ids": [e.evidence_id for e in bundle], "hits": hits}
        except Failure as exc:
            if exc.code == "BUDGET_EXHAUSTED" and not api.journal.rows(cell.cell):
                raise
            prior = {"failure": exc.code}
        prior.update(wall_ms=round(1000 * (_sec() - started), 3), usage=api.journal.telemetry(cell.cell))
        store.seal(key, prior)
    context = None
    if "failure" not in prior:
        info = prior["scope"]
        scope = Scope(tuple(info["ids"]), info["status"], info["comparison"])
        context = (prior["plan"], scope, tuple(retriever.get(eid) for eid in prior["evidence_ids"]), prior["hits"])
    return context, prior


def _stress_job(cell, retriever, question, job, final_dir):
    qid = job["question_id"]
    artifact = read_json(final_dir / (digest(f"{qid}/A") + ".json"))
    data = artifact["result"]
    if digest(data) != artifact["result_sha256"]:
        raise Failure("STRESS_BASE_ARTIFACT_CHANGED")
    original = data.get("shared")
    if not original:
        return {"execution_kind": "stress", "outputs": {a: technical("STRESS_BASE_UNAVAILABLE")
                for a in ("A0", "A1", "A2", "A3")}, "trace": {}}
    variant = job["variant"]
    scope_raw = original["trace"]["scope"]
    scope = Scope(tuple(scope_raw["ids"]), scope_raw["status"], scope_raw["comparison"])
    basis = tuple(retriever.get(e["evidence_id"]) for e in original["evidence"])
    targets = variant["evidence_ids"]

    def perturb(retriever, scope, evidence):
        if variant["kind"] == "oracle_evidence":
            return pack_evidence([retriever.get(eid) for eid in targets], scope)
        if variant["kind"] == "missing_essential_premise":
            from dataclasses import replace
            return tuple(replace(e, parent_context=None) if (e.parent_context or {}).get("evidence_id") in targets else e
                         for e in evidence if e.evidence_id not in targets)
        if variant["kind"] == "counter_evidence_insertion":
            return pack_evidence([retriever.get(eid) for eid in targets], scope, pinned=targets, previous=evidence)
        raise Failure("UNREGISTERED_STRESS_VARIANT")

    report = execute(cell, retriever, question, replay=True, stress=perturb,
                     initial=(original["trace"]["plan"], scope, basis, original["trace"]["initial_hits"]))
    report["execution_kind"] = "stress_replay"
    report["stress"] = {**variant, "host_shared_sha256": digest(original),
                        "evidence_ids_before": [e.evidence_id for e in basis],
                        "manipulation_changed_bundle": bool(report.get("shared") and (
                            digest(report["shared"]["evidence"]) != digest(original["evidence"])))}
    return report


def _dev_prior(path, question_path):
    from .evaluation import load_cells
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,72}", path):
        raise Failure("INVALID_PRIOR_RUN_ID")
    manifest, cells = load_cells(RUN / path)
    if manifest["identity"]["mode"] != "dev" or manifest["identity"]["questions_sha256"] != file_hash(question_path):
        raise Failure("PRIOR_DEV_COHORT_MISMATCH")
    closed = {c["question_id"]: "sealed" for c in cells}
    database = (RUN / "openrouter_dev.sqlite").as_uri() + "?mode=ro"
    db = sqlite3.connect(database, uri=True)
    try:
        for row in db.execute("SELECT DISTINCT cell FROM calls WHERE substr(cell,1,?)=?",
                              (len(path) + 1, path + "/")):
            parts = row[0].split("/")
            if len(parts) == 3 and parts[2] == "A" and parts[1] not in closed:
                closed[parts[1]] = "interrupted_prior_attempt_no_redispatch"
    finally:
        db.close()
    return closed


def run(mode, run_id, authorization=None, primary_analysis=None, final_run=None, continue_dev_from=None):
    stress = []
    if mode != "dev":
        lock = validate_final_lock()
        if not _smoke_receipt():
            raise Failure("REAL_OPENROUTER_SMOKE_REQUIRED")
        if mode == "extended":
            if not primary_analysis or not final_run:
                raise Failure("PRIMARY_RESULTS_AND_FINAL_RUN_REQUIRED")
            stress = read_jsonl(require_extended(lock, primary_analysis, final_run))
            if (len(stress) != 24 or len({x["question_id"] for x in stress}) != 24
                    or any(sum(x["kind"] == kind for x in stress) != 8 for kind in (
                        "oracle_evidence", "missing_essential_premise", "counter_evidence_insertion"))):
                raise Failure("STRESS_SCHEDULE_NOT_ADJUDICATED")
    if final_run and not re.fullmatch(r"[A-Za-z0-9_-]{1,72}", final_run):
        raise Failure("INVALID_BASE_RUN_ID")
    approval = spending_approval(mode, authorization)
    question_path = DIRECTORY / ("dev_questions.jsonl" if mode == "dev" else "final_questions.jsonl")
    questions = _public_questions(question_path)
    prior = {}
    if continue_dev_from:
        if mode != "dev" or continue_dev_from == run_id:
            raise Failure("PRIOR_ENGINEERING_CONTINUATION_ONLY_FOR_DEV")
        prior = _dev_prior(continue_dev_from, question_path)
    store = RunStore(run_id, mode, question_path, _jobs(mode, {k: v for k, v in questions.items()
                                                              if k not in prior}, stress))
    if prior:
        store.identity["prior_dev_run"] = continue_dev_from
        store.identity["prior_intents"] = prior
        store.signature = digest(store.identity)
    with writer_lock(store.directory):
        if not _smoke_receipt():
            return store.manifest(blocker="REAL_OPENROUTER_SMOKE_REQUIRED")
        try:
            active_key()
        except Failure as exc:
            return store.manifest(blocker=exc.code)
        journal = Journal(RUN / "openrouter_dev.sqlite", approval["cap_usd"], approval["authorization_id"],
                          supersedes=approval.get("supersedes_authorization_id"))
        try:
            store.manifest(journal)
            api = OpenRouter(journal)
            retriever = None
            for job in store.jobs:
                key, qid = job["key"], job["question_id"]
                question = questions[qid]
                if store.read(key) is not None:
                    continue
                if retriever is None:
                    retriever = MiniLM()
                cell = api.for_cell(f"{run_id}/{key}")
                try:
                    if job["kind"] == "replay":
                        result = execute(cell, retriever, question, replay=True)
                    elif job["kind"] == "stress":
                        result = _stress_job(cell, retriever, question, job, RUN / final_run)
                    else:
                        arm = job["arm"]
                        context, prefix = _e2e_prefix(store, api, retriever, job, question)
                        if context is None:
                            result = {"execution_kind": "end_to_end", "outputs": {arm: technical(prefix["failure"])},
                                      "shared": None, "trace": {}, "wall_ms": 0}
                        elif arm == "E1" and journal.rows(cell.cell):
                            # The historical native B2 generates per-turn pair inventory IDs;
                            # do not rerun or switch that partially dispatched legacy turn.
                            result = {"execution_kind": "end_to_end", "outputs": {arm: technical("INTERRUPTED_NATIVE_B2")},
                                      "shared": None, "trace": {}, "wall_ms": 0}
                        elif arm == "E2":
                            result = execute(cell, retriever, question, initial=context)
                        else:
                            result = run_baseline(cell, retriever, qid, question, arm, initial=context)
                        result["wall_ms"] += prefix["wall_ms"]
                        result["shared_initial_hash"] = digest(prefix)
                        result["prefix_usage"] = prefix["usage"]
                except Failure as exc:
                    if exc.code in BLOCKING:
                        return store.manifest(journal, exc.code)
                    raise
                result.update(question_id=qid, question_text=question, cell_key=key, scheduled_kind=job["kind"],
                              repeat=job.get("repeat"), usage=journal.telemetry(cell.cell))
                blocking = {out.get("failure") for out in result["outputs"].values()} & BLOCKING
                if blocking == {"BUDGET_EXHAUSTED"} and not result["usage"] and not result.get("prefix_usage"):
                    return store.manifest(journal, "BUDGET_EXHAUSTED")
                store.seal(key, result)
                store.manifest(journal, sorted(blocking)[0] if blocking else None)
                print(f"{key} " + ", ".join(f"{a}={o['disposition']}" for a, o in result["outputs"].items()), flush=True)
                if blocking:
                    return store.manifest(journal, sorted(blocking)[0])
            return store.manifest(journal)
        finally:
            journal.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("dev", "final", "extended"))
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--authorization")
    parser.add_argument("--primary-analysis")
    parser.add_argument("--final-run")
    parser.add_argument("--continue-dev-from")
    args = parser.parse_args()
    try:
        result = run(args.mode, args.run_id, args.authorization, args.primary_analysis, args.final_run,
                     args.continue_dev_from)
    except Failure as exc:
        print(json.dumps({"status": "blocked", "blocker": exc.code}))
        return 2
    print(json.dumps({**result["identity"], "completed": len(result["completed"]),
                      "failed": len(result["failed"]), "pending": len(result["pending"]),
                      "next": result["next"]}, indent=2))
    return 2 if result["blocker"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
