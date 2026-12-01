"""Offline functional roles for the DV-OGEC-RAG skeleton.

The classes in this module are deliberately small and deterministic.  They
provide the typed observation-producing boundary around the F1 controller;
they do not implement retrieval ranking, language-model inference, NLP, or a
provider SDK.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, FrozenSet, Iterable, Mapping, Optional, Sequence, Tuple

from .contracts import (
    AuthorityBinding,
    AuthorityBindingStatus,
    ActionExecutor,
    ActionKind,
    AnswerCoverage,
    AnswerObservation,
    AtomicClaim,
    BudgetState,
    ClaimSupport,
    ClaimSupportObservation,
    ControllerDecision,
    ControllerState,
    DecisionPolicy,
    EvidenceBundle,
    EvidenceMemoryView,
    EvidenceCoverage,
    EvidenceItem,
    Generator,
    GroundedDiscrepancy,
    ClaimDecomposer,
    MultipleChoiceTask,
    ObligationPlanner,
    Plan,
    PlanStatus,
    PostVerifier,
    PostVerificationObservation,
    PostVerificationStatus,
    PreVerifier,
    PredictedObligation,
    PreVerificationObservation,
    Provenance,
    ProviderError,
    RetrievalResult,
    RetrievalBudget,
    Retriever,
    RunManifest,
    RuntimeQuestion,
    RuntimePhase,
    SourcePolicy,
    SourceValidity,
    VerificationObservation,
    VerificationStatus,
    derive_preverification_status,
)
from .control import Controller, DeterministicActionExecutor, DeterministicRulesPolicy


class SyntheticGeneratorMode(str, Enum):
    """Intentional output fixtures used by offline validation."""

    COMPLETE = "complete"
    OMIT_LAST = "omit_last"
    UNSUPPORTED = "unsupported"


def _t16_decompose(decomposer, plan, answer, memory):
    """TASK 16 C2: give the decomposer EvidenceMemory when the profile enables it."""
    from .t16 import profile as _t16
    if _t16.enabled("C2"):
        import inspect
        try:
            accepts = "memory" in inspect.signature(decomposer.decompose).parameters
        except (TypeError, ValueError):
            accepts = False
        if accepts:
            return decomposer.decompose(plan, answer, memory=memory)
    return decomposer.decompose(plan, answer)


@dataclass(frozen=True)
class EvidenceMemoryUpdate:
    """Result of an append-only EvidenceMemory merge."""

    memory: "EvidenceMemory"
    added_ids: Tuple[str, ...] = ()
    duplicate_ids: Tuple[str, ...] = ()
    conflict_ids: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "added_ids", tuple(self.added_ids))
        object.__setattr__(self, "duplicate_ids", tuple(self.duplicate_ids))
        object.__setattr__(self, "conflict_ids", tuple(self.conflict_ids))


def _canonical(value: Any) -> Any:
    """Make JSON-like metadata deterministic enough for fixture fingerprints."""

    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(key): _canonical(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (tuple, list, set, frozenset)):
        values = [_canonical(item) for item in value]
        if isinstance(value, (set, frozenset)):
            return sorted(values, key=repr)
        return values
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return repr(value)


def _evidence_fingerprint(item: EvidenceItem) -> str:
    provenance = item.provenance
    payload = {
        "text": item.text,
        "source_ref": item.source_ref,
        "provenance": None
        if provenance is None
        else {
            "provider_id": provenance.provider_id,
            "locator": provenance.locator,
        },
        "metadata": item.metadata,
    }
    encoded = repr(_canonical(payload)).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _stable_generated_evidence_id(item: EvidenceItem) -> str:
    return f"evidence-{_evidence_fingerprint(item)[:16]}"


def _with_evidence_id(item: EvidenceItem, evidence_id: str) -> EvidenceItem:
    return item if item.evidence_id == evidence_id else replace(item, evidence_id=evidence_id)


@dataclass(frozen=True)
class EvidenceMemory:
    """Immutable, append-only logical evidence memory.

    ``add`` returns an update containing a new memory.  Existing items are
    never replaced.  Identical content is deduplicated by a stable content
    fingerprint; an ID collision with different content is retained under a
    deterministic suffixed ID and reported in ``conflict_ids``.
    """

    bundle: EvidenceBundle = field(default_factory=EvidenceBundle)

    def __post_init__(self) -> None:
        if not isinstance(self.bundle, EvidenceBundle):
            raise TypeError("EvidenceMemory.bundle must be an EvidenceBundle")

    @property
    def items(self) -> Tuple[EvidenceItem, ...]:
        return self.bundle.items

    @property
    def retrieval_round(self) -> int:
        return self.bundle.retrieval_round

    def ids(self) -> FrozenSet[str]:
        return self.bundle.ids()

    @classmethod
    def from_bundle(cls, bundle: EvidenceBundle) -> "EvidenceMemory":
        return cls(bundle)

    def evidence_for_obligation(self, obligation_id: str) -> Tuple[EvidenceItem, ...]:
        return tuple(
            item
            for item in self.items
            if _support_level(item, obligation_id) is not EvidenceCoverage.MISSING
        )

    def add(
        self,
        items: Iterable[EvidenceItem] | EvidenceItem | EvidenceBundle,
        retrieval_round: Optional[int] = None,
    ) -> EvidenceMemoryUpdate:
        if isinstance(items, EvidenceBundle):
            if retrieval_round is None:
                retrieval_round = items.retrieval_round
            incoming_items: Iterable[EvidenceItem] = items.items
        elif isinstance(items, EvidenceItem):
            incoming_items = (items,)
        else:
            incoming_items = items
        current_items = list(self.items)
        existing_by_id = {item.evidence_id: item for item in current_items}
        existing_by_fingerprint = {
            _evidence_fingerprint(item): item.evidence_id for item in current_items
        }
        added_ids = []
        duplicate_ids = []
        conflict_ids = []

        for incoming in incoming_items:
            if not isinstance(incoming, EvidenceItem):
                raise TypeError("EvidenceMemory accepts EvidenceItem values only")
            if not incoming.text or not incoming.source_ref:
                raise ValueError("evidence text and source_ref are required")

            fingerprint = _evidence_fingerprint(incoming)
            requested_id = incoming.evidence_id or _stable_generated_evidence_id(incoming)
            duplicate_id = existing_by_fingerprint.get(fingerprint)
            if duplicate_id is not None:
                duplicate_ids.append(requested_id)
                continue

            stored = _with_evidence_id(incoming, requested_id)
            if requested_id in existing_by_id:
                conflict_ids.append(requested_id)
                stored = _with_evidence_id(
                    stored,
                    f"{requested_id}~{fingerprint[:12]}",
                )
                while stored.evidence_id in existing_by_id:
                    stored = _with_evidence_id(
                        stored,
                        f"{stored.evidence_id}~{fingerprint[:8]}",
                    )

            current_items.append(stored)
            existing_by_id[stored.evidence_id] = stored
            existing_by_fingerprint[fingerprint] = stored.evidence_id
            added_ids.append(stored.evidence_id)

        if retrieval_round is None:
            item_rounds = tuple(
                item.provenance.retrieval_round
                for item in current_items
                if item.provenance is not None
            )
            incoming_round = max((self.retrieval_round,) + item_rounds)
        else:
            incoming_round = retrieval_round
        if type(incoming_round) is not int or incoming_round < 0:
            raise ValueError("retrieval_round must be a non-negative integer")
        next_round = max(self.retrieval_round, incoming_round)
        next_memory = EvidenceMemory(
            EvidenceBundle(items=tuple(current_items), retrieval_round=next_round)
        )
        return EvidenceMemoryUpdate(
            memory=next_memory,
            added_ids=tuple(added_ids),
            duplicate_ids=tuple(duplicate_ids),
            conflict_ids=tuple(conflict_ids),
        )

    def append(
        self,
        items: Iterable[EvidenceItem] | EvidenceItem | EvidenceBundle,
        retrieval_round: Optional[int] = None,
    ) -> EvidenceMemoryUpdate:
        """Alias emphasizing the append-only semantics."""

        return self.add(items, retrieval_round=retrieval_round)

    def with_items(
        self,
        items: Iterable[EvidenceItem] | EvidenceItem | EvidenceBundle,
        retrieval_round: Optional[int] = None,
    ) -> "EvidenceMemory":
        return self.add(items, retrieval_round=retrieval_round).memory

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": [_evidence_to_dict(item) for item in self.items],
            "retrieval_round": self.retrieval_round,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "EvidenceMemory":
        raw_items = value.get("items")
        if raw_items is None and isinstance(value.get("bundle"), Mapping):
            bundle = value["bundle"]
            raw_items = bundle.get("items", ())
            retrieval_round = bundle.get("retrieval_round", 0)
        else:
            retrieval_round = value.get("retrieval_round", 0)
        items = tuple(_evidence_from_dict(item) for item in (raw_items or ()))
        return cls(EvidenceBundle(items=items, retrieval_round=int(retrieval_round)))


def _as_memory(memory: EvidenceMemoryView | EvidenceBundle) -> EvidenceMemoryView:
    """Accept the canonical memory view and the legacy F1 bundle at the edge."""

    if isinstance(memory, EvidenceBundle):
        return EvidenceMemory.from_bundle(memory)
    return memory


def _evidence_to_dict(item: EvidenceItem) -> dict[str, Any]:
    provenance = item.provenance
    return {
        "evidence_id": item.evidence_id,
        "text": item.text,
        "source_ref": item.source_ref,
        "provenance": None
        if provenance is None
        else {
            "provider_id": provenance.provider_id,
            "locator": provenance.locator,
            "retrieval_round": provenance.retrieval_round,
        },
        "metadata": _canonical(item.metadata),
    }


def _evidence_from_dict(value: Mapping[str, Any]) -> EvidenceItem:
    raw_provenance = value.get("provenance")
    provenance = (
        None
        if raw_provenance is None
        else Provenance(
            provider_id=str(raw_provenance["provider_id"]),
            locator=str(raw_provenance["locator"]),
            retrieval_round=int(raw_provenance["retrieval_round"]),
        )
    )
    return EvidenceItem(
        evidence_id=str(value.get("evidence_id", "")),
        text=str(value["text"]),
        source_ref=str(value["source_ref"]),
        provenance=provenance,
        metadata=dict(value.get("metadata", {})),
    )


def _coerce_coverage(value: Any) -> EvidenceCoverage:
    if isinstance(value, EvidenceCoverage):
        return value
    normalized = str(value).strip().lower()
    aliases = {
        "covered": EvidenceCoverage.COVERED,
        "partial": EvidenceCoverage.PARTIAL,
        "missing": EvidenceCoverage.MISSING,
    }
    return aliases.get(normalized, EvidenceCoverage.MISSING)


def _metadata_ids(value: Any) -> Tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    if isinstance(value, Iterable) and not isinstance(value, Mapping):
        return tuple(str(item) for item in value)
    return ()


def _support_level(item: EvidenceItem, obligation_id: str) -> EvidenceCoverage:
    metadata = item.metadata
    raw_supports = metadata.get("supports_obligations", metadata.get("supports"))
    raw: Any = None
    if isinstance(raw_supports, Mapping):
        raw = raw_supports.get(obligation_id)
    elif obligation_id in _metadata_ids(raw_supports):
        raw = EvidenceCoverage.COVERED

    if raw is None and obligation_id in _metadata_ids(metadata.get("partial_obligations")):
        raw = EvidenceCoverage.PARTIAL
    if raw is None and obligation_id in _metadata_ids(metadata.get("covered_obligations")):
        raw = EvidenceCoverage.COVERED
    if raw is None and obligation_id in _metadata_ids(metadata.get("obligation_ids")):
        raw = EvidenceCoverage.COVERED
    return _coerce_coverage(raw) if raw is not None else EvidenceCoverage.MISSING


def _source_validity(item: EvidenceItem, source_policy: SourcePolicy) -> SourceValidity:
    from .source_eligibility import evidence_source_validity
    return evidence_source_validity(item, source_policy)


def _aggregate_source_validity(
    items: Sequence[EvidenceItem], source_policy: SourcePolicy
) -> SourceValidity:
    if not items:
        return SourceValidity.UNKNOWN
    validities = tuple(_source_validity(item, source_policy) for item in items)
    if SourceValidity.WRONG_SOURCE in validities:
        return SourceValidity.WRONG_SOURCE
    if SourceValidity.MISSING_PROVENANCE in validities:
        return SourceValidity.MISSING_PROVENANCE
    if all(validity is SourceValidity.VALID for validity in validities):
        return SourceValidity.VALID
    return SourceValidity.UNKNOWN


# Exact aliases for the five source IDs in the frozen KOA index. A phrase is
# never matched by general prestige, fuzzy similarity, or a model verdict.
_KOA_AUTHORITY_ALIASES = {
    "acsqhc_koa_2024": ("acsqhc", "acsqhc 2024", "australian commission on safety and quality in health care"),
    "byt_cxuongkhop_2014": ("byt", "byt 2014", "bo y te", "bộ y tế", "bộ y tế 2014"),
    "eular_koa_2023": ("eular", "eular 2023", "2023 eular"),
    "nice_ng226_2022": ("nice", "nice ng226", "nice ng226 2022", "nice 2022", "nice guideline"),
    "va_dod_oa_2026": ("va dod", "va/dod", "va-dod", "va dod 2026", "va/dod 2026"),
}


def _authority_words(value: str) -> str:
    return " ".join(re.findall(r"\w+", value.casefold(), flags=re.UNICODE))


def authority_phrase_is_question_grounded(question: str, phrase: str) -> bool:
    """Require the provider's requested-authority phrase in question text."""
    needle = _authority_words(phrase)
    return bool(needle) and f" {needle} " in f" {_authority_words(question)} "


