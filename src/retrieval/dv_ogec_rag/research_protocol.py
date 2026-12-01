"""Researcher-approved R6 stochasticity and comparison declarations; no runs."""
import json
from .experiment import ConfigurationError


def stochasticity_protocol():
    return {"version": "r6.stochasticity.v1", "seed": None, "temperature": None,
        "seeded_determinism": "NOT_DEMONSTRATED", "exp0_replicates": 1,
        "exp0_comparative_claims": False, "comparison_replicates": 3,
        "independent_immutable_runs": True, "best_replicate_selection": False,
        "aggregation_later": ["individual", "mean", "standard_deviation"],
        "identity_drift": "INVALIDATE_MATCHED_CAMPAIGN_NO_CROSS_DRIFT_AVERAGING"}


_CONTROLS = ("benchmark", "split", "sample_assignment", "corpus", "index", "retriever",
             "embedding", "top_k", "reranker", "backbone_alias_policy", "decoding", "budgets")


def comparison_controls():
    full = "METHOD_FULL_DVOGEC"
    rows = []
    for other, treatment in (("METHOD_ABL_GENERIC_CORRECTION", "correction_targeting"),
            ("METHOD_ABL_NO_SOURCE_AWARE", "source_aware_state"),
            ("METHOD_ABL_POSTHOC_PLAN", "planning_timing"),
            ("METHOD_ABL_PRE_ONLY", "verification_placement"),
            ("METHOD_ABL_POST_ONLY", "verification_placement"),
            ("METHOD_VERSION1", "architecture"), ("METHOD_GENERIC_GAP", "architecture")):
        architecture = treatment == "architecture"
        rows.append({"reference": full, "treatment_variant": other,
            "comparison_kind": "ARCHITECTURAL_COMPARATOR" if architecture else "CONTROLLED_ABLATION",
            "treatment_dimensions": [treatment], "invariants": list(_CONTROLS),
            "intrinsic_role_prompt_differences": ("DECLARE_FROM_ACTUAL_ADAPTER_PROFILES" if architecture
                or treatment in {"planning_timing", "verification_placement"} else "NONE"),
            "budget_exceptions": (["corrective_retrieval_limit=0:post-only"] if other == "METHOD_ABL_POST_ONLY" else []),
            "task_eligibility": "FROZEN_VARIANT_TASK_MATRIX_INTERSECTION"})
    return rows


def validate_comparison(declaration):
    if declaration not in comparison_controls():
        raise ConfigurationError("undeclared comparison or confound")
    return json.loads(json.dumps(declaration))


def exp0_budget_contract():
    """Exact current FULL program + one nested revision, not fixture ceilings."""
    from .runner_workflow import compile_workflow, StepKind
    from .variants import get_variant
    steps = compile_workflow(get_variant("METHOD_FULL_DVOGEC"))
    expected = ["PLAN_QUESTION_ONLY", "INITIAL_RETRIEVAL", "OBLIGATION_VERIFICATION",
        "CORRECTIVE_RETRIEVAL", "OBLIGATION_VERIFICATION", "PRE_EVIDENCE_GATE", "GENERATE",
        "DECOMPOSE", "ATOMIC_VERIFICATION", "REVISION_CYCLE", "POST_EVIDENCE_GATE", "EMIT_ANSWER"]
    if [step.kind.value for step in steps] != expected:
        raise ConfigurationError("FULL authorization graph changed; re-adjudicate budget")
    # REVISION_CYCLE is itself counted once; its executor counts these three
    # nested operations separately. No other workflow step is a loop.
    nested = [StepKind.REVISE.value, StepKind.DECOMPOSE.value, StepKind.ATOMIC_VERIFICATION.value]
    maximum = len(steps) + len(nested)
    if maximum > 16:
        raise ConfigurationError("FULL legitimate path exceeds approved ceiling")
    return {"initial_retrieval": 1, "corrective_retrieval": 1, "revision_attempts": 1,
        "model_calls": 9, "controller_steps": maximum, "compiled_steps": expected,
        "nested_revision_steps": nested,
        "role_maxima": {"planner": 1, "pre_verifier": 2, "generator": 1, "reviser": 1,
            "decomposer": 2, "post_verifier": 2, "generic_judge": 0, "jev": 0}}
