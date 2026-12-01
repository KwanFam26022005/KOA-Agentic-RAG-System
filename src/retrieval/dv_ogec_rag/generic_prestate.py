"""O-blind semantic pre-control for the matched Phase-4 comparator.

This does not change the historical GenericSufficiencyJudge. No benchmark or
evaluator dependency belongs at this provider boundary.
"""
from dataclasses import dataclass
from typing import Tuple

from .contracts import GroundedDiscrepancy, SourcePolicy, SourceValidity
from .functional import derive_discrepancy_identity
from .llm import (LLMRole, LLMRoleError, _RoleAdapter, _as_string_list,
                  _prompt, _role_parse_error, _schema)
from .role_profiles import PlanProfile, VerificationProfile
from .runner_config import digest
from .source_eligibility import (SOURCE_ELIGIBILITY_CONTRACT,
    eligible_pre_evidence, public_question_source_policy, support_source_validity)


GENERIC_PRESTATE_VERSION = "phase4.generic-prestate.source-symmetric.v2"
GENERIC_PRESTATE_INSTRUCTION = (
    "Act as a generic pre-generation evidence sufficiency assessor. Given only the "
    "question, current evidence, public source policy and previous generic gaps, "
    "report concise material information still missing for answering the question "
    "from this evidence. Do not prepare a question-derived checklist or a plan. "
    "Return no gaps when the current evidence is sufficient. Incomplete or irrelevant "
    "evidence is a gap, not a conflict. A discrepancy requires materially incompatible "
    "propositions addressing the same question-relevant scope. Different populations, "
    "exceptions, interventions, qualifiers or times are not conflicts merely because "
    "wording differs. Ground every discrepancy to at least two distinct current "
    "evidence IDs. Source authority and provenance are enforced by code; a wrong "
    "source is not itself a semantic gap or conflict. Do not output status, readiness, "
    "confidence, obligation fields or discrepancy identifiers."
)
GENERIC_PRESTATE_SCHEMA = _schema({
    "gaps": {"type": "array", "items": _schema({"description": {"type": "string"}})},
    "discrepancies": {"type": "array", "items": _schema({
        "evidence_ids": {"type": "array", "items": {"type": "string"}, "minItems": 2}})},
})


@dataclass(frozen=True)
class GenericPreObservation:
    gaps: Tuple[str, ...]
    discrepancies: Tuple[GroundedDiscrepancy, ...] = ()

    def __post_init__(self):
        if (type(self.gaps) is not tuple or type(self.discrepancies) is not tuple
                or any(type(x) is not str or not x.strip() for x in self.gaps)
                or len(set(self.gaps)) != len(self.gaps)
                or any(type(x) is not GroundedDiscrepancy for x in self.discrepancies)):
            raise ValueError("invalid generic semantic observation")


@dataclass(frozen=True)
class GenericPreState:
    semantic: GenericPreObservation
    unresolved_discrepancy_ids: Tuple[str, ...]
    source_blockers: Tuple[Tuple[str, str], ...]
    question_hash: str
    evidence_hash: str
    source_policy_hash: str
    evidence_count: int

    @property
    def sufficient(self):
        return (self.evidence_count > 0 and not self.semantic.gaps
                and not self.unresolved_discrepancy_ids and not self.source_blockers)

    @property
    def missing_information(self):
        """Recovery targets, not a fabricated model-authored gap aggregate."""
        return (self.semantic.gaps
                + tuple("Resolve incompatible evidence: " + ", ".join(d.evidence_ids)
                        for d in self.semantic.discrepancies)
                + tuple("Find eligible evidence from the requested task sources"
                        for _ in self.source_blockers[:1])
                + (() if self.evidence_count else ("Find evidence answering the question",)))


def _policy_payload(policy):
    if type(policy) is not SourcePolicy:
        raise ValueError("typed public source policy required")
    return {"allowed_source_refs": (None if policy.allowed_source_refs is None
             else sorted(policy.allowed_source_refs)),
            "require_locator": policy.require_locator, "require_citations": policy.require_citations}


def generic_payload(question, memory, source_policy, previous=None):
    """Allowlist projection: arbitrary Q/E metadata never crosses this firewall.

    No Plan, authority-binding mapping, task annotations or debug context parameter
    is accepted. Evidence prose remains untrusted task data, not control fields.
    """
    if type(question.question_text) is not str or not question.question_text.strip():
        raise ValueError("question required")
    support_memory, public_policy, authority_blocker = eligible_pre_evidence(
        question, memory, source_policy)
    evidence = []
    for item in support_memory.items:
        provenance = item.provenance
        row = {"evidence_id": item.evidence_id, "text": item.text, "source_ref": item.source_ref,
               "locator": None if provenance is None else provenance.locator}
        if any(value is not None and type(value) is not str for value in row.values()):
            raise ValueError("closed evidence projection required")
        evidence.append(row)
    if previous is not None and type(previous) is not GenericPreState:
        raise ValueError("only previous generic state permitted")
    policy_payload = _policy_payload(public_policy)
    policy_payload["requested_authority_blocker"] = authority_blocker
    return {"question": question.question_text, "evidence": evidence,
            "public_source_policy": policy_payload,
            "previous_gaps": [] if previous is None else list(previous.semantic.gaps)}


