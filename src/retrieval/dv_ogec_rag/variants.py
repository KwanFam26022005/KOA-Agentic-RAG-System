"""Researcher-approved I5 component definitions; no execution or evaluator access.

Registry identity is part of effective configuration, not an implicit default.
VERSION1 and GENERIC_GAP are separate workflows, not weakened DV-OGEC plans.
"""
from dataclasses import asdict, dataclass, replace
from enum import Enum
from types import MappingProxyType


class PlannerTiming(str, Enum):
    OFF = "OFF"
    PRE_GENERATION = "PRE_GENERATION"
    POST_GENERATION = "POST_GENERATION"


class CorrectionKind(str, Enum):
    NONE = "NONE"
    OBLIGATION_TARGETED_CORRECTION = "OBLIGATION_TARGETED_CORRECTION"
    GENERIC_CORRECTION = "GENERIC_CORRECTION"
    GENERIC_GAP = "GENERIC_GAP"
    VERSION1_CLAIM_TRIGGERED = "VERSION1_CLAIM_TRIGGERED"


class EvidenceGate(str, Enum):
    NONE = "NONE"
    PRE_GENERATION = "PRE_GENERATION"
    DUAL = "DUAL"
    POST_GENERATION_EVIDENCE_POLICY = "POST_GENERATION_EVIDENCE_POLICY"


@dataclass(frozen=True)
class VariantDefinition:
    variant_id: str
    planner_timing: PlannerTiming
    planner_input: str
    evidence_obligation_mapper: bool
    typed_obligation_state: bool
    source_aware_obligation_state: bool
    pre_generation_verification: bool
    generic_sufficiency_judge: bool
    generic_gap_state: bool
    claim_decomposer: bool
    atomic_post_verifier: bool
    obligation_answer_completeness: bool
    correction_strategy: CorrectionKind
    corrective_retrieval_limit: int
    evidence_gate: EvidenceGate
    abstention: bool
    revise_after_new_evidence: bool = False
    initial_retrieval_limit: int = 1
    schema_version: str = "i5.variant.v1"
    post_verification_revision: bool = False

    def __post_init__(self):
        if not isinstance(self.planner_timing, PlannerTiming):
            raise ValueError("explicit planner timing required")
        if not isinstance(self.correction_strategy, CorrectionKind) or not isinstance(self.evidence_gate, EvidenceGate):
            raise ValueError("explicit correction strategy and evidence gate required")
        if self.initial_retrieval_limit != 1 or type(self.corrective_retrieval_limit) is not int or self.corrective_retrieval_limit not in (0, 1):
            raise ValueError("variant retrieval limits must be initial=1, corrective<=1")
        planned = self.planner_timing is not PlannerTiming.OFF
        if self.planner_input != ("QUESTION_ONLY" if planned else "NONE"):
            raise ValueError("planner may only consume question-side input")
        if (self.typed_obligation_state or self.evidence_obligation_mapper
                or self.source_aware_obligation_state or self.obligation_answer_completeness) and not planned:
            raise ValueError("obligation components require a predicted obligation planner")
        if self.source_aware_obligation_state and not self.typed_obligation_state:
            raise ValueError("source-aware obligations require typed state")
        if self.generic_sufficiency_judge != self.generic_gap_state:
            raise ValueError("generic judge and gap state must be paired")
        matched = self.variant_id == "MATCHED_GENERIC_PRESTATE"
        if self.generic_gap_state and ((planned and not matched) or self.evidence_obligation_mapper or self.typed_obligation_state):
            raise ValueError("generic gap must not inherit obligation state")
        if matched and (self.planner_timing is not PlannerTiming.PRE_GENERATION
                        or not self.obligation_answer_completeness
                        or not self.post_verification_revision or not self.generic_gap_state):
            raise ValueError("matched comparator requires shared plan and common downstream")
        if self.atomic_post_verifier and not self.claim_decomposer:
            raise ValueError("atomic verification requires claim decomposition")
        if self.obligation_answer_completeness and not self.atomic_post_verifier:
            raise ValueError("answer completeness requires post-verification")
        if self.post_verification_revision and not self.atomic_post_verifier:
            raise ValueError("post-verification revision requires atomic verifier")
        if (self.correction_strategy is CorrectionKind.NONE) != (self.corrective_retrieval_limit == 0):
            raise ValueError("correction strategy and budget disagree")
        if self.correction_strategy in {CorrectionKind.OBLIGATION_TARGETED_CORRECTION, CorrectionKind.GENERIC_CORRECTION} and not self.evidence_obligation_mapper:
            raise ValueError("DV-OGEC correction requires obligation/evidence observations")
        if self.correction_strategy is CorrectionKind.GENERIC_GAP and not self.generic_gap_state:
            raise ValueError("generic-gap correction requires the generic judge")
        if self.correction_strategy is CorrectionKind.VERSION1_CLAIM_TRIGGERED and (planned or self.pre_generation_verification or not self.atomic_post_verifier):
            raise ValueError("Version-1 correction is post-generation and claim-triggered")
        if self.planner_timing is PlannerTiming.POST_GENERATION and (self.pre_generation_verification or not self.revise_after_new_evidence):
            raise ValueError("posthoc planning removes pre-generation gate and supports revision")
        if self.evidence_gate is not EvidenceGate.NONE and not self.abstention:
            raise ValueError("evidence gating requires explicit abstention")

    @property
    def material_obligation_planner(self):
        return self.planner_timing is not PlannerTiming.OFF

    def to_dict(self):
        return {key: value.value if isinstance(value, Enum) else value
                for key, value in asdict(self).items()}