def bind_authority_phrase(
    phrase: Optional[str], source_ids: Iterable[str], *,
    aliases: Optional[Mapping[str, Sequence[str]]] = None,
) -> AuthorityBinding:
    """Resolve only exact frozen IDs/aliases; unresolved is never permissive."""
    if phrase is None:
        return AuthorityBinding(None, AuthorityBindingStatus.NONE_REQUIRED)
    registry = frozenset(source_ids)
    if aliases is None:
        from .scoped_retrieval import ACTIVE_VARIANT, resolve_authority
        if ACTIVE_VARIANT.get() is not None:
            binding = resolve_authority(phrase)
            if binding.source_id is not None and binding.source_id not in registry:
                return AuthorityBinding(phrase, AuthorityBindingStatus.UNRESOLVED)
            return binding
    alias_registry = _KOA_AUTHORITY_ALIASES if aliases is None else aliases
    normalized = _authority_words(phrase)
    matches = tuple(sorted(source_id for source_id in registry if normalized in {
        _authority_words(source_id),
        *(_authority_words(alias) for alias in alias_registry.get(source_id, ())),
    }))
    if len(matches) == 1:
        return AuthorityBinding(phrase, AuthorityBindingStatus.RESOLVED, matches[0])
    if matches:
        return AuthorityBinding(phrase, AuthorityBindingStatus.AMBIGUOUS)
    if aliases is None or aliases is _KOA_AUTHORITY_ALIASES:
        from .t16 import profile as _t16
        if _t16.enabled("C7"):
            from .t16.authority_resolution import resolve_canonical_authority
            return resolve_canonical_authority(phrase, registry)
    return AuthorityBinding(phrase, AuthorityBindingStatus.UNRESOLVED)


def bind_plan_authorities(plan: Plan, source_ids: Iterable[str]) -> Mapping[str, AuthorityBinding]:
    """Bind once after question-only planning against the frozen source registry."""
    registry = tuple(source_ids)
    return {obligation.obligation_id: bind_authority_phrase(obligation.source_constraint, registry)
            for obligation in plan.obligations}


def derive_discrepancy_identity(obligation_id: str, evidence_ids: Sequence[str]) -> str:
    """Stable identity for one validated semantic relation, not a text judgment."""
    canonical = tuple(sorted(evidence_ids))
    if (type(obligation_id) is not str or not obligation_id
            or len(canonical) < 2 or len(canonical) != len(set(canonical))
            or any(type(reference) is not str or not reference for reference in canonical)):
        raise ValueError("invalid grounded discrepancy identity input")
    encoded = repr((obligation_id, canonical)).encode("utf-8")
    return "disc-" + hashlib.sha256(encoded).hexdigest()


def reduce_obligation_state(
    plan: Plan,
    memory: EvidenceMemoryView,
    observations: Sequence[VerificationObservation],
    source_policy: SourcePolicy,
    authority_bindings: Mapping[str, AuthorityBinding],
) -> PreVerificationObservation:
    """One active V2 authority for aggregates, source eligibility and READY.

    Call only after structural/reference validation. Coverage and witness choice
    remain semantic model outputs; source/provenance and logical consequences do not.
    """
    by_id = {observation.obligation_id: observation for observation in observations}
    evidence = {item.evidence_id: item for item in memory.items}
    ordered = []
    uncovered = []
    unresolved = []
    seen_discrepancies = set()
    for obligation in plan.obligations:
        row = by_id[obligation.obligation_id]
        binding = authority_bindings.get(obligation.obligation_id)
        if binding is None:
            binding = bind_authority_phrase(obligation.source_constraint, ())
        from .source_eligibility import support_source_validity
        support_policy = source_policy
        if binding.status is AuthorityBindingStatus.RESOLVED:
            scope = frozenset({binding.source_id})
            if source_policy.allowed_source_refs is not None:
                scope &= source_policy.allowed_source_refs
            support_policy = SourcePolicy(scope, source_policy.require_locator,
                                          source_policy.require_citations)
        validity = support_source_validity(support_policy, row.evidence_ids, evidence)
        if binding.status in {AuthorityBindingStatus.UNRESOLVED, AuthorityBindingStatus.AMBIGUOUS}:
            validity = SourceValidity.UNKNOWN
        canonical_discrepancies = tuple(GroundedDiscrepancy(references)
            for references in sorted({tuple(sorted(item.evidence_ids))
                                      for item in row.discrepancies}))
        discrepancy_ids = tuple(derive_discrepancy_identity(
            obligation.obligation_id, item.evidence_ids) for item in canonical_discrepancies)
        ordered.append(replace(row, source_validity=validity,
                               discrepancies=canonical_discrepancies,
                               discrepancy_ids=discrepancy_ids))
        if row.coverage is not EvidenceCoverage.COVERED:
            uncovered.append(obligation.obligation_id)
        for discrepancy_id in discrepancy_ids:
            if discrepancy_id not in seen_discrepancies:
                seen_discrepancies.add(discrepancy_id)
                unresolved.append(discrepancy_id)
    expected = tuple(obligation.obligation_id for obligation in plan.obligations)
    status = derive_preverification_status(expected, ordered, uncovered, unresolved)
    return PreVerificationObservation(status, tuple(ordered), tuple(uncovered), tuple(unresolved))