def reduce_generic_prestate(question, memory, observation, source_policy):
    """The single generic readiness authority. Never infer medical meaning here."""
    if type(observation) is not GenericPreObservation:
        raise ValueError("typed generic semantic output required")
    payload = generic_payload(question, memory, source_policy)
    support_memory, public_policy, authority_blocker = eligible_pre_evidence(
        question, memory, source_policy)
    known = support_memory.ids()
    canonical = set()
    for discrepancy in observation.discrepancies:
        refs = discrepancy.evidence_ids
        if (len(refs) < 2 or len(refs) != len(set(refs))
                or any(type(x) is not str or not x for x in refs) or not set(refs) <= known):
            raise ValueError("invalid current-snapshot discrepancy references")
        canonical.add(tuple(sorted(refs)))
    semantic = GenericPreObservation(observation.gaps,
        tuple(GroundedDiscrepancy(refs) for refs in sorted(canonical)))
    namespace = "question-" + digest(question.question_text)
    ids = tuple(derive_discrepancy_identity(namespace, d.evidence_ids) for d in semantic.discrepancies)
    support_validity = support_source_validity(public_policy,
        tuple(sorted(known)), {item.evidence_id: item for item in support_memory.items})
    blockers = (() if support_validity is SourceValidity.VALID else
                (("SUPPORT_EVIDENCE", "NO_SOURCE_ELIGIBLE_SUPPORT"),))
    if authority_blocker:
        blockers += (("QUESTION_AUTHORITY", authority_blocker),)
    return GenericPreState(semantic, ids, blockers, digest(question.question_text),
        digest(payload["evidence"]), digest(payload["public_source_policy"]), len(support_memory.items))


def validate_generic_state(state, question, memory, policy):
    if (type(state) is not GenericPreState
            or state != reduce_generic_prestate(question, memory, state.semantic, policy)):
        raise ValueError("stale or inconsistent generic state")


class MatchedGenericPreVerifier(_RoleAdapter):
    role = LLMRole.PRE_VERIFIER

    def __init__(self, backend):
        super().__init__(backend, plan_profile=PlanProfile.FORBIDDEN)

    def judge(self, question, memory, source_policy=SourcePolicy(), previous=None):
        payload = generic_payload(question, memory, source_policy, previous)
        try:
            raw = self._complete(payload, _prompt(GENERIC_PRESTATE_INSTRUCTION, payload),
                GENERIC_PRESTATE_SCHEMA, operation="matched_generic_prestate")
            if set(raw) != {"gaps", "discrepancies"}:
                raise ValueError("closed generic semantic fields required")
            if type(raw["gaps"]) is not list or type(raw["discrepancies"]) is not list:
                raise ValueError("generic arrays required")
            gaps = []
            for gap in raw["gaps"]:
                if type(gap) is not dict or set(gap) != {"description"}:
                    raise ValueError("closed generic gap required")
                gaps.append(gap["description"])
            discrepancies = []
            for item in raw["discrepancies"]:
                if type(item) is not dict or set(item) != {"evidence_ids"}:
                    raise ValueError("closed grounded generic discrepancy required")
                discrepancies.append(GroundedDiscrepancy(_as_string_list(
                    item["evidence_ids"], "malformed_discrepancy_evidence_ids")))
            state = reduce_generic_prestate(question, memory,
                GenericPreObservation(tuple(gaps), tuple(discrepancies)), source_policy)
            self.backend.record_role_outcome(self.role, typed_object_constructed="PASS",
                                            role_validation_valid="PASS")
            return state
        except LLMRoleError:
            raise
        except Exception as exc:
            raise _role_parse_error(self.backend, self.role, exc) from None


class MatchedGenericQueryBuilder:
    """Preserve every gap/recovery target; optional Q anchor shares A's policy."""
    version = "phase4.generic-gap-budget.v1"

    def build(self, question, target):
        from .role_profiles import GenericGap
        if type(target) is not GenericGap or not question.question_text.strip():
            raise ValueError("typed generic recovery target required")
        return "Missing information: " + "; ".join(target.missing_information) + "\nQuestion: " + question.question_text

    def compile(self, target, budget, *, original_question, source_scope=None):
        from .query_budget import RetrievalQueryBudget
        from .role_profiles import GenericGap
        from .retrieval_errors import QueryConstructionError
        if type(target) is not GenericGap or type(budget) is not RetrievalQueryBudget:
            raise ValueError("typed generic target and frozen encoder budget required")
        mandatory = "; ".join(target.missing_information)
        query = "Missing information: " + mandatory + ("\nQuestion: " + original_question if original_question else "")
        omitted = []
        if budget.count(query) > budget.token_limit:
            query = "Missing information: " + mandatory
            omitted.append("original_question_anchor")
        if budget.count(query) > budget.token_limit:
            query = mandatory
            omitted.append("labels_and_scaffolding")
        count = budget.count(query)
        observation = {"query_kind": "CORRECTIVE", "compiler_version": self.version,
            "generic_recovery_targets": list(target.missing_information), "compiled_query": query,
            "token_count": count, "token_limit": budget.token_limit,
            "omitted_optional_components": omitted,
            "source_scope": None if source_scope is None else list(source_scope),
            "status": "COMPILED" if count <= budget.token_limit else "FAILED_QUERY_CONSTRUCTION"}
        if count > budget.token_limit:
            raise QueryConstructionError(observation)
        return observation


def generic_prompt_identity():
    template = {"instructions": [GENERIC_PRESTATE_INSTRUCTION],
        "wrapper": _prompt("<INSTRUCTION>", {}), "plan_profile": PlanProfile.FORBIDDEN.value,
        "verification_profile": VerificationProfile.OBLIGATION_AWARE.value,
        "source_eligibility_contract": SOURCE_ELIGIBILITY_CONTRACT}
    return {"role": MatchedGenericPreVerifier.__name__, "prompt_version": GENERIC_PRESTATE_VERSION,
            "prompt_content_hash": digest(template), "output_schema_hash": digest(GENERIC_PRESTATE_SCHEMA)}
