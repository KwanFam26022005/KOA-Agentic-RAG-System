"""Task 21 case execution with stage-level failure and replay isolation."""
from dataclasses import asdict
import re
import time

from ev_arag.common import Failure, digest
from ev_arag.method import PRE_ELIGIBLE, _state, draft_answer, initial_context
from ev_arag.release import release, technical
from evaluation.koa import (
    ARMS, BLOCKERS, StageGroup, _evidence_trace, _pre_with_correction, _render_unverified,
    _verified, replay_dependency,
)

STOP = BLOCKERS | {"PROVIDER_QUOTA_EXHAUSTED", "INFERENCE_KEY_REQUIRED"}


def run_case(api, retriever, case):
    if (set(case) != {"id", "question"} or not isinstance(case["id"], str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", case["id"]) or not isinstance(case["question"], str)):
        raise Failure("KOA_RUNTIME_REQUIRES_PUBLIC_INPUT_ONLY")
    question = case["question"]
    cell = api.for_cell(f"koa/{case['id']}/matched")
    start = time.perf_counter()
    traces = {name: {} for name in ("initial", "draft01", "E1", "E2")}
    groups = {name: StageGroup(cell, name.lower(), trace) for name, trace in traces.items()}
    outputs, shared = {}, {}
    failure_sources = {}
    blocker = None

    def record_failure(error, name, arms):
        nonlocal blocker
        trace = traces.setdefault(name, {})
        trace["failure"] = {"code": error.code, "stage": trace.get("stage")}
        for arm in arms:
            outputs[arm] = technical(error.code)
            failure_sources[arm] = name
        if error.code in STOP:
            blocker = error.code

    def measure(name, operation):
        mark = time.perf_counter()
        try:
            return operation()
        finally:
            traces[name]["wall_ms"] = round((time.perf_counter() - mark) * 1000, 3)

    def verified(name, state, draft):
        artifact = _verified(groups[name], state, draft, traces[name])
        output = release(artifact, "flat")
        shared[name] = artifact.wire()
        outputs[name] = output

    initial = traces["initial"]
    initial["stage"] = "planning_source_scope_retrieval"
    draft01 = None
    e2_draft_shared = False
    try:
        plan, scope, bundle, hits = measure("initial", lambda: initial_context(groups["initial"], retriever, question))
        initial.update(plan=plan, scope=asdict(scope), initial_hits=hits)
        _evidence_trace(initial, bundle, hits)
    except Failure as exc:
        record_failure(exc, "initial", ARMS)
    else:
        state0 = _state(question, plan, scope, bundle)
        allowed0 = {e.evidence_id for e in bundle}
        try:
            draft01 = measure("draft01", lambda: draft_answer(groups["draft01"], state0) if bundle else ())
            traces["draft01"]["draft"] = "\n".join(draft01)
            outputs["E0"] = _render_unverified(draft01, bundle, plan["language"])
        except Failure as exc:
            record_failure(exc, "draft01", ("E0", "E1"))
        if draft01 is not None:
            try:
                measure("E1", lambda: verified("E1", {**state0, "pre": {}}, draft01))
            except Failure as exc:
                record_failure(exc, "E1", ("E1",))

        if blocker is None:
            def run_e2():
                nonlocal e2_draft_shared
                group, trace = groups["E2"], traces["E2"]
                _evidence_trace(trace, bundle)
                final_state, pre = _pre_with_correction(group, retriever, state0, scope, bundle, trace)
                allowed = {eid for row in pre.values() if row["verdict"] in PRE_ELIGIBLE
                           for eid in (*row["witnesses"], row["condition_evidence_id"]) if eid is not None}
                trace["allowed_citation_ids"] = sorted(allowed)
                trace["pre_stopped_generation"] = bool(final_state["evidence"] and not allowed)
                if not allowed:
                    draft2 = ()
                elif draft01 is not None and final_state == state0 and allowed == allowed0:
                    draft2, e2_draft_shared = draft01, True
                else:
                    draft2 = draft_answer(group, final_state, allowed=allowed)
                verified("E2", {**final_state, "pre": pre}, draft2)

            try:
                measure("E2", run_e2)
            except Failure as exc:
                record_failure(exc, "E2", ("E2", "E2-D"))
            else:
                try:
                    outputs["E2-D"] = replay_dependency(outputs["E2"], shared["E2"])
                except Failure as exc:
                    traces["E2-D"] = {"stage": "dependency_replay"}
                    record_failure(exc, "E2-D", ("E2-D",))
        else:
            for arm in ("E2", "E2-D"):
                outputs[arm] = {**technical(blocker), "execution_status": "NOT_EXECUTED"}
                failure_sources[arm] = "admission_blocker"

    prefix, d01, e1, e2 = [g.stages for g in groups.values()]
    e2_standalone = prefix + e2 + (d01 if e2_draft_shared else [])
    return {
        "id": case["id"], "question": question, "outputs": outputs, "shared": shared, "traces": traces,
        "blocker": blocker, "failure_source_by_arm": failure_sources,
        "session_wall_ms": round((time.perf_counter() - start) * 1000, 3),
        "standalone_stages": {"E0": prefix + d01, "E1": prefix + d01 + e1,
                              "E2": e2_standalone, "E2-D": e2_standalone},
        "draft_identity": {"e0_e1_sha256": digest(draft01) if draft01 is not None else None,
                           "e2_reused_e0_e1": e2_draft_shared},
    }