class _MalformedRoleOutput(ValueError):
    """Safe, typed marker for a structurally invalid role response."""

    def __init__(
        self,
        code: str,
        *,
        path: Optional[str] = None,
        expected_relation: Optional[str] = None,
        observed: Optional[Mapping[str, object]] = None,
        typed_object_constructed: bool = False,
    ) -> None:
        super().__init__(code)
        self.code = code
        # These values are structural diagnostics only. Callers must not put
        # provider text, evidence text, prompts, or raw identifiers here.
        self.validation_path = path
        self.expected_relation = expected_relation
        self.observed = dict(observed or {})
        self.typed_object_constructed = typed_object_constructed


def _safe_identifier_summary(value: object) -> Mapping[str, object]:
    """Describe an identifier without persisting its raw value."""

    if type(value) is not str:
        return {"value_type": type(value).__name__}
    return {
        "value_type": "str",
        "value_length": len(value),
        "value_sha256": hashlib.sha256(value.encode("utf-8")).hexdigest(),
    }


def _require_nonempty_text(value: object, code: str) -> None:
    if type(value) is not str or not value:
        raise _MalformedRoleOutput(code)


def _require_unique_ids(values: object, code: str) -> Tuple[str, ...]:
    if not isinstance(values, tuple):
        raise _MalformedRoleOutput(code)
    if any(type(value) is not str or not value for value in values):
        raise _MalformedRoleOutput(code)
    if len(values) != len(set(values)):
        raise _MalformedRoleOutput(code)
    return values


def _require_evidence_references(
    references: object,
    memory: EvidenceMemoryView,
    *,
    required: bool,
    code: str,
) -> Tuple[str, ...]:
    normalized = _require_unique_ids(references, code)
    if required and not normalized:
        raise _MalformedRoleOutput(code)
    if any(reference not in memory.ids() for reference in normalized):
        raise _MalformedRoleOutput(code)
    return normalized


def _validate_plan_output(plan: object, question: RuntimeQuestion) -> Plan:
    if not isinstance(plan, Plan):
        raise _MalformedRoleOutput("malformed_plan")
    _require_nonempty_text(plan.plan_id, "malformed_plan")
    if plan.run_id != question.run_id or not isinstance(plan.status, PlanStatus):
        raise _MalformedRoleOutput("malformed_plan")
    if not isinstance(plan.obligations, tuple) or not isinstance(
        plan.constraints, Mapping
    ):
        raise _MalformedRoleOutput("malformed_plan")
    obligation_ids = []
    for obligation in plan.obligations:
        if not isinstance(obligation, PredictedObligation):
            raise _MalformedRoleOutput("malformed_plan")
        _require_nonempty_text(obligation.obligation_id, "malformed_obligation")
        _require_nonempty_text(obligation.description, "malformed_obligation")
        if not isinstance(obligation.metadata, Mapping):
            raise _MalformedRoleOutput("malformed_obligation")
        obligation_ids.append(obligation.obligation_id)
    if len(obligation_ids) != len(set(obligation_ids)):
        raise _MalformedRoleOutput("duplicate_obligation_id")
    if plan.status is PlanStatus.COMPLETE and not plan.obligations:
        raise _MalformedRoleOutput("complete_plan_without_obligations")
    if plan.status is PlanStatus.EMPTY and plan.obligations:
        raise _MalformedRoleOutput("empty_plan_with_obligations")
    if plan.status is PlanStatus.UNAVAILABLE and plan.obligations:
        raise _MalformedRoleOutput("unavailable_plan_with_obligations")
    return plan


def _validate_retrieval_output(
    result: object,
    memory: EvidenceMemoryView,
) -> RetrievalResult:
    if not isinstance(result, RetrievalResult):
        raise _MalformedRoleOutput("malformed_retrieval_result")
    if type(result.retrieval_round) is not int or result.retrieval_round < 0:
        raise _MalformedRoleOutput("malformed_retrieval_round")
    if result.error is not None and not isinstance(result.error, ProviderError):
        raise _MalformedRoleOutput("malformed_retrieval_error")
    if not isinstance(result.items, tuple):
        raise _MalformedRoleOutput("malformed_evidence_items")
    seen = set()
    for item in result.items:
        if not isinstance(item, EvidenceItem):
            raise _MalformedRoleOutput("malformed_evidence_item")
        _require_nonempty_text(item.evidence_id, "malformed_evidence_id")
        _require_nonempty_text(item.text, "malformed_evidence_item")
        _require_nonempty_text(item.source_ref, "malformed_evidence_item")
        if not isinstance(item.metadata, Mapping):
            raise _MalformedRoleOutput("malformed_evidence_item")
        if item.evidence_id in seen:
            raise _MalformedRoleOutput("duplicate_evidence_id")
        seen.add(item.evidence_id)
        if item.provenance is not None:
            if not isinstance(item.provenance, Provenance):
                raise _MalformedRoleOutput("malformed_provenance")
            if type(item.provenance.retrieval_round) is not int:
                raise _MalformedRoleOutput("malformed_provenance")
            if type(item.provenance.provider_id) is not str or type(
                item.provenance.locator
            ) is not str:
                raise _MalformedRoleOutput("malformed_provenance")
    del memory
    return result


def _validate_pre_output(
    pre: object,
    plan: Plan,
    memory: EvidenceMemoryView,
    *,
    semantic_only: bool = False,
    source_policy: Optional[SourcePolicy] = None,
    authority_bindings: Optional[Mapping[str, AuthorityBinding]] = None,
) -> PreVerificationObservation:
    if not isinstance(pre, PreVerificationObservation):
        raise _MalformedRoleOutput("malformed_pre_verification")
    if not isinstance(pre.status, VerificationStatus) or not isinstance(
        pre.observations, tuple
    ):
        raise _MalformedRoleOutput("malformed_pre_verification")
    if pre.status is VerificationStatus.ERROR:
        raise _MalformedRoleOutput("malformed_pre_verification")
    expected = frozenset(obligation.obligation_id for obligation in plan.obligations)
    observed_ids = []
    for observation_index, observation in enumerate(pre.observations):
        if not isinstance(observation, VerificationObservation):
            raise _MalformedRoleOutput(
                "malformed_verification_observation",
                path=f"observations[{observation_index}]",
                expected_relation="typed_verification_observation",
                observed={"value_type": type(observation).__name__},
                typed_object_constructed=True,
            )
        if type(observation.obligation_id) is not str:
            raise _MalformedRoleOutput(
                "malformed_verification_observation",
                path=f"observations[{observation_index}].obligation_id",
                expected_relation="nonempty_string_obligation_id",
                observed=_safe_identifier_summary(observation.obligation_id),
                typed_object_constructed=True,
            )
        if observation.obligation_id not in expected:
            raise _MalformedRoleOutput(
                "preverifier_unknown_obligation_id",
                path=f"observations[{observation_index}].obligation_id",
                expected_relation="member_of_request_obligation_ids",
                observed={
                    **_safe_identifier_summary(observation.obligation_id),
                    "expected_obligation_count": len(expected),
                    "observation_count": len(pre.observations),
                },
                typed_object_constructed=True,
            )
        if observation.obligation_id in observed_ids:
            raise _MalformedRoleOutput(
                "preverifier_duplicate_obligation_id",
                path=f"observations[{observation_index}].obligation_id",
                expected_relation="unique_request_obligation_id",
                observed={
                    **_safe_identifier_summary(observation.obligation_id),
                    "first_observation_index": observed_ids.index(
                        observation.obligation_id
                    ),
                    "duplicate_observation_index": observation_index,
                    "observation_count": len(pre.observations),
                },
                typed_object_constructed=True,
            )
        if not isinstance(observation.coverage, EvidenceCoverage) or not isinstance(
            observation.source_validity, SourceValidity
        ):
            raise _MalformedRoleOutput(
                "malformed_verification_observation",
                path=f"observations[{observation_index}]",
                expected_relation="coverage_and_source_validity_enums",
                observed={
                    "coverage_type": type(observation.coverage).__name__,
                    "source_validity_type": type(
                        observation.source_validity
                    ).__name__,
                },
                typed_object_constructed=True,
            )
        required = observation.coverage in {
            EvidenceCoverage.COVERED,
            EvidenceCoverage.PARTIAL,
        }
        references = _require_unique_ids(
            observation.evidence_ids, "malformed_pre_evidence_ids"
        )
        if required and not references:
            raise _MalformedRoleOutput(
                "preverifier_evidence_ids_required",
                path=f"observations[{observation_index}].evidence_ids",
                expected_relation="nonempty_for_covered_or_partial",
                observed={
                    "coverage": observation.coverage.value,
                    "reference_count": 0,
                    "memory_evidence_count": len(memory.ids()),
                },
                typed_object_constructed=True,
            )
        unknown_references = tuple(
            reference for reference in references if reference not in memory.ids()
        )
        if unknown_references:
            first_unknown = references.index(unknown_references[0])
            raise _MalformedRoleOutput(
                "preverifier_unknown_evidence_id",
                path=(
                    f"observations[{observation_index}].evidence_ids[{first_unknown}]"
                ),
                expected_relation="member_of_request_evidence_ids",
                observed={
                    **_safe_identifier_summary(unknown_references[0]),
                    "reference_count": len(references),
                    "unknown_reference_count": len(unknown_references),
                    "memory_evidence_count": len(memory.ids()),
                },
                typed_object_constructed=True,
            )
        if semantic_only:
            if observation.discrepancy_ids:
                raise _MalformedRoleOutput(
                    "preverifier_model_authored_discrepancy_id",
                    path=f"observations[{observation_index}].discrepancy_ids",
                    expected_relation="runtime_generated_only",
                    typed_object_constructed=True,
                )
            if not isinstance(observation.discrepancies, tuple):
                raise _MalformedRoleOutput("malformed_pre_discrepancies",
                    path=f"observations[{observation_index}].discrepancies",
                    expected_relation="tuple_of_grounded_discrepancies",
                    typed_object_constructed=True)
            for discrepancy_index, discrepancy in enumerate(observation.discrepancies):
                path = f"observations[{observation_index}].discrepancies[{discrepancy_index}].evidence_ids"
                if not isinstance(discrepancy, GroundedDiscrepancy):
                    raise _MalformedRoleOutput("malformed_pre_discrepancy",
                        path=path, expected_relation="typed_grounded_discrepancy",
                        typed_object_constructed=True)
                references = discrepancy.evidence_ids
                if (not isinstance(references, tuple) or len(references) < 2
                        or any(type(reference) is not str or not reference for reference in references)
                        or len(references) != len(set(references))):
                    raise _MalformedRoleOutput("malformed_pre_discrepancy_references",
                        path=path, expected_relation="two_or_more_distinct_evidence_ids",
                        observed={"reference_count": len(references)},
                        typed_object_constructed=True)
                if any(reference not in memory.ids() for reference in references):
                    raise _MalformedRoleOutput("preverifier_unknown_discrepancy_evidence_id",
                        path=path, expected_relation="member_of_current_evidence_snapshot",
                        observed={"reference_count": len(references),
                                  "memory_evidence_count": len(memory.ids())},
                        typed_object_constructed=True)
        else:
            _require_unique_ids(
                observation.discrepancy_ids, "malformed_pre_discrepancy_ids"
            )
        observed_ids.append(observation.obligation_id)
    if semantic_only:
        if (not expected or len(observed_ids) != len(expected)
                or set(observed_ids) != expected):
            raise _MalformedRoleOutput(
                "preverifier_missing_obligation_id",
                path="observations",
                expected_relation="all_request_obligations_observed_once",
                observed={"expected_obligation_count": len(expected),
                          "observation_count": len(observed_ids)},
                typed_object_constructed=True,
            )
        return reduce_obligation_state(
            plan, memory, pre.observations,
            SourcePolicy() if source_policy is None else source_policy,
            {} if authority_bindings is None else authority_bindings,
        )
    uncovered = _require_unique_ids(
        pre.uncovered_obligation_ids, "malformed_uncovered_obligation_ids"
    )
    unresolved = _require_unique_ids(
        pre.unresolved_discrepancy_ids, "malformed_pre_discrepancy_ids"
    )
    invalid_uncovered = tuple(value for value in uncovered if value not in expected)
    if invalid_uncovered:
        first_invalid = uncovered.index(invalid_uncovered[0])
        raise _MalformedRoleOutput(
            "preverifier_invalid_uncovered_id",
            path=f"uncovered_obligation_ids[{first_invalid}]",
            expected_relation="member_of_request_obligation_ids",
            observed={
                **_safe_identifier_summary(invalid_uncovered[0]),
                "uncovered_count": len(uncovered),
                "invalid_uncovered_count": len(invalid_uncovered),
                "expected_obligation_count": len(expected),
            },
            typed_object_constructed=True,
        )
    status = derive_preverification_status(
        tuple(obligation.obligation_id for obligation in plan.obligations),
        pre.observations,
        uncovered,
        unresolved,
    )
    return replace(pre, status=status)


