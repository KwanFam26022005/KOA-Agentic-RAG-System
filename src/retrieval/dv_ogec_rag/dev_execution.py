"""Execution policy for the SAME factory; configuration is not authorization.

SCIEntific execution requires a separately approved, hash-pinned live receipt.
No credentials, evaluator dependency or implicit benchmark path is accepted.
"""
from dataclasses import dataclass
import json
import re

from .experiment import ConfigurationError, ExecutionMode, ProviderAuthorizationMode


DEV_NAMESPACES = frozenset({"koa_rc0.2.0_dev_exp0", "koa_rc0.2.0_dev_core_ablation",
                            "koa_rc0.2.0_dev_method_comparison", "koa_rc0.2.0_dev_unified_comparative",
                            "research.e1.dev-exploratory.v1", "research.e1.dev-exploratory.v2", "research.e1.dev-exploratory.v3", "research.e1.dev-exploratory.m4", "research.e1-v2.question-visibility.v1"})
TASKS = frozenset({"koa_evidence_sufficiency", "koa_recovery_evidence_gating"})


def experiment_status(config):
    if config.execution_mode is ExecutionMode.SCIENTIFIC_DEV:
        return "PRE_REVIEW_DEVELOPMENT_ONLY"
    if config.execution_mode is ExecutionMode.INFRA_VALIDATION_ONLY:
        return "INFRA_VALIDATION_ONLY"
    raise ConfigurationError("unsupported runner execution mode")


