"""Researcher-approved prospective Post policy; execution is a separate domain.

No arm, outcome, benchmark label or revision budget enters semantic derivation.
The legacy model-status contract remains selectable for historical identities.
"""
from dataclasses import asdict, dataclass, fields, is_dataclass
from enum import Enum
import hashlib
import json
from typing import Mapping

from .contracts import (
    AnswerCoverage, AnswerObservation, AtomicClaim, ClaimSupport,
    ClaimSupportObservation, EvidenceBundle, Plan, PlanStatus,
    PostVerificationObservation, RuntimeQuestion, SourcePolicy, SourceValidity,
)

VERSION = "phase4.postverifier-total-decision.v1"
REGISTERED_VERSION = "phase4.postverifier-total-decision.v2.obligation-registry"
ISSUE_REFERENCE_VERSION = "post.issue-reference-registry.v1"
PRIMITIVE_VERSION = "phase4.postverifier-primitives.v1"
LEGACY_VERSION = "postverifier.model-aggregate.legacy.v1"


class SemanticDecision(str, Enum):
    PASS = "pass"
    NEEDS_REVISION = "needs_revision"
    CANNOT_ACCEPT = "cannot_accept"


class Materiality(str, Enum):
    BLOCKING = "acceptance_blocking"
    NONBLOCKING = "nonblocking"
    INDETERMINATE = "indeterminate"


class PostDecisionContractError(ValueError):
    """Invalid execution/required primitives, never scientific abstention."""
    code = "post_verifier_v1_contract_violation"


@dataclass(frozen=True)
class PostDiscrepancy:
    discrepancy_id: str
    materiality: Materiality
    claim_ids: tuple[str, ...]
    obligation_ids: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    rationale: str


@dataclass(frozen=True)
class RevisionTarget:
    kind: str
    target_id: str
    deficiency: str


@dataclass(frozen=True)
class PostPrimitives:
    claim_observations: tuple[ClaimSupportObservation, ...]
    answer_coverage: AnswerCoverage = AnswerCoverage.UNKNOWN
    unresolved_hard_failure_ids: tuple[str, ...] = ()
    unaddressed_obligation_ids: tuple[str, ...] = ()
    revision_possible: bool = False
    discrepancies: tuple[PostDiscrepancy, ...] = ()


@dataclass(frozen=True)
class PostAcceptanceContext:
    """Code-derived facts about the actual request and frozen acceptance guards."""
    claim_ids: tuple[str, ...]
    obligation_ids: tuple[str, ...]
    mapped_obligation_ids: tuple[str, ...]
    memory_ids: tuple[str, ...]
    valid_provenance_ids: tuple[str, ...]
    eligible_evidence_ids: tuple[str, ...]
    constraints_satisfied: bool
    constraint_targets: tuple[RevisionTarget, ...]
    completeness_applicable: bool
    input_binding: str


@dataclass(frozen=True)
class ObligationIssueLink:
    obligation_id: str
    discrepancy_ids: tuple[str, ...]


@dataclass(frozen=True)
class RegisteredPostAcceptanceContext(PostAcceptanceContext):
    """Explicit prospective context; historical context serialization is intact."""
    obligation_issue_links: tuple[ObligationIssueLink, ...]
    issue_reference_contract_version: str = ISSUE_REFERENCE_VERSION


def register_issue_context(context, discrepancies):
    """Compile only the declared obligation edges; never infer claim/hard links."""
    if (type(context) not in {PostAcceptanceContext, RegisteredPostAcceptanceContext}
            or type(discrepancies) is not tuple
            or any(type(issue) is not PostDiscrepancy for issue in discrepancies)):
        raise PostDecisionContractError('post_v2_invalid_registry_input')
    links=tuple(ObligationIssueLink(oid,tuple(issue.discrepancy_id for issue in discrepancies
        if oid in issue.obligation_ids)) for oid in context.obligation_ids)
    return RegisteredPostAcceptanceContext(**{f.name:getattr(context,f.name)
        for f in fields(PostAcceptanceContext)},obligation_issue_links=links)