def _validate_answer_output(
    answer: object,
    memory: EvidenceMemoryView,
) -> AnswerObservation:
    if not isinstance(answer, AnswerObservation):
        raise _MalformedRoleOutput("malformed_answer")
    _require_nonempty_text(answer.answer_id, "malformed_answer")
    if type(answer.text) is not str:
        raise _MalformedRoleOutput("malformed_answer")
    _require_evidence_references(
        answer.citation_evidence_ids,
        memory,
        required=False,
        code="invalid_answer_evidence_reference",
    )
    if answer.revision_of is not None and type(answer.revision_of) is not str:
        raise _MalformedRoleOutput("malformed_answer")
    return answer


def _validate_choice_output(
    answer: AnswerObservation,
    choice_task: Optional[MultipleChoiceTask],
) -> AnswerObservation:
    if choice_task is None:
        return answer
    if answer.choice_label is None:
        raise _MalformedRoleOutput("missing_choice_label")
    if answer.choice_label not in choice_task.labels:
        raise _MalformedRoleOutput("invalid_choice_label")
    return answer


def _validate_claims_output(
    claims: object,
    plan: Plan,
    memory: EvidenceMemoryView,
) -> Tuple[AtomicClaim, ...]:
    if not isinstance(claims, (tuple, list)):
        raise _MalformedRoleOutput("malformed_claims")
    expected = frozenset(obligation.obligation_id for obligation in plan.obligations)
    claim_ids = []
    normalized = tuple(claims)
    for claim in normalized:
        if not isinstance(claim, AtomicClaim):
            raise _MalformedRoleOutput("malformed_claim")
        _require_nonempty_text(claim.claim_id, "malformed_claim")
        _require_nonempty_text(claim.text, "malformed_claim")
        _require_unique_ids(claim.obligation_ids, "malformed_claim_obligation_ids")
        _require_unique_ids(claim.evidence_ids, "malformed_claim_evidence_ids")
        if not set(claim.obligation_ids).issubset(expected):
            raise _MalformedRoleOutput("invalid_claim_obligation_reference")
        _require_evidence_references(
            claim.evidence_ids,
            memory,
            required=False,
            code="invalid_claim_evidence_reference",
        )
        if not isinstance(claim.metadata, Mapping):
            raise _MalformedRoleOutput("malformed_claim")
        claim_ids.append(claim.claim_id)
    if len(claim_ids) != len(set(claim_ids)):
        raise _MalformedRoleOutput("duplicate_claim_id")
    return normalized


def _validate_post_output(
    post: object,
    plan: Plan,
    claims: Tuple[AtomicClaim, ...],
    memory: EvidenceMemoryView,
) -> PostVerificationObservation:
    from .post_decision import CanonicalPostVerificationObservation, validate_canonical_post
    if isinstance(post, CanonicalPostVerificationObservation):
        return validate_canonical_post(post, plan=plan, claims=claims, memory=memory)
    if not isinstance(post, PostVerificationObservation):
        raise _MalformedRoleOutput("malformed_post_verification")
    if not isinstance(post.status, PostVerificationStatus) or not isinstance(
        post.answer_coverage, AnswerCoverage
    ) or type(post.revision_possible) is not bool or not isinstance(
        post.claim_observations, tuple
    ):
        raise _MalformedRoleOutput("malformed_post_verification")
    claim_ids = frozenset(claim.claim_id for claim in claims)
    observed_claim_ids = []
    for observation in post.claim_observations:
        if not isinstance(observation, ClaimSupportObservation):
            raise _MalformedRoleOutput("malformed_claim_support_observation")
        if (
            type(observation.claim_id) is not str
            or observation.claim_id not in claim_ids
            or observation.claim_id in observed_claim_ids
        ):
            raise _MalformedRoleOutput("invalid_post_claim_reference")
        if not isinstance(observation.support, ClaimSupport):
            raise _MalformedRoleOutput("malformed_claim_support_observation")
        required = observation.support in {
            ClaimSupport.SUPPORTED,
            ClaimSupport.PARTIAL,
        }
        _require_evidence_references(
            observation.evidence_ids,
            memory,
            required=required,
            code="invalid_post_evidence_reference",
        )
        _require_unique_ids(
            observation.discrepancy_ids, "malformed_post_discrepancy_ids"
        )
        observed_claim_ids.append(observation.claim_id)
    unresolved = _require_unique_ids(
        post.unresolved_hard_failure_ids, "malformed_post_failure_ids"
    )
    expected_obligations = frozenset(
        obligation.obligation_id for obligation in plan.obligations
    )
    unaddressed = _require_unique_ids(
        post.unaddressed_obligation_ids, "malformed_unaddressed_obligation_ids"
    )
    if not set(unaddressed).issubset(expected_obligations):
        raise _MalformedRoleOutput("invalid_unaddressed_obligation_reference")
    if post.status is PostVerificationStatus.PASS:
        if (
            post.answer_coverage is not AnswerCoverage.ADDRESSED
            or unresolved
            or unaddressed
            or set(observed_claim_ids) != claim_ids
            or any(
                observation.support is not ClaimSupport.SUPPORTED
                for observation in post.claim_observations
            )
        ):
            raise _MalformedRoleOutput("invalid_pass_post_verification")
    return post


class SyntheticObligationPlanner:
    """A deterministic planner over explicitly supplied generic obligations."""

    def __init__(
        self,
        obligations: Sequence[PredictedObligation],
        constraints: Optional[Mapping[str, Any]] = None,
    ) -> None:
        self.obligations = tuple(obligations)
        self.constraints = dict(constraints or {})

    def plan(self, question: RuntimeQuestion) -> Plan:
        status = PlanStatus.COMPLETE if self.obligations else PlanStatus.EMPTY
        return Plan(
            plan_id=f"{question.run_id}:plan",
            run_id=question.run_id,
            status=status,
            obligations=self.obligations,
            constraints=self.constraints,
        )


