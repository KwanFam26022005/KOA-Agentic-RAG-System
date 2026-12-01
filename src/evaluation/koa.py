"""Task 21 matched KOA experiment using the frozen Task 20 inference primitives."""
from dataclasses import asdict
import re
import time

from ev_arag.common import Failure, digest
from ev_arag.method import (
    PRE_ELIGIBLE, _hits_wire, _retrieve, _state, decompose, draft_answer,
    initial_context, pack_evidence,
)
from ev_arag.release import LIMITATIONS, SharedInput, cited_ids, from_wire, release, technical
from ev_arag.verification import deep_verify, escalation_targets, post_verify, pre_verify


ARMS = ("E0", "E1", "E2", "E2-D")
BLOCKERS = {
    "BUDGET_EXHAUSTED", "PHASE_BUDGET_EXHAUSTED", "OPENROUTER_KEY_ABSENT", "HTTP_401", "HTTP_402",
    "HTTP_403", "PROVIDER_CHARGE_EXCEEDS_RESERVATION", "ACTIVE_BUDGET_APPROVAL_CHANGED",
    "OBSERVATION_INPUT_CHANGED", "INTERRUPTED_OR_ACTIVE_API_REQUEST", "OPENROUTER_KEY_CAP_EXHAUSTED",
}


class StageGroup:
    """Name stage inputs separately while retaining one Task 20 retry per intent."""

    def __init__(self, cell, name, trace):
        self.cell = cell
        self.name = name
        self.trace = trace
        self.stages = []

    def _call(self, method, stage, *args, **kwargs):
        key = f"{self.name}_{stage}"
        self.stages.append(key)
        self.trace["stage"] = stage
        return method(key, *args, **kwargs)

    def chat(self, stage, *args, **kwargs):
        return self._call(self.cell.chat, stage, *args, **kwargs)

    def decide(self, stage, *args, **kwargs):
        return self._call(self.cell.decide, stage, *args, **kwargs)


def _evidence_trace(trace, bundle, hits=None):
    kept = {e.evidence_id for e in bundle}
    trace["evidence"] = [e.wire() for e in bundle]
    if hits is not None:
        trace["packing_omitted_hit_ids"] = [r["evidence_id"] for r in hits if r["evidence_id"] not in kept]


def _render_unverified(draft, evidence, language):
    citations = set().union(*(set(cited_ids(span)) for span in draft))
    return {"disposition": "FULL" if draft else "ABSTAIN",
            "text": "\n".join(draft) if draft else LIMITATIONS[language]["abstain"],
            "citation_ids": sorted(citations), "citations": [e.wire() for e in evidence if e.evidence_id in citations],
            "unit_ids": [f"U{i}" for i in range(1, len(draft) + 1)], "policy": "unverified"}


def _verified(cell, state, draft, trace):
    # The no-PRE arm exposes absence explicitly. The inherited trigger reads a
    # condition field, so supply non-triggering sentinels only to that local call.
    trace["draft"] = "\n".join(draft)
    units = decompose(cell, state, draft) if draft else ()
    observations = ()
    if units:
        state = {**state, "draft": trace["draft"], "units": [asdict(u) for u in units]}
        trace["decomposed_units"] = state["units"]
        observations, answers = post_verify(cell, state, units)
        trace["decision_post"] = {"observations": [asdict(o) for o in observations], "answers": answers}
        trigger_state = state if state["pre"] else {**state, "pre": {
            o["obligation_id"]: {"condition": "not_assessed"} for o in state["plan"]["obligations"]}}
        targets = escalation_targets(trigger_state, units, observations)
        trace["deep_targets"] = targets
        if targets:
            observations, trace["neon_observations"] = deep_verify(cell, state, units, observations, targets)
    trace["stage"] = "final_validation"
    return SharedInput(state["question"], state["plan"]["language"], tuple(state["scope_ids"]),
                       tuple(o["obligation_id"] for o in state["plan"]["obligations"]), tuple(state["evidence"]),
                       trace["draft"], units, observations, dict(trace))


