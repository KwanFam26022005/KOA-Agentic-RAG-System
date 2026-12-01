"""Execute the locked Task 21 cohorts and preserve resumable raw results."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from functools import partial
import time

from ev_arag.common import Failure, digest, file_hash, write_json, write_jsonl
from ev_arag.harness import runtime_versions, writer_lock
from ev_arag.openrouter import OpenRouter, active_key

from .infra import (ADMISSION_FAILURES, ENGINEERING, LEDGER, LOCK, PHASE_LOCKS, ROOT, RUN,
                    TASK, Checkpoints, LockedRetriever, TaskJournal, cap_from_env, ledger_summary,
                    now, read)


SHARED = (
    "common.py", "costs.py", "harness.py", "method.py", "openrouter.py", "protocol.json", "release.py",
    "retrieval.py", "verification.py", "wire.py",
)
PHASE_FILES = {
    "external": ("external.py", "external_data.py", "external_metrics.py", "external/manifest.json",
                 "external/evaluation_runtime.jsonl", "external/evaluation_reference.jsonl",
                 "external/calibration_runtime.jsonl", "external/calibration_reference.jsonl"),
    "koa": ("koa.py", "koa_data.py", "koa_score.py", "koa/cohort_manifest.json"),
}


def preflight_receipt():
    if not ENGINEERING.is_file() or read(ENGINEERING).get("status") != "passed":
        raise Failure("TASK21_REAL_ENGINEERING_GATE_NOT_PASSED")
    receipt = read(ENGINEERING)
    for key, path in (("decompose_sha256", "method.py"), ("provider_schema_sha256", "wire.py")):
        if receipt[key] != file_hash(ROOT / "ev_arag" / path):
            raise Failure("TASK21_ENGINEERING_RECEIPT_OUT_OF_DATE")
    return receipt


def _planned(phase):
    if phase == "external":
        from .external_data import load_split
        return load_split("evaluation")
    from .koa_data import load_questions
    return load_questions()


def _input_hashes(phase):
    files = [LOCK, ENGINEERING, TASK / "infra.py", TASK / "execution.py", TASK / "__main__.py",
             TASK / "cost_forecast.json"]
    files.extend(TASK / name for name in PHASE_FILES[phase])
    files.extend(ROOT / "ev_arag" / name for name in SHARED)
    if phase == "external":
        files.append(RUN / "calibration_summary.json")
    else:
        files.append(RUN / "koa_judge_smoke.json")
    return {p.relative_to(ROOT).as_posix(): file_hash(p) for p in files}


def freeze(phase):
    path = PHASE_LOCKS[phase]
    if path.exists():
        return validate(phase)
    preflight_receipt()
    inputs = _planned(phase)
    if len(inputs) != {"external": 120, "koa": 24}[phase] or len({r["id"] for r in inputs}) != len(inputs):
        raise Failure("TASK21_PLANNED_COHORT_SIZE_MISMATCH")
    if phase == "external":
        if read(RUN / "calibration_summary.json")["contract_status"] != "passed":
            raise Failure("TASK21_EXTERNAL_CONTRACT_CALIBRATION_INCOMPLETE")
    else:
        from .koa_data import cohort_manifest, load_references
        if read(RUN / "koa_judge_smoke.json").get("contract_status") != "passed":
            raise Failure("TASK21_BLINDED_JUDGE_CONTRACT_NOT_PASSED")
        if digest(cohort_manifest()) != digest(read(TASK / "koa/cohort_manifest.json")):
            raise Failure("TASK21_KOA_COHORT_MANIFEST_MISMATCH")
        if set(load_references()) != {r["id"] for r in inputs}:
            raise Failure("TASK21_KOA_REFERENCE_KEYS_MISMATCH")
    result = {"locked_utc": now(), "phase": phase, "protocol_id": read(LOCK)["id"], "planned_count": len(inputs),
              "planned_order": [r["id"] for r in inputs], "runtime_inputs_sha256": digest(inputs),
              "bound_files": _input_hashes(phase), "interpreter": runtime_versions(),
              "admission_scope": "Phase compiled and frozen before evaluation dispatch. Pending outcomes remain in the planned denominator."}
    write_json(path, result)
    return result


def validate(phase):
    path = PHASE_LOCKS[phase]
    if not path.is_file():
        raise Failure("TASK21_PHASE_NOT_LOCKED")
    lock = read(path)
    if lock["bound_files"] != _input_hashes(phase) or digest(_planned(phase)) != lock["runtime_inputs_sha256"]:
        raise Failure("TASK21_PHASE_LOCK_CONTENT_CHANGED")
    if lock["interpreter"] != runtime_versions():
        raise Failure("TASK21_LOCKED_INTERPRETER_CHANGED")
    return lock


def _auth(api):
    auth = api.auth_smoke()
    if auth["is_management_key"] or auth["is_provisioning_key"]:
        raise Failure("INFERENCE_KEY_REQUIRED")
    if auth["limit_exhausted"]:
        raise Failure("OPENROUTER_KEY_CAP_EXHAUSTED")


def _case_blocker(row):
    if row.get("blocker"):
        return row["blocker"]
    for arm in row.get("arms", {}).values():
        if arm.get("error") in ADMISSION_FAILURES:
            return arm["error"]
    return None


def _dispatch(namespace, job, evaluate, cap):
    key = job.get("id") or job["blind_id"]
    cell = f"{namespace}/{key}"
    journal = TaskJournal(LEDGER, cap)
    api = OpenRouter(journal, timeout=60)
    start = time.perf_counter()
    try:
        try:
            core = evaluate(api, cell, job)
        except Failure as exc:
            core = {"error": exc.code, "status": "TECHNICAL_FAILURE"}
            if exc.code in ADMISSION_FAILURES:
                core["blocker"] = exc.code
        if "blind_id" in job:
            core["blind_id"] = job["blind_id"]
        return {**core, "id": key, "wall_ms": round(1000 * (time.perf_counter() - start), 3),
                "usage": [r for r in journal.telemetry() if r["cell"] == cell or r["cell"].startswith(cell + "/")]}
    finally:
        journal.close()


def _run_jobs(namespace, jobs, evaluate, identity, *, jobs_at_once, output):
    cap = cap_from_env()
    active_key()
    RUN.mkdir(parents=True, exist_ok=True)
    keys = [j.get("id") or j["blind_id"] for j in jobs]
    target = RUN / output
    if len(keys) != len(set(keys)):
        raise Failure("TASK21_DUPLICATE_JOB_ID")
    with writer_lock(RUN / "checkpoints" / namespace):
        checkpoints = Checkpoints(RUN / "checkpoints" / namespace, identity)
        rows = {key: row for key in keys if (row := checkpoints.get(key)) is not None}
        remaining = iter(job for key, job in zip(keys, jobs) if key not in rows)
        blocker = None
        if len(rows) < len(jobs):
            with ThreadPoolExecutor(max_workers=jobs_at_once) as pool:
                pending = set()

                def submit():
                    job = next(remaining, None)
                    if job is not None:
                        pending.add(pool.submit(_dispatch, namespace, job, evaluate, cap))

                control = TaskJournal(LEDGER, cap)
                try:
                    _auth(OpenRouter(control))
                except Failure as exc:
                    blocker = exc.code
                finally:
                    control.close()
                if blocker is None:
                    for _ in range(jobs_at_once):
                        submit()
                while pending:
                    completed, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for future in completed:
                        row = future.result()
                        rows[row["id"]] = row
                        checkpoints.put(row["id"], row)
                        blocker = blocker or _case_blocker(row)
                    if len(rows) % 6 == 0 or not pending or blocker:
                        print(f"{namespace}: {len(rows)}/{len(jobs)} checkpointed", flush=True)
                    if not blocker:
                        for _ in completed:
                            submit()
        write_jsonl(target, (rows[key] for key in keys if key in rows))
        meta = {"phase": namespace, "protocol_lock_sha256": identity, "latest_utc": now(),
                "planned": len(jobs), "checkpointed": len(rows), "blocker": blocker,
                "missing_ids": [key for key in keys if key not in rows], "predictions_sha256": file_hash(target),
                "accounting": ledger_summary([u for row in rows.values() for u in row["usage"]])}
        write_json(RUN / f"{namespace.replace('/', '_')}_execution.json", meta)
        return meta


def external_case(api, cell, job):
    from .external import run_case
    return run_case(api.for_cell(cell), job)


def calibrate(jobs_at_once):
    from .external import ARMS, STAGES
    from .external_data import load_split
    from ev_arag.common import read_jsonl

    preflight_receipt()
    job_rows = load_split("calibration")
    identity = digest({"runtime": job_rows, "wire": file_hash(TASK / "external.py"),
                       "protocol": file_hash(LOCK)})
    output = "external_calibration_v2_predictions.jsonl"
    summary = _run_jobs("calibration/token-cap-v2", job_rows, external_case, identity,
                        jobs_at_once=jobs_at_once, output=output)
    rows = read_jsonl(RUN / output)
    seen_stages = {u["stage"] for row in rows for u in row["usage"] if u["status"] == "ok"}
    expected_stages = {stage for stages in STAGES.values() for stage in stages}
    validated = sum(all(row.get("arms", {}).get(arm, {}).get("status") == "OK" for arm in ARMS) for row in rows)
    # A realized trigger is informative but unnecessary because Neon chat and the shared schema were both qualified.
    summary.update({"contract_status": "passed" if validated == len(job_rows) else "blocked",
                    "all_arms_valid": validated, "expected_stages": sorted(expected_stages),
                    "observed_successful_stages": sorted(seen_stages),
                    "supersedes": "external_calibration_predictions.jsonl",
                    "change": "Pre-evaluation contract correction for capped reasoning completions. V0 384→1200 tokens, V2 512→1500 tokens. Prompts, labels, triggers and cohort unchanged.",
                    "use": "Non-evaluation contract check. No reference label consumed and no selection based on correctness."})
    receipt = RUN / "calibration_summary.json"
    if not receipt.exists() or read(receipt)["predictions_sha256"] != summary["predictions_sha256"]:
        write_json(receipt, summary)
    return summary


def judge_smoke():
    from ev_arag.common import read_jsonl
    from .koa_score import judge, synthetic_packet

    preflight_receipt()
    packet = synthetic_packet()
    identity = digest([packet, file_hash(LOCK)])
    output = "koa_judge_smoke_predictions.jsonl"

    def assess(api, cell, item):
        return {"rating": judge(api.for_cell(cell), item), "status": "OK"}

    result = _run_jobs("engineering/koa-judge", [packet], assess, identity, jobs_at_once=1, output=output)
    predictions = read_jsonl(RUN / output)
    answer = predictions[0].get("rating", {}).get("answers", {}).get("a123", {}) if predictions else {}
    result["contract_status"] = "passed" if answer and not answer.get("issues") else "blocked"
    result["use"] = "Synthetic test of blinded batch scoring, exact answer spans and evidence witness parsing."
    write_json(RUN / "koa_judge_smoke.json", result)
    return result


def evaluate(phase, jobs_at_once):
    validate(phase)
    identity = file_hash(PHASE_LOCKS[phase])
    if phase == "external":
        evaluator = external_case
    else:
        from .koa import run_case
        from ev_arag.retrieval import MiniLM

        retriever = LockedRetriever(MiniLM())

        def evaluator(api, _cell, job):
            return run_case(api, retriever, job)

    return _run_jobs(phase, _planned(phase), evaluator, identity, jobs_at_once=jobs_at_once,
                     output=f"{phase}_predictions.jsonl")


def run_review(jobs_at_once):
    from ev_arag.common import read_jsonl
    from .koa_data import load_references
    from .koa_score import build_packets, judge

    validate("koa")
    predictions = RUN / "koa_predictions.jsonl"
    rows = read_jsonl(predictions)
    packets, mapping = build_packets(rows, load_references())
    write_jsonl(RUN / "koa_blinded_packets.jsonl", packets)
    write_json(RUN / "koa_blind_mapping.json", mapping)
    identity = digest([file_hash(PHASE_LOCKS["koa"]), file_hash(predictions), packets, mapping])

    def assess(api, cell, packet):
        return {"blind_id": packet["blind_id"], "rating": judge(api.for_cell(cell), packet), "status": "OK"}

    return _run_jobs("koa-judge", packets, assess, identity, jobs_at_once=jobs_at_once,
                     output="koa_judgments.jsonl")