class SyntheticEvidenceRetriever:
    """Return fixture evidence by requested obligation, preserving fixture order."""

    backend_id = "synthetic-retriever"

    def __init__(
        self,
        evidence_by_obligation: Mapping[str, Sequence[EvidenceItem]],
    ) -> None:
        self.evidence_by_obligation = {
            str(obligation_id): tuple(items)
            for obligation_id, items in evidence_by_obligation.items()
        }

    def retrieve(
        self,
        question: RuntimeQuestion,
        plan: Plan,
        target_obligation_ids: Tuple[str, ...],
        memory: EvidenceMemoryView,
        source_policy: Optional[SourcePolicy] = None,
    ) -> RetrievalResult:
        memory = _as_memory(memory)
        del question, source_policy
        targets = tuple(target_obligation_ids) or tuple(
            obligation.obligation_id for obligation in plan.obligations
        )
        items = []
        seen_by_id = {}
        for obligation_id in targets:
            for item in self.evidence_by_obligation.get(obligation_id, ()):
                prior = seen_by_id.get(item.evidence_id)
                if prior is None:
                    seen_by_id[item.evidence_id] = item
                    items.append(item)
                elif prior != item:
                    # Keep conflicting same-ID payloads visible; the runtime
                    # validator will reject the malformed retrieval result.
                    items.append(item)
        return RetrievalResult(
            items=tuple(items),
            retrieval_round=memory.retrieval_round + 1,
        )


class DeterministicPreVerifier:
    """Evaluate semantic support and source validity independently per obligation."""

    backend_id = "synthetic-pre-verifier"

    def verify(
        self,
        plan: Plan,
        memory: EvidenceMemoryView,
        source_policy: SourcePolicy,
    ) -> PreVerificationObservation:
        memory = _as_memory(memory)
        if plan.status is not PlanStatus.COMPLETE or not plan.obligations:
            return PreVerificationObservation(status=VerificationStatus.NOT_READY)

        observations = []
        uncovered = []
        unresolved = []
        for obligation in plan.obligations:
            candidates = memory.evidence_for_obligation(obligation.obligation_id)
            coverage_values = tuple(
                _support_level(item, obligation.obligation_id) for item in candidates
            )
            if EvidenceCoverage.COVERED in coverage_values:
                coverage = EvidenceCoverage.COVERED
            elif EvidenceCoverage.PARTIAL in coverage_values:
                coverage = EvidenceCoverage.PARTIAL
            else:
                coverage = EvidenceCoverage.MISSING
            source_validity = _aggregate_source_validity(candidates, source_policy)
            discrepancy_ids = ()
            if candidates and source_validity is not SourceValidity.VALID:
                discrepancy_ids = (f"pre:source:{obligation.obligation_id}",)
                unresolved.extend(discrepancy_ids)
            if coverage is not EvidenceCoverage.COVERED:
                uncovered.append(obligation.obligation_id)
            observations.append(
                VerificationObservation(
                    obligation_id=obligation.obligation_id,
                    coverage=coverage,
                    source_validity=source_validity,
                    evidence_ids=tuple(item.evidence_id for item in candidates),
                    discrepancy_ids=discrepancy_ids,
                )
            )

        return PreVerificationObservation(
            status=derive_preverification_status(
                tuple(obligation.obligation_id for obligation in plan.obligations),
                observations,
                uncovered,
                unresolved,
            ),
            observations=tuple(observations),
            uncovered_obligation_ids=tuple(uncovered),
            unresolved_discrepancy_ids=tuple(unresolved),
        )


class SyntheticGroundedGenerator:
    """Generate simple fixture answers from visible obligations and evidence."""

    backend_id = "synthetic-generator"

    def __init__(self, mode: SyntheticGeneratorMode = SyntheticGeneratorMode.COMPLETE) -> None:
        self.mode = (
            mode if isinstance(mode, SyntheticGeneratorMode) else SyntheticGeneratorMode(mode)
        )

    def generate(
        self,
        question: RuntimeQuestion,
        plan: Plan,
        memory: EvidenceMemoryView,
        pre_verification: Optional[PreVerificationObservation] = None,
        answer: Optional[AnswerObservation] = None,
        revision_claim_ids: Tuple[str, ...] = (),
        *,
        previous_answer: Optional[AnswerObservation] = None,
        choice_task: Optional[MultipleChoiceTask] = None,
    ) -> AnswerObservation:
        memory = _as_memory(memory)
        # Preserve the old F2 positional shape where the fourth argument was
        # the previous answer, while exposing the canonical F0 input shape.
        if isinstance(pre_verification, AnswerObservation) and answer is None:
            answer = pre_verification
            pre_verification = None
        if previous_answer is not None:
            if answer is not None and answer != previous_answer:
                raise ValueError("conflicting answer arguments")
            answer = previous_answer
        del question, pre_verification, revision_claim_ids
        obligations = list(plan.obligations)
        if self.mode is SyntheticGeneratorMode.OMIT_LAST and answer is None:
            obligations = obligations[:-1]

        lines = []
        citations = []
        for obligation in obligations:
            if self.mode is SyntheticGeneratorMode.UNSUPPORTED:
                text = f"unsupported synthetic statement for {obligation.description}"
            else:
                text = obligation.description
            lines.append(f"[{obligation.obligation_id}] {text}")
            citations.extend(
                item.evidence_id
                for item in memory.evidence_for_obligation(obligation.obligation_id)
            )

        # Stable order is part of the fixture contract.  Incomplete output can
        # intentionally be empty when the plan has one obligation.
        citation_ids = tuple(dict.fromkeys(citations))
        suffix = ":initial" if answer is None else ":revision"
        answer_id = (
            f"{plan.run_id}:answer{suffix}"
            if answer is None
            else f"{answer.answer_id}:revision"
        )
        return AnswerObservation(
            answer_id=answer_id,
            text="\n".join(lines),
            citation_evidence_ids=()
            if self.mode is SyntheticGeneratorMode.UNSUPPORTED
            else citation_ids,
            revision_of=None if answer is None else answer.answer_id,
            choice_label=(
                None
                if choice_task is None
                else choice_task.labels[0]
            ),
        )


class SyntheticClaimDecomposer:
    """Parse only the bracketed syntax emitted by SyntheticGroundedGenerator."""

    _line_pattern = re.compile(r"^\[([^\]]+)\]\s*(.*)$")

    def decompose(
        self, plan: Plan, answer: AnswerObservation
    ) -> Tuple[AtomicClaim, ...]:
        known_ids = frozenset(obligation.obligation_id for obligation in plan.obligations)
        claims = []
        for index, line in enumerate(answer.text.splitlines(), start=1):
            match = self._line_pattern.match(line.strip())
            if match is None:
                continue
            obligation_id, text = match.groups()
            obligation_ids = (obligation_id,) if obligation_id in known_ids else ()
            unsupported = text.lower().startswith("unsupported synthetic statement")
            claims.append(
                AtomicClaim(
                    claim_id=f"{answer.answer_id}:claim:{index}",
                    text=text,
                    obligation_ids=obligation_ids,
                    evidence_ids=answer.citation_evidence_ids,
                    metadata={"synthetic_unsupported": unsupported},
                )
            )

        if not claims and answer.text:
            claims.append(
                AtomicClaim(
                    claim_id=f"{answer.answer_id}:claim:1",
                    text=answer.text,
                    obligation_ids=tuple(
                        obligation.obligation_id for obligation in plan.obligations
                    ),
                    evidence_ids=answer.citation_evidence_ids,
                )
            )
        return tuple(claims)


def _claim_support(
    claim: AtomicClaim,
    memory: EvidenceMemoryView,
) -> Tuple[ClaimSupport, Tuple[str, ...]]:
    if claim.metadata.get("synthetic_unsupported"):
        return ClaimSupport.UNSUPPORTED, ()
    if not claim.obligation_ids or not claim.evidence_ids:
        return ClaimSupport.UNSUPPORTED, tuple(claim.evidence_ids)

    evidence_by_id = {item.evidence_id: item for item in memory.items}
    referenced = [evidence_by_id[evidence_id] for evidence_id in claim.evidence_ids if evidence_id in evidence_by_id]
    if not referenced:
        return ClaimSupport.UNSUPPORTED, tuple(claim.evidence_ids)

    levels = []
    for obligation_id in claim.obligation_ids:
        obligation_levels = tuple(
            _support_level(item, obligation_id) for item in referenced
        )
        if EvidenceCoverage.COVERED in obligation_levels:
            levels.append(EvidenceCoverage.COVERED)
        elif EvidenceCoverage.PARTIAL in obligation_levels:
            levels.append(EvidenceCoverage.PARTIAL)
        else:
            levels.append(EvidenceCoverage.MISSING)
    if levels and all(level is EvidenceCoverage.COVERED for level in levels):
        return ClaimSupport.SUPPORTED, tuple(claim.evidence_ids)
    if EvidenceCoverage.PARTIAL in levels:
        return ClaimSupport.PARTIAL, tuple(claim.evidence_ids)
    return ClaimSupport.UNSUPPORTED, tuple(claim.evidence_ids)


