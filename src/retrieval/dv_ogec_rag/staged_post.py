"""Opt-in B+C POST: code identities, checkpointed semantics, immutable replay.

The v2 reader remains in answer_correctness. No provider, retrieval, action,
authorization or oracle is available here. A diagnosis is never a final POST.
"""
from copy import deepcopy
from dataclasses import dataclass, fields, replace
import json
import re

from . import answer_correctness as a
from .contracts import AnswerCoverage, ClaimSupport, ClaimSupportObservation
from .post_decision import (PostDiscrepancy, PostPrimitives, PostAcceptanceContext, Materiality,
    PostDecisionContractError, _json, _digest, acceptance_context, diagnosis_targets, validate_diagnosis_observations,
    register_issue_context)
from . import scoped_pairs as pairs

VERSION = "m2.staged-post-correctness.v1"
DIAGNOSIS_VERSION = "m2.post-semantic-diagnosis.v1"
REGISTERED_VERSION = "m2.staged-post-correctness.v2.obligation-registry"
REGISTERED_DIAGNOSIS_VERSION = "m2.post-semantic-diagnosis.v2.obligation-registry"
ENVELOPE_VERSION = "m2.post-target-envelope.v1"
ASSESSMENT_VERSION = "m2.post-grounded-assessment.v1"
DIAGNOSIS_OPERATION = "post_verifier_diagnosis"
ASSESSMENT_OPERATION = "post_verifier_remedies"


class StagedPostContractError(PostDecisionContractError):
    code = "staged_post_contract_violation"

    def __init__(self, stage, violation):
        self.stage = stage
        self.violation = violation if re.fullmatch(r"[a-zA-Z0-9_]+", violation or "") else "invalid_staged_contract"
        super().__init__(self.violation)


