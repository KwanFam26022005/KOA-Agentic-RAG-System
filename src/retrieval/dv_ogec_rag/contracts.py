"""Minimal, provider-neutral runtime contracts for F1.

This module intentionally contains only data-independent contracts and
serialization helpers. It does not import a model SDK, dataset, retriever
backend, or Jev client.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass, replace
from enum import Enum
from types import MappingProxyType
from typing import Any, FrozenSet, Mapping, Optional, Protocol, Sequence, Tuple, TypeAlias


Metadata: TypeAlias = dict[str, Any]


class RuntimePhase(str, Enum):
    """Operational phases corresponding to the F0 checkpoints."""

    PLANNING = "planning"
    EVIDENCE_ACQUISITION = "evidence_acquisition"
    PRE_VERIFICATION = "pre_verification"
    GENERATION = "generation"
    POST_VERIFICATION = "post_verification"
    TERMINAL = "terminal"


class ActionKind(str, Enum):
    RETRIEVE = "retrieve"
    GENERATE = "generate"
    REVISE = "revise"
    ACCEPT = "accept"
    ABSTAIN = "abstain"


class PlanStatus(str, Enum):
    COMPLETE = "complete"
    EMPTY = "empty"
    UNAVAILABLE = "unavailable"


class EvidenceCoverage(str, Enum):
    COVERED = "covered"
    PARTIAL = "partial"
    MISSING = "missing"


class SourceValidity(str, Enum):
    VALID = "valid"
    WRONG_SOURCE = "wrong_source"
    MISSING_PROVENANCE = "missing_provenance"
    UNKNOWN = "unknown"


class VerificationStatus(str, Enum):
    READY = "ready"
    NOT_READY = "not_ready"
    ERROR = "error"


class ClaimSupport(str, Enum):
    SUPPORTED = "supported"
    PARTIAL = "partial"
    MISSING = "missing"
    UNSUPPORTED = "unsupported"
    CONTRADICTED = "contradicted"
    UNCERTAIN = "uncertain"


class PostVerificationStatus(str, Enum):
    PASS = "pass"
    NEEDS_REVISION = "needs_revision"
    ERROR = "error"


class AnswerCoverage(str, Enum):
    ADDRESSED = "addressed"
    PARTIAL = "partial"
    OMITTED = "omitted"
    UNKNOWN = "unknown"


class DiscrepancyKind(str, Enum):
    CONFLICT = "conflict"
    WRONG_SOURCE = "wrong_source"
    MISSING_PROVENANCE = "missing_provenance"
    MISSING_CITATION = "missing_citation"
    OMITTED_OBLIGATION = "omitted_obligation"
    UNSUPPORTED_CLAIM = "unsupported_claim"
    PROVIDER_ERROR = "provider_error"


class ProposalStatus(str, Enum):
    READY = "ready"
    ERROR = "error"


class PolicyRequestStatus(str, Enum):
    """Sanitized status of a policy-provider request."""

    SUCCESS = "success"
    ERROR = "error"
    MALFORMED_RESPONSE = "malformed_response"
    INVALID_RESPONSE = "invalid_response"


@dataclass(frozen=True)
class PolicyTelemetry:
    """Measured policy-call metadata; absent measurements remain ``None``."""

    requested_model: Optional[str] = None
    returned_model: Optional[str] = None
    usage: Optional[Mapping[str, int]] = None
    latency_ms: Optional[float] = None
    request_status: Optional[PolicyRequestStatus] = None
    confidence: Optional[float] = None

    def __post_init__(self) -> None:
        if self.usage is not None:
            object.__setattr__(self, "usage", dict(self.usage))


@dataclass(frozen=True)
class RuntimeQuestion:
    run_id: str
    question_text: str
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", dict(self.metadata))


@dataclass(frozen=True)
class ChoiceOption:
    """Provider-neutral answer option; it contains no gold/reference data."""

    label: str
    text: str

    def __post_init__(self) -> None:
        if type(self.label) is not str or not self.label.strip():
            raise ValueError("choice option label is required")
        if type(self.text) is not str or not self.text.strip():
            raise ValueError("choice option text is required")


@dataclass(frozen=True)
class MultipleChoiceTask:
    """Minimal generator-side choice context, separate from retrieval input."""

    options: Tuple[ChoiceOption, ...]
    single_choice: bool = True

    def __post_init__(self) -> None:
        normalized = tuple(self.options)
        if not normalized or not all(
            isinstance(option, ChoiceOption) for option in normalized
        ):
            raise ValueError("multiple-choice task requires typed options")
        labels = tuple(option.label for option in normalized)
        if len(labels) != len(set(labels)):
            raise ValueError("multiple-choice option labels must be unique")
        if type(self.single_choice) is not bool or not self.single_choice:
            raise ValueError("only single-choice tasks are supported")
        object.__setattr__(self, "options", normalized)

    @property
    def labels(self) -> Tuple[str, ...]:
        return tuple(option.label for option in self.options)

    def to_dict(self) -> dict[str, Any]:
        return {
            "options": [
                {"label": option.label, "text": option.text}
                for option in self.options
            ],
            "single_choice": self.single_choice,
        }


class ObligationKind(str, Enum):
    OTHER = "other"


@dataclass(frozen=True, init=False)
class MaterialObligation:
    """Question-derived requirement, never a benchmark annotation.

    ``description`` and ``PredictedObligation`` remain compatibility aliases.
    Legacy metadata permits only scalar kind/type hints, not arbitrary payloads.
    """

    obligation_id: str
    requirement: str
    kind: ObligationKind = ObligationKind.OTHER
    required_for_completion: bool = True
    source_constraint: Optional[str] = None
    population_constraint: Optional[str] = None
    qualifier: Optional[str] = None
    temporal_constraint: Optional[str] = None
    planner_confidence: Optional[float] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __init__(self, obligation_id: str, description: Optional[str] = None,
                 metadata: Optional[Mapping[str, Any]] = None, *,
                 requirement: Optional[str] = None,
                 kind: ObligationKind = ObligationKind.OTHER,
                 required_for_completion: bool = True,
                 source_constraint: Optional[str] = None,
                 population_constraint: Optional[str] = None,
                 qualifier: Optional[str] = None,
                 temporal_constraint: Optional[str] = None,
                 planner_confidence: Optional[float] = None) -> None:
        if description is not None and requirement is not None and description != requirement:
            raise ValueError("description and requirement disagree")
        requirement = requirement if requirement is not None else description
        if not isinstance(obligation_id, str) or not obligation_id.strip():
            raise ValueError("obligation_id must be nonempty")
        if not isinstance(requirement, str) or not requirement.strip():
            raise ValueError("requirement must be nonempty")
        if not isinstance(kind, ObligationKind) or type(required_for_completion) is not bool:
            raise ValueError("invalid obligation kind or completion flag")
        for constraint in (source_constraint, population_constraint, qualifier, temporal_constraint):
            if constraint is not None and (not isinstance(constraint, str) or not constraint.strip()):
                raise ValueError("obligation constraints must be nonempty strings")
        if planner_confidence is not None and (
            type(planner_confidence) not in (int, float) or not 0 <= planner_confidence <= 1
        ):
            raise ValueError("planner confidence must be between zero and one")
        safe_metadata = dict(metadata or {})
        if any(key not in {"kind", "type"} or not isinstance(value, str)
               for key, value in safe_metadata.items()):
            raise ValueError("obligation metadata is not allowlisted")
        values = dict(obligation_id=obligation_id, requirement=requirement, kind=kind,
                      required_for_completion=required_for_completion,
                      source_constraint=source_constraint, population_constraint=population_constraint,
                      qualifier=qualifier, temporal_constraint=temporal_constraint,
                      planner_confidence=planner_confidence, metadata=MappingProxyType(safe_metadata))
        for name, value in values.items():
            object.__setattr__(self, name, value)

    @property
    def description(self) -> str:
        return self.requirement

    def to_dict(self) -> dict[str, Any]:
        return _encode(self)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> MaterialObligation:
        allowed = {item.name for item in fields(cls)} | {"description"}
        if set(value) - allowed:
            raise ValueError("unknown obligation fields")
        payload = dict(value)
        payload["kind"] = ObligationKind(payload.get("kind", "other"))
        return cls(**payload)


PredictedObligation = MaterialObligation


@dataclass(frozen=True)
class Plan:
    plan_id: str
    run_id: str
    status: PlanStatus
    obligations: Tuple[PredictedObligation, ...] = ()
    constraints: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "obligations", tuple(self.obligations))
        object.__setattr__(self, "constraints", dict(self.constraints))


@dataclass(frozen=True)
class Provenance:
    provider_id: str
    locator: str
    retrieval_round: int


@dataclass(frozen=True)
class EvidenceItem:
    evidence_id: str
    text: str
    source_ref: str
    provenance: Optional[Provenance] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", dict(self.metadata))


@dataclass(frozen=True)
class EvidenceBundle:
    items: Tuple[EvidenceItem, ...] = ()
    retrieval_round: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "items", tuple(self.items))

    def ids(self) -> FrozenSet[str]:
        return frozenset(item.evidence_id for item in self.items)


class EvidenceMemoryView(Protocol):
    """Canonical read-only memory view consumed by F2 role interfaces."""

    @property
    def items(self) -> Tuple[EvidenceItem, ...]:
        ...

    @property
    def retrieval_round(self) -> int:
        ...

    def ids(self) -> FrozenSet[str]:
        ...

    def evidence_for_obligation(
        self, obligation_id: str
    ) -> Tuple[EvidenceItem, ...]:
        ...


@dataclass(frozen=True)
class SourcePolicy:
    allowed_source_refs: Optional[FrozenSet[str]] = None
    require_locator: bool = True
    require_citations: bool = True

    def __post_init__(self) -> None:
        if self.allowed_source_refs is not None:
            object.__setattr__(
                self, "allowed_source_refs", frozenset(self.allowed_source_refs)
            )


class AuthorityBindingStatus(str, Enum):
    NONE_REQUIRED = "none_required"
    RESOLVED = "resolved"
    UNRESOLVED = "unresolved"
    AMBIGUOUS = "ambiguous"


@dataclass(frozen=True)
class AuthorityBinding:
    """Deterministic binding of a question-grounded phrase to a frozen source."""

    requested_phrase: Optional[str]
    status: AuthorityBindingStatus
    source_id: Optional[str] = None

    def __post_init__(self) -> None:
        if self.status is AuthorityBindingStatus.NONE_REQUIRED:
            if self.requested_phrase is not None or self.source_id is not None:
                raise ValueError("unrequested authority cannot bind a source")
        elif not self.requested_phrase:
            raise ValueError("authority binding requires a requested phrase")
        if (self.status is AuthorityBindingStatus.RESOLVED) != bool(self.source_id):
            raise ValueError("only resolved authority may contain a source ID")


@dataclass(frozen=True)
class Discrepancy:
    discrepancy_id: str
    kind: DiscrepancyKind
    hard: bool = True


@dataclass(frozen=True)
class GroundedDiscrepancy:
    """A model-judged semantic conflict grounded to current evidence units.

    Identity is deliberately absent: runtime code derives discrepancy IDs
    only after validating these references against the current snapshot.
    """

    evidence_ids: Tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "evidence_ids", tuple(self.evidence_ids))


@dataclass(frozen=True)
class VerificationObservation:
    """Separate semantic coverage from source/provenance validity."""

    obligation_id: str
    coverage: EvidenceCoverage
    source_validity: SourceValidity
    evidence_ids: Tuple[str, ...] = ()
    discrepancy_ids: Tuple[str, ...] = ()
    discrepancies: Tuple[GroundedDiscrepancy, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "evidence_ids", tuple(self.evidence_ids))
        object.__setattr__(self, "discrepancy_ids", tuple(self.discrepancy_ids))
        object.__setattr__(self, "discrepancies", tuple(self.discrepancies))


def derive_preverification_status(
    expected_obligation_ids: Sequence[str],
    observations: Sequence[VerificationObservation],
    uncovered_obligation_ids: Sequence[str],
    unresolved_discrepancy_ids: Sequence[str],
) -> VerificationStatus:
    """Derive READY only after structural and reference validation succeeds.

    Evidence-reference validity is deliberately a validation precondition, not
    a boolean input: an invalid reference is a contract failure and must never
    be reduced to NOT_READY.
    """

    expected = tuple(expected_obligation_ids)
    observed = tuple(observation.obligation_id for observation in observations)
    ready = (
        bool(expected)
        and len(expected) == len(set(expected))
        and len(observed) == len(expected)
        and len(observed) == len(set(observed))
        and set(observed) == set(expected)
        and not uncovered_obligation_ids
        and not unresolved_discrepancy_ids
        and all(
            observation.coverage is EvidenceCoverage.COVERED
            and observation.source_validity is SourceValidity.VALID
            and not observation.discrepancy_ids
            for observation in observations
        )
    )
    return VerificationStatus.READY if ready else VerificationStatus.NOT_READY


@dataclass(frozen=True)
class PreVerificationObservation:
    status: VerificationStatus
    observations: Tuple[VerificationObservation, ...] = ()
    uncovered_obligation_ids: Tuple[str, ...] = ()
    unresolved_discrepancy_ids: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "observations", tuple(self.observations))
        object.__setattr__(
            self, "uncovered_obligation_ids", tuple(self.uncovered_obligation_ids)
        )
        object.__setattr__(
            self,
            "unresolved_discrepancy_ids",
            tuple(self.unresolved_discrepancy_ids),
        )

    @property
    def is_ready(self) -> bool:
        """Expose the normalized deterministic status to downstream code."""

        return self.status is VerificationStatus.READY


@dataclass(frozen=True)
class AnswerObservation:
    answer_id: str
    text: str
    citation_evidence_ids: Tuple[str, ...] = ()
    revision_of: Optional[str] = None
    choice_label: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "citation_evidence_ids", tuple(self.citation_evidence_ids)
        )
        if self.choice_label is not None and (
            type(self.choice_label) is not str or not self.choice_label.strip()
        ):
            raise ValueError("choice_label must be non-empty text when provided")


@dataclass(frozen=True)
class AtomicClaim:
    claim_id: str
    text: str
    obligation_ids: Tuple[str, ...] = ()
    evidence_ids: Tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "obligation_ids", tuple(self.obligation_ids))
        object.__setattr__(self, "evidence_ids", tuple(self.evidence_ids))
        object.__setattr__(self, "metadata", dict(self.metadata))


@dataclass(frozen=True)
class ClaimSupportObservation:
    claim_id: str
    support: ClaimSupport
    evidence_ids: Tuple[str, ...] = ()
    discrepancy_ids: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "evidence_ids", tuple(self.evidence_ids))
        object.__setattr__(self, "discrepancy_ids", tuple(self.discrepancy_ids))


@dataclass(frozen=True)
class PostVerificationObservation:
    status: PostVerificationStatus
    claim_observations: Tuple[ClaimSupportObservation, ...] = ()
    unresolved_hard_failure_ids: Tuple[str, ...] = ()
    revision_possible: bool = False
    # UNKNOWN is deliberately fail-closed for legacy or incomplete payloads.
    answer_coverage: AnswerCoverage = AnswerCoverage.UNKNOWN
    unaddressed_obligation_ids: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "claim_observations", tuple(self.claim_observations)
        )
        object.__setattr__(
            self,
            "unresolved_hard_failure_ids",
            tuple(self.unresolved_hard_failure_ids),
        )
        object.__setattr__(
            self,
            "unaddressed_obligation_ids",
            tuple(self.unaddressed_obligation_ids),
        )


@dataclass(frozen=True)
class ProviderError:
    stage: str
    provider_id: str
    code: str
    retryable: bool
    attempt: int
    safe_message: str


@dataclass(frozen=True)
class RetrievalResult:
    """Canonical provider-neutral result for one retrieval round."""

    items: Tuple[EvidenceItem, ...] = ()
    retrieval_round: int = 0
    error: Optional[ProviderError] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "items", tuple(self.items))


class RetrievalMode(str, Enum):
    INITIAL = "initial"
    CORRECTIVE = "corrective"


@dataclass(frozen=True)
class RetrievalBudget:
    initial_retrieval_limit: int = 1
    corrective_retrieval_limit: int = 1
    initial_retrievals_used: int = 0
    corrective_retrievals_used: int = 0

    def is_well_formed(self) -> bool:
        values = (self.initial_retrieval_limit, self.corrective_retrieval_limit,
                  self.initial_retrievals_used, self.corrective_retrievals_used)
        return (all(type(value) is int and 0 <= value <= 1 for value in values)
                and self.initial_retrievals_used <= self.initial_retrieval_limit
                and self.corrective_retrievals_used <= self.corrective_retrieval_limit
                and self.corrective_retrievals_used <= self.initial_retrievals_used)

    @property
    def next_mode(self) -> RetrievalMode:
        return RetrievalMode.INITIAL if self.initial_retrievals_used == 0 else RetrievalMode.CORRECTIVE

    def can_retrieve(self, mode: RetrievalMode) -> bool:
        if not self.is_well_formed() or not isinstance(mode, RetrievalMode):
            return False
        if mode is RetrievalMode.INITIAL:
            return self.initial_retrievals_used < self.initial_retrieval_limit
        return (self.initial_retrievals_used == 1
                and self.corrective_retrievals_used < self.corrective_retrieval_limit)

    def consume(self, mode: RetrievalMode) -> RetrievalBudget:
        if not self.can_retrieve(mode):
            raise ValueError("retrieval role budget exhausted or malformed")
        if mode is RetrievalMode.INITIAL:
            return replace(self, initial_retrievals_used=self.initial_retrievals_used + 1)
        return replace(self, corrective_retrievals_used=self.corrective_retrievals_used + 1)


@dataclass(frozen=True)
class BudgetState:
    retrieval_rounds_used: int = 0
    retrieval_rounds_limit: int = 0
    revision_attempts_used: int = 0
    revision_attempts_limit: int = 0
    model_calls_used: int = 0
    model_calls_limit: Optional[int] = None
    no_progress_steps: int = 0
    no_progress_limit: int = 3
    retrieval: Optional[RetrievalBudget] = None

    def __post_init__(self) -> None:
        # Legacy totals are accepted for archived fixtures, but can never grant
        # a second correction. Canonical callers supply the explicit role budget.
        if self.retrieval is None:
            valid_totals = (type(self.retrieval_rounds_used) is int
                            and type(self.retrieval_rounds_limit) is int)
            if valid_totals:
                role_budget = RetrievalBudget(
                    initial_retrieval_limit=int(self.retrieval_rounds_limit > 0),
                    corrective_retrieval_limit=int(self.retrieval_rounds_limit > 1),
                    initial_retrievals_used=min(self.retrieval_rounds_used, 1),
                    corrective_retrievals_used=max(0, self.retrieval_rounds_used - 1),
                )
            else:
                role_budget = RetrievalBudget(initial_retrieval_limit=-1)
            object.__setattr__(self, "retrieval", role_budget)

    @property
    def retrieval_rounds_remaining(self) -> int:
        role_remaining = (self.retrieval.initial_retrieval_limit
                          + self.retrieval.corrective_retrieval_limit
                          - self.retrieval.initial_retrievals_used
                          - self.retrieval.corrective_retrievals_used)
        return max(0, min(self.retrieval_rounds_limit - self.retrieval_rounds_used, role_remaining))

    @property
    def revision_attempts_remaining(self) -> int:
        return max(0, self.revision_attempts_limit - self.revision_attempts_used)

    @property
    def model_calls_remaining(self) -> Optional[int]:
        if self.model_calls_limit is None:
            return None
        return max(0, self.model_calls_limit - self.model_calls_used)

    def is_well_formed(self) -> bool:
        if (not isinstance(self.retrieval, RetrievalBudget)
                or not self.retrieval.is_well_formed()
                or self.retrieval_rounds_used != (self.retrieval.initial_retrievals_used
                                                 + self.retrieval.corrective_retrievals_used)):
            return False
        integer_fields = (
            self.retrieval_rounds_used,
            self.retrieval_rounds_limit,
            self.revision_attempts_used,
            self.revision_attempts_limit,
            self.model_calls_used,
            self.no_progress_steps,
            self.no_progress_limit,
        )
        if any(type(value) is not int for value in integer_fields):
            return False
        if self.model_calls_limit is not None and type(self.model_calls_limit) is not int:
            return False
        non_negative = (
            self.retrieval_rounds_used >= 0
            and self.retrieval_rounds_limit >= 0
            and self.revision_attempts_used >= 0
            and self.revision_attempts_limit >= 0
            and self.model_calls_used >= 0
            and self.no_progress_steps >= 0
            and self.no_progress_limit >= 0
        )
        within_limits = (
            self.retrieval_rounds_used <= self.retrieval_rounds_limit
            and self.revision_attempts_used <= self.revision_attempts_limit
            and self.no_progress_steps <= self.no_progress_limit
        )
        model_limit_ok = self.model_calls_limit is None or (
            self.model_calls_limit >= 0
            and self.model_calls_used <= self.model_calls_limit
        )
        return non_negative and within_limits and model_limit_ok

    def can_retrieve(self, mode: Optional[RetrievalMode] = None) -> bool:
        return (
            self.is_well_formed()
            and self.retrieval_rounds_used < self.retrieval_rounds_limit
            and self.no_progress_steps < self.no_progress_limit
            and self.retrieval.can_retrieve(mode or self.retrieval.next_mode)
        )

    def can_revise(self) -> bool:
        return (
            self.is_well_formed()
            and self.revision_attempts_used < self.revision_attempts_limit
            and self.no_progress_steps < self.no_progress_limit
        )

    def can_model_call(self) -> bool:
        return (
            self.is_well_formed()
            and self.no_progress_steps < self.no_progress_limit
            and (
                self.model_calls_limit is None
                or self.model_calls_used < self.model_calls_limit
            )
        )

    def consume_retrieval(self, mode: Optional[RetrievalMode] = None) -> "BudgetState":
        mode = mode or self.retrieval.next_mode
        if not self.can_retrieve(mode):
            raise ValueError("retrieval budget exhausted or malformed")
        return BudgetState(
            retrieval=self.retrieval.consume(mode),
            retrieval_rounds_used=self.retrieval_rounds_used + 1,
            retrieval_rounds_limit=self.retrieval_rounds_limit,
            revision_attempts_used=self.revision_attempts_used,
            revision_attempts_limit=self.revision_attempts_limit,
            model_calls_used=self.model_calls_used,
            model_calls_limit=self.model_calls_limit,
            no_progress_steps=self.no_progress_steps,
            no_progress_limit=self.no_progress_limit,
        )

    def consume_revision(self) -> "BudgetState":
        if not self.can_revise():
            raise ValueError("revision budget exhausted or malformed")
        return BudgetState(
            retrieval=self.retrieval,
            retrieval_rounds_used=self.retrieval_rounds_used,
            retrieval_rounds_limit=self.retrieval_rounds_limit,
            revision_attempts_used=self.revision_attempts_used + 1,
            revision_attempts_limit=self.revision_attempts_limit,
            model_calls_used=self.model_calls_used,
            model_calls_limit=self.model_calls_limit,
            no_progress_steps=self.no_progress_steps,
            no_progress_limit=self.no_progress_limit,
        )

    def consume_model_call(self) -> "BudgetState":
        if not self.can_model_call():
            raise ValueError("model-call ceiling exhausted or malformed")
        return BudgetState(
            retrieval=self.retrieval,
            retrieval_rounds_used=self.retrieval_rounds_used,
            retrieval_rounds_limit=self.retrieval_rounds_limit,
            revision_attempts_used=self.revision_attempts_used,
            revision_attempts_limit=self.revision_attempts_limit,
            model_calls_used=self.model_calls_used + 1,
            model_calls_limit=self.model_calls_limit,
            no_progress_steps=self.no_progress_steps,
            no_progress_limit=self.no_progress_limit,
        )

    def record_progress(self, progressed: bool) -> "BudgetState":
        next_no_progress = 0 if progressed else self.no_progress_steps + 1
        return BudgetState(
            retrieval=self.retrieval,
            retrieval_rounds_used=self.retrieval_rounds_used,
            retrieval_rounds_limit=self.retrieval_rounds_limit,
            revision_attempts_used=self.revision_attempts_used,
            revision_attempts_limit=self.revision_attempts_limit,
            model_calls_used=self.model_calls_used,
            model_calls_limit=self.model_calls_limit,
            no_progress_steps=next_no_progress,
            no_progress_limit=self.no_progress_limit,
        )


@dataclass(frozen=True)
class RunManifest:
    run_id: str
    schema_version: str
    policy_id: str


@dataclass(frozen=True)
class TraceEvent:
    step: int
    phase_before: RuntimePhase
    phase_after: RuntimePhase
    action: Optional[ActionKind]
    reason_code: str
    backend_id: Optional[str] = None
    guard_passed: bool = True
    progressed: Optional[bool] = None
    provider_error: Optional[ProviderError] = None
    telemetry: Optional[PolicyTelemetry] = None


@dataclass(frozen=True)
class RuntimeTrace:
    events: Tuple[TraceEvent, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "events", tuple(self.events))

    def append(self, event: TraceEvent) -> "RuntimeTrace":
        return RuntimeTrace(events=self.events + (event,))


@dataclass(frozen=True)
class ControllerState:
    manifest: RunManifest
    question: RuntimeQuestion
    plan: Plan
    evidence: EvidenceBundle
    budget: BudgetState
    phase: RuntimePhase
    pre_verification: Optional[PreVerificationObservation] = None
    answer: Optional[AnswerObservation] = None
    claims: Tuple[AtomicClaim, ...] = ()
    post_verification: Optional[PostVerificationObservation] = None
    source_policy: SourcePolicy = field(default_factory=SourcePolicy)
    authority_bindings: Mapping[str, AuthorityBinding] = field(default_factory=dict)
    trace: RuntimeTrace = field(default_factory=RuntimeTrace)
    last_error: Optional[ProviderError] = None
    terminal_reason: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "claims", tuple(self.claims))
        object.__setattr__(self, "authority_bindings", MappingProxyType(dict(self.authority_bindings)))

    def to_dict(self) -> dict[str, Any]:
        return _encode(self)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ControllerState":
        return _decode_controller_state(value)


@dataclass(frozen=True)
class DecisionProposal:
    action: Optional[ActionKind]
    backend_id: str
    reason_code: str = "unspecified"
    target_obligation_ids: Tuple[str, ...] = ()
    target_claim_ids: Tuple[str, ...] = ()
    scores: Mapping[str, float] = field(default_factory=dict)
    probabilities: Mapping[str, float] = field(default_factory=dict)
    status: ProposalStatus = ProposalStatus.READY
    error: Optional[ProviderError] = None
    telemetry: Optional[PolicyTelemetry] = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "target_obligation_ids", tuple(self.target_obligation_ids)
        )
        object.__setattr__(self, "target_claim_ids", tuple(self.target_claim_ids))
        object.__setattr__(self, "scores", dict(self.scores))
        object.__setattr__(self, "probabilities", dict(self.probabilities))

    def to_dict(self) -> dict[str, Any]:
        return _encode(self)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "DecisionProposal":
        return _decode_decision_proposal(value)


@dataclass(frozen=True)
class GuardResult:
    allowed: bool
    reason_code: str


@dataclass(frozen=True)
class ControllerDecision:
    proposal: DecisionProposal
    valid_actions: FrozenSet[ActionKind]
    approved_action: Optional[ActionKind]
    guard_passed: bool
    reason_code: str
    next_phase: RuntimePhase
    fallback_used: bool = False
    provider_error: Optional[ProviderError] = None
    telemetry: Optional[PolicyTelemetry] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "valid_actions", frozenset(self.valid_actions))


@dataclass(frozen=True)
class ObligationDecisionSummary:
    """Minimal obligation status exposed to a decision backend.

    This projection intentionally contains identifiers and normalized
    observations only.  It does not expose evidence text, answer text, or
    evaluator/reference data.
    """

    obligation_id: str
    coverage: EvidenceCoverage
    source_validity: SourceValidity
    evidence_ids: Tuple[str, ...] = ()
    discrepancy_ids: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "evidence_ids", tuple(self.evidence_ids))
        object.__setattr__(self, "discrepancy_ids", tuple(self.discrepancy_ids))


@dataclass(frozen=True)
class DecisionView:
    """Canonical, provider-neutral projection used for action selection."""

    phase: RuntimePhase
    valid_actions: FrozenSet[ActionKind]
    obligation_summaries: Tuple[ObligationDecisionSummary, ...] = ()
    pre_status: Optional[VerificationStatus] = None
    pre_ready: bool = False
    post_verification: Optional[PostVerificationObservation] = None
    answer_exists: bool = False
    claims_exist: bool = False
    budget: BudgetState = field(default_factory=BudgetState)
    prior_action: Optional[ActionKind] = None
    no_progress_steps: int = 0
    last_error: Optional[ProviderError] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "valid_actions", frozenset(self.valid_actions))
        object.__setattr__(
            self, "obligation_summaries", tuple(self.obligation_summaries)
        )

    def to_dict(self) -> dict[str, Any]:
        return _encode(self)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "DecisionView":
        return _decode_decision_view(value)


class ObligationPlanner(Protocol):
    def plan(self, question: RuntimeQuestion) -> Plan:
        ...


# Backward-compatible F1 spelling.  The canonical name is ObligationPlanner.
Planner = ObligationPlanner


class Retriever(Protocol):
    def retrieve(
        self,
        question: RuntimeQuestion,
        plan: Plan,
        target_obligation_ids: Tuple[str, ...],
        memory: EvidenceMemoryView,
        source_policy: Optional[SourcePolicy] = None,
    ) -> RetrievalResult:
        ...


class ObservationAwareRetriever(Protocol):
    """Optional retrieval boundary with controller-reserved role and verified gaps."""

    def retrieve_with_observation(
        self, question: RuntimeQuestion, plan: Plan, memory: EvidenceMemoryView,
        source_policy: SourcePolicy, *, mode: RetrievalMode,
        observation: Optional[PreVerificationObservation],
    ) -> RetrievalResult:
        ...


class PreVerifier(Protocol):
    def verify(
        self,
        plan: Plan,
        memory: EvidenceMemoryView,
        source_policy: SourcePolicy,
    ) -> PreVerificationObservation:
        ...


class Generator(Protocol):
    def generate(
        self,
        question: RuntimeQuestion,
        plan: Plan,
        memory: EvidenceMemoryView,
        pre_verification: Optional[PreVerificationObservation] = None,
        answer: Optional[AnswerObservation] = None,
        revision_claim_ids: Tuple[str, ...] = (),
        choice_task: Optional[MultipleChoiceTask] = None,
        revision_post: Optional[PostVerificationObservation] = None,
        source_policy: Optional[SourcePolicy] = None,
    ) -> AnswerObservation:
        ...


class ClaimDecomposer(Protocol):
    def decompose(
        self, plan: Plan, answer: AnswerObservation
    ) -> Tuple[AtomicClaim, ...]:
        ...


class PostVerifier(Protocol):
    def verify(
        self,
        question: RuntimeQuestion,
        plan: Plan,
        memory: EvidenceMemoryView,
        answer: AnswerObservation,
        claims: Tuple[AtomicClaim, ...],
    ) -> PostVerificationObservation:
        ...


class DecisionPolicy(Protocol):
    backend_id: str

    def propose(
        self, view: DecisionView, valid_actions: FrozenSet[ActionKind]
    ) -> DecisionProposal:
        ...


class DecisionViewPolicy(Protocol):
    """Equivalent spelling of the view-only policy boundary."""

    backend_id: str

    def propose_view(
        self, view: DecisionView, valid_actions: FrozenSet[ActionKind]
    ) -> DecisionProposal:
        ...


class ActionExecutor(Protocol):
    def execute(
        self,
        state: ControllerState,
        decision: ControllerDecision,
        progressed: Optional[bool] = True,
    ) -> ControllerState:
        ...


def _encode(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        return {item.name: _encode(getattr(value, item.name)) for item in fields(value)}
    if isinstance(value, Mapping):
        return {str(key): _encode(item) for key, item in value.items()}
    if isinstance(value, (tuple, list, set, frozenset)):
        iterable = value
        if isinstance(value, (set, frozenset)):
            iterable = sorted(value, key=lambda item: str(item))
        return [_encode(item) for item in iterable]
    return value


def _decode_provider_error(value: Optional[Mapping[str, Any]]) -> Optional[ProviderError]:
    if value is None:
        return None
    return ProviderError(
        stage=str(value["stage"]),
        provider_id=str(value["provider_id"]),
        code=str(value["code"]),
        retryable=bool(value["retryable"]),
        attempt=int(value["attempt"]),
        safe_message=str(value["safe_message"]),
    )


def _decode_policy_telemetry(
    value: Optional[Mapping[str, Any]],
) -> Optional[PolicyTelemetry]:
    if value is None:
        return None
    request_status = value.get("request_status")
    return PolicyTelemetry(
        requested_model=value.get("requested_model"),
        returned_model=value.get("returned_model"),
        usage=(
            None
            if value.get("usage") is None
            else dict(value.get("usage", {}))
        ),
        latency_ms=value.get("latency_ms"),
        request_status=(
            None
            if request_status is None
            else PolicyRequestStatus(request_status)
        ),
        confidence=value.get("confidence"),
    )


def _decode_provenance(value: Optional[Mapping[str, Any]]) -> Optional[Provenance]:
    if value is None:
        return None
    return Provenance(
        provider_id=str(value["provider_id"]),
        locator=str(value["locator"]),
        retrieval_round=int(value["retrieval_round"]),
    )


def _decode_question(value: Mapping[str, Any]) -> RuntimeQuestion:
    return RuntimeQuestion(
        run_id=str(value["run_id"]),
        question_text=str(value["question_text"]),
        metadata=dict(value.get("metadata", {})),
    )


def _decode_obligation(value: Mapping[str, Any]) -> PredictedObligation:
    return MaterialObligation.from_dict(value)


def _decode_plan(value: Mapping[str, Any]) -> Plan:
    return Plan(
        plan_id=str(value["plan_id"]),
        run_id=str(value["run_id"]),
        status=PlanStatus(value["status"]),
        obligations=tuple(_decode_obligation(item) for item in value["obligations"]),
        constraints=dict(value.get("constraints", {})),
    )


def _decode_evidence_item(value: Mapping[str, Any]) -> EvidenceItem:
    return EvidenceItem(
        evidence_id=str(value["evidence_id"]),
        text=str(value["text"]),
        source_ref=str(value["source_ref"]),
        provenance=_decode_provenance(value.get("provenance")),
        metadata=dict(value.get("metadata", {})),
    )


def _decode_evidence_bundle(value: Mapping[str, Any]) -> EvidenceBundle:
    return EvidenceBundle(
        items=tuple(_decode_evidence_item(item) for item in value["items"]),
        retrieval_round=int(value["retrieval_round"]),
    )


def _decode_verification_observation(
    value: Mapping[str, Any],
) -> VerificationObservation:
    return VerificationObservation(
        obligation_id=str(value["obligation_id"]),
        coverage=EvidenceCoverage(value["coverage"]),
        source_validity=SourceValidity(value["source_validity"]),
        evidence_ids=tuple(value.get("evidence_ids", ())),
        discrepancy_ids=tuple(value.get("discrepancy_ids", ())),
        discrepancies=tuple(GroundedDiscrepancy(tuple(item["evidence_ids"]))
                            for item in value.get("discrepancies", ())),
    )


def _decode_pre_verification(
    value: Optional[Mapping[str, Any]],
) -> Optional[PreVerificationObservation]:
    if value is None:
        return None
    return PreVerificationObservation(
        status=VerificationStatus(value["status"]),
        observations=tuple(
            _decode_verification_observation(item) for item in value["observations"]
        ),
        uncovered_obligation_ids=tuple(value.get("uncovered_obligation_ids", ())),
        unresolved_discrepancy_ids=tuple(
            value.get("unresolved_discrepancy_ids", ())
        ),
    )


def _decode_answer(
    value: Optional[Mapping[str, Any]],
) -> Optional[AnswerObservation]:
    if value is None:
        return None
    return AnswerObservation(
        answer_id=str(value["answer_id"]),
        text=str(value["text"]),
        citation_evidence_ids=tuple(value.get("citation_evidence_ids", ())),
        revision_of=value.get("revision_of"),
        choice_label=value.get("choice_label"),
    )


def _decode_claim(value: Mapping[str, Any]) -> AtomicClaim:
    return AtomicClaim(
        claim_id=str(value["claim_id"]),
        text=str(value["text"]),
        obligation_ids=tuple(value.get("obligation_ids", ())),
        evidence_ids=tuple(value.get("evidence_ids", ())),
        metadata=dict(value.get("metadata", {})),
    )


def _decode_claim_support(
    value: Mapping[str, Any],
) -> ClaimSupportObservation:
    return ClaimSupportObservation(
        claim_id=str(value["claim_id"]),
        support=ClaimSupport(value["support"]),
        evidence_ids=tuple(value.get("evidence_ids", ())),
        discrepancy_ids=tuple(value.get("discrepancy_ids", ())),
    )


def _decode_post_verification(
    value: Optional[Mapping[str, Any]],
) -> Optional[PostVerificationObservation]:
    if value is None:
        return None
    if "contract_version" in value:
        from .post_decision import canonical_from_dict
        return canonical_from_dict(dict(value))
    return PostVerificationObservation(
        status=PostVerificationStatus(value["status"]),
        claim_observations=tuple(
            _decode_claim_support(item) for item in value["claim_observations"]
        ),
        unresolved_hard_failure_ids=tuple(
            value.get("unresolved_hard_failure_ids", ())
        ),
        revision_possible=bool(value["revision_possible"]),
        answer_coverage=AnswerCoverage(
            value.get("answer_coverage", AnswerCoverage.UNKNOWN.value)
        ),
        unaddressed_obligation_ids=tuple(
            value.get("unaddressed_obligation_ids", ())
        ),
    )


def _decode_obligation_decision_summary(
    value: Mapping[str, Any],
) -> ObligationDecisionSummary:
    return ObligationDecisionSummary(
        obligation_id=str(value["obligation_id"]),
        coverage=EvidenceCoverage(value["coverage"]),
        source_validity=SourceValidity(value["source_validity"]),
        evidence_ids=tuple(value.get("evidence_ids", ())),
        discrepancy_ids=tuple(value.get("discrepancy_ids", ())),
    )


def _decode_decision_view(value: Mapping[str, Any]) -> DecisionView:
    prior_action = value.get("prior_action")
    pre_status = value.get("pre_status")
    return DecisionView(
        phase=RuntimePhase(value["phase"]),
        valid_actions=frozenset(
            ActionKind(action) for action in value.get("valid_actions", ())
        ),
        obligation_summaries=tuple(
            _decode_obligation_decision_summary(item)
            for item in value.get("obligation_summaries", ())
        ),
        pre_status=(None if pre_status is None else VerificationStatus(pre_status)),
        pre_ready=bool(value.get("pre_ready", False)),
        post_verification=_decode_post_verification(
            value.get("post_verification")
        ),
        answer_exists=bool(value.get("answer_exists", False)),
        claims_exist=bool(value.get("claims_exist", False)),
        budget=_decode_budget(value["budget"]),
        prior_action=(
            None if prior_action is None else ActionKind(prior_action)
        ),
        no_progress_steps=int(value.get("no_progress_steps", 0)),
        last_error=_decode_provider_error(value.get("last_error")),
    )


def _decode_budget(value: Mapping[str, Any]) -> BudgetState:
    return BudgetState(
        retrieval=(None if value.get("retrieval") is None
                   else RetrievalBudget(**value["retrieval"])),
        retrieval_rounds_used=int(value["retrieval_rounds_used"]),
        retrieval_rounds_limit=int(value["retrieval_rounds_limit"]),
        revision_attempts_used=int(value["revision_attempts_used"]),
        revision_attempts_limit=int(value["revision_attempts_limit"]),
        model_calls_used=int(value["model_calls_used"]),
        model_calls_limit=(
            None
            if value.get("model_calls_limit") is None
            else int(value["model_calls_limit"])
        ),
        no_progress_steps=int(value["no_progress_steps"]),
        no_progress_limit=int(value["no_progress_limit"]),
    )


def _decode_source_policy(value: Mapping[str, Any]) -> SourcePolicy:
    allowed = value.get("allowed_source_refs")
    return SourcePolicy(
        allowed_source_refs=None if allowed is None else frozenset(allowed),
        require_locator=bool(value["require_locator"]),
        require_citations=bool(value["require_citations"]),
    )


def _decode_trace(value: Mapping[str, Any]) -> RuntimeTrace:
    events = []
    for item in value["events"]:
        action = (
            None
            if item.get("action") is None
            else ActionKind(item["action"])
        )
        events.append(
            TraceEvent(
                step=int(item["step"]),
                phase_before=RuntimePhase(item["phase_before"]),
                phase_after=RuntimePhase(item["phase_after"]),
                action=action,
                reason_code=str(item["reason_code"]),
                backend_id=item.get("backend_id"),
                guard_passed=bool(item["guard_passed"]),
                progressed=item.get("progressed"),
                provider_error=_decode_provider_error(item.get("provider_error")),
                telemetry=_decode_policy_telemetry(item.get("telemetry")),
            )
        )
    return RuntimeTrace(events=tuple(events))


def _decode_controller_state(value: Mapping[str, Any]) -> ControllerState:
    manifest_value = value["manifest"]
    manifest = RunManifest(
        run_id=str(manifest_value["run_id"]),
        schema_version=str(manifest_value["schema_version"]),
        policy_id=str(manifest_value["policy_id"]),
    )
    return ControllerState(
        manifest=manifest,
        question=_decode_question(value["question"]),
        plan=_decode_plan(value["plan"]),
        evidence=_decode_evidence_bundle(value["evidence"]),
        budget=_decode_budget(value["budget"]),
        phase=RuntimePhase(value["phase"]),
        pre_verification=_decode_pre_verification(value.get("pre_verification")),
        answer=_decode_answer(value.get("answer")),
        claims=tuple(_decode_claim(item) for item in value.get("claims", ())),
        post_verification=_decode_post_verification(
            value.get("post_verification")
        ),
        source_policy=_decode_source_policy(value["source_policy"]),
        authority_bindings={key: AuthorityBinding(
            item.get("requested_phrase"), AuthorityBindingStatus(item["status"]),
            item.get("source_id")) for key, item in value.get("authority_bindings", {}).items()},
        trace=_decode_trace(value["trace"]),
        last_error=_decode_provider_error(value.get("last_error")),
        terminal_reason=value.get("terminal_reason"),
    )


def _decode_decision_proposal(value: Mapping[str, Any]) -> DecisionProposal:
    action_value = value.get("action")
    return DecisionProposal(
        action=None if action_value is None else ActionKind(action_value),
        backend_id=str(value["backend_id"]),
        reason_code=str(value.get("reason_code", "unspecified")),
        target_obligation_ids=tuple(value.get("target_obligation_ids", ())),
        target_claim_ids=tuple(value.get("target_claim_ids", ())),
        scores=dict(value.get("scores", {})),
        probabilities=dict(value.get("probabilities", {})),
        status=ProposalStatus(value.get("status", ProposalStatus.READY.value)),
        error=_decode_provider_error(value.get("error")),
        telemetry=_decode_policy_telemetry(value.get("telemetry")),
    )


def serialize_controller_state(state: ControllerState) -> dict[str, Any]:
    return state.to_dict()


def deserialize_controller_state(value: Mapping[str, Any]) -> ControllerState:
    return ControllerState.from_dict(value)


def serialize_decision_proposal(proposal: DecisionProposal) -> dict[str, Any]:
    return proposal.to_dict()


def deserialize_decision_proposal(
    value: Mapping[str, Any],
) -> DecisionProposal:
    return DecisionProposal.from_dict(value)


def serialize_decision_view(view: DecisionView) -> dict[str, Any]:
    return view.to_dict()


def deserialize_decision_view(value: Mapping[str, Any]) -> DecisionView:
    return DecisionView.from_dict(value)