class DeterministicPostVerifier:
    """Keep claim support and obligation coverage as separate observations."""

    backend_id = "synthetic-post-verifier"

    def verify(
        self,
        question: RuntimeQuestion,
        plan: Plan,
        memory: EvidenceMemoryView,
        answer: AnswerObservation,
        claims: Tuple[AtomicClaim, ...],
    ) -> PostVerificationObservation:
        memory = _as_memory(memory)
        del question
        expected_ids = tuple(obligation.obligation_id for obligation in plan.obligations)
        expected = frozenset(expected_ids)
        if plan.status is not PlanStatus.COMPLETE or not expected:
            return PostVerificationObservation(
                status=PostVerificationStatus.NEEDS_REVISION,
                answer_coverage=AnswerCoverage.OMITTED,
                unaddressed_obligation_ids=expected_ids,
                revision_possible=False,
            )

        observations = []
        failures = []
        for claim in claims:
            support, evidence_ids = _claim_support(claim, memory)
            discrepancy_ids = ()
            if support is not ClaimSupport.SUPPORTED:
                discrepancy_ids = (f"post:claim:{claim.claim_id}",)
                failures.append(f"claim:{claim.claim_id}")
            observations.append(
                ClaimSupportObservation(
                    claim_id=claim.claim_id,
                    support=support,
                    evidence_ids=evidence_ids,
                    discrepancy_ids=discrepancy_ids,
                )
            )

        addressed = frozenset(
            obligation_id
            for claim in claims
            for obligation_id in claim.obligation_ids
            if obligation_id in expected
        )
        unaddressed = tuple(
            obligation_id for obligation_id in expected_ids if obligation_id not in addressed
        )
        if not addressed:
            answer_coverage = AnswerCoverage.OMITTED
        elif unaddressed:
            answer_coverage = AnswerCoverage.PARTIAL
        else:
            answer_coverage = AnswerCoverage.ADDRESSED
        for obligation_id in unaddressed:
            failures.append(f"omitted:{obligation_id}")

        all_supported = bool(observations) and all(
            observation.support is ClaimSupport.SUPPORTED
            for observation in observations
        )
        passed = answer_coverage is AnswerCoverage.ADDRESSED and all_supported
        revision_possible = self._revision_possible(plan, memory, claims, unaddressed)
        return PostVerificationObservation(
            status=PostVerificationStatus.PASS if passed else PostVerificationStatus.NEEDS_REVISION,
            claim_observations=tuple(observations),
            unresolved_hard_failure_ids=tuple(dict.fromkeys(failures)),
            revision_possible=revision_possible,
            answer_coverage=answer_coverage,
            unaddressed_obligation_ids=unaddressed,
        )

    @staticmethod
    def _revision_possible(
        plan: Plan,
        memory: EvidenceMemoryView,
        claims: Sequence[AtomicClaim],
        unaddressed: Sequence[str],
    ) -> bool:
        if any(not memory.evidence_for_obligation(obligation_id) for obligation_id in unaddressed):
            return False
        for claim in claims:
            if claim.metadata.get("synthetic_unsupported") or not claim.evidence_ids:
                if claim.obligation_ids and any(
                    not memory.evidence_for_obligation(obligation_id)
                    for obligation_id in claim.obligation_ids
                ):
                    return False
        return bool(plan.obligations) and bool(unaddressed or claims)


class FailingPostVerifier:
    """Synthetic verifier failure used to exercise fail-closed routing."""

    backend_id = "synthetic-failing-post-verifier"

    def verify(
        self,
        question: RuntimeQuestion,
        plan: Plan,
        memory: EvidenceMemoryView,
        answer: AnswerObservation,
        claims: Tuple[AtomicClaim, ...],
    ) -> PostVerificationObservation:
        del question, plan, memory, answer, claims
        return PostVerificationObservation(
            status=PostVerificationStatus.ERROR,
            answer_coverage=AnswerCoverage.OMITTED,
            revision_possible=False,
        )


class InternalOperationAuthorizer:
    """Phase gate for shared-backbone operations inside the workflow.

    Controller actions remain the only route selector. This gate covers role
    calls that occur as consequences of an authorized action (or during
    planning) and therefore do not need new action enum members. The shared
    backend performs the single mutable request-budget reservation immediately
    before its injected transport call; this check prevents an invalid phase
    or an already exhausted budget from reaching that backend. The runtime
    does not claim concurrency safety for the check/reservation pair.
    """

    _ROLE_PHASES = {
        "planner": frozenset({RuntimePhase.PLANNING}),
        "pre_verifier": frozenset({RuntimePhase.PRE_VERIFICATION}),
        "generator": frozenset({RuntimePhase.GENERATION}),
        "claim_decomposer": frozenset({RuntimePhase.GENERATION}),
        # The pipeline calls PostVerifier before record_generation_result
        # commits the generated answer (GENERATION), while replay/explicit
        # post-verification may enter from the committed POST_VERIFICATION
        # phase.
        "post_verifier": frozenset(
            {RuntimePhase.GENERATION, RuntimePhase.POST_VERIFICATION}
        ),
    }

    @classmethod
    def authorize(
        cls,
        role: object,
        phase: RuntimePhase,
    ) -> Optional[ProviderError]:
        backend = getattr(role, "backend", None)
        role_marker = getattr(role, "role", None)
        role_name = getattr(role_marker, "value", role_marker)
        if backend is None or role_name not in cls._ROLE_PHASES:
            # Synthetic F2 roles have no shared provider budget and retain
            # their existing deterministic call boundary.
            return None

        provider_id = str(
            getattr(
                getattr(backend, "config", None),
                "provider_id",
                getattr(backend, "backend_id", type(backend).__name__),
            )
        )
        if phase not in cls._ROLE_PHASES[role_name]:
            return ProviderError(
                stage=str(role_name),
                provider_id=provider_id,
                code="invalid_operation_phase",
                retryable=False,
                attempt=1,
                safe_message="invalid_operation_phase",
            )

        request_budget = getattr(backend, "request_budget", None)
        if request_budget is None:
            return ProviderError(
                stage=str(role_name),
                provider_id=provider_id,
                code="missing_request_budget",
                retryable=False,
                attempt=1,
                safe_message="missing_request_budget",
            )
        remaining = getattr(request_budget, "remaining", None)
        if remaining == 0:
            return ProviderError(
                stage=str(role_name),
                provider_id=provider_id,
                code="request_budget_exhausted",
                retryable=False,
                attempt=1,
                safe_message="request_budget_exhausted",
            )
        if remaining is not None and (
            type(remaining) is not int or remaining < 0
        ):
            return ProviderError(
                stage=str(role_name),
                provider_id=provider_id,
                code="malformed_request_budget",
                retryable=False,
                attempt=1,
                safe_message="malformed_request_budget",
            )
        return None


@dataclass(frozen=True)
class PipelineResult:
    state: ControllerState
    memory: EvidenceMemory


