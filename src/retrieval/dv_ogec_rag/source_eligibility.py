"""Common, public source eligibility for prospective paired PRE control.

Provenance and requested-authority eligibility are separate checks. An item
can remain in append-only memory without being eligible to witness support.
This module never takes an obligation plan, semantic outcome or corpus lookup.
"""
import re

from .contracts import (AuthorityBindingStatus, EvidenceBundle, SourcePolicy,
                        SourceValidity)


SOURCE_ELIGIBILITY_CONTRACT = "phase4.requested-source-support-eligibility.v1"


def contract():
    """Explicit authorization identity for the prospective semantic contract."""
    return {
        "version": SOURCE_ELIGIBILITY_CONTRACT,
        "public_policy": "exact_question_authority_intersect_task_source_allowlist",
        "provenance": "independent_hard_guard_preserved",
        "paired_pre_projection": "same_public_source_eligible_evidence_view",
        "full_support": "exact_selected_witnesses_plus_obligation_source_constraint",
        "generic_support": "no_gap_judgment_on_eligible_view_without_obligations",
        "unreferenced_wrong_source_memory": "retained_nonblocking",
        "unknown_or_out_of_view_reference": "FAIL_CLOSED",
        "empty_or_unresolved_source_view": "NOT_READY",
        "normalization": "none_exact_canonical_ids_only",
    }


def provenance_validity(item, policy):
    """Validate provenance independently of an item's requested source."""
    provenance = item.provenance
    if (provenance is None or not provenance.provider_id
            or type(provenance.retrieval_round) is not int
            or provenance.retrieval_round < 0
            or (policy.require_locator and not provenance.locator)):
        return SourceValidity.MISSING_PROVENANCE
    return SourceValidity.VALID


def evidence_source_validity(item, policy):
    """An eligible witness has valid provenance and an allowed source."""
    if type(policy) is not SourcePolicy:
        raise ValueError("typed public source policy required")
    provenance = provenance_validity(item, policy)
    if provenance is not SourceValidity.VALID:
        return provenance
    if (policy.allowed_source_refs is not None
            and item.source_ref not in policy.allowed_source_refs):
        return SourceValidity.WRONG_SOURCE
    return SourceValidity.VALID


def support_source_validity(policy, candidate_refs, registry):
    """Apply eligibility only to exact, current candidate support references.

    No reference is repaired or silently dropped. Unreferenced memory items
    cannot poison this relation. Empty support never satisfies a requirement.
    """
    if type(policy) is not SourcePolicy:
        raise ValueError("typed public source policy required")
    refs = tuple(candidate_refs)
    if (any(type(ref) is not str or not ref for ref in refs)
            or len(refs) != len(set(refs)) or any(ref not in registry for ref in refs)
            or any(registry[ref].evidence_id != ref for ref in refs)):
        raise ValueError("invalid request-scoped support reference")
    if not refs:
        return SourceValidity.UNKNOWN
    validities = tuple(evidence_source_validity(registry[ref], policy) for ref in refs)
    if SourceValidity.WRONG_SOURCE in validities:
        return SourceValidity.WRONG_SOURCE
    if SourceValidity.MISSING_PROVENANCE in validities:
        return SourceValidity.MISSING_PROVENANCE
    return SourceValidity.VALID


def public_question_source_policy(question, policy):
    """Resolve only an explicit, public Q authority with the existing aliases.

    Neither hidden plans nor obligation observations can enter this function.
    Unresolved explicit authority fails closed, rather than inventing authority.
    """
    from .functional import _KOA_AUTHORITY_ALIASES, bind_authority_phrase
    if type(policy) is not SourcePolicy:
        raise ValueError("typed public source policy required")
    from .scoped_retrieval import ACTIVE_VARIANT, public_scope
    if ACTIVE_VARIANT.get() is not None:
        scope = public_scope(question.question_text, policy.allowed_source_refs)
        allowed = None if scope.allowed_sources is None else frozenset(scope.allowed_sources)
        return (SourcePolicy(allowed, policy.require_locator, policy.require_citations),
                scope.status if allowed == frozenset() else None)
    match = re.search(
        r"\baccording\s+to\s+(.+?)(?:[,;?]|\s+(?:what|which|how|when|is|are|does|do)\b|$)",
        question.question_text, re.IGNORECASE)
    if match is None:
        return policy, None
    binding = bind_authority_phrase(match.group(1).strip(), _KOA_AUTHORITY_ALIASES)
    if binding.status is not AuthorityBindingStatus.RESOLVED:
        return policy, "UNRESOLVED_QUESTION_AUTHORITY"
    scope = frozenset({binding.source_id})
    if policy.allowed_source_refs is not None:
        scope &= policy.allowed_source_refs
    return SourcePolicy(scope, policy.require_locator, policy.require_citations), None


def eligible_pre_evidence(question, memory, policy):
    """Project a common support-eligible PRE view; retain original memory.

    Generic has no support-witness output field. Its no-gap observation is
    therefore assessed on this eligible view, so inaccessible wrong-source
    evidence cannot satisfy the judgment. FULL receives the same public view;
    its additional obligation constraints remain part of the intended contrast.
    """
    from .functional import EvidenceMemory
    public_policy, blocker = public_question_source_policy(question, policy)
    items = (() if blocker else tuple(item for item in memory.items
        if evidence_source_validity(item, public_policy) is SourceValidity.VALID))
    bundle = EvidenceBundle(items, memory.retrieval_round)
    return EvidenceMemory.from_bundle(bundle), public_policy, blocker
