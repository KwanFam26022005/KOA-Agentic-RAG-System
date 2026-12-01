"""Compile adjudicated component order without running a question or model.

The compiled program is a construction contract. It is deliberately not an
alternate Controller: execution must supply the existing guard/executor boundary.
"""
from dataclasses import dataclass
from enum import Enum

from .variants import CorrectionKind, EvidenceGate, PlannerTiming, VariantDefinition


class StepKind(str, Enum):
    PLAN_QUESTION_ONLY = "PLAN_QUESTION_ONLY"
    INITIAL_RETRIEVAL = "INITIAL_RETRIEVAL"
    OBLIGATION_VERIFICATION = "OBLIGATION_VERIFICATION"
    GENERIC_SUFFICIENCY = "GENERIC_SUFFICIENCY"
    CORRECTIVE_RETRIEVAL = "CORRECTIVE_RETRIEVAL"
    GENERATE = "GENERATE"
    REVISE = "REVISE"
    REVISION_CYCLE = "REVISION_CYCLE"
    DECOMPOSE = "DECOMPOSE"
    ATOMIC_VERIFICATION = "ATOMIC_VERIFICATION"
    PRE_EVIDENCE_GATE = "PRE_EVIDENCE_GATE"
    POST_EVIDENCE_GATE = "POST_EVIDENCE_GATE"
    EMIT_ANSWER = "EMIT_ANSWER"


class Condition(str, Enum):
    ALWAYS = "ALWAYS"
    INSUFFICIENT = "INSUFFICIENT"
    AFTER_CORRECTION = "AFTER_CORRECTION"
    NEW_EVIDENCE_ACQUIRED = "NEW_EVIDENCE_ACQUIRED"
    REVISION_POSSIBLE = "REVISION_POSSIBLE"


@dataclass(frozen=True)
class WorkflowStep:
    kind: StepKind
    condition: Condition = Condition.ALWAYS
    correction_strategy: CorrectionKind = CorrectionKind.NONE

    def to_dict(self):
        return {"kind": self.kind.value, "condition": self.condition.value,
                "correction_strategy": self.correction_strategy.value}


def compile_workflow(variant: VariantDefinition) -> tuple[WorkflowStep, ...]:
    """No variant-name branching; decisions use declared component switches.

    Conditions describe state-dependent execution. A gate stops on ABSTAIN;
    AFTER_CORRECTION does not mean an unconditional second verification.
    Posthoc revision is only possible when correction adds new evidence.
    """
    steps = []
    add = lambda kind, condition=Condition.ALWAYS: steps.append(WorkflowStep(kind, condition))
    if variant.planner_timing is PlannerTiming.PRE_GENERATION:
        add(StepKind.PLAN_QUESTION_ONLY)
    add(StepKind.INITIAL_RETRIEVAL)
    posthoc = variant.planner_timing is PlannerTiming.POST_GENERATION
    if posthoc:
        add(StepKind.GENERATE)
        add(StepKind.PLAN_QUESTION_ONLY)
    judge = (StepKind.GENERIC_SUFFICIENCY if variant.generic_sufficiency_judge
             else StepKind.OBLIGATION_VERIFICATION)
    evidence_check = variant.pre_generation_verification or posthoc
    claim_correction = variant.correction_strategy is CorrectionKind.VERSION1_CLAIM_TRIGGERED
    if evidence_check:
        add(judge)
        if variant.corrective_retrieval_limit and not claim_correction:
            steps.append(WorkflowStep(StepKind.CORRECTIVE_RETRIEVAL, Condition.INSUFFICIENT,
                                      variant.correction_strategy))
            add(judge, Condition.AFTER_CORRECTION)
        if variant.evidence_gate in {EvidenceGate.PRE_GENERATION, EvidenceGate.DUAL}:
            add(StepKind.PRE_EVIDENCE_GATE)
    if posthoc:
        add(StepKind.REVISE, Condition.NEW_EVIDENCE_ACQUIRED)
    else:
        add(StepKind.GENERATE)
    if variant.claim_decomposer:
        add(StepKind.DECOMPOSE)
    if variant.atomic_post_verifier:
        add(StepKind.ATOMIC_VERIFICATION)
    if variant.post_verification_revision:
        add(StepKind.REVISION_CYCLE, Condition.REVISION_POSSIBLE)
    if claim_correction:
        steps.append(WorkflowStep(StepKind.CORRECTIVE_RETRIEVAL, Condition.INSUFFICIENT,
                                  variant.correction_strategy))
        add(StepKind.ATOMIC_VERIFICATION, Condition.AFTER_CORRECTION)
    if variant.evidence_gate in {EvidenceGate.DUAL, EvidenceGate.POST_GENERATION_EVIDENCE_POLICY}:
        add(StepKind.POST_EVIDENCE_GATE)
    add(StepKind.EMIT_ANSWER)
    return tuple(steps)


def required_live_roles(variant: VariantDefinition) -> frozenset[str]:
    """Provider role slots reachable in the selected compiled workflow.

    Conditional steps require qualification too: their execution can be legal.
    Local retrieval, policy and reducer steps never require provider receipts.
    The generic_judge slot binds the selected variant's actual adapter contract;
    MatchedGenericPreVerifier and GenericSufficiencyJudge remain distinct.
    Construction and qualification must both use this projection.
    """
    step_roles = {
        StepKind.PLAN_QUESTION_ONLY: ("planner",),
        StepKind.INITIAL_RETRIEVAL: (),
        StepKind.OBLIGATION_VERIFICATION: ("pre_verifier",),
        StepKind.GENERIC_SUFFICIENCY: ("generic_judge",),
        StepKind.CORRECTIVE_RETRIEVAL: (),
        StepKind.GENERATE: ("generator",),
        StepKind.REVISE: ("reviser",),
        StepKind.REVISION_CYCLE: ("reviser", "decomposer", "post_verifier"),
        StepKind.DECOMPOSE: ("decomposer",),
        StepKind.ATOMIC_VERIFICATION: ("post_verifier",),
        StepKind.PRE_EVIDENCE_GATE: (),
        StepKind.POST_EVIDENCE_GATE: (),
        StepKind.EMIT_ANSWER: (),
    }
    # A new workflow instruction must explicitly declare provider ownership.
    if set(step_roles) != set(StepKind):
        raise ValueError("workflow provider role coverage incomplete")
    return frozenset(role for step in compile_workflow(variant) for role in step_roles[step.kind])
