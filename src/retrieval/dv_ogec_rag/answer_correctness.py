"""Prospective M1-E shared POST contract; no semantic oracle or new role.

The model observes original-question fulfillment and proposes grounded edits.
Code checks closed records, current bindings, witnesses and complete blocker
accounting. Semantic entailment/applicability still require qualification.
The existing scoped-pair reducer and its historical wire contract are unchanged.
"""
from dataclasses import dataclass, fields
import json

from .contracts import AnswerCoverage, ClaimSupport, EvidenceBundle
from .post_decision import (
    CanonicalPostVerificationObservation, PostDecisionContractError,
    RevisionTarget, SemanticDecision, _digest, _json,
)

VERSION = "m1e.post-question-completeness.v2"
FEEDBACK_VERSION = "m1e.grounded-revision-feedback.v1"


def contract():
    return {"version": VERSION, "feedback_version": FEEDBACK_VERSION,
        "question": "ORIGINAL_QUESTION_NOT_PLAN_LABELS",
        "absence": "BOUNDED_QUESTION_SNAPSHOT_OR_EXPLICIT_ELIGIBLE_WITNESS",
        "revision": "EVERY_BLOCKER_GROUNDED_REQUIREMENTS_PRESERVED_NO_UNANCHORED_PAIR_BLOCKER",
        "verification": "FRESH_DECOMPOSITION_AND_POST_AFTER_ONE_REVISION",
        "ownership": "MODEL_SEMANTICS_CODE_INTEGRITY_NOT_TRUTH_ORACLE",
        "scope": "IDENTICAL_FULL_GENERIC_COMMON_DOWNSTREAM"}


def _object(properties):
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


def _array(item):
    return {"type": "array", "items": item}


_TEXT = {"type": "string"}
_BOOL = {"type": "boolean"}
_STRINGS = _array(_TEXT)
_WITNESSES = _array(_object({"evidence_id": _TEXT, "quote": _TEXT}))
_TARGET = _object({"kind": {"type": "string", "enum": ["claim", "obligation", "discrepancy", "answer"]},
                   "target_id": _TEXT, "deficiency": _TEXT})
REVIEW_SCHEMA = _object({
    "all_question_requirements_enumerated": _BOOL,
    "requirements": _array(_object({
        "question_span": _TEXT, "required_information": _TEXT, "obligation_ids": _STRINGS,
        "coverage": {"type": "string", "enum": [x.value for x in AnswerCoverage]},
        "answer_spans": _STRINGS, "reports_missing_information": _BOOL,
        "missing_information_answers_question": _BOOL, "scope_applicable": _BOOL,
        "witnesses": _WITNESSES,
        "uses_bounded_snapshot_absence": _BOOL, "reviewed_evidence_ids": _STRINGS,
    })),
    "remedies": _array(_object({
        "target": _TARGET, "justified": _BOOL, "proposed_edit": _TEXT,
        "requirement_indices": _array({"type": "integer"}),
        "preserves_all_requirements": _BOOL, "reports_missing_information": _BOOL,
        "scope_applicable": _BOOL, "witnesses": _WITNESSES,
        "preserved_claim_ids": _STRINGS, "unresolved_issues": _STRINGS,
    })),
})


def schema(base_schema):
    return _object({**base_schema["properties"], "question_correctness": REVIEW_SCHEMA})