_FULL = VariantDefinition(
    "METHOD_FULL_DVOGEC", PlannerTiming.PRE_GENERATION, "QUESTION_ONLY",
    True, True, True, True, False, False, True, True, True,
    CorrectionKind.OBLIGATION_TARGETED_CORRECTION, 1, EvidenceGate.DUAL, True,
    post_verification_revision=True,
)
_A0 = VariantDefinition(
    "BENCH_A0", PlannerTiming.OFF, "NONE", False, False, False,
    False, False, False, False, False, False, CorrectionKind.NONE, 0,
    EvidenceGate.NONE, False,
)
_A1 = replace(_A0, variant_id="BENCH_A1", generic_sufficiency_judge=True,
              generic_gap_state=True, pre_generation_verification=True)
_A2 = replace(_A1, variant_id="BENCH_A2", correction_strategy=CorrectionKind.GENERIC_GAP,
              corrective_retrieval_limit=1)
_DEFINITIONS = (
    _A0, _A1, _A2,
    replace(_A2, variant_id="BENCH_A3", evidence_gate=EvidenceGate.PRE_GENERATION, abstention=True),
    VariantDefinition(
        "METHOD_VERSION1", PlannerTiming.OFF, "NONE", False, False, False,
        False, False, False, True, True, False, CorrectionKind.VERSION1_CLAIM_TRIGGERED,
        1, EvidenceGate.POST_GENERATION_EVIDENCE_POLICY, True,
    ),
    VariantDefinition(
        "METHOD_GENERIC_GAP", PlannerTiming.OFF, "NONE", False, False, False,
        True, True, True, True, True, False, CorrectionKind.GENERIC_GAP,
        1, EvidenceGate.DUAL, True,
    ),
    _FULL,
    replace(_FULL, variant_id="MATCHED_GENERIC_PRESTATE", evidence_obligation_mapper=False,
            typed_obligation_state=False, source_aware_obligation_state=False,
            generic_sufficiency_judge=True, generic_gap_state=True,
            correction_strategy=CorrectionKind.GENERIC_GAP),
    replace(_FULL, variant_id="METHOD_ABL_GENERIC_CORRECTION", correction_strategy=CorrectionKind.GENERIC_CORRECTION),
    replace(_FULL, variant_id="METHOD_ABL_NO_SOURCE_AWARE", source_aware_obligation_state=False),
    replace(_FULL, variant_id="METHOD_ABL_POSTHOC_PLAN", planner_timing=PlannerTiming.POST_GENERATION,
            pre_generation_verification=False, evidence_gate=EvidenceGate.POST_GENERATION_EVIDENCE_POLICY,
            revise_after_new_evidence=True, post_verification_revision=False),
    replace(_FULL, variant_id="METHOD_ABL_PRE_ONLY", claim_decomposer=False, atomic_post_verifier=False,
            obligation_answer_completeness=False, evidence_gate=EvidenceGate.PRE_GENERATION, post_verification_revision=False),
    replace(_FULL, variant_id="METHOD_ABL_POST_ONLY", pre_generation_verification=False,
            correction_strategy=CorrectionKind.NONE, corrective_retrieval_limit=0,
            evidence_gate=EvidenceGate.POST_GENERATION_EVIDENCE_POLICY),
)
VARIANTS = MappingProxyType({item.variant_id: item for item in _DEFINITIONS})


def get_variant(variant_id: str) -> VariantDefinition:
    try:
        return VARIANTS[variant_id]
    except KeyError as exc:
        raise ValueError(f"unregistered variant: {variant_id}") from exc


class SufficiencyCapability(str, Enum):
    UNSUPPORTED_TASK = "UNSUPPORTED_TASK"
    OBLIGATION_PREVERIFICATION = "OBLIGATION_PREVERIFICATION"
    GENERIC_SUFFICIENCY = "GENERIC_SUFFICIENCY"


# Researcher-adjudicated INPUT_BUNDLE_VERIFICATION capability, not final action.
SUFFICIENCY_CAPABILITIES = MappingProxyType({
    "BENCH_A0": SufficiencyCapability.UNSUPPORTED_TASK,
    "BENCH_A1": SufficiencyCapability.GENERIC_SUFFICIENCY,
    "BENCH_A2": SufficiencyCapability.GENERIC_SUFFICIENCY,
    "BENCH_A3": SufficiencyCapability.GENERIC_SUFFICIENCY,
    "METHOD_VERSION1": SufficiencyCapability.UNSUPPORTED_TASK,
    "METHOD_GENERIC_GAP": SufficiencyCapability.GENERIC_SUFFICIENCY,
    "METHOD_FULL_DVOGEC": SufficiencyCapability.OBLIGATION_PREVERIFICATION,
    # The separately matched-compute sufficiency sub-study is not yet approved.
    "MATCHED_GENERIC_PRESTATE": SufficiencyCapability.UNSUPPORTED_TASK,
    "METHOD_ABL_GENERIC_CORRECTION": SufficiencyCapability.OBLIGATION_PREVERIFICATION,
    "METHOD_ABL_NO_SOURCE_AWARE": SufficiencyCapability.OBLIGATION_PREVERIFICATION,
    "METHOD_ABL_POSTHOC_PLAN": SufficiencyCapability.UNSUPPORTED_TASK,
    "METHOD_ABL_PRE_ONLY": SufficiencyCapability.OBLIGATION_PREVERIFICATION,
    "METHOD_ABL_POST_ONLY": SufficiencyCapability.UNSUPPORTED_TASK,
})


def task_capabilities(variant_id):
    get_variant(variant_id)
    return {"version": "i5.task-capabilities.v1", "recovery": True,
            "evidence_sufficiency": SUFFICIENCY_CAPABILITIES[variant_id].value}