def _pre_with_correction(cell, retriever, state, scope, bundle, trace):
    """Reuse Task 20 limits and pinning, exposing the new bundle even on a failing second PRE."""
    pre, answers = pre_verify(cell, "pre", state)
    trace["initial_pre"] = {"observations": pre, "answers": answers,
                            "evidence_ids": [e.evidence_id for e in bundle]}
    trace["resolved_pre"] = pre
    missing = {oid for oid, assessment in pre.items() if assessment["verdict"] != "full"}
    trace["corrective"] = {"ran": False}
    if not scope.ids or not missing:
        return state, pre
    trace["stage"] = "corrective_retrieval"
    trace["corrective"] = {"ran": True, "pre_changed": False}
    pins = tuple(dict.fromkeys(eid for assessment in pre.values()
                              for eid in (*assessment["witnesses"], assessment["condition_evidence_id"])
                              if eid is not None))
    query = " | ".join(o["corrective_query"] for o in state["plan"]["obligations"]
                       if o["obligation_id"] in missing)
    trace["corrective"].update(query=query, pins=pins)
    hits = _retrieve(retriever, query, scope, exclude={e.evidence_id for e in bundle})
    updated = pack_evidence([e for e, _ in hits], scope, pinned=pins, previous=bundle)
    hit_rows = _hits_wire(hits)
    kept = {e.evidence_id for e in updated}
    trace["corrective"].update(hits=hit_rows, omitted_candidate_ids=sorted(
        ({row["evidence_id"] for row in hit_rows} | {e.evidence_id for e in bundle}) - kept))
    if updated == bundle:
        return state, pre
    trace["corrective"]["pre_changed"] = True
    _evidence_trace(trace, updated)
    state = {**state, "evidence": trace["evidence"]}
    pre, answers = pre_verify(cell, "pre_corrected", state)
    trace["corrective"].update(observations=pre, answers=answers)
    trace["resolved_pre"] = pre
    return state, pre


def run_case(api, retriever, case):
    """One public intent, one shared prefix, one E2-D replay of E2's verified state."""
    if (set(case) != {"id", "question"} or not isinstance(case["id"], str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", case["id"]) or not isinstance(case["question"], str)):
        raise Failure("KOA_RUNTIME_REQUIRES_PUBLIC_INPUT_ONLY")
    question = case["question"]
    cell = api.for_cell(f"koa/{case['id']}/matched")
    start = time.perf_counter()
    traces = {name: {} for name in ("initial", "draft01", "E1", "E2")}
    groups = {name: StageGroup(cell, name.lower(), trace) for name, trace in traces.items()}
    outputs, shared = {}, {}
    blocker = None

    def record_failure(error, name, arms):
        nonlocal blocker
        traces[name]["failure"] = {"code": error.code, "stage": traces[name].get("stage")}
        for arm in arms:
            outputs[arm] = technical(error.code)
        if error.code in BLOCKERS:
            blocker = error.code

    def measure(name, operation):
        mark = time.perf_counter()
        try:
            return operation()
        finally:
            traces[name]["wall_ms"] = round((time.perf_counter() - mark) * 1000, 3)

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

        if draft01 is not None and "E1" not in outputs:
            try:
                def run_e1():
                    verified = _verified(groups["E1"], {**state0, "pre": {}}, draft01, traces["E1"])
                    shared["E1"] = verified.wire()
                    outputs["E1"] = release(verified, "flat")

                measure("E1", run_e1)
            except Failure as exc:
                record_failure(exc, "E1", ("E1",))

        if blocker is None:
            try:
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
                    verified = _verified(group, {**final_state, "pre": pre}, draft2, trace)
                    shared["E2"] = verified.wire()
                    outputs["E2"] = release(verified, "flat")
                    outputs["E2-D"] = replay_dependency(outputs["E2"], shared["E2"])

                measure("E2", run_e2)
            except Failure as exc:
                record_failure(exc, "E2", ("E2", "E2-D"))
        else:
            for arm in ("E2", "E2-D"):
                outputs[arm] = technical(blocker)

    stages = [groups["initial"].stages, groups["draft01"].stages, groups["E1"].stages, groups["E2"].stages]
    prefix, d01, e1, e2 = stages
    e2_standalone = prefix + e2 + (d01 if e2_draft_shared else [])
    return {
        "id": case["id"], "question": question, "outputs": outputs, "shared": shared, "traces": traces,
        "blocker": blocker, "session_wall_ms": round((time.perf_counter() - start) * 1000, 3),
        "standalone_stages": {"E0": prefix + d01, "E1": prefix + d01 + e1,
                              "E2": e2_standalone, "E2-D": e2_standalone},
        "draft_identity": {"e0_e1_sha256": digest(draft01) if draft01 is not None else None,
                           "e2_reused_e0_e1": e2_draft_shared},
    }


def replay_dependency(output, shared):
    if output["disposition"] == "TECHNICAL_FAILURE":
        return dict(output)
    if shared is None:
        raise Failure("KOA_REPLAY_REQUIRES_VERIFIED_INPUT")
    return release(from_wire(shared), "dependency")