def _registered_issue_ids(primitives, context):
    if (context.issue_reference_contract_version!=ISSUE_REFERENCE_VERSION
            or type(context.obligation_issue_links) is not tuple
            or any(type(link) is not ObligationIssueLink for link in context.obligation_issue_links)):
        raise PostDecisionContractError('post_v2_invalid_issue_registry')
    identifiers=tuple(issue.discrepancy_id for issue in primitives.discrepancies)
    for link in context.obligation_issue_links:
        _ids(link.discrepancy_ids,identifiers)
    expected=register_issue_context(context,primitives.discrepancies).obligation_issue_links
    if context.obligation_issue_links!=expected:
        raise PostDecisionContractError('post_v2_issue_registry_scope_mismatch')
    return {identifier for link in context.obligation_issue_links for identifier in link.discrepancy_ids}


def registered_context_from_dict(value):
    """Closed version-aware reader. Never reinterpret an old context as new."""
    try:
        if (type(value) is not dict or set(value)!={f.name for f in fields(RegisteredPostAcceptanceContext)}
                or value['issue_reference_contract_version']!=ISSUE_REFERENCE_VERSION):
            raise ValueError('closed registered context required')
        arrays={'claim_ids','obligation_ids','mapped_obligation_ids','memory_ids',
                'valid_provenance_ids','eligible_evidence_ids'}
        if (any(type(value[k]) is not list for k in arrays)
                or type(value['constraint_targets']) is not list
                or type(value['obligation_issue_links']) is not list):
            raise ValueError('typed registered arrays required')
        links=[]
        for row in value['obligation_issue_links']:
            if (type(row) is not dict or set(row)!={'obligation_id','discrepancy_ids'}
                    or type(row['discrepancy_ids']) is not list):
                raise ValueError('closed obligation issue edge required')
            links.append(ObligationIssueLink(row['obligation_id'],tuple(row['discrepancy_ids'])))
        return RegisteredPostAcceptanceContext(**{**value,**{k:tuple(value[k]) for k in arrays},
            'constraint_targets':tuple(RevisionTarget(**x) for x in value['constraint_targets']),
            'obligation_issue_links':tuple(links)})
    except (KeyError,TypeError,ValueError) as exc:
        raise PostDecisionContractError('post_v2_malformed_registered_context') from exc


@dataclass(frozen=True)
class CanonicalPostVerificationObservation(PostVerificationObservation):
    """A semantic result has no ERROR member; raw status is diagnostic only."""
    status: SemanticDecision
    primitives: PostPrimitives | None = None
    acceptance_context: PostAcceptanceContext | None = None
    revision_targets: tuple[RevisionTarget, ...] = ()
    raw_model_status: str | None = None
    derived_canonical_status: SemanticDecision | None = None
    status_mismatch: bool | None = None
    contract_version: str = VERSION


def contract():
    return {
        "version": VERSION, "primitive_version": PRIMITIVE_VERSION,
        "ownership": "MODEL_PRIMITIVES_CODE_DECISION",
        "semantic_decisions": [v.value for v in SemanticDecision],
        "execution_failure": "SEPARATE_NO_SEMANTIC_DECISION",
        "pass": "ALL_APPLICABLE_FROZEN_ACCEPTANCE_CONDITIONS_IFF",
        "revision": "NOT_PASS_AND_FEASIBLE_AND_CONCRETE_IDENTIFIED_TARGET",
        "cannot_accept": "NOT_PASS_AND_NOT_VALID_CORRECTIVE_REVISION",
        "unknown_materiality": "BLOCKING",
        "missing_materiality": "EXECUTION_FAILURE",
        "nonblocking": "EXPLICIT_GROUNDED_SEMANTIC_OBSERVATION_REQUIRED",
        "raw_model_status": "DIAGNOSTIC_NOT_AN_OPERAND",
        "budget": "ACTION_POLICY_ONLY_EXISTING_LIMITS",
        "scope": "IDENTICAL_FULL_GENERIC_COMMON_DOWNSTREAM",
    }


