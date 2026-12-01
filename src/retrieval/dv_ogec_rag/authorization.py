"""Explicit authorization inputs; no fabricated plan or verifier observations."""
from dataclasses import dataclass, field
from typing import Mapping

from .contracts import (AnswerObservation, AtomicClaim, AuthorityBinding, BudgetState, EvidenceBundle,
    Plan, PostVerificationObservation, PreVerificationObservation, ProviderError,
    RuntimePhase, SourcePolicy)
from .role_profiles import GenericSufficiencyObservation
from .runner_workflow import WorkflowStep
from .variants import VariantDefinition, get_variant


@dataclass(frozen=True)
class AuthorizationProfile:
    variant: VariantDefinition

    def __post_init__(self):
        if self.variant != get_variant(self.variant.variant_id):
            raise ValueError("authorization requires frozen adjudicated variant")

    @property
    def canonical_full(self):
        return self.variant.variant_id in {
            "METHOD_FULL_DVOGEC", "METHOD_ABL_GENERIC_CORRECTION"}


@dataclass(frozen=True)
class ProfileAuthorizationState:
    profile: AuthorizationProfile
    step: WorkflowStep
    phase: RuntimePhase
    budget: BudgetState
    evidence: EvidenceBundle
    plan: Plan | None = None
    pre_verification: PreVerificationObservation | None = None
    generic: GenericSufficiencyObservation | None = None
    answer: AnswerObservation | None = None
    claims: tuple[AtomicClaim, ...] = ()
    post_verification: PostVerificationObservation | None = None
    source_policy: SourcePolicy = field(default_factory=SourcePolicy)
    authority_bindings: Mapping[str, AuthorityBinding] = field(default_factory=dict)
    last_error: ProviderError | None = None
    new_evidence: bool = False