def checkpoint(stage, function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except PostDecisionContractError as exc:
        raise StagedPostContractError(stage, str(exc)) from None


def reject_duplicate_json_keys(items):
    """Staged wire records must not lose duplicate slots during JSON decoding."""
    result = {}
    for key,value in items:
        if key in result:
            a._fail("staged_duplicate_json_key")
        result[key] = value
    return result


def contract():
    return {**a.contract(), "version": VERSION, "diagnosis": DIAGNOSIS_VERSION,
        "target_envelope": ENVELOPE_VERSION, "assessment": ASSESSMENT_VERSION,
        "operations": ["post_verifier_pairs", DIAGNOSIS_OPERATION, ASSESSMENT_OPERATION],
        "assessment_branch": "ONLY_NONEMPTY_CANONICAL_TARGETS_EVERY_TARGET_INCLUDING_NO_REMEDY",
        "identity": "CODE_OWNED_REQUEST_SLOTS_NO_OUTPUT_REPAIR",
        "physical_requests_per_pass": "ceil(P/10)+1+int(bool(targets))",
        "existing_execution_limits": "UNCHANGED_SEPARATE_AUTHORIZATION_REQUIRED"}


DIAGNOSIS_INSTRUCTION = (
    "Act as the semantic diagnosis stage of m2.staged-post-correctness.v1. "
    "Assess every supplied claim in its assigned claim slot. Code supplies IDs; "
    "never generate a final action, status, revision feasibility or remedies. "
    "Use known issue_index references exactly; additional discrepancies have no "
    "model-generated ID. Their claim/obligation scope declares their semantic links. "
    "Report all anchored blocking pair issues and preserve hard failures. "
    "Distinguish acceptance-blocking materiality from the hard_failure flag. "
    "Partial or unsupported support, omitted information, an unresolved evidence "
    "conflict, or absence of a grounded remedy does not by itself establish an "
    "additional hard failure. Set hard_failure only when an explicit hard "
    "constraint violation is independently established from supplied inputs, "
    "and identify that constraint and its violation in the rationale. Preserve "
    "genuine hard failures; do not relabel them as ordinary conflicts. For "
    "example, equally applicable manuals disagreeing on a component's mass "
    "establish a blocking conflict; violating an explicit permitted-source "
    "constraint is a separate hard constraint violation. Never "
    "default indeterminate materiality to nonblocking. Assess support independently "
    "of completeness and do not upgrade partial claims. Quote eligible witnesses. "
    "Apply m3.scope-support-guidance.v1: judge a claim with the entity, time, "
    "configuration and qualifiers required by its question and obligation. "
    "Matching a value in a source does not establish that source's applicability. "
    "Use uncertain when the requested scope of that support cannot be established; "
    "do not use partial merely because an undated or unscoped note repeats the "
    "candidate's value. Partial requires an actually supported part of the claim "
    "within an established applicable scope. Do not turn unknown applicability "
    "into established non-applicability or contradiction. Explicitly superseded "
    "or different-scope evidence requires its own grounded interpretation. "
    "Apply m3.requirement-applicability-guidance.v1: in question_correctness.requirements, "
    "scope_applicable asks whether the candidate's answer span addresses the "
    "entity, property and scope requested by that requirement; it does not ask "
    "whether a cited source proves that answer applies. Assess answer coverage "
    "and evidence support separately. A supplied answer to the requested current "
    "measurement can have scope_applicable=true and coverage=addressed while "
    "claim support is uncertain because its evidence lacks a date or setup. "
    "Unknown evidence applicability alone must not set requirement scope_applicable=false. "
    "An answer explicitly about another entity, property, time or configuration "
    "does not fulfill the requested scope. Missing information or an inability "
    "statement does not automatically answer a required value. Applicability and "
    "coverage never establish claim truth, resolve a discrepancy or authorize repair. "
    + a.INSTRUCTION.split("Provide exactly one explicit remedy assessment")[0]
)
ASSESSMENT_INSTRUCTION = (
    "Act as the grounded remedy stage of m2.staged-post-correctness.v1. "
    "The validated diagnosis and target_envelope are immutable observations, not "
    "an oracle. Assess EVERY fixed target slot, including no-remedy targets. "
    "Do not generate target IDs, deficiencies or mandatory requirement mappings. "
    "additional_requirement_indices selects only further affected requirements. "
    "preserved_claim_ids selects unchanged, already SUPPORTED residual claims, "
    "not claims being edited. Select the appropriate subset; never copy the entire "
    "domain merely because it is available. A partial claim cannot be preserved. "
    "A repair can instead use current eligible exact witness quotes. "
    "Preserve all original-question requirements, scope and qualifiers. Deleting "
    "an extraneous assertion is legal only if the remaining answer fulfills Q. "
    "An unknown-value or conflicting-values report does not repair a required "
    "value unless Q actually permits that answer form. Local wording improvement "
    "is not global repair. Explain unresolved issues for unrepairable targets. "
    "Assess whether all proposed edits can coexist and remedy every blocker. "
    "Do not alter the diagnosis or retrieve evidence. Feasibility is independent "
    "of execution budget and does not authorize revision or claim repair success."
)


def _refs_schema(ids):
    ids = sorted(ids)
    return ({"type": "array", "items": {"type": "string", "enum": ids}}
            if ids else {"type": "array", "items": {"type": "string"}, "maxItems": 0})


def canonical_target_items(targets):
    """tN is a code-owned ordinal, never JSON object insertion order.

    Reject aliases such as t01 and gaps instead of inventing a target order.
    The canonical ordering also reproduces historical native t0..tN receipts.
    """
    if type(targets) is not dict:
        a._fail('staged_invalid_target_slots')
    if any(type(slot) is not str or not re.fullmatch(r't(0|[1-9][0-9]*)',slot) for slot in targets):
        a._fail('staged_invalid_target_slots')
    ordered=sorted(targets,key=lambda slot:int(slot[1:]))
    if ordered!=['t'+str(i) for i in range(len(ordered))]:
        a._fail('staged_ambiguous_target_ordinals')
    return tuple((slot,targets[slot]) for slot in ordered)


def _known_ids(ledger, context):
    return sorted({"pair:" + o["pair_id"] for o in ledger["observations"]}
        | {t.target_id for t in context.constraint_targets if t.kind == "discrepancy"})


def diagnosis_context(ledger, context):
    return {"contract_version": DIAGNOSIS_VERSION,
        "claim_slots": {f"c{i}": c["claim_id"] for i,c in enumerate(ledger["projection"]["claims"])},
        "known_issue_registry": [{"issue_index": i, "discrepancy_id": identifier}
            for i,identifier in enumerate(_known_ids(ledger, context))],
        "additional_issues": "Code assigns IDs after validated semantic records; never invent IDs."}


def diagnosis_schema(ledger, context):
    projection = ledger["projection"]
    eids, oids = context.memory_ids, context.obligation_ids
    claim_ids = context.claim_ids
    issue = {"materiality": {"type": "string", "enum": [x.value for x in Materiality]},
        "claim_ids": _refs_schema(claim_ids), "obligation_ids": _refs_schema(oids),
        "evidence_ids": _refs_schema(eids), "rationale": a._TEXT, "hard_failure": a._BOOL}
    known = _known_ids(ledger, context)
    known_schema = a._array(a._object({"issue_index": {"type": "integer", "enum": list(range(len(known)))}, **issue}))
    if not known:
        known_schema = {**a._array(a._object({"issue_index": {"type": "integer"}, **issue})), "maxItems": 0}
    review = deepcopy(a.REVIEW_SCHEMA["properties"])
    review.pop("remedies")
    requirement = review["requirements"]["items"]["properties"]
    requirement["obligation_ids"] = _refs_schema(oids)
    requirement["reviewed_evidence_ids"] = _refs_schema(context.eligible_evidence_ids)
    requirement["witnesses"]["items"]["properties"]["evidence_id"] = (
        {"type": "string", "enum": sorted(context.eligible_evidence_ids)} if context.eligible_evidence_ids else a._TEXT)
    return a._object({"claim_observations": a._object({f"c{i}": a._object({
            "support": {"type": "string", "enum": [x.value for x in ClaimSupport]},
            "evidence_ids": _refs_schema(eids)}) for i,_ in enumerate(projection["claims"])}),
        "answer_coverage": {"type": "string", "enum": [x.value for x in AnswerCoverage]},
        "unaddressed_obligation_ids": _refs_schema(oids),
        "discrepancy_observations": known_schema,
        "additional_discrepancies": a._array(a._object(issue)),
        "question_correctness": a._object(review)})


@dataclass(frozen=True)
class DiagnosisObservations:
    claim_observations: tuple
    answer_coverage: AnswerCoverage
    unresolved_hard_failure_ids: tuple
    unaddressed_obligation_ids: tuple
    discrepancies: tuple


@dataclass(frozen=True)
class PostDiagnosis:
    raw_json: str
    input_bindings_json: str
    pair_coverage_json: str
    base_context_json: str
    scope_json: str
    source_sha256: str
    contract_version: str = DIAGNOSIS_VERSION


@dataclass(frozen=True)
class _TargetBasis:
    primitives: DiagnosisObservations
    answer_coverage: AnswerCoverage
    revision_targets: tuple
    pair_coverage_json: str


@dataclass(frozen=True)
class StagedPostObservation(a.CorrectnessPostObservation):
    diagnosis_json: str = ""
    target_envelope_json: str = ""
    assessment_json: str = ""
    contract_version: str = VERSION


def _replay_diagnosis(diagnosis):
    if (type(diagnosis) is not PostDiagnosis
            or diagnosis.contract_version not in {DIAGNOSIS_VERSION,REGISTERED_DIAGNOSIS_VERSION}):
        a._fail("staged_diagnosis_contract")
    if (type(diagnosis.source_sha256) is not str or len(diagnosis.source_sha256) != 64
            or any(c not in "0123456789abcdef" for c in diagnosis.source_sha256)):
        a._fail("staged_scientific_source_binding")
    raw = json.loads(diagnosis.raw_json)
    ledger = json.loads(diagnosis.pair_coverage_json)
    pairs.validate_ledger(ledger)
    base_context = pairs._context_from_dict(json.loads(diagnosis.base_context_json))
    # Stored base facts have the historical shape. Only the explicit successor
    # compiles obligation edges from the replayed model observations below.
    if type(base_context) is not PostAcceptanceContext:
        a._fail('staged_base_context_registry_injection')
    a._check(raw, diagnosis_schema(ledger, base_context))
    bindings, scope = json.loads(diagnosis.input_bindings_json), json.loads(diagnosis.scope_json)
    if (set(bindings) != {"question", "plan", "memory", "answer", "claims", "source_policy"}
            or any(type(x) is not str or len(x) != 64 or any(c not in "0123456789abcdef" for c in x) for x in bindings.values())
            or set(scope) != {"source_policy", "plan_obligations", "pre_ready", "source_blocker"}
            or type(scope["pre_ready"]) is not bool or type(scope["source_blocker"]) is not bool):
        a._fail("staged_input_binding")
    known = _known_ids(ledger, base_context)
    seen, discrepancies, hard = set(), [], []
    for i,row in enumerate((*raw["discrepancy_observations"], *raw["additional_discrepancies"])):
        if i < len(raw["discrepancy_observations"]):
            idx = row["issue_index"]
            if type(idx) is not int or idx not in range(len(known)) or idx in seen:
                a._fail("staged_unknown_or_duplicate_issue_slot")
            seen.add(idx); identifier = known[idx]
        else:
            identifier = "diagnosis:" + _digest({"bindings": bindings, "additional_issue": i-len(raw["discrepancy_observations"])})
        if row["hard_failure"]:
            hard.append(identifier)
        discrepancies.append(PostDiscrepancy(identifier, Materiality(row["materiality"]),
            tuple(row["claim_ids"]), tuple(row["obligation_ids"]), tuple(row["evidence_ids"]), row["rationale"]))
    _, pair_targets = pairs.acceptance_effects(ledger)
    if not {t.target_id for t in pair_targets} <= {x.discrepancy_id for x in discrepancies}:
        a._fail("staged_blocking_pair_diagnosis_missing")
    observations = []
    for i,claim in enumerate(ledger["projection"]["claims"]):
        row = raw["claim_observations"][f"c{i}"]
        observations.append(ClaimSupportObservation(claim["claim_id"], ClaimSupport(row["support"]),
            tuple(row["evidence_ids"]), tuple(d.discrepancy_id for d in discrepancies if claim["claim_id"] in d.claim_ids)))
    obs = DiagnosisObservations(tuple(observations), AnswerCoverage(raw["answer_coverage"]),
        tuple(hard), tuple(raw["unaddressed_obligation_ids"]), tuple(discrepancies))
    if diagnosis.contract_version==REGISTERED_DIAGNOSIS_VERSION:
        base_context=register_issue_context(base_context,obs.discrepancies)
    validate_diagnosis_observations(obs, base_context)
    a.validate_requirements(raw["question_correctness"], ledger["projection"],
        set(base_context.eligible_evidence_ids), base_context.obligation_ids)
    allowed, targets = pairs.acceptance_effects(ledger)
    context = replace(base_context, constraints_satisfied=base_context.constraints_satisfied and allowed,
        constraint_targets=tuple(dict.fromkeys((*base_context.constraint_targets, *targets))),
        input_binding=pairs.digest({"base": base_context.input_binding, "pair_ledger": ledger, "version": pairs.VERSION}))
    return obs, context, ledger, raw, scope


def diagnose(raw, *, ledger, question, plan, memory, answer, claims, source_policy, source_sha256, pre_ready=True,
             contract_version=DIAGNOSIS_VERSION):
    if contract_version not in {DIAGNOSIS_VERSION,REGISTERED_DIAGNOSIS_VERSION}:
        a._fail('staged_diagnosis_contract')
    from .llm import _question_payload, _plan_payload, _evidence_payload, _source_policy_payload
    from .source_eligibility import public_question_source_policy
    projection = {"question": _question_payload(question), "plan": _plan_payload(plan),
        "evidence": _evidence_payload(memory), "source_policy": _source_policy_payload(source_policy),
        "answer": {"answer_id": answer.answer_id, "text": answer.text, "citation_evidence_ids": list(answer.citation_evidence_ids)},
        "claims": [{"claim_id": c.claim_id, "text": c.text, "obligation_ids": list(c.obligation_ids), "evidence_ids": list(c.evidence_ids)} for c in claims]}
    if ledger["projection"] != projection:
        a._fail("staged_ledger_current_projection_mismatch")
    context = acceptance_context(question, plan, memory, answer, claims, source_policy,
        completeness_applicable=True, pre_ready=pre_ready)
    policy, blocker = public_question_source_policy(question, source_policy)
    diagnosis = PostDiagnosis(a._canonical(raw), a._canonical(a.input_bindings(question, plan, memory, answer, claims, source_policy)),
        a._canonical(ledger), a._canonical(context), a._canonical({"source_policy": _json(policy),
            "plan_obligations": _json(plan.obligations), "pre_ready": pre_ready, "source_blocker": bool(blocker)}), source_sha256,
        contract_version=contract_version)
    _replay_diagnosis(diagnosis)
    return diagnosis


def target_envelope(diagnosis):
    obs, context, ledger, raw, scope = _replay_diagnosis(diagnosis)
    basis = _TargetBasis(obs, obs.answer_coverage, diagnosis_targets(obs, context), diagnosis.pair_coverage_json)
    review = raw["question_correctness"]
    targets = a.target_inventory(basis, review)
    registries = a._target_registry(basis, scope)
    if any(t.target_id not in registries.get(t.kind,{}) for t in targets):
        a._fail("staged_unresolvable_target")
    envelope = {"contract_version": ENVELOPE_VERSION, "source_sha256": diagnosis.source_sha256,
        "input_bindings": json.loads(diagnosis.input_bindings_json),
        "diagnosis_sha256": _digest(diagnosis), "pair_ledger_sha256": _digest(ledger),
        "registries": registries, "requirement_indices": list(range(len(review["requirements"]))),
        "supported_claim_ids": sorted(o.claim_id for o in obs.claim_observations if o.support is ClaimSupport.SUPPORTED
            and o.evidence_ids and set(o.evidence_ids) <= set(context.eligible_evidence_ids)),
        "eligible_evidence_ids": list(context.eligible_evidence_ids),
        "targets": {f"t{i}": {"target": _json(t), "mandatory_requirement_indices": sorted(a._required_indices(
            t, registries[t.kind][t.target_id], registries, review["requirements"]))} for i,t in enumerate(targets)}}
    return {**envelope, "envelope_sha256": _digest(envelope)}


def assessment_schema(envelope):
    assessments = {}
    for slot,row in canonical_target_items(envelope["targets"]):
        properties = deepcopy(a.REVIEW_SCHEMA["properties"]["remedies"]["items"]["properties"])
        properties.pop("target"); properties.pop("requirement_indices")
        extra = sorted(set(envelope["requirement_indices"]) - set(row["mandatory_requirement_indices"]))
        properties["additional_requirement_indices"] = ({"type": "array", "items": {"type": "integer", "enum": extra}}
            if extra else {"type": "array", "items": {"type": "integer"}, "maxItems": 0})
        properties["preserved_claim_ids"] = _refs_schema(envelope["supported_claim_ids"])
        properties["witnesses"]["items"]["properties"]["evidence_id"] = (
            {"type": "string", "enum": sorted(envelope["eligible_evidence_ids"])} if envelope["eligible_evidence_ids"] else a._TEXT)
        assessments[slot] = a._object(properties)
    return a._object({"envelope_sha256": {"type": "string", "enum": [envelope["envelope_sha256"]]},
        "assessments": a._object(assessments), "global_revision_possible": a._BOOL,
        "global_edits_compatible": a._BOOL, "global_unresolved_issues": a._STRINGS})


def diagnosis_payload(ledger, context, source_sha256):
    allowed, targets = pairs.acceptance_effects(ledger)
    return {**ledger["projection"], "source_sha256": source_sha256,
        "complete_grounded_pair_observations": ledger["observations"], "pair_coverage": ledger["coverage"],
        "pair_acceptance_constraints": {"satisfied": allowed, "revision_targets": [_json(t) for t in targets]},
        "diagnosis_contract": diagnosis_context(ledger, context)}


def assessment_payload(diagnosis, envelope):
    if envelope != target_envelope(diagnosis):
        a._fail("staged_target_envelope_tampered_or_stale")
    ledger = json.loads(diagnosis.pair_coverage_json)
    context = pairs._context_from_dict(json.loads(diagnosis.base_context_json))
    return {**diagnosis_payload(ledger, context, diagnosis.source_sha256),
        "validated_diagnosis": _json(diagnosis), "target_envelope": envelope}


def finalize(diagnosis, envelope, assessment):
    expected = target_envelope(diagnosis)
    if envelope != expected:
        a._fail("staged_target_envelope_tampered_or_stale")
    obs, context, ledger, raw, scope = _replay_diagnosis(diagnosis)
    review = {**deepcopy(raw["question_correctness"]), "remedies": []}
    feasible = False
    if envelope["targets"]:
        a._check(assessment, assessment_schema(envelope))
        if assessment["envelope_sha256"] != envelope["envelope_sha256"]:
            a._fail("staged_assessment_binding")
        for slot,entry in canonical_target_items(envelope["targets"]):
            row = deepcopy(assessment["assessments"][slot])
            extra = row.pop("additional_requirement_indices")
            a._refs(extra, set(envelope["requirement_indices"]) - set(entry["mandatory_requirement_indices"]))
            a._refs(row["preserved_claim_ids"], envelope["supported_claim_ids"])
            evidence = {e["evidence_id"]:e for e in ledger["projection"]["evidence"]}
            a._witnesses(row["witnesses"], evidence, set(envelope["eligible_evidence_ids"]))
            if any(not x.strip() for x in row["unresolved_issues"]):
                a._fail("empty_unresolved_issue")
            review["remedies"].append({**row, "target": entry["target"],
                "requirement_indices": sorted(set(entry["mandatory_requirement_indices"]) | set(extra))})
        if any(not x.strip() for x in assessment["global_unresolved_issues"]):
            a._fail("staged_empty_global_issue")
        feasible = (assessment["global_revision_possible"] and assessment["global_edits_compatible"]
                    and not assessment["global_unresolved_issues"])
    elif assessment is not None:
        a._fail("staged_unexpected_assessment")
    # Final primitives exist only after checkpointed diagnosis AND assessment.
    primitives = PostPrimitives(obs.claim_observations, obs.answer_coverage,
        obs.unresolved_hard_failure_ids, obs.unaddressed_obligation_ids, bool(feasible), obs.discrepancies)
    base_context = pairs._context_from_dict(json.loads(diagnosis.base_context_json))
    if diagnosis.contract_version==REGISTERED_DIAGNOSIS_VERSION:
        base_context=register_issue_context(base_context,obs.discrepancies)
    base = pairs.derive_batched_post(primitives, base_context, ledger, raw_model_status=None)
    post = a._reduce(base, review, json.loads(diagnosis.input_bindings_json), scope)
    return StagedPostObservation(**{f.name:getattr(post,f.name) for f in fields(a.CorrectnessPostObservation)
            if f.name != "contract_version"}, diagnosis_json=a._canonical(diagnosis),
        target_envelope_json=a._canonical(envelope), assessment_json=a._canonical(assessment),
        contract_version=REGISTERED_VERSION if diagnosis.contract_version==REGISTERED_DIAGNOSIS_VERSION else VERSION)


def staged_from_dict(value):
    if type(value) is not dict or set(value) != {f.name for f in fields(StagedPostObservation)}:
        a._fail("staged_closed_receipt")
    if value["contract_version"] not in {VERSION,REGISTERED_VERSION}:
        a._fail("staged_wrong_contract")
    strict=lambda raw:json.loads(raw,object_pairs_hook=reject_duplicate_json_keys)
    diagnosis = PostDiagnosis(**strict(value["diagnosis_json"]))
    post = finalize(diagnosis, strict(value["target_envelope_json"]), strict(value["assessment_json"]))
    if _json(post) != value:
        a._fail("staged_receipt_tampered")
    return post


def validate_staged_post(post, *, question=None, plan=None, memory=None, answer=None, claims=None, source_policy=None):
    if type(post) is not StagedPostObservation or staged_from_dict(_json(post)) != post:
        a._fail("staged_canonical_tampered")
    # Existing final guard semantics and current-input integrity remain intact.
    legacy = a.CorrectnessPostObservation(**{f.name:getattr(post,f.name) for f in fields(a.CorrectnessPostObservation)
        if f.name != "contract_version"})
    a.validate_correctness_post(legacy, question=question, plan=plan, memory=memory,
        answer=answer, claims=claims, source_policy=source_policy)
    return post