def validate_dev_policy(policy):
    from .runner_config import digest
    from .provider_reproducibility import alias_policy
    from .research_protocol import stochasticity_protocol
    fields = {"task", "locale", "sample_assignment_hash", "alias_policy_hash", "qualification_hash",
              "stochasticity_hash", "replicate_count", "replicate_number", "campaign_id", "study_kind"}
    optional = {"endpoint_identity", "endpoint_qualification_hash",
                "common_downstream_profile", "preregistration_hash",
                "engineering_child_plan", "scoped_retrieval_variant",
                "experiment_id", "execution_node_id", "execution_graph_hash"}
    if type(policy) is not dict or not fields <= set(policy) or set(policy) - fields - optional:
        raise ConfigurationError("closed explicit DEV policy required")
    if "scoped_retrieval_variant" in policy:
        from .scoped_retrieval import VARIANTS
        if policy["scoped_retrieval_variant"] not in VARIANTS:
            raise ConfigurationError("unsupported scoped retrieval variant")
    endpoint_fields = {"endpoint_identity", "endpoint_qualification_hash"}
    if set(policy) & endpoint_fields:
        from .provider_reproducibility import endpoint_identity, ProviderEndpointMismatch
        if not endpoint_fields <= set(policy):
            raise ProviderEndpointMismatch()
        identity = policy["endpoint_identity"]
        if (type(identity) is not dict or endpoint_identity(identity.get("normalized_endpoint")) != identity
                or not re.fullmatch(r"[a-f0-9]{64}", str(policy["endpoint_qualification_hash"]))):
            raise ProviderEndpointMismatch()
    if policy["task"] not in TASKS or policy["locale"] not in {"en", "vi"}:
        raise ConfigurationError("unsupported DEV task/locale")
    for name in ("sample_assignment_hash", "alias_policy_hash", "stochasticity_hash", "qualification_hash"):
        if name == "qualification_hash" and policy[name] is None:
            continue  # A pending configuration may be authored, never executed.
        if type(policy[name]) is not str or not re.fullmatch(r"[a-f0-9]{64}", policy[name]):
            raise ConfigurationError("invalid DEV identity: " + name)
    if policy["alias_policy_hash"] != digest(alias_policy()) or policy["stochasticity_hash"] != digest(stochasticity_protocol()):
        raise ConfigurationError("DEV reproducibility protocol drift")
    expected = 1 if policy["study_kind"] == "EXP0_NONCOMPARATIVE" else 3
    if 'engineering_child_plan' in policy:
        child=policy['engineering_child_plan']
        fields={'schema','classification','parent_protocol_sha256','plan_sha256','question_ids','parent_replicates'}
        if (type(child) is not dict or set(child)!=fields
                or child['schema']!='research.e1-v2.engineering-child.v1'
                or child['classification']!='DEV_ENGINEERING_PILOT_NOT_CONFIRMATORY'
                or child['parent_replicates']!=3 or policy['study_kind']!='MATCHED_PRESTATE_CORE'
                or type(child['question_ids']) is not list or len(child['question_ids'])!=3
                or len(set(child['question_ids']))!=3
                or any(type(q) is not str or not q for q in child['question_ids'])
                or any(not re.fullmatch(r'[a-f0-9]{64}',str(child[k])) for k in ('parent_protocol_sha256','plan_sha256'))):
            raise ConfigurationError('invalid prospective engineering child policy')
        expected=1
    from .unified_campaign import EXECUTION_FAMILY, input_profile, node_id, EXPERIMENT_VARIANTS
    if policy["study_kind"] not in {"EXP0_NONCOMPARATIVE", "CONTROLLED_ABLATION", "ARCHITECTURAL_COMPARATOR", "MATCHED_PRESTATE_CORE", EXECUTION_FAMILY}:
        raise ConfigurationError("unknown study kind")
    campaign_fields = {"common_downstream_profile", "preregistration_hash"}
    unified_fields = {"experiment_id", "execution_node_id", "execution_graph_hash"}
    if policy["study_kind"] == EXECUTION_FAMILY:
        experiment = policy.get("experiment_id")
        if (not (unified_fields | campaign_fields) <= set(policy) or experiment not in EXPERIMENT_VARIANTS
                or policy["execution_node_id"] not in {node_id(experiment, v) for v in EXPERIMENT_VARIANTS[experiment]}
                or policy["common_downstream_profile"] != input_profile(experiment)
                or not re.fullmatch(r"[a-f0-9]{64}", str(policy["execution_graph_hash"]))
                or not re.fullmatch(r"[a-f0-9]{64}", str(policy["preregistration_hash"]))):
            raise ConfigurationError("UNIFIED_EXPLICIT_GRAPH_NODE_PROFILE_REQUIRED")
    elif set(policy) & unified_fields:
        raise ConfigurationError("unified fields cannot enter historical execution profiles")
    elif policy["study_kind"] == "MATCHED_PRESTATE_CORE":
        from .paired_campaign import DOWNSTREAM_PROFILE
        if (not campaign_fields <= set(policy) or policy["common_downstream_profile"] != DOWNSTREAM_PROFILE
                or not re.fullmatch(r"[a-f0-9]{64}", str(policy["preregistration_hash"]))):
            raise ConfigurationError("matched preregistration/downstream profile required")
    elif set(policy) & campaign_fields:
        raise ConfigurationError("campaign fields cannot enter historical execution profiles")
    if (type(policy["replicate_count"]) is not int or policy["replicate_count"] != expected
            or type(policy["replicate_number"]) is not int or not 1 <= policy["replicate_number"] <= expected
            or type(policy["campaign_id"]) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", policy["campaign_id"])):
        raise ConfigurationError("invalid independent-replicate protocol")


def validate_execution_config(config):
    from .variants import SUFFICIENCY_CAPABILITIES, SufficiencyCapability
    if config.execution_mode is ExecutionMode.INFRA_VALIDATION_ONLY:
        if (config.split.name != "synthetic" or config.experiment_family != "dvogec_infra_validation"
                or config.runner.dev_policy_json is not None or config.runner.construction_mode == "REAL_ADAPTERS_LIVE"):
            raise ConfigurationError("INFRA cannot masquerade as scientific execution")
        return
    if (config.execution_mode is not ExecutionMode.SCIENTIFIC_DEV or config.split.name != "dev"
            or config.runner.allow_test_split is not False or config.experiment_family not in DEV_NAMESPACES
            or config.runner.construction_mode != "REAL_ADAPTERS_LIVE"):
        raise ConfigurationError("explicit DEV-only live construction required; TEST forbidden")
    if config.runner.dev_policy_json is None:
        raise ConfigurationError("frozen DEV policy required")
    policy = json.loads(config.runner.dev_policy_json)
    validate_dev_policy(policy)
    if 'engineering_child_plan' in policy and config.experiment_family!='research.e1-v2.question-visibility.v1':
        raise ConfigurationError('engineering child requires E1-v2 execution namespace')
    if 'scoped_retrieval_variant' in policy and config.experiment_family!='research.e1-v2.question-visibility.v1':
        raise ConfigurationError('scoped retrieval requires an explicit research policy')
    exp0 = (policy["study_kind"] == "EXP0_NONCOMPARATIVE" and config.variant_id == "METHOD_FULL_DVOGEC"
            and policy["task"] == "koa_recovery_evidence_gating" and config.experiment_family == "koa_rc0.2.0_dev_exp0")
    paired = (policy["study_kind"] == "MATCHED_PRESTATE_CORE"
              and config.variant_id in {"METHOD_FULL_DVOGEC", "MATCHED_GENERIC_PRESTATE"}
              and policy["task"] == "koa_recovery_evidence_gating"
              and config.experiment_family in {"koa_rc0.2.0_dev_method_comparison", "research.e1.dev-exploratory.v1", "research.e1.dev-exploratory.v2", "research.e1.dev-exploratory.v3", "research.e1.dev-exploratory.m4", "research.e1-v2.question-visibility.v1"})
    from .unified_campaign import EXECUTION_FAMILY, DEV_NAMESPACE, EXPERIMENT_VARIANTS, node_id
    unified = (policy["study_kind"] == EXECUTION_FAMILY and config.experiment_family == DEV_NAMESPACE
               and policy["task"] == "koa_recovery_evidence_gating"
               and config.variant_id in EXPERIMENT_VARIANTS.get(policy.get("experiment_id"), ())
               and policy["execution_node_id"] == node_id(policy["experiment_id"], config.variant_id))
    if not (exp0 or paired or unified):
        raise ConfigurationError("only the adjudicated EXP-0 execution family is enabled")
    if (policy["task"] == "koa_evidence_sufficiency"
            and SUFFICIENCY_CAPABILITIES[config.variant_id] is SufficiencyCapability.UNSUPPORTED_TASK):
        raise ConfigurationError("UNSUPPORTED_TASK")
    if config.seed is not None or config.runner.temperature is not None:
        raise ConfigurationError("unsupported non-null temperature/seed")
    if config.model.name != "gpt-5.6-luna" or config.model.version != "UNRESOLVED_PROVIDER_ALIAS":
        raise ConfigurationError("unapproved scientific backbone identity")
    from .research_protocol import exp0_budget_contract
    expected = exp0_budget_contract()
    from .scoped_pairs import VERSION as PAIR_VERSION
    from .answer_correctness import VERSION as CORRECTNESS_VERSION
    post = json.loads(config.runner.role_settings_json)["post_verifier"]["settings"]
    model_calls = expected["model_calls"]
    from .staged_post import VERSION as STAGED_VERSION
    from .referenced_post import VERSION as REFERENCE_VERSION
    from .compact_post import VERSION as COMPACT_VERSION
    from .member_post import VERSION as M4_VERSION
    prospective = config.experiment_family in {"research.e1.dev-exploratory.v1", "research.e1.dev-exploratory.v2", "research.e1.dev-exploratory.v3", "research.e1.dev-exploratory.m4", "research.e1-v2.question-visibility.v1"}
    if (post.get("post_decision_contract_version") in {PAIR_VERSION, CORRECTNESS_VERSION}
            or prospective and post.get('post_decision_contract_version') in {STAGED_VERSION, REFERENCE_VERSION,COMPACT_VERSION,M4_VERSION}):
        from .paired_campaign import role_maxima
        if not paired and not (unified and policy.get("experiment_id") == "E1"):
            raise ConfigurationError("batched verification belongs to approved matched E1 contract")
        model_calls = sum(role_maxima(config.variant_id).values())
    if (config.budget.model_calls != model_calls or config.budget.max_steps != expected["controller_steps"]
            or config.budget.revision_attempts != 1):
        raise ConfigurationError("EXP-0 scientific budget drift")


def require_live_authorization(config):
    if (config.provider_authorization.mode is not ProviderAuthorizationMode.LIVE_AUTHORIZED
            or config.provider_authorization.provider_ids != ("openai",)):
        raise ConfigurationError("explicit OpenAI live authorization required")
    if json.loads(config.runner.dev_policy_json)["qualification_hash"] is None:
        raise ConfigurationError("LIVE_PROVIDER_QUALIFICATION_REQUIRED")


@dataclass(frozen=True)
class DevSample:
    """Gold-free task input. ExperimentRunner rebinds it to released DEV rows."""
    sample_id: str
    question_text: str
    task_type: str
    assignment_hash: str
    locked_source_scope: tuple[str, ...] = ()
    split: str = "dev"

    def __post_init__(self):
        if (self.split != "dev" or self.task_type not in TASKS
                or type(self.sample_id) is not str or not self.sample_id.strip()
                or self.sample_id.startswith("synthetic-")
                or type(self.question_text) is not str or not self.question_text.strip()
                or not re.fullmatch(r"[a-f0-9]{64}", self.assignment_hash)
                or type(self.locked_source_scope) is not tuple
                or any(type(s) is not str or not s for s in self.locked_source_scope)):
            raise ConfigurationError("invalid DEV-only typed input")


def recovery_dev_inputs(adapter):
    """Only the existing R1 DEV projection; no raw/evaluator data retained."""
    from .benchmark_koa import KOABenchmarkAdapter
    from .runner_config import digest
    from .runner import safe_data
    if type(adapter) is not KOABenchmarkAdapter or not adapter.connection.runtime_contract_ready:
        raise ConfigurationError("validated R1 DEV adapter required")
    _, cases = adapter.load_dev_inputs()
    ordered = tuple(sorted(cases, key=lambda item: item.case_id))
    assignment_hash = digest([safe_data(item) for item in ordered])
    return tuple(DevSample(item.case_id, item.information_need_reference,
        "koa_recovery_evidence_gating", assignment_hash, item.locked_source_scope) for item in ordered)