def _json(value):
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        return {f.name: _json(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, Mapping):
        return {str(k): _json(v) for k, v in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted(_json(x) for x in value)
    if isinstance(value, (tuple, list)):
        return [_json(x) for x in value]
    return value


def _digest(value):
    return hashlib.sha256(json.dumps(_json(value), sort_keys=True,
        separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def _ids(value, domain=None, *, required=False):
    if (type(value) is not tuple or (required and not value)
            or any(type(x) is not str or not x.strip() for x in value)
            or len(set(value)) != len(value)
            or (domain is not None and not set(value) <= set(domain))):
        raise PostDecisionContractError("invalid_post_v1_reference_or_cardinality")
    return value


def acceptance_context(question, plan, memory, answer, claims, source_policy,
                       *, completeness_applicable=True, pre_ready=True):
    """Resolve existing guard facts before reduction, never from model flags."""
    from .source_eligibility import (
        evidence_source_validity, provenance_validity, public_question_source_policy,
    )
    if (not isinstance(question, RuntimeQuestion)
            or not isinstance(answer, AnswerObservation) or not answer.text.strip()
            or type(claims) is not tuple or not claims
            or any(not isinstance(c, AtomicClaim) for c in claims)
            or type(source_policy) is not SourcePolicy
            or type(completeness_applicable) is not bool or type(pre_ready) is not bool):
        raise PostDecisionContractError("invalid_post_v1_input_context")
    if completeness_applicable and (not isinstance(plan, Plan)
            or plan.status is not PlanStatus.COMPLETE or not plan.obligations):
        raise PostDecisionContractError("invalid_post_v1_required_plan")
    if not completeness_applicable and plan is not None:
        raise PostDecisionContractError("atomic_post_v1_cannot_consume_plan")
    bundle = memory if isinstance(memory, EvidenceBundle) else memory.bundle
    if not isinstance(bundle, EvidenceBundle):
        raise PostDecisionContractError("invalid_post_v1_memory")
    claim_ids = _ids(tuple(c.claim_id for c in claims), required=True)
    obligations = _ids(tuple(o.obligation_id for o in plan.obligations)) if plan else ()
    memory_ids = _ids(tuple(e.evidence_id for e in bundle.items))
    registry = dict(zip(memory_ids, bundle.items))
    if any(not e.text or not e.source_ref for e in bundle.items):
        raise PostDecisionContractError("invalid_post_v1_evidence")
    proven = tuple(e.evidence_id for e in bundle.items
                   if provenance_validity(e, source_policy) is SourceValidity.VALID)
    if set(proven) != set(memory_ids):
        raise PostDecisionContractError("invalid_post_v1_provenance")
    policy, source_blocker = public_question_source_policy(question, source_policy)
    eligible = tuple(e.evidence_id for e in bundle.items
                     if not source_blocker and evidence_source_validity(e, policy) is SourceValidity.VALID)
    targets = []
    _ids(answer.citation_evidence_ids, memory_ids)
    if source_policy.require_citations and not answer.citation_evidence_ids:
        targets.append(RevisionTarget("answer", answer.answer_id, "missing_required_citation"))
    if not set(answer.citation_evidence_ids) <= set(eligible):
        targets.append(RevisionTarget("answer", answer.answer_id, "citation_source_constraint"))
    mapped = set()
    for claim in claims:
        _ids(claim.evidence_ids, memory_ids)
        _ids(claim.obligation_ids, obligations)
        mapped.update(claim.obligation_ids)
        if source_policy.require_citations and not claim.evidence_ids:
            targets.append(RevisionTarget("claim", claim.claim_id, "missing_required_citation"))
        if not set(claim.evidence_ids) <= set(eligible):
            targets.append(RevisionTarget("claim", claim.claim_id, "citation_source_constraint"))
    return PostAcceptanceContext(claim_ids, obligations, tuple(sorted(mapped)), memory_ids,
        proven, eligible, bool(pre_ready and not source_blocker and not targets), tuple(targets),
        completeness_applicable, _digest({"question": question, "plan": plan, "memory": bundle,
            "answer": answer, "claims": claims, "source_policy": source_policy,
            "completeness_applicable": completeness_applicable, "pre_ready": pre_ready}))


def _validate_primitives(p, c):
    if (type(p) is not PostPrimitives or type(c) not in {PostAcceptanceContext, RegisteredPostAcceptanceContext}
            or type(p.revision_possible) is not bool
            or not isinstance(p.answer_coverage, AnswerCoverage)
            or type(p.claim_observations) is not tuple or not p.claim_observations
            or type(p.discrepancies) is not tuple
            or type(c.constraints_satisfied) is not bool
            or type(c.completeness_applicable) is not bool):
        raise PostDecisionContractError("malformed_post_v1_required_primitives")
    validate_diagnosis_observations(p, c)


def validate_diagnosis_observations(p, c):
    """Shared observation guards; no final status or feasibility is constructed."""
    if (type(c) not in {PostAcceptanceContext, RegisteredPostAcceptanceContext}
            or not isinstance(p.answer_coverage, AnswerCoverage)
            or type(p.claim_observations) is not tuple or not p.claim_observations
            or type(p.discrepancies) is not tuple
            or type(c.constraints_satisfied) is not bool
            or type(c.completeness_applicable) is not bool):
        raise PostDecisionContractError("malformed_post_v1_required_primitives")
    _ids(c.claim_ids, required=True)
    for value, domain in ((c.obligation_ids, None), (c.memory_ids, None),
                          (c.mapped_obligation_ids, c.obligation_ids),
                          (c.valid_provenance_ids, c.memory_ids), (c.eligible_evidence_ids, c.valid_provenance_ids)):
        _ids(value, domain)
    if (type(c.constraint_targets) is not tuple
            or any(type(t) is not RevisionTarget or t.kind not in {"claim", "answer", "obligation", "discrepancy"}
                or type(t.target_id) is not str or not t.target_id.strip()
                or type(t.deficiency) is not str or not t.deficiency.strip() for t in c.constraint_targets)
            or type(c.input_binding) is not str or len(c.input_binding) != 64
            or any(x not in "0123456789abcdef" for x in c.input_binding)):
        raise PostDecisionContractError("invalid_post_v1_code_derived_context")
    observed = []
    expected_issues = set(p.unresolved_hard_failure_ids)
    issue_claims = {}
    for observation in p.claim_observations:
        if (not isinstance(observation, ClaimSupportObservation)
                or not isinstance(observation.support, ClaimSupport)):
            raise PostDecisionContractError("malformed_post_v1_claim_observation")
        observed.append(observation.claim_id)
        _ids(observation.evidence_ids, c.memory_ids,
             required=observation.support in {ClaimSupport.SUPPORTED, ClaimSupport.PARTIAL})
        if not set(observation.evidence_ids) <= set(c.valid_provenance_ids):
            raise PostDecisionContractError("invalid_post_v1_support_provenance")
        _ids(observation.discrepancy_ids)
        for identifier in observation.discrepancy_ids:
            expected_issues.add(identifier)
            issue_claims.setdefault(identifier, set()).add(observation.claim_id)
    _ids(tuple(observed), c.claim_ids, required=True)
    if set(observed) != set(c.claim_ids):
        raise PostDecisionContractError("post_v1_claim_dropped_or_missing")
    _ids(p.unresolved_hard_failure_ids)
    _ids(p.unaddressed_obligation_ids, c.obligation_ids)
    if not c.completeness_applicable and p.unaddressed_obligation_ids:
        raise PostDecisionContractError("atomic_post_v1_obligation_exposure")
    identifiers = []
    for issue in p.discrepancies:
        if type(issue) is not PostDiscrepancy or not isinstance(issue.materiality, Materiality):
            raise PostDecisionContractError("missing_post_v1_materiality")
        identifiers.append(issue.discrepancy_id)
        _ids(issue.claim_ids, c.claim_ids)
        _ids(issue.obligation_ids, c.obligation_ids)
        _ids(issue.evidence_ids, c.memory_ids)
        if not issue.claim_ids and not issue.obligation_ids:
            raise PostDecisionContractError("ungrounded_post_v1_issue_scope")
        if not issue_claims.get(issue.discrepancy_id, set()) <= set(issue.claim_ids):
            raise PostDecisionContractError("post_v1_issue_scope_mismatch")
        if type(issue.rationale) is not str or not issue.rationale.strip():
            raise PostDecisionContractError("missing_post_v1_issue_rationale")
        if issue.materiality is Materiality.NONBLOCKING and (
                not issue.evidence_ids or not set(issue.evidence_ids) <= set(c.valid_provenance_ids)
                or issue.discrepancy_id in p.unresolved_hard_failure_ids):
            raise PostDecisionContractError("invalid_post_v1_nonblocking_grounding")
    _ids(tuple(identifiers))
    if type(c) is RegisteredPostAcceptanceContext:
        expected_issues.update(_registered_issue_ids(p,c))
    if set(identifiers) != expected_issues:
        raise PostDecisionContractError("missing_or_unreferenced_post_v1_discrepancy")


def diagnosis_targets(p, c):
    """Derive targets from validated observations without inventing feasibility."""
    missing_mapping = tuple(x for x in c.obligation_ids if x not in c.mapped_obligation_ids)
    witness_source_failures = tuple(o for o in p.claim_observations
        if o.evidence_ids and not set(o.evidence_ids) <= set(c.eligible_evidence_ids))
    targets = list(c.constraint_targets)
    targets.extend(RevisionTarget("claim", o.claim_id, "support_" + o.support.value)
        for o in p.claim_observations if o.support is not ClaimSupport.SUPPORTED)
    targets.extend(RevisionTarget("obligation", x, "unaddressed_requirement")
        for x in dict.fromkeys((*p.unaddressed_obligation_ids, *missing_mapping)))
    targets.extend(RevisionTarget("discrepancy", d.discrepancy_id, d.materiality.value)
        for d in p.discrepancies if d.materiality is not Materiality.NONBLOCKING)
    targets.extend(RevisionTarget("claim", o.claim_id, "support_source_constraint") for o in witness_source_failures)
    return tuple(dict.fromkeys(targets))


def derive_post_decision(primitives, context, *, raw_model_status=None):
    _validate_primitives(primitives, context)
    if raw_model_status is not None and raw_model_status not in {"pass", "needs_revision", "error"}:
        raise PostDecisionContractError("invalid_legacy_post_status_diagnostic")
    p, c = primitives, context
    blocked = tuple(d for d in p.discrepancies if d.materiality is not Materiality.NONBLOCKING)
    missing_mapping = tuple(x for x in c.obligation_ids if x not in c.mapped_obligation_ids)
    witness_source_failures = tuple(o for o in p.claim_observations
        if o.evidence_ids and not set(o.evidence_ids) <= set(c.eligible_evidence_ids))
    complete = (not c.completeness_applicable or (p.answer_coverage is AnswerCoverage.ADDRESSED
        and not p.unaddressed_obligation_ids and not missing_mapping))
    passed = (all(o.support is ClaimSupport.SUPPORTED for o in p.claim_observations)
        and complete and not p.unresolved_hard_failure_ids and not blocked
        and c.constraints_satisfied and not witness_source_failures)
    targets = diagnosis_targets(p, c)
    status = (SemanticDecision.PASS if passed else SemanticDecision.NEEDS_REVISION
        if p.revision_possible and targets else SemanticDecision.CANNOT_ACCEPT)
    return CanonicalPostVerificationObservation(
        status=status, claim_observations=p.claim_observations,
        unresolved_hard_failure_ids=p.unresolved_hard_failure_ids,
        revision_possible=p.revision_possible, answer_coverage=p.answer_coverage,
        unaddressed_obligation_ids=p.unaddressed_obligation_ids, primitives=p,
        acceptance_context=c, revision_targets=targets, raw_model_status=raw_model_status,
        derived_canonical_status=status,
        status_mismatch=None if raw_model_status is None else raw_model_status != status.value,
        contract_version=REGISTERED_VERSION if type(c) is RegisteredPostAcceptanceContext else VERSION)


def validate_canonical_post(post, *, plan=None, claims=None, memory=None,
                            question=None, answer=None, source_policy=None):
    from .staged_post import StagedPostObservation, validate_staged_post
    if type(post) is StagedPostObservation:
        return validate_staged_post(post, question=question, plan=plan, claims=claims,
            memory=memory, answer=answer, source_policy=source_policy)
    from .answer_correctness import CorrectnessPostObservation, validate_correctness_post
    if type(post) is CorrectnessPostObservation:
        return validate_correctness_post(post, question=question, plan=plan, claims=claims,
            memory=memory, answer=answer, source_policy=source_policy)
    from .scoped_pairs import BatchedPostVerificationObservation, validate_batched_post
    if type(post) is BatchedPostVerificationObservation:
        return validate_batched_post(post, plan=plan, claims=claims, memory=memory)
    if (type(post) is not CanonicalPostVerificationObservation
            or post.contract_version not in {VERSION,REGISTERED_VERSION}):
        raise PostDecisionContractError("post_v1_reducer_bypass_or_wrong_contract")
    expected = derive_post_decision(post.primitives, post.acceptance_context,
                                   raw_model_status=post.raw_model_status)
    if post != expected:
        raise PostDecisionContractError("post_v1_canonical_result_tampered")
    if claims is not None and set(post.acceptance_context.claim_ids) != {x.claim_id for x in claims}:
        raise PostDecisionContractError("post_v1_context_claim_mismatch")
    if plan is not None and set(post.acceptance_context.obligation_ids) != {x.obligation_id for x in plan.obligations}:
        raise PostDecisionContractError("post_v1_context_plan_mismatch")
    if memory is not None and set(post.acceptance_context.memory_ids) != (
            {x.evidence_id for x in memory.items} if isinstance(memory, EvidenceBundle) else set(memory.ids())):
        raise PostDecisionContractError("post_v1_context_memory_mismatch")
    return post


def canonical_from_dict(value):
    """Explicit V1 receipt decoder; never guess a legacy semantic observation."""
    from .staged_post import VERSION as STAGED_VERSION, REGISTERED_VERSION as STAGED_REGISTERED, staged_from_dict
    if type(value) is dict and value.get("contract_version") in {STAGED_VERSION,STAGED_REGISTERED}:
        return staged_from_dict(value)
    from .answer_correctness import VERSION as CORRECTNESS_VERSION, correctness_from_dict
    if type(value) is dict and value.get("contract_version") == CORRECTNESS_VERSION:
        return correctness_from_dict(value)
    from .scoped_pairs import VERSION as PAIR_VERSION, canonical_batched_from_dict
    if type(value) is dict and value.get("contract_version") == PAIR_VERSION:
        return canonical_batched_from_dict(value)
    if type(value) is not dict or set(value) != {f.name for f in fields(CanonicalPostVerificationObservation)}:
        raise PostDecisionContractError("closed_post_v1_receipt_required")
    try:
        p = value["primitives"]
        if type(p) is not dict or set(p) != {f.name for f in fields(PostPrimitives)}:
            raise ValueError("closed primitive receipt required")
        raw = {"status": value["raw_model_status"] or "error",
            "claim_observations": p["claim_observations"], "answer_coverage": p["answer_coverage"],
            "revision_possible": p["revision_possible"], "unresolved_hard_failure_ids": p["unresolved_hard_failure_ids"],
            "unaddressed_obligation_ids": p["unaddressed_obligation_ids"], "discrepancy_observations": p["discrepancies"]}
        primitives = primitives_from_dict(raw)
        c = value["acceptance_context"]
        if type(c) is dict and 'issue_reference_contract_version' in c:
            context=registered_context_from_dict(c)
        else:
            if type(c) is not dict or set(c) != {f.name for f in fields(PostAcceptanceContext)}:
                raise ValueError("closed acceptance context required")
            names = {"claim_ids", "obligation_ids", "mapped_obligation_ids", "memory_ids", "valid_provenance_ids", "eligible_evidence_ids"}
            if any(type(c[k]) is not list for k in names) or type(c["constraint_targets"]) is not list:
                raise ValueError("typed context arrays required")
            context = PostAcceptanceContext(**{**c, **{k: tuple(c[k]) for k in names},
                "constraint_targets": tuple(RevisionTarget(**x) for x in c["constraint_targets"])})
        post = derive_post_decision(primitives, context, raw_model_status=value["raw_model_status"])
        if _json(post) != value:
            raise PostDecisionContractError("post_v1_receipt_tampered")
        return post
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, PostDecisionContractError):
            raise
        raise PostDecisionContractError("malformed_post_v1_receipt") from exc


def primitives_from_dict(raw, *, atomic_only=False):
    required = {"status", "claim_observations", "answer_coverage", "revision_possible",
                "unresolved_hard_failure_ids", "unaddressed_obligation_ids", "discrepancy_observations"}
    if atomic_only:
        required -= {"answer_coverage", "unaddressed_obligation_ids"}
    if type(raw) is not dict or set(raw) != required:
        raise PostDecisionContractError("missing_post_v1_required_primitive_field")
    try:
        arrays = {"claim_observations", "unresolved_hard_failure_ids", "discrepancy_observations"}
        if not atomic_only:
            arrays.add("unaddressed_obligation_ids")
        if any(type(raw[name]) is not list for name in arrays) or type(raw["revision_possible"]) is not bool:
            raise ValueError("typed primitive arrays and boolean required")
        for x in raw["claim_observations"]:
            if (type(x) is not dict or set(x) != {"claim_id", "support", "evidence_ids", "discrepancy_ids"}
                    or type(x["evidence_ids"]) is not list or type(x["discrepancy_ids"]) is not list):
                raise ValueError("closed typed claim observation required")
        for x in raw["discrepancy_observations"]:
            if (type(x) is not dict or set(x) != {"discrepancy_id", "materiality", "claim_ids", "obligation_ids", "evidence_ids", "rationale"}
                    or any(type(x[name]) is not list for name in ("claim_ids", "obligation_ids", "evidence_ids"))):
                raise ValueError("closed typed discrepancy observation required")
        observations = tuple(ClaimSupportObservation(x["claim_id"], ClaimSupport(x["support"]),
            tuple(x["evidence_ids"]), tuple(x["discrepancy_ids"])) for x in raw["claim_observations"])
        issues = tuple(PostDiscrepancy(x["discrepancy_id"], Materiality(x["materiality"]),
            tuple(x["claim_ids"]), tuple(x["obligation_ids"]), tuple(x["evidence_ids"]), x["rationale"])
            for x in raw["discrepancy_observations"])
        return PostPrimitives(observations, AnswerCoverage.UNKNOWN if atomic_only else AnswerCoverage(raw["answer_coverage"]),
            tuple(raw["unresolved_hard_failure_ids"]), () if atomic_only else tuple(raw["unaddressed_obligation_ids"]),
            raw["revision_possible"], issues)
    except (KeyError, TypeError, ValueError) as exc:
        raise PostDecisionContractError("malformed_post_v1_required_primitives") from exc