INSTRUCTION = (
    " Apply m1e.post-question-completeness.v2 to the ORIGINAL question independently "
    "of Plan coverage. Enumerate every material explicit information requirement, "
    "including requirements omitted by the Plan; quote its exact question span. "
    "Grounding is not question fulfillment. For a value/relation/condition/comparison/"
    "recommendation request, assess whether the candidate supplies the requested "
    "information separately from whether evidence establishes its truth. An "
    "unresolved evidence conflict does not by itself make a supplied information "
    "slot unaddressed; retain partial or unsupported claim support and blocking "
    "discrepancies independently. Missing material information, a wrong entity, "
    "property, value type or required scope does not fulfill the requirement. "
    "Coverage alone never warrants acceptance or a grounded remedy. For a "
    "value/relation/condition/comparison/"
    "recommendation request, saying that evidence lacks it does not supply it. "
    "Set reports_missing_information for such epistemic responses. Set "
    "missing_information_answers_question only when the original question actually "
    "requests presence, permits an unavailable response or a qualified alternative. "
    "An applicable explicitly evidenced negative fact is different from an epistemic "
    "inability statement; silence is not a negative fact. Every addressed requirement "
    "needs exact answer spans, eligible witness quotes and scope applicability. "
    "When uses_bounded_snapshot_absence is false, reviewed_evidence_ids MUST be an "
    "empty array []. reviewed_evidence_ids is exclusively for bounded-snapshot "
    "absence coverage, not a general list of inspected evidence. For affirmative "
    "claims and explicitly evidenced negative facts, use eligible witnesses with "
    "exact evidence quotes instead. "
    "For an absence conclusion based on review rather than an explicit negative witness, "
    "uses_bounded_snapshot_absence must be true, the question must ask about this exact "
    "supplied snapshot, and reviewed_evidence_ids must enumerate its entire eligible "
    "evidence set. A top-k miss never establishes corpus or world absence. Empty "
    "snapshots cannot provide the required citation/witness: do not invent one. "
    "Provide exactly one explicit remedy assessment for EVERY required "
    "(kind, target_id, deficiency) tuple obtained by the supplied target rules. "
    "Form the full union of supplied constraint targets, pair acceptance targets "
    "and targets derived from your primitive/question observations; deduplicate "
    "only identical tuples. Never omit, merge or substitute required tuples, even "
    "when they share a target_id or describe the same issue. Discrepancy IDs are "
    "opaque authoritative input references: copy each exactly into claim "
    "discrepancy_ids and discrepancy_observations.discrepancy_id. Never invent, "
    "normalize, reinterpret, prefix or concatenate kind/target metadata, or append "
    "a deficiency to an ID. A remedy target has separate kind, target_id and "
    "deficiency fields; for kind=discrepancy, target_id is the same exact supplied "
    "discrepancy ID. Never encode a tuple or human-readable composite string into "
    "any ID field. Two assessments may share that unchanged target_id with "
    "deficiency=acceptance_blocking and deficiency=acceptance_blocking_pair_conflict; "
    "both remain required when applicable, without creating two discrepancy IDs. "
    "Assess unrepairable targets too "
    "(justified=false, explain unresolved_issues). "
    "A remedy uses current eligible exact witness quotes or already supported residual "
    "claims. Deleting an extraneous unsupported assertion is allowed only when all "
    "question requirements remain fulfilled; preserved_claim_ids must retain every "
    "requirement's answer spans and obligation mapping when no new witness is supplied. "
    "Preserve scope, qualifiers and every "
    "material requirement; rewriting a required value as unknown is not a remedy. "
    "requirement_indices index your ordered requirements; use all relevant entries. "
    "A proposed edit is not a successful repair. Do not request retrieval or retries. "
    "revision_possible alone cannot authorize revision. No benchmark truth is available."
)
REVISER_INSTRUCTION = (
    " Use the bound m1e.grounded-revision-feedback.v1 targets. Address every supplied "
    "deficiency and preserve all original-question requirements and supported residual "
    "content. Follow the scoped current-evidence remedy, never invent evidence or "
    "replace a required value with an inability statement. All edits receive fresh "
    "decomposition and POST; do not claim verification success."
)


def _fail(message):
    raise PostDecisionContractError("m1e_" + message)


def _check(value, spec):
    """Closed schema validation also for local fakes and persisted receipts."""
    kind = spec["type"]
    if kind == "object":
        if type(value) is not dict or set(value) != set(spec["properties"]):
            _fail("closed_record_required")
        for key, child in spec["properties"].items():
            _check(value[key], child)
    elif kind == "array":
        if type(value) is not list:
            _fail("array_required")
        for item in value:
            _check(item, spec["items"])
    elif type(value) is not {"string": str, "boolean": bool, "integer": int}[kind]:
        _fail("primitive_type")
    if "enum" in spec and value not in spec["enum"]:
        _fail("unknown_value")