class DualVerificationPipeline:
    """Connect F2 role observations to the unchanged F1 control plane."""

    def __init__(
        self,
        planner: ObligationPlanner,
        retriever: Retriever,
        pre_verifier: PreVerifier,
        generator: Generator,
        claim_decomposer: ClaimDecomposer,
        post_verifier: PostVerifier,
        *,
        policy: Optional[DecisionPolicy] = None,
        budget: Optional[BudgetState] = None,
        source_policy: Optional[SourcePolicy] = None,
        controller: Optional[Controller] = None,
        action_executor: Optional[ActionExecutor] = None,
        choice_task: Optional[MultipleChoiceTask] = None,
        schema_version: str = "f2",
    ) -> None:
        self.planner = planner
        self.retriever = retriever
        self.pre_verifier = pre_verifier
        self.generator = generator
        self.claim_decomposer = claim_decomposer
        self.post_verifier = post_verifier
        self.policy = policy or DeterministicRulesPolicy()
        self.budget = budget
        self.source_policy = source_policy or SourcePolicy()
        self.controller = controller or Controller(self.policy)
        self.action_executor = action_executor or DeterministicActionExecutor(
            self.controller
        )
        self.choice_task = choice_task
        self.schema_version = schema_version

    def run(self, question: RuntimeQuestion) -> PipelineResult:
        budget = self.budget or BudgetState(
            retrieval_rounds_limit=2,
            retrieval=RetrievalBudget(initial_retrieval_limit=1, corrective_retrieval_limit=1),
            revision_attempts_limit=2,
            model_calls_limit=6,
            no_progress_limit=3,
        )
        manifest = RunManifest(
            run_id=question.run_id,
            schema_version=self.schema_version,
            policy_id=getattr(self.policy, "backend_id", "policy"),
        )
        state = self.controller.initial_state(
            question, manifest, budget, self.source_policy
        )
        planner_authorization_error = InternalOperationAuthorizer.authorize(
            self.planner, state.phase
        )
        if planner_authorization_error is not None:
            error = _role_error(
                "planner",
                self.planner,
                _FunctionalRoleError(planner_authorization_error),
            )
            state = self.controller.record_operation_event(
                state,
                operation="planner_authorization_rejected",
                backend_id=_role_backend_id(self.planner),
                authorized=False,
                provider_error=error,
            )
            plan = Plan(
                plan_id=f"{question.run_id}:plan",
                run_id=question.run_id,
                status=PlanStatus.UNAVAILABLE,
                obligations=(),
            )
            state = replace(state, last_error=error)
        else:
            try:
                plan = self.planner.plan(question)
                plan = _validate_plan_output(plan, question)
            except Exception as exc:
                error = _role_error("planner", self.planner, exc)
                state = self.controller.record_operation_event(
                    state,
                    operation="planner_failed",
                    backend_id=_role_backend_id(self.planner),
                    provider_error=error,
                )
                plan = Plan(
                    plan_id=f"{question.run_id}:plan",
                    run_id=question.run_id,
                    status=PlanStatus.UNAVAILABLE,
                    obligations=(),
                )
                state = replace(state, last_error=error)
            else:
                state = self.controller.record_operation_event(
                    state,
                    operation="planner_completed",
                    backend_id=_role_backend_id(self.planner),
                )
        state = self.controller.after_planning(state, plan)
        memory = EvidenceMemory()
        if state.phase is RuntimePhase.TERMINAL:
            return PipelineResult(state=state, memory=memory)

        # Budgets/no-progress are the normal loop bound.  This additional
        # finite cap protects custom synthetic roles that violate that rule.
        for _ in range(100):
            if state.phase is RuntimePhase.TERMINAL:
                break
            decision = self.controller.decide(state)
            action = decision.approved_action
            if action is None or not decision.guard_passed:
                state = self.action_executor.execute(state, decision)
                break

            if action is ActionKind.RETRIEVE:
                targets = self._retrieval_targets(state, decision)
                # ActionExecutor is the authorization boundary.  Retrieval is
                # intentionally not called until this transition has
                # revalidated the current state and reserved retrieval budget.
                authorized_state = self.action_executor.execute(
                    state, decision, progressed=None
                )
                if authorized_state.phase is RuntimePhase.TERMINAL:
                    state = authorized_state
                    break
                if authorized_state.phase is not RuntimePhase.PRE_VERIFICATION:
                    authorization_error = ProviderError(
                        stage="action_executor",
                        provider_id="controller",
                        code="retrieval_authorization_failed",
                        retryable=False,
                        attempt=1,
                        safe_message="retrieval_authorization_failed",
                    )
                    state = self.controller.record_operation_event(
                        state,
                        operation="retriever_authorization_rejected",
                        backend_id=_role_backend_id(self.retriever),
                        authorized=False,
                        provider_error=authorization_error,
                    )
                    state = replace(
                        state,
                        phase=RuntimePhase.TERMINAL,
                        terminal_reason="abstain:retrieval_authorization_failed",
                        last_error=authorization_error,
                    )
                    break
                try:
                    contextual_retrieve = getattr(self.retriever, "retrieve_with_observation", None)
                    if callable(contextual_retrieve):
                        result = contextual_retrieve(
                            question, authorized_state.plan, memory, authorized_state.source_policy,
                            mode=state.budget.retrieval.next_mode, observation=state.pre_verification,
                        )
                    else:
                        result = self.retriever.retrieve(
                            question,
                            authorized_state.plan,
                            targets,
                            memory,
                            authorized_state.source_policy,
                        )
                    result = _validate_retrieval_output(result, memory)
                    if result.error is not None:
                        raise _FunctionalRoleError(result.error)
                    update = memory.add(result.items, result.retrieval_round)
                    memory = update.memory
                except _FunctionalRoleError as exc:
                    error = _role_error("retriever", self.retriever, exc)
                    failed_state = replace(
                        authorized_state,
                        budget=authorized_state.budget.record_progress(False),
                    )
                    failed_state = self.controller.record_operation_event(
                        failed_state,
                        operation="retriever_failed",
                        backend_id=_role_backend_id(self.retriever),
                        provider_error=error,
                    )
                    state = self.controller.record_provider_error(
                        failed_state,
                        error,
                        ActionKind.RETRIEVE,
                    )
                except Exception as exc:
                    error = _role_error("retriever", self.retriever, exc)
                    failed_state = replace(
                        authorized_state,
                        budget=authorized_state.budget.record_progress(False),
                    )
                    failed_state = self.controller.record_operation_event(
                        failed_state,
                        operation="retriever_failed",
                        backend_id=_role_backend_id(self.retriever),
                        provider_error=error,
                    )
                    state = self.controller.record_provider_error(
                        failed_state,
                        error,
                        ActionKind.RETRIEVE,
                    )
                else:
                    next_state = replace(
                        authorized_state,
                        budget=authorized_state.budget.record_progress(
                            bool(update.added_ids)
                        ),
                        evidence=memory.bundle,
                    )
                    next_state = self.controller.record_operation_event(
                        next_state,
                        operation="retriever_completed",
                        backend_id=_role_backend_id(self.retriever),
                    )
                    pre_authorization_error = InternalOperationAuthorizer.authorize(
                        self.pre_verifier, next_state.phase
                    )
                    if pre_authorization_error is not None:
                        error = _role_error(
                            "pre_verifier",
                            self.pre_verifier,
                            _FunctionalRoleError(pre_authorization_error),
                        )
                        state = self.controller.record_operation_event(
                            next_state,
                            operation="pre_verifier_authorization_rejected",
                            backend_id=_role_backend_id(self.pre_verifier),
                            authorized=False,
                            provider_error=error,
                        )
                        state = replace(
                            state,
                            evidence=memory.bundle,
                            phase=RuntimePhase.PRE_VERIFICATION,
                            pre_verification=PreVerificationObservation(
                                status=VerificationStatus.ERROR
                            ),
                            last_error=error,
                        )
                    else:
                        try:
                            pre = self.pre_verifier.verify(
                                next_state.plan,
                                memory,
                                next_state.source_policy,
                            )
                            pre = _validate_pre_output(
                                pre, next_state.plan, memory
                            )
                        except Exception as exc:
                            error = _role_error(
                                "pre_verifier", self.pre_verifier, exc
                            )
                            state = self.controller.record_operation_event(
                                next_state,
                                operation="pre_verifier_failed",
                                backend_id=_role_backend_id(self.pre_verifier),
                                provider_error=error,
                            )
                            state = replace(
                                state,
                                evidence=memory.bundle,
                                phase=RuntimePhase.PRE_VERIFICATION,
                                pre_verification=PreVerificationObservation(
                                    status=VerificationStatus.ERROR
                                ),
                                last_error=error,
                            )
                        else:
                            next_state = self.controller.record_operation_event(
                                next_state,
                                operation="pre_verifier_completed",
                                backend_id=_role_backend_id(self.pre_verifier),
                            )
                            state = self.controller.record_retrieval_result(
                                next_state, memory.bundle, pre
                            )
                continue

            if action in {ActionKind.GENERATE, ActionKind.REVISE}:
                previous_answer = state.answer
                revision_claim_ids = (
                    decision.proposal.target_claim_ids
                    if action is ActionKind.REVISE
                    else ()
                )
                next_state = self.action_executor.execute(
                    state, decision, progressed=None
                )
                if next_state.phase is RuntimePhase.TERMINAL:
                    state = next_state
                    break
                if next_state.phase is not RuntimePhase.GENERATION:
                    authorization_error = ProviderError(
                        stage="action_executor",
                        provider_id="controller",
                        code="generation_authorization_failed",
                        retryable=False,
                        attempt=1,
                        safe_message="generation_authorization_failed",
                    )
                    state = self.controller.record_operation_event(
                        state,
                        operation="generation_authorization_rejected",
                        backend_id=_role_backend_id(self.generator),
                        authorized=False,
                        provider_error=authorization_error,
                    )
                    state = replace(
                        state,
                        phase=RuntimePhase.TERMINAL,
                        terminal_reason="abstain:generation_authorization_failed",
                        last_error=authorization_error,
                    )
                    break
                generator_authorization_error = InternalOperationAuthorizer.authorize(
                    self.generator, next_state.phase
                )
                if generator_authorization_error is not None:
                    error = _role_error(
                        "generator",
                        self.generator,
                        _FunctionalRoleError(generator_authorization_error),
                    )
                    next_state = self.controller.record_operation_event(
                        next_state,
                        operation="generator_authorization_rejected",
                        backend_id=_role_backend_id(self.generator),
                        authorized=False,
                        provider_error=error,
                    )
                    state = self.controller.record_provider_error(
                        replace(
                            next_state,
                            budget=next_state.budget.record_progress(False),
                        ),
                        error,
                        action,
                    )
                    continue
                try:
                    generator_kwargs = {
                        "pre_verification": state.pre_verification,
                        "answer": previous_answer,
                        "revision_claim_ids": revision_claim_ids,
                    }
                    if self.choice_task is not None:
                        generator_kwargs["choice_task"] = self.choice_task
                    answer = self.generator.generate(
                        question,
                        state.plan,
                        memory,
                        **generator_kwargs,
                    )
                    answer = _validate_answer_output(answer, memory)
                    answer = _validate_choice_output(answer, self.choice_task)
                except _FunctionalRoleError as exc:
                    error = _role_error("generator", self.generator, exc)
                    failed_state = self.controller.record_operation_event(
                        next_state,
                        operation="generator_failed",
                        backend_id=_role_backend_id(self.generator),
                        provider_error=error,
                    )
                    state = self.controller.record_provider_error(
                        replace(
                            failed_state,
                            budget=failed_state.budget.record_progress(False),
                        ),
                        error,
                        action,
                    )
                    continue
                except Exception as exc:
                    error = _role_error("generator", self.generator, exc)
                    failed_state = self.controller.record_operation_event(
                        next_state,
                        operation="generator_failed",
                        backend_id=_role_backend_id(self.generator),
                        provider_error=error,
                    )
                    state = self.controller.record_provider_error(
                        replace(
                            failed_state,
                            budget=failed_state.budget.record_progress(False),
                        ),
                        error,
                        action,
                    )
                    continue

                next_state = self.controller.record_operation_event(
                    next_state,
                    operation="generator_completed",
                    backend_id=_role_backend_id(self.generator),
                )
                claim_authorization_error = InternalOperationAuthorizer.authorize(
                    self.claim_decomposer, next_state.phase
                )
                if claim_authorization_error is not None:
                    error = _role_error(
                        "claim_decomposer",
                        self.claim_decomposer,
                        _FunctionalRoleError(claim_authorization_error),
                    )
                    next_state = self.controller.record_operation_event(
                        next_state,
                        operation="claim_decomposer_authorization_rejected",
                        backend_id=_role_backend_id(self.claim_decomposer),
                        authorized=False,
                        provider_error=error,
                    )
                    state = self.controller.record_provider_error(
                        replace(
                            next_state,
                            budget=next_state.budget.record_progress(False),
                        ),
                        error,
                        action,
                    )
                    continue
                try:
                    claims = _t16_decompose(self.claim_decomposer, state.plan, answer, memory)
                    claims = _validate_claims_output(
                        claims, state.plan, memory
                    )
                except _FunctionalRoleError as exc:
                    error = _role_error(
                        "claim_decomposer", self.claim_decomposer, exc
                    )
                    failed_state = self.controller.record_operation_event(
                        next_state,
                        operation="claim_decomposer_failed",
                        backend_id=_role_backend_id(self.claim_decomposer),
                        provider_error=error,
                    )
                    state = self.controller.record_provider_error(
                        replace(
                            failed_state,
                            budget=failed_state.budget.record_progress(False),
                        ),
                        error,
                        action,
                    )
                    continue
                except Exception as exc:
                    error = _role_error(
                        "claim_decomposer", self.claim_decomposer, exc
                    )
                    failed_state = self.controller.record_operation_event(
                        next_state,
                        operation="claim_decomposer_failed",
                        backend_id=_role_backend_id(self.claim_decomposer),
                        provider_error=error,
                    )
                    state = self.controller.record_provider_error(
                        replace(
                            failed_state,
                            budget=failed_state.budget.record_progress(False),
                        ),
                        error,
                        action,
                    )
                    continue

                next_state = self.controller.record_operation_event(
                    next_state,
                    operation="claim_decomposer_completed",
                    backend_id=_role_backend_id(self.claim_decomposer),
                )
                post_authorization_error = InternalOperationAuthorizer.authorize(
                    self.post_verifier, next_state.phase
                )
                if post_authorization_error is not None:
                    from .post_decision import VERSION, PostDecisionContractError
                    from .scoped_pairs import VERSION as PAIR_VERSION
                    if getattr(self.post_verifier, "decision_contract_version", None) in {VERSION, PAIR_VERSION}:
                        raise PostDecisionContractError("post_verifier_authorization_rejected")
                    error = _role_error(
                        "post_verifier",
                        self.post_verifier,
                        _FunctionalRoleError(post_authorization_error),
                    )
                    next_state = self.controller.record_operation_event(
                        next_state,
                        operation="post_verifier_authorization_rejected",
                        backend_id=_role_backend_id(self.post_verifier),
                        authorized=False,
                        provider_error=error,
                    )
                    state = self.controller.record_generation_result(
                        replace(
                            next_state,
                            budget=next_state.budget.record_progress(False),
                        ),
                        answer,
                        claims,
                        PostVerificationObservation(
                            status=PostVerificationStatus.ERROR,
                            answer_coverage=AnswerCoverage.UNKNOWN,
                        ),
                    )
                    state = replace(state, last_error=error)
                    continue
                try:
                    from .post_decision import VERSION
                    from .scoped_pairs import VERSION as PAIR_VERSION
                    prospective_post = getattr(self.post_verifier, "decision_contract_version", None) in {VERSION, PAIR_VERSION}
                    post = self.post_verifier.verify(question, state.plan, memory, answer, claims,
                        **({"source_policy": state.source_policy, "pre_ready": state.pre_verification.is_ready}
                           if prospective_post else {}))
                    post = _validate_post_output(
                        post, state.plan, claims, memory
                    )
                except _FunctionalRoleError as exc:
                    if prospective_post:
                        raise
                    error = _role_error(
                        "post_verifier", self.post_verifier, exc
                    )
                    failed_state = self.controller.record_operation_event(
                        next_state,
                        operation="post_verifier_failed",
                        backend_id=_role_backend_id(self.post_verifier),
                        provider_error=error,
                    )
                    state = self.controller.record_generation_result(
                        replace(
                            failed_state,
                            budget=failed_state.budget.record_progress(False),
                        ),
                        answer,
                        claims,
                        PostVerificationObservation(
                            status=PostVerificationStatus.ERROR,
                            answer_coverage=AnswerCoverage.UNKNOWN,
                        ),
                    )
                    state = replace(state, last_error=error)
                    continue
                except Exception as exc:
                    if prospective_post:
                        raise
                    error = _role_error(
                        "post_verifier", self.post_verifier, exc
                    )
                    failed_state = self.controller.record_operation_event(
                        next_state,
                        operation="post_verifier_failed",
                        backend_id=_role_backend_id(self.post_verifier),
                        provider_error=error,
                    )
                    state = self.controller.record_generation_result(
                        replace(
                            failed_state,
                            budget=failed_state.budget.record_progress(False),
                        ),
                        answer,
                        claims,
                        PostVerificationObservation(
                            status=PostVerificationStatus.ERROR,
                            answer_coverage=AnswerCoverage.UNKNOWN,
                        ),
                    )
                    state = replace(state, last_error=error)
                    continue

                next_state = self.controller.record_operation_event(
                    next_state,
                    operation="post_verifier_completed",
                    backend_id=_role_backend_id(self.post_verifier),
                )
                state = self.controller.record_generation_result(
                    replace(
                        next_state,
                        budget=next_state.budget.record_progress(True),
                    ),
                    answer,
                    claims,
                    post,
                )
                continue

            # ACCEPT and ABSTAIN are terminal actions.  The guard has already
            # checked the complete normalized state before this point.
            state = self.action_executor.execute(state, decision)
            break
        else:
            # Custom roles must not be able to create an unbounded run.
            state = replace(
                state,
                phase=RuntimePhase.TERMINAL,
                terminal_reason="abstain:step_limit",
            )
        return PipelineResult(state=state, memory=memory)

    @staticmethod
    def _retrieval_targets(
        state: ControllerState, decision: ControllerDecision
    ) -> Tuple[str, ...]:
        proposed = tuple(decision.proposal.target_obligation_ids)
        if proposed:
            return proposed
        if state.pre_verification is None:
            return tuple(obligation.obligation_id for obligation in state.plan.obligations)
        unresolved = []
        for observation in state.pre_verification.observations:
            if (
                observation.coverage is not EvidenceCoverage.COVERED
                or observation.source_validity is not SourceValidity.VALID
                or observation.discrepancy_ids
            ):
                unresolved.append(observation.obligation_id)
        return tuple(unresolved) or tuple(
            obligation.obligation_id for obligation in state.plan.obligations
        )


