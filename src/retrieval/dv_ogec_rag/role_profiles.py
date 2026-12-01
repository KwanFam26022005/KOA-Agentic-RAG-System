"""Explicit, data-independent role semantics approved for I5 construction."""
from dataclasses import dataclass
from enum import Enum

from .contracts import Plan, PlanStatus, VerificationStatus


@dataclass(frozen=True)
class PreControlReadinessReceipt:
    """Campaign-only minimal downstream input; not verifier observations.

    The guard checks the actual arm-specific state before this receipt is made.
    No semantic coverage, witness selection or source verdict is fabricated.
    """
    status: VerificationStatus = VerificationStatus.READY

    def __post_init__(self):
        if self.status is not VerificationStatus.READY:
            raise ValueError("downstream receipt requires an already authorized pre-gate")


class PlanProfile(str, Enum):
    REQUIRED = "REQUIRED"
    OPTIONAL_POSTHOC = "OPTIONAL_POSTHOC"
    FORBIDDEN = "FORBIDDEN"


class VerificationProfile(str, Enum):
    OBLIGATION_AWARE = "OBLIGATION_AWARE"
    ATOMIC_ONLY = "ATOMIC_ONLY"


def require_plan_profile(plan, profile):
    if not isinstance(profile, PlanProfile):
        raise ValueError("explicit plan profile required")
    if plan is None:
        if profile is PlanProfile.REQUIRED:
            raise ValueError("obligation-aware profile requires a real predicted Plan")
        return
    if profile is PlanProfile.FORBIDDEN:
        raise ValueError("planner-free profile cannot consume a Plan")
    if not isinstance(plan, Plan) or plan.status is not PlanStatus.COMPLETE or not plan.obligations:
        raise ValueError("usable predicted Plan required; empty-plan workaround forbidden")


@dataclass(frozen=True)
class GenericGap:
    missing_information: tuple[str, ...]

    def __post_init__(self):
        if (type(self.missing_information) is not tuple or not self.missing_information
                or any(type(x) is not str or not x.strip() for x in self.missing_information)):
            raise ValueError("nonempty immutable generic gap required")


@dataclass(frozen=True)
class GenericSufficiencyObservation:
    sufficient: bool
    missing_information: tuple[str, ...] = ()

    def __post_init__(self):
        if type(self.sufficient) is not bool or type(self.missing_information) is not tuple:
            raise ValueError("typed generic sufficiency observation required")
        if any(type(x) is not str or not x.strip() for x in self.missing_information):
            raise ValueError("invalid generic gap")
        if self.sufficient and self.missing_information:
            raise ValueError("sufficient observation cannot carry a missing gap")


@dataclass(frozen=True)
class ClaimCorrectionTarget:
    target_claim_ids: tuple[str, ...]
    missing_claim_support: tuple[str, ...]

    def __post_init__(self):
        for value in (self.target_claim_ids, self.missing_claim_support):
            if type(value) is not tuple or not value or any(type(x) is not str or not x.strip() for x in value):
                raise ValueError("nonempty immutable claim targets required")
        if len(self.target_claim_ids) != len(self.missing_claim_support) or len(set(self.target_claim_ids)) != len(self.target_claim_ids):
            raise ValueError("inconsistent claim targets")


class GenericGapQueryBuilder:
    version = "i5.generic-gap-query.v1"

    def build(self, question, target):
        if not isinstance(target, GenericGap) or not question.question_text.strip():
            raise ValueError("question and typed GenericGap required")
        return question.question_text + "\nMissing information: " + "; ".join(target.missing_information)


class ClaimCorrectiveQueryBuilder:
    version = "i5.version1-claim-query.v1"

    def build(self, question, target):
        if not isinstance(target, ClaimCorrectionTarget) or not question.question_text.strip():
            raise ValueError("question and typed ClaimCorrectionTarget required")
        return question.question_text + "\nFind support for claims: " + "; ".join(target.missing_claim_support)