def _refs(values, domain):
    if len(values) != len(set(values)) or not set(values) <= set(domain):
        _fail("unknown_or_duplicate_reference")


def _text(value):
    if not value.strip():
        _fail("empty_required_text")


def _canonical(value):
    return json.dumps(_json(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _bundle(memory):
    return memory if isinstance(memory, EvidenceBundle) else memory.bundle


def input_bindings(question, plan, memory, answer, claims, source_policy):
    return {name: _digest(value) for name, value in {
        "question": question, "plan": plan, "memory": _bundle(memory),
        "answer": answer, "claims": claims, "source_policy": source_policy}.items()}


@dataclass(frozen=True)
class CorrectnessPostObservation(CanonicalPostVerificationObservation):
    base_post_json: str = ""
    question_correctness_json: str = ""
    input_bindings_json: str = ""
    scope_json: str = ""
    contract_version: str = VERSION


def _witnesses(rows, evidence, eligible):
    seen = set()
    for row in rows:
        eid, quote = row["evidence_id"], row["quote"]
        if (eid not in eligible or not quote.strip() or quote not in evidence[eid]["text"]
                or (eid, quote) in seen):
            _fail("invalid_ineligible_or_duplicate_witness")
        seen.add((eid, quote))


def _fulfilled(requirement):
    return (requirement["coverage"] == AnswerCoverage.ADDRESSED.value
        and requirement["scope_applicable"] and bool(requirement["answer_spans"])
        and bool(requirement["witnesses"])
        and (not requirement["reports_missing_information"]
             or requirement["missing_information_answers_question"]))


def target_inventory(base, review):
    """Use existing target kinds and IDs; Q-only omissions attach to the answer."""
    projection = json.loads(base.pair_coverage_json)["projection"]
    answer_id = projection["answer"]["answer_id"]
    targets = list(base.revision_targets)
    for i, req in enumerate(review["requirements"]):
        if not _fulfilled(req):
            if req["obligation_ids"]:
                targets.extend(RevisionTarget("obligation", oid, "unaddressed_requirement")
                               for oid in req["obligation_ids"])
            else:
                targets.append(RevisionTarget("answer", answer_id, f"question_requirement_unfulfilled:{i}"))
    if not review["all_question_requirements_enumerated"]:
        targets.append(RevisionTarget("answer", answer_id, "question_review_incomplete"))
    if base.answer_coverage is not AnswerCoverage.ADDRESSED and not targets:
        targets.append(RevisionTarget("answer", answer_id, "answer_coverage_incomplete"))
    return tuple(dict.fromkeys(targets))


def observer_context(context):
    return {"eligible_evidence_ids": list(context.eligible_evidence_ids),
        "constraint_targets": _json(context.constraint_targets),
        "target_rules": [
            "Include supplied constraint_targets and pair_acceptance_constraints.revision_targets.",
            "Each non-supported claim: claim/<claim_id>/support_<support>.",
            "Support from excluded evidence: claim/<claim_id>/support_source_constraint.",
            "Each missing mapping or unaddressed O: obligation/<obligation_id>/unaddressed_requirement.",
            "Each non-nonblocking discrepancy: discrepancy/<discrepancy_id>/<materiality>.",
            "Each unfulfilled question requirement uses its existing O target(s); if none, answer/<answer_id>/question_requirement_unfulfilled:<index>.",
            "If enumeration incomplete: answer/<answer_id>/question_review_incomplete.",
            "If base coverage not addressed and otherwise no targets: answer/<answer_id>/answer_coverage_incomplete.",
            "Deduplicate identical (kind,target_id,deficiency); keep different deficiencies on the same ID."]}


def _target_registry(base, scope):
    ledger = json.loads(base.pair_coverage_json)
    projection = ledger["projection"]
    registries = {
        "claim": {c["claim_id"]: c for c in projection["claims"]},
        "obligation": {o["obligation_id"]: o for o in scope["plan_obligations"]},
        "answer": {projection["answer"]["answer_id"]: projection["answer"]},
        "discrepancy": {d.discrepancy_id: _json(d) for d in base.primitives.discrepancies},
    }
    registries["discrepancy"].update({"pair:" + o["pair_id"]: o for o in ledger["observations"]})
    return registries


def _required_indices(target, content, registries, requirements):
    if target.kind == "answer" and target.deficiency.startswith("question_requirement_unfulfilled:"):
        return {int(target.deficiency.split(":")[-1])}
    oids = {target.target_id} if target.kind == "obligation" else set(content.get("obligation_ids", []))
    for cid in content.get("claim_ids", []):
        oids.update(registries["claim"][cid].get("obligation_ids", []))
    relevant = {i for i, r in enumerate(requirements) if oids.intersection(r["obligation_ids"])}
    return relevant or set(range(len(requirements)))


def _reduce(base, review, bindings, scope):
    from .scoped_pairs import validate_batched_post, has_unanchored_acceptance_blocker
    validate_batched_post(base)
    _check(review, REVIEW_SCHEMA)
    if (type(bindings) is not dict or set(bindings) != {"question", "plan", "memory", "answer", "claims", "source_policy"}
            or any(type(x) is not str or len(x) != 64 or any(c not in "0123456789abcdef" for c in x) for x in bindings.values())):
        _fail("invalid_input_bindings")
    if (type(scope) is not dict or set(scope) != {"source_policy", "plan_obligations", "pre_ready", "source_blocker"}
            or type(scope["pre_ready"]) is not bool or type(scope["source_blocker"]) is not bool):
        _fail("invalid_code_scope")
    ledger = json.loads(base.pair_coverage_json)
    projection = ledger["projection"]
    evidence = {e["evidence_id"]: e for e in projection["evidence"]}
    claims = {c["claim_id"]: c for c in projection["claims"]}
    eligible = set(base.acceptance_context.eligible_evidence_ids)
    requirements = validate_requirements(review, projection, eligible, base.acceptance_context.obligation_ids)
    targets = target_inventory(base, review)
    registries = _target_registry(base, scope)
    return _reduce_remedies(base, review, bindings, scope, ledger, claims, evidence, eligible,
                           requirements, targets, registries)


def validate_requirements(review, projection, eligible, obligation_ids):
    """Original question-review checks, also usable before remedy assessment."""
    evidence = {e["evidence_id"]: e for e in projection["evidence"]}
    requirements = review["requirements"]
    if not requirements:
        _fail("question_requirements_missing")
    keys, mapped = set(), set()
    for req in requirements:
        _text(req["question_span"]); _text(req["required_information"])
        key = (req["question_span"], req["required_information"])
        if key in keys or req["question_span"] not in projection["question"]["question"]:
            _fail("duplicate_or_unanchored_requirement")
        keys.add(key)
        _refs(req["obligation_ids"], obligation_ids)
        mapped.update(req["obligation_ids"])
        _refs(req["answer_spans"], req["answer_spans"])
        if any(not text.strip() or text not in projection["answer"]["text"] for text in req["answer_spans"]):
            _fail("answer_span_not_current")
        _witnesses(req["witnesses"], evidence, eligible)
        _refs(req["reviewed_evidence_ids"], eligible)
        if req["uses_bounded_snapshot_absence"]:
            if (not req["reports_missing_information"] or not req["missing_information_answers_question"]
                    or not eligible or set(req["reviewed_evidence_ids"]) != eligible):
                _fail("absence_without_bounded_coverage")
        elif req["reviewed_evidence_ids"]:
            _fail("unused_absence_coverage")
    if mapped != set(obligation_ids):
        _fail("question_review_dropped_plan_requirement")
    return requirements


def _reduce_remedies(base, review, bindings, scope, ledger, claims, evidence, eligible,
                     requirements, targets, registries):
    from .scoped_pairs import has_unanchored_acceptance_blocker
    if any(t.target_id not in registries.get(t.kind, {}) for t in targets):
        _fail("unresolvable_revision_target")
    expected = set(targets)
    observed, feasible = set(), bool(targets)
    supported = {o.claim_id for o in base.claim_observations
        if o.support is ClaimSupport.SUPPORTED and o.evidence_ids and set(o.evidence_ids) <= eligible}
    for remedy in review["remedies"]:
        target = RevisionTarget(**remedy["target"])
        if target not in expected or target in observed:
            _fail("unknown_stale_or_duplicate_remedy_target")
        observed.add(target)
        indices = remedy["requirement_indices"]
        _refs(indices, range(len(requirements)))
        required_indices = _required_indices(target, registries[target.kind][target.target_id], registries, requirements)
        if not required_indices <= set(indices):
            _fail("remedy_dropped_target_question_requirement")
        _refs(remedy["preserved_claim_ids"], supported)
        _witnesses(remedy["witnesses"], evidence, eligible)
        if any(not x.strip() for x in remedy["unresolved_issues"]):
            _fail("empty_unresolved_issue")
        residual = [claims[cid] for cid in remedy["preserved_claim_ids"]]
        residual_obligations = {oid for c in residual for oid in c.get("obligation_ids", [])}
        residual_complete = (bool(residual) and review["all_question_requirements_enumerated"]
            and all(_fulfilled(req) and set(req["obligation_ids"]) <= residual_obligations
                    and all(any(span in c["text"] for c in residual) for span in req["answer_spans"])
                    for req in requirements))
        justified = (remedy["justified"] and bool(remedy["proposed_edit"].strip())
            and bool(indices) and remedy["preserves_all_requirements"]
            and remedy["scope_applicable"] and not remedy["unresolved_issues"]
            and bool(remedy["witnesses"] or residual_complete)
            and (not remedy["reports_missing_information"]
                 or all(requirements[i]["missing_information_answers_question"] for i in indices)))
        feasible = feasible and justified
    if observed != expected:
        _fail("material_target_missing_remedy_assessment")
    complete = (review["all_question_requirements_enumerated"] and all(map(_fulfilled, requirements)))
    # An incomplete enumeration cannot warrant an all-requirement repair promise.
    # Unscoped pair blockers have no valid repair target and cannot be wished away.
    feasible = bool(feasible and base.primitives.revision_possible
        and review["all_question_requirements_enumerated"] and scope["pre_ready"]
        and not scope["source_blocker"] and not has_unanchored_acceptance_blocker(ledger))
    passed = base.status is SemanticDecision.PASS and complete and not targets
    status = (SemanticDecision.PASS if passed else SemanticDecision.NEEDS_REVISION
              if feasible else SemanticDecision.CANNOT_ACCEPT)
    values = {f.name: getattr(base, f.name) for f in fields(CanonicalPostVerificationObservation)}
    values.update(status=status, revision_possible=feasible, revision_targets=targets,
        answer_coverage=base.answer_coverage if complete else AnswerCoverage.PARTIAL,
        derived_canonical_status=status,
        status_mismatch=None if base.raw_model_status is None else base.raw_model_status != status.value,
        contract_version=VERSION)
    return CorrectnessPostObservation(**values, base_post_json=_canonical(base),
        question_correctness_json=_canonical(review), input_bindings_json=_canonical(bindings),
        scope_json=_canonical(scope))


def derive_correctness_post(base, review, question, plan, memory, answer, claims,
                            source_policy, *, pre_ready=True):
    from .post_decision import acceptance_context
    from .source_eligibility import public_question_source_policy
    from .scoped_pairs import validate_batched_post
    validate_batched_post(base, plan=plan, claims=claims, memory=memory)
    context = acceptance_context(question, plan, memory, answer, claims, source_policy,
        completeness_applicable=True, pre_ready=pre_ready)
    from .post_decision import RegisteredPostAcceptanceContext,register_issue_context
    if type(base.acceptance_context) is RegisteredPostAcceptanceContext:
        context=register_issue_context(context,base.primitives.discrepancies)
    if _json(context) != json.loads(base.base_acceptance_context_json):
        _fail("base_request_binding_mismatch")
    policy, blocker = public_question_source_policy(question, source_policy)
    return _reduce(base, review, input_bindings(question, plan, memory, answer, claims, source_policy),
        {"source_policy": _json(policy), "plan_obligations": _json(plan.obligations),
         "pre_ready": pre_ready, "source_blocker": bool(blocker)})


def validate_correctness_post(post, *, question=None, plan=None, memory=None,
                              answer=None, claims=None, source_policy=None):
    from .scoped_pairs import canonical_batched_from_dict, validate_batched_post
    if type(post) is not CorrectnessPostObservation or post.contract_version != VERSION:
        _fail("wrong_contract")
    base = canonical_batched_from_dict(json.loads(post.base_post_json))
    validate_batched_post(base, plan=plan, claims=claims, memory=memory)
    bindings = json.loads(post.input_bindings_json)
    expected = _reduce(base, json.loads(post.question_correctness_json), bindings, json.loads(post.scope_json))
    if post != expected:
        _fail("canonical_result_tampered")
    for name, value in {"question": question, "plan": plan, "memory": None if memory is None else _bundle(memory),
                        "answer": answer, "claims": claims, "source_policy": source_policy}.items():
        if value is not None and _digest(value) != bindings[name]:
            _fail("stale_" + name)
    projection = json.loads(base.pair_coverage_json)["projection"]
    if answer is not None and projection["answer"] != {"answer_id": answer.answer_id,
            "text": answer.text, "citation_evidence_ids": list(answer.citation_evidence_ids)}:
        _fail("stale_answer_projection")
    if question is not None and projection["question"] != {"run_id": question.run_id, "question": question.question_text}:
        _fail("stale_question_projection")
    if plan is not None and json.loads(post.scope_json)["plan_obligations"] != _json(plan.obligations):
        _fail("stale_plan_constraints")
    if all(x is not None for x in (question, plan, memory, answer, claims, source_policy)):
        scope = json.loads(post.scope_json)
        rebuilt = derive_correctness_post(base, json.loads(post.question_correctness_json),
            question, plan, memory, answer, claims, source_policy, pre_ready=scope["pre_ready"])
        if rebuilt != post:
            _fail("code_scope_or_binding_tampered")
    return post


def correctness_from_dict(value):
    if type(value) is not dict or set(value) != {f.name for f in fields(CorrectnessPostObservation)}:
        _fail("closed_receipt_required")
    from .scoped_pairs import canonical_batched_from_dict
    post = _reduce(canonical_batched_from_dict(json.loads(value["base_post_json"])),
        json.loads(value["question_correctness_json"]), json.loads(value["input_bindings_json"]),
        json.loads(value["scope_json"]))
    if _json(post) != value:
        _fail("receipt_tampered")
    return post


def revision_feedback(post, *, question, plan, memory, answer, source_policy):
    """Code-owned projection from one verified POST, never rediscovered target IDs."""
    from .post_decision import validate_canonical_post
    validate_canonical_post(post, question=question, plan=plan, memory=memory,
                            answer=answer, source_policy=source_policy)
    if post.status is not SemanticDecision.NEEDS_REVISION or not post.revision_possible:
        _fail("revision_not_justified")
    from .scoped_pairs import canonical_batched_from_dict
    base = canonical_batched_from_dict(json.loads(post.base_post_json))
    scope = json.loads(post.scope_json)
    review = json.loads(post.question_correctness_json)
    registries = _target_registry(base, scope)
    remedies = {RevisionTarget(**r["target"]): r for r in review["remedies"]}
    targets = []
    for target in post.revision_targets:
        content = registries.get(target.kind, {}).get(target.target_id)
        if content is None:
            _fail("unresolvable_revision_target")
        targets.append({**_json(target), "content": content, "remedy": remedies[target]})
    return {"contract_version": FEEDBACK_VERSION, "post_sha256": _digest(post),
        "input_bindings": json.loads(post.input_bindings_json), "answer_id": answer.answer_id,
        "source_policy": scope["source_policy"],
        "eligible_evidence_ids": list(post.acceptance_context.eligible_evidence_ids),
        "question_requirements": review["requirements"], "targets": targets}