class _FunctionalRoleError(RuntimeError):
    def __init__(self, error: ProviderError) -> None:
        super().__init__(error.safe_message)
        self.error = error


def _role_backend_id(role: object) -> str:
    return str(getattr(role, "backend_id", type(role).__name__))


def _role_error(stage: str, role: object, exc: Exception) -> ProviderError:
    provider_id = getattr(role, "backend_id", type(role).__name__)
    if isinstance(exc, _MalformedRoleOutput):
        return ProviderError(
            stage=stage,
            provider_id=str(provider_id),
            code=exc.code,
            retryable=False,
            attempt=1,
            safe_message=exc.code,
        )
    if isinstance(exc, _FunctionalRoleError):
        source = exc.error
        return ProviderError(
            stage=stage,
            provider_id=str(provider_id),
            code=source.code,
            retryable=source.retryable,
            attempt=source.attempt,
            safe_message=source.safe_message,
        )
    # Shared LLM role adapters expose the same sanitized ProviderError shape
    # without depending on this module's private functional error class.
    # Preserve its category/retryability while retaining the pipeline stage.
    source = getattr(exc, "error", None)
    if isinstance(source, ProviderError):
        return ProviderError(
            stage=stage,
            provider_id=str(getattr(source, "provider_id", provider_id)),
            code=source.code,
            retryable=source.retryable,
            attempt=source.attempt,
            safe_message=source.safe_message,
        )
    return ProviderError(
        stage=stage,
        provider_id=str(provider_id),
        code="role_exception",
        retryable=False,
        attempt=1,
        safe_message=type(exc).__name__,
    )


# Short aliases keep the synthetic boundary discoverable without introducing
# a second implementation hierarchy.
SyntheticRetriever = SyntheticEvidenceRetriever
FakeObligationPlanner = SyntheticObligationPlanner
FakeRetriever = SyntheticEvidenceRetriever
FakePreVerifier = DeterministicPreVerifier
FakeGenerator = SyntheticGroundedGenerator
FakeClaimDecomposer = SyntheticClaimDecomposer
FakePostVerifier = DeterministicPostVerifier


__all__ = [
    "ClaimDecomposer",
    "DeterministicPostVerifier",
    "DeterministicPreVerifier",
    "DualVerificationPipeline",
    "EvidenceMemory",
    "EvidenceMemoryView",
    "EvidenceMemoryUpdate",
    "FailingPostVerifier",
    "FakeClaimDecomposer",
    "FakeGenerator",
    "FakeObligationPlanner",
    "FakePostVerifier",
    "FakePreVerifier",
    "FakeRetriever",
    "Generator",
    "InternalOperationAuthorizer",
    "ObligationPlanner",
    "PipelineResult",
    "PostVerifier",
    "PreVerifier",
    "Retriever",
    "RetrievalResult",
    "SyntheticClaimDecomposer",
    "SyntheticEvidenceRetriever",
    "SyntheticGeneratorMode",
    "SyntheticGroundedGenerator",
    "SyntheticObligationPlanner",
    "SyntheticRetriever",
]
