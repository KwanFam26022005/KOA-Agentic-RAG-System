"""Explicit Phase-4 authorization and fail-fast orchestration.

Scientific workflows remain in ComposedRuntime and the existing paired wrapper.
This module owns experiment identity, exposure, ordering and immutable receipts.
It never loads a benchmark, evaluator, credentials or a provider SDK.
"""
from dataclasses import dataclass
from enum import Enum
import hashlib
import json
from pathlib import Path
import re

from .experiment import ConfigurationError, build_source_identity
from .runner_config import canonical, digest
from .runner_workflow import required_live_roles
from .variants import get_variant


EXECUTION_FAMILY = "PHASE4_UNIFIED_COMPARATIVE"
DEV_NAMESPACE = "koa_rc0.2.0_dev_unified_comparative"
GRAPH_SCHEMA = "phase4.unified-execution-graph.v1"
AUTHORIZATION_SCHEMA = "phase4.unified-authorization.v1"
NATIVE_PROFILE = "NATIVE_REGISTERED_WORKFLOW"
from .paired_campaign import ARM_A, ARM_B, DOWNSTREAM_PROFILE

# One allowlist, also used by policy validation, config authoring and inventory.
EXPERIMENT_VARIANTS = {
    "E1": (ARM_A, ARM_B),
    "E2": (ARM_A, "METHOD_ABL_GENERIC_CORRECTION"),
    "E3": (ARM_A, "METHOD_ABL_NO_SOURCE_AWARE"),
    "E4": (ARM_A, "METHOD_ABL_PRE_ONLY", "METHOD_ABL_POST_ONLY"),
}
AUTHORIZED_VARIANTS = frozenset(v for values in EXPERIMENT_VARIANTS.values() for v in values)
EVALUATION_CLASSES = {e: "INFERENTIAL_READY" if e == "E1" else "ACTION_CONTROL_ONLY"
                      for e in EXPERIMENT_VARIANTS}
FAILURE_POLICY = "FIRST_FAILURE_FREEZES_ALL_NO_RETRY_NO_REPLACEMENT"
TEST_POLICY = "NO_INFERENCE_NO_SCORING_NO_GOLD"


def _closed(value, fields, error):
    if type(value) is not dict or set(value) != set(fields):
        raise ConfigurationError(error)


def _sha(value):
    if type(value) is not str or re.fullmatch(r"[a-f0-9]{64}", value) is None:
        raise ConfigurationError("UNIFIED_INVALID_SHA256")
    return value


def _id(value):
    if type(value) is not str or re.fullmatch(r"[A-Za-z0-9_-]{1,100}", value) is None:
        raise ConfigurationError("UNIFIED_INVALID_IDENTIFIER")
    return value


def input_profile(experiment_id):
    if experiment_id not in EXPERIMENT_VARIANTS:
        raise ConfigurationError("UNIFIED_UNKNOWN_EXPERIMENT")
    return DOWNSTREAM_PROFILE if experiment_id == "E1" else NATIVE_PROFILE


def node_id(experiment_id, variant_id):
    if variant_id not in EXPERIMENT_VARIANTS.get(experiment_id, ()):
        raise ConfigurationError("UNIFIED_VARIANT_NOT_AUTHORIZED_FOR_EXPERIMENT")
    return experiment_id + "__" + variant_id


def validate_provider_contract(backend, *, experiment_id=None):
    from .llm import SharedBackendConfig
    from .runtime_contracts import exp0_backend_config, current_e1_backend_config
    # The prospective verification amendment applies only to explicit E1.
    # Historical and E2/E3/E4 contracts retain their original frozen values.
    expected = (current_e1_backend_config() if experiment_id == "E1"
                and backend == current_e1_backend_config() else exp0_backend_config())
    if type(backend) is not SharedBackendConfig or backend.to_dict() != expected.to_dict():
        raise ConfigurationError("UNIFIED_PROVIDER_CONTRACT_DRIFT")


def validate_transport_preflight(transport, backend, identity, *, experiment_id=None):
    """Reject unsafe cached options and endpoint overrides before new client work."""
    import os
    from .llm import OpenAIResponsesTransport
    from .provider_reproducibility import endpoint_identity
    validate_provider_contract(backend, experiment_id=experiment_id)
    if type(transport) is not OpenAIResponsesTransport or transport.injected_client:
        raise ConfigurationError("UNIFIED_REAL_NONINJECTED_TRANSPORT_REQUIRED")
    configured = transport._explicit_base_url or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1"
    if endpoint_identity(configured) != identity:
        raise ConfigurationError("PROVIDER_ENDPOINT_MISMATCH")
    client = transport._client
    if client is not None:
        if getattr(client, "max_retries", None) != 0:
            raise ConfigurationError("PROVIDER_RETRY_CONFIGURATION_REJECTED")
        if getattr(getattr(client, "_client", None), "follow_redirects", None) is not False:
            raise ConfigurationError("PROVIDER_REDIRECT_CONFIGURATION_REJECTED")
        if endpoint_identity(str(client.base_url)) != identity:
            raise ConfigurationError("PROVIDER_ENDPOINT_MISMATCH")


def authorized_runtime(effective, roles, retriever, authorization):
    from .runner import ComposedRuntime

    class AuthorizedComparativeRuntime(ComposedRuntime):
        def _initialize(self, sample):
            authorization.require_scientific_execution()
            authorization.validate_runtime(self.effective)
            policy = json.loads(self.effective.config.runner.dev_policy_json)
            if policy["experiment_id"] == "E1" and not getattr(self, "_shared_preparation_mode", False):
                raise ConfigurationError("UNIFIED_E1_PAIRED_ORCHESTRATION_REQUIRED")
            super()._initialize(sample)

    return AuthorizedComparativeRuntime(effective, roles, retriever)


def role_contract_descriptor(variant_id, role, profile, backend, endpoint, environment, *, experiment_id=None):
    """Slot/operation and actual serialization profile are part of identity.

    Generator and Reviser use one adapter/settings hash, but different semantic
    operations. They are explicitly covered rather than deduplicated by name.
    E1's minimal receipt and native verifier-state inputs are separate contracts.
    """
    from .real_construction import real_role_settings
    from .provider_reproducibility import endpoint_identity
    from .execution_metadata import validate_execution_environment
    validate_provider_contract(backend, experiment_id=experiment_id)
    from .runtime_contracts import current_e1_backend_config
    current_e1 = backend == current_e1_backend_config()
    if current_e1 and (variant_id not in EXPERIMENT_VARIANTS["E1"] or profile != DOWNSTREAM_PROFILE):
        raise ConfigurationError("CURRENT_BATCHED_CONTRACT_REQUIRES_MATCHED_E1_PROFILE")
    variant = get_variant(variant_id)
    if variant_id not in AUTHORIZED_VARIANTS or role not in required_live_roles(variant):
        raise ConfigurationError("UNIFIED_INACTIVE_OR_UNAUTHORIZED_ROLE")
    if profile not in (DOWNSTREAM_PROFILE, NATIVE_PROFILE):
        raise ConfigurationError("UNIFIED_UNKNOWN_INPUT_PROFILE")
    if endpoint_identity(endpoint.get("normalized_endpoint")) != endpoint:
        raise ConfigurationError("PROVIDER_ENDPOINT_MISMATCH")
    validate_execution_environment(environment)
    from .scoped_pairs import VERSION as PAIR_VERSION
    settings = real_role_settings(backend, variant, model_revision="UNRESOLVED_PROVIDER_ALIAS",
        post_decision_contract_version=PAIR_VERSION if current_e1 else "postverifier.model-aggregate.legacy.v1")[role]
    return _role_descriptor(role, settings, profile, endpoint, environment)


def _role_descriptor(role, settings, profile, endpoint, environment):
    from .provider_reproducibility import role_contract_hash
    identity = settings["settings"]["prompt_identity"]
    projection = profile if role in ("generator", "reviser") else "REGISTERED_ROLE_INPUT"
    descriptor = {"role": role, "implementation": identity["role"],
        "role_settings": settings, "role_contract_hash": role_contract_hash(settings),
        "input_profile": projection, "endpoint_identity": endpoint,
        "execution_environment": environment, "execution_family": EXECUTION_FAMILY}
    return {"qualification_contract_id": digest(descriptor), **descriptor}


def required_role_contracts(backend, endpoint, environment):
    """Resolver-derived tuples, with exact variant/node applicability."""
    from .real_construction import real_role_settings
    from .execution_metadata import validate_execution_environment
    from .provider_reproducibility import endpoint_identity
    validate_provider_contract(backend)
    validate_execution_environment(environment)
    if endpoint_identity(endpoint.get("normalized_endpoint")) != endpoint:
        raise ConfigurationError("PROVIDER_ENDPOINT_MISMATCH")
    settings_by_variant = {v: real_role_settings(backend, get_variant(v), model_revision="UNRESOLVED_PROVIDER_ALIAS")
                           for v in sorted(AUTHORIZED_VARIANTS)}
    unique = {}
    matrix = []
    for experiment, variants in EXPERIMENT_VARIANTS.items():
        for variant_id in variants:
            nid = node_id(experiment, variant_id)
            for role in sorted(required_live_roles(get_variant(variant_id))):
                row = _role_descriptor(role, settings_by_variant[variant_id][role], input_profile(experiment),
                                       endpoint, environment)
                key = row["qualification_contract_id"]
                if key not in unique:
                    unique[key] = {**row, "applicable_nodes": [], "applicable_variants": []}
                unique[key]["applicable_nodes"].append(nid)
                if variant_id not in unique[key]["applicable_variants"]:
                    unique[key]["applicable_variants"].append(variant_id)
                matrix.append({"experiment_id": experiment, "node_id": nid, "variant_id": variant_id,
                              "role": role, "qualification_contract_id": key})
    contracts = [unique[key] for key in sorted(unique)]
    if len(contracts) > 20:
        raise ConfigurationError("QUALIFICATION_SCOPE_EXPLOSION")
    return {"contracts": contracts, "matrix": matrix, "count": len(contracts)}


def experiment_matrix():
    return [{"experiment_id": e, "variants": list(variants),
             "evaluation_class": EVALUATION_CLASSES[e],
             "contrasts": [[variants[0], control] for control in variants[1:]]}
            for e, variants in EXPERIMENT_VARIANTS.items()]


def graph_nodes():
    return [{"node_id": node_id(e, v), "experiment_id": e, "variant_id": v,
             "variant_hash": digest(get_variant(v).to_dict()), "input_profile": input_profile(e),
             "active_roles": sorted(required_live_roles(get_variant(v))),
             "preparation_policy": "E1_SHARED_PLANNER_E0" if e == "E1" else "INDEPENDENT_NATIVE",
             "exposure": {"shared_plan": "DOWNSTREAM_ONLY_FOR_GENERIC" if v == ARM_B else
                          "REGISTERED_PLANNER_OUTPUT",
                          "shared_E0": e == "E1", "cross_experiment": False,
                          "pre_control": get_variant(v).pre_generation_verification}}
            for e, variants in EXPERIMENT_VARIANTS.items() for v in variants]


def deterministic_schedule(question_ids, replicate_count=3):
    """Interleave experiments within each block; E1 retains approved AB/BA order."""
    if (type(question_ids) not in (list, tuple) or not question_ids
            or len(question_ids) != len(set(question_ids)) or replicate_count != 3):
        raise ConfigurationError("UNIFIED_INVALID_POPULATION_OR_REPLICATES")
    for qid in question_ids:
        _id(qid)
    cells = []
    experiments = tuple(EXPERIMENT_VARIANTS)
    for qi, qid in enumerate(sorted(question_ids)):
        for rep in range(1, replicate_count + 1):
            offset = (qi + rep - 1) % len(experiments)
            experiment_order = experiments[offset:] + experiments[:offset]
            for experiment in experiment_order:
                variants = EXPERIMENT_VARIANTS[experiment]
                if experiment == "E1":
                    ordered = variants if (qi + rep) % 2 else variants[::-1]
                else:
                    position = int(hashlib.sha256(f"{qid}\0{rep}\0{experiment}".encode()).hexdigest(), 16) % len(variants)
                    ordered = variants[position:] + variants[:position]
                group = f"{experiment}__{qid}__r{rep}" if experiment == "E1" else None
                for order, variant in enumerate(ordered):
                    nid = node_id(experiment, variant)
                    cells.append({"cell_id": f"{nid}__{qid}__r{rep}", "ordinal": len(cells),
                        "experiment_id": experiment, "question_id": qid, "replicate_id": rep,
                        "node_id": nid, "variant_id": variant, "arm_order": order,
                        "shared_preparation_group": group})
    return cells


@dataclass(frozen=True)
class UnifiedExecutionGraph:
    graph_json: str

    @classmethod
    def build(cls, *, source_hash, question_ids, mode="DRY_RUN"):
        value = {"schema_version": GRAPH_SCHEMA, "execution_family": EXECUTION_FAMILY,
            "source_hash": _sha(source_hash), "mode": mode, "replicate_count": 3,
            "question_ids": sorted(question_ids), "experiments": experiment_matrix(),
            "nodes": graph_nodes(), "schedule": deterministic_schedule(question_ids),
            "cross_experiment_FULL_reuse": False, "failure_policy": FAILURE_POLICY,
            "test_policy": TEST_POLICY}
        result = cls(canonical(value))
        result.validate(expected_source=source_hash)
        return result

    def validate(self, *, expected_source=None):
        value = json.loads(self.graph_json)
        _closed(value, {"schema_version", "execution_family", "source_hash", "mode", "replicate_count",
            "question_ids", "experiments", "nodes", "schedule", "cross_experiment_FULL_reuse",
            "failure_policy", "test_policy"}, "UNIFIED_CLOSED_GRAPH_REQUIRED")
        _sha(value["source_hash"])
        if expected_source is not None and value["source_hash"] != expected_source:
            raise ConfigurationError("UNIFIED_GRAPH_SOURCE_DRIFT")
        if (value["schema_version"] != GRAPH_SCHEMA or value["execution_family"] != EXECUTION_FAMILY
                or value["mode"] not in ("DRY_RUN", "SCIENTIFIC_CAMPAIGN")
                or value["replicate_count"] != 3 or value["cross_experiment_FULL_reuse"] is not False
                or value["failure_policy"] != FAILURE_POLICY or value["test_policy"] != TEST_POLICY):
            raise ConfigurationError("UNIFIED_GRAPH_CONTRACT_DRIFT")
        ids = value["question_ids"]
        if type(ids) is not list or ids != sorted(set(ids)):
            raise ConfigurationError("UNIFIED_POPULATION_DRIFT")
        if value["mode"] == "DRY_RUN" and any(not q.startswith("synthetic-") for q in ids):
            raise ConfigurationError("DRY_RUN_REQUIRES_SYNTHETIC_IDENTIFIERS")
        if value["mode"] == "SCIENTIFIC_CAMPAIGN" and (len(ids) != 16 or any(q.startswith("synthetic-") for q in ids)):
            raise ConfigurationError("UNIFIED_DEV_POPULATION_REQUIRED")
        if value["experiments"] != experiment_matrix() or value["nodes"] != graph_nodes():
            raise ConfigurationError("UNIFIED_VARIANT_OR_TREATMENT_EXPOSURE_DRIFT")
        if value["schedule"] != deterministic_schedule(ids):
            raise ConfigurationError("UNIFIED_SCHEDULE_OR_REUSE_DRIFT")
        return value

    @property
    def graph_hash(self):
        return digest(self.validate())

    def inventory(self):
        graph = self.validate()
        return {e: {"nominal_arm_runs": sum(c["experiment_id"] == e for c in graph["schedule"]),
                    "unique_execution_cells": sum(c["experiment_id"] == e for c in graph["schedule"]),
                    "shared_preparation_groups": len({c["shared_preparation_group"] for c in graph["schedule"]
                                                     if c["experiment_id"] == e and c["shared_preparation_group"]}),
                    "cross_experiment_FULL_reuse": False} for e in EXPERIMENT_VARIANTS}


def _read_pinned(directory, pin):
    _closed(pin, {"path", "sha256", "bytes"}, "UNIFIED_CLOSED_ARTIFACT_PIN_REQUIRED")
    _sha(pin["sha256"])
    if (type(pin["path"]) is not str or Path(pin["path"]).name != pin["path"]
            or type(pin["bytes"]) is not int or pin["bytes"] < 1):
        raise ConfigurationError("UNIFIED_INVALID_ARTIFACT_PATH")
    root = Path(directory).resolve(strict=True)
    try:
        path = (root / pin["path"]).resolve(strict=True)
        if path.parent != root or not path.is_file():
            raise OSError()
        raw = path.read_bytes()
    except OSError:
        raise ConfigurationError("UNIFIED_ARTIFACT_MISSING") from None
    if len(raw) != pin["bytes"] or hashlib.sha256(raw).hexdigest() != pin["sha256"]:
        raise ConfigurationError("UNIFIED_ARTIFACT_HASH_OR_SIZE_DRIFT")
    return json.loads(raw)


@dataclass(frozen=True)
class UnifiedCampaignAuthorization:
    manifest_json: str
    artifact_directory: Path
    workspace: Path

    @classmethod
    def load(cls, path, expected_sha256, *, workspace):
        from .provider_reproducibility import load_qualification
        path = Path(path).resolve(strict=True)
        root = Path(workspace).resolve(strict=True)
        if not path.is_relative_to(root):
            raise ConfigurationError("UNIFIED_AUTHORIZATION_OUTSIDE_WORKSPACE")
        value = load_qualification(path, expected_sha256)
        authorization = cls(canonical(value), path.parent, root)
        authorization.validate()
        return authorization

    def validate(self):
        from .execution_metadata import validate_execution_environment
        from .llm import SharedBackendConfig
        from .provider_reproducibility import endpoint_identity
        value = json.loads(self.manifest_json)
        _closed(value, {"schema_version", "execution_family", "mode", "source_hash", "graph",
            "node_configs", "qualification_inventory_hash", "endpoint_identity", "execution_environment",
            "timeout_seconds", "max_retries", "automatic_redirects", "protocol_amendment", "pre_inference"},
            "UNIFIED_CLOSED_AUTHORIZATION_REQUIRED")
        if (value["schema_version"] != AUTHORIZATION_SCHEMA or value["execution_family"] != EXECUTION_FAMILY
                or value["mode"] not in ("DRY_RUN", "SCIENTIFIC_CAMPAIGN")
                or type(value["timeout_seconds"]) not in (int, float) or value["timeout_seconds"] != 30
                or type(value["max_retries"]) is not int or value["max_retries"] != 0
                or value["automatic_redirects"] is not False):
            raise ConfigurationError("UNIFIED_AUTHORIZATION_OR_PROVIDER_POLICY_DRIFT")
        _sha(value["source_hash"])
        if build_source_identity(self.workspace).source_hash != value["source_hash"]:
            raise ConfigurationError("UNIFIED_AUTHORIZATION_SOURCE_DRIFT")
        environment = validate_execution_environment(value["execution_environment"])
        if endpoint_identity(value["endpoint_identity"].get("normalized_endpoint")) != value["endpoint_identity"]:
            raise ConfigurationError("PROVIDER_ENDPOINT_MISMATCH")
        graph = UnifiedExecutionGraph(canonical(_read_pinned(self.artifact_directory, value["graph"])))
        decoded = graph.validate(expected_source=value["source_hash"])
        if decoded["mode"] != value["mode"] or set(value["node_configs"]) != {n["node_id"] for n in decoded["nodes"]}:
            raise ConfigurationError("UNIFIED_AUTHORIZATION_GRAPH_COVERAGE_DRIFT")
        for config_hash in value["node_configs"].values():
            _sha(config_hash)
        from .runtime_contracts import exp0_backend_config
        inventory = required_role_contracts(exp0_backend_config(), value["endpoint_identity"], environment)
        if value["qualification_inventory_hash"] != digest(inventory):
            raise ConfigurationError("UNIFIED_QUALIFICATION_INVENTORY_DRIFT")
        if value["mode"] == "DRY_RUN":
            if value["protocol_amendment"] is not None or value["pre_inference"] is not None:
                raise ConfigurationError("DRY_RUN_CANNOT_AUTHORIZE_SCIENTIFIC_CAMPAIGN")
        else:
            protocol = _read_pinned(self.artifact_directory, value["protocol_amendment"])
            validate_protocol_amendment(protocol, expected_source=value["source_hash"])
            pre = _read_pinned(self.artifact_directory, value["pre_inference"])
            validate_pre_inference(pre, graph=graph, protocol=protocol)
        return value, graph

    def validate_runtime(self, effective):
        value, graph = self.validate()
        config = effective.config
        policy = json.loads(config.runner.dev_policy_json)
        node = next((n for n in graph.validate()["nodes"] if n["node_id"] == policy.get("execution_node_id")), None)
        if (node is None or config.experiment_family != DEV_NAMESPACE or policy.get("study_kind") != EXECUTION_FAMILY
                or config.variant_id != node["variant_id"] or policy.get("experiment_id") != node["experiment_id"]
                or policy.get("execution_graph_hash") != graph.graph_hash
                or config.runner.source_hash != value["source_hash"]
                or effective.scientific_hash != value["node_configs"].get(node["node_id"])
                or policy.get("endpoint_identity") != value["endpoint_identity"]
                or policy.get("common_downstream_profile") != node["input_profile"]):
            raise ConfigurationError("UNIFIED_RUNTIME_NOT_BOUND_TO_AUTHORIZATION")
        if value["mode"] == "SCIENTIFIC_CAMPAIGN":
            protocol = _read_pinned(self.artifact_directory, value["protocol_amendment"])
            if policy["preregistration_hash"] != digest(protocol["approved_preregistration"]):
                raise ConfigurationError("UNIFIED_RUNTIME_PREREGISTRATION_MISMATCH")
        return node

    def validate_role_bindings(self, effective, qualification_path):
        """Existing source/environment checks plus exact operation/profile scope."""
        from .llm import SharedBackendConfig
        from .provider_reproducibility import load_qualification, _resolve_child_artifact
        node = self.validate_runtime(effective)
        value = json.loads(self.manifest_json)
        settings = json.loads(effective.config.runner.role_settings_json)
        backend = SharedBackendConfig.from_dict(settings["planner"]["settings"]["backend_config"])
        validate_provider_contract(backend, experiment_id=node["experiment_id"])
        policy = json.loads(effective.config.runner.dev_policy_json)
        manifest = load_qualification(qualification_path, policy["qualification_hash"])
        from .provider_reproducibility import VERSIONED_RUNTIME_QUALIFICATION_MANIFEST_SCHEMA
        from .runtime_contracts import current_e1_backend_config
        schema = (VERSIONED_RUNTIME_QUALIFICATION_MANIFEST_SCHEMA
                  if node["experiment_id"] == "E1" and backend == current_e1_backend_config()
                  else "r7.runtime-qualification-manifest.v1")
        if manifest.get("schema_version") != schema:
            raise ConfigurationError("UNIFIED_OPERATION_SCOPED_QUALIFICATION_REQUIRED")
        by_role = {b["role"]: b for b in manifest["role_bindings"]}
        for role in node["active_roles"]:
            public = "claim_decomposer" if role == "decomposer" else role
            binding = by_role.get(public)
            if binding is None:
                raise ConfigurationError("LIVE_ROLE_QUALIFICATION_REQUIRED: " + role)
            child = _resolve_child_artifact(qualification_path, binding["receipt_path"])
            receipt = load_qualification(child, binding["receipt_sha256"])
            expected = _role_descriptor(role, settings[role], node["input_profile"],
                                        value["endpoint_identity"], value["execution_environment"])
            scope = receipt.get("unified_scope")
            _closed(scope, {"execution_family", "qualification_contract_id", "role", "input_profile",
                            "applicable_nodes", "applicable_variants"}, "UNIFIED_ROLE_SCOPE_REQUIRED")
            if (scope["execution_family"] != EXECUTION_FAMILY or scope["role"] != role
                    or scope["qualification_contract_id"] != expected["qualification_contract_id"]
                    or scope["input_profile"] != expected["input_profile"]
                    or node["node_id"] not in scope["applicable_nodes"]
                    or node["variant_id"] not in scope["applicable_variants"]
                    or any(v not in AUTHORIZED_VARIANTS for v in scope["applicable_variants"])):
                raise ConfigurationError("UNIFIED_ROLE_OPERATION_PROFILE_MISMATCH: " + role)

    def require_scientific_execution(self):
        value, _ = self.validate()
        if value["mode"] != "SCIENTIFIC_CAMPAIGN":
            raise ConfigurationError("UNIFIED_DRY_RUN_SCIENTIFIC_EXECUTION_FORBIDDEN")


def validate_protocol_amendment(value, *, expected_source):
    _closed(value, {"schema_version", "execution_family", "source_hash", "primary_experiment",
        "supporting_experiments", "historical_E1_excluded", "comparative_outcomes_before_freeze",
        "test_policy", "approved_preregistration", "experiment_matrix_hash", "researcher_approval"},
        "UNIFIED_CLOSED_PROTOCOL_REQUIRED")
    from .paired_campaign import validate_preregistration
    validate_preregistration(value["approved_preregistration"])
    if (value["schema_version"] != "phase4.unified-protocol-amendment.v1"
            or value["execution_family"] != EXECUTION_FAMILY or value["source_hash"] != expected_source
            or value["primary_experiment"] != "E1" or value["supporting_experiments"] != ["E2", "E3", "E4"]
            or value["historical_E1_excluded"] is not True or value["comparative_outcomes_before_freeze"] != 0
            or value["test_policy"] != TEST_POLICY or value["experiment_matrix_hash"] != digest(experiment_matrix())
            or type(value["researcher_approval"]) is not str or not value["researcher_approval"].strip()):
        raise ConfigurationError("UNIFIED_PROTOCOL_SCIENTIFIC_DRIFT")


def validate_pre_inference(value, *, graph, protocol):
    _closed(value, {"schema_version", "execution_family", "source_hash", "graph_hash", "protocol_hash",
        "comparative_outcomes_observed", "official_metrics_observed", "provider_readiness",
        "test_policy", "timeout_seconds", "max_retries", "automatic_redirects"},
        "UNIFIED_CLOSED_PRE_INFERENCE_REQUIRED")
    if value != {"schema_version": "phase4.unified-pre-inference.v1", "execution_family": EXECUTION_FAMILY,
        "source_hash": graph.validate()["source_hash"], "graph_hash": graph.graph_hash,
        "protocol_hash": digest(protocol), "comparative_outcomes_observed": 0, "official_metrics_observed": 0,
        "provider_readiness": "PASS", "test_policy": TEST_POLICY,
        "timeout_seconds": 30, "max_retries": 0, "automatic_redirects": False}:
        raise ConfigurationError("UNIFIED_PRE_INFERENCE_GATE_FAILED")


class CellState(str, Enum):
    PLANNED = "PLANNED"
    ATTEMPTED = "ATTEMPTED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    UNATTEMPTED = "UNATTEMPTED"


@dataclass(frozen=True)
class ComparativeCellResult:
    """Execution failure is separate from semantic ANSWER/ABSTAIN."""
    terminal_action: str | None
    raw_output: dict | None
    resources: dict | None
    trajectory: dict | None
    failure: dict | None = None
    mechanism: dict | None = None

    def __post_init__(self):
        if self.failure is not None:
            if self.terminal_action is not None or self.raw_output is not None:
                raise ConfigurationError("UNIFIED_FAILURE_CANNOT_BE_SEMANTIC_OUTCOME")
            _closed(self.failure, {"stage", "code", "provider_provenance"}, "UNIFIED_FAILURE_PROVENANCE_REQUIRED")
            if type(self.failure["stage"]) is not str or type(self.failure["code"]) is not str:
                raise ConfigurationError("UNIFIED_INVALID_FAILURE")
        elif self.terminal_action not in ("ANSWER", "ABSTAIN") or type(self.raw_output) is not dict:
            raise ConfigurationError("UNIFIED_VALID_TERMINAL_OUTCOME_REQUIRED")
        canonical(self.to_dict())  # Null retained; nonfinite values rejected.

    def to_dict(self):
        return {"terminal_action": self.terminal_action, "raw_output": self.raw_output,
                "resources": self.resources, "trajectory": self.trajectory,
                "failure": self.failure, "mechanism": self.mechanism}


def runtime_mechanism(runtime):
    """Runtime-safe diagnostics only, never external correctness labels."""
    plan = getattr(runtime, "plan", None)
    pre = getattr(runtime, "pre", None)
    return {"source_aware_mechanism_enabled": runtime.effective.variant.source_aware_obligation_state,
            "source_constraint_present": any(o.source_constraint is not None for o in plan.obligations) if plan else False,
            "source_blocker_triggered": any(o.source_validity.value != "valid" for o in pre.observations) if pre else None,
            "verification_placement": {"PRE": runtime.effective.variant.pre_generation_verification,
                                        "POST": runtime.effective.variant.atomic_post_verifier}}


class SharedPreparationFailure(Exception):
    def __init__(self, result):
        self.result = result
        super().__init__("UNIFIED_SHARED_PREPARATION_FAILED")


class UnifiedCampaignOrchestrator:
    """One-shot ordered cell executor; freezes raw state on the first failure.

    A callback supplies scientific execution without duplicating reducers. Dry
    runs require explicit synthetic identifiers. Production execution requires
    a hash-bound authorization and cannot use the dry-run callback boundary.
    """
    def __init__(self, graph, output_directory, *, authorization=None):
        if type(graph) is not UnifiedExecutionGraph:
            raise ConfigurationError("UNIFIED_TYPED_GRAPH_REQUIRED")
        self.graph = graph
        self.value = graph.validate()
        self.authorization = authorization
        if self.value["mode"] == "SCIENTIFIC_CAMPAIGN":
            if type(authorization) is not UnifiedCampaignAuthorization:
                raise ConfigurationError("UNIFIED_CAMPAIGN_AUTHORIZATION_REQUIRED")
            authorization.require_scientific_execution()
            if authorization.validate()[1].graph_hash != graph.graph_hash:
                raise ConfigurationError("UNIFIED_ORCHESTRATOR_GRAPH_MISMATCH")
        self.directory = Path(output_directory)
        if (self.value["mode"] == "SCIENTIFIC_CAMPAIGN"
                and not self.directory.resolve().is_relative_to(authorization.workspace.resolve())):
            raise ConfigurationError("UNIFIED_OUTPUT_OUTSIDE_WORKSPACE")
        self._executed = False

    def run_dry(self, execute_cell, *, prepare_group=None):
        if self.value["mode"] != "DRY_RUN":
            raise ConfigurationError("UNIFIED_FAKE_CALLBACK_FORBIDDEN_IN_SCIENTIFIC_CAMPAIGN")
        return self._run(execute_cell, prepare_group=prepare_group)

    def run_scientific(self, *, effective_configs, dependency_builder, benchmark_adapter):
        """Production constructors plus existing native/E1-paired workflows."""
        from .dev_execution import DevSample, recovery_dev_inputs
        from .benchmark_koa import KOABenchmarkAdapter
        from .paired_campaign import PairedArmRuntime, prepare_shared_block, validate_matched_configs
        from .real_construction import build_real_runtime
        from .runner import SampleStatus
        if self.value["mode"] != "SCIENTIFIC_CAMPAIGN":
            raise ConfigurationError("UNIFIED_DRY_RUN_SCIENTIFIC_EXECUTION_FORBIDDEN")
        self.authorization.require_scientific_execution()
        if set(effective_configs) != {n["node_id"] for n in self.value["nodes"]}:
            raise ConfigurationError("UNIFIED_RUNTIME_CONFIG_COVERAGE_MISMATCH")
        if type(benchmark_adapter) is not KOABenchmarkAdapter or not benchmark_adapter.connection.runtime_contract_ready:
            raise ConfigurationError("UNIFIED_APPROVED_DEV_RUNTIME_ADAPTER_REQUIRED")
        release = benchmark_adapter.connection.identity.manifest_sha256
        if any(e.config.dataset.digest != release for e in effective_configs.values()):
            raise ConfigurationError("UNIFIED_BENCHMARK_RELEASE_DRIFT")
        samples = recovery_dev_inputs(benchmark_adapter)
        sample_by_id = {s.sample_id: s for s in samples}
        if (len(sample_by_id) != len(samples) or set(sample_by_id) != set(self.value["question_ids"])
                or any(type(s) is not DevSample for s in samples)):
            raise ConfigurationError("UNIFIED_RUNTIME_POPULATION_MISMATCH")
        for effective in effective_configs.values():
            self.authorization.validate_runtime(effective)
        validate_matched_configs(effective_configs[node_id("E1", ARM_A)], effective_configs[node_id("E1", ARM_B)])

        def build(cell, nid=None):
            effective = effective_configs[nid or cell["node_id"]]
            return build_real_runtime(effective, dependency_builder(effective, cell),
                                      unified_campaign=self.authorization)

        def prepare(cell):
            from time import perf_counter
            runtime = build(cell, node_id("E1", ARM_A))
            runtime._shared_preparation_mode = True
            started = perf_counter()
            try:
                prepared = prepare_shared_block(runtime, sample_by_id[cell["question_id"]], cell["replicate_id"])
                artifact = prepared.artifact()
                artifact.update(shared_artifact_id=cell["shared_preparation_group"],
                    exposure_map={node_id("E1", ARM_A): "PLAN_AND_E0",
                                  node_id("E1", ARM_B): "E0_PRE_ONLY_PLAN_DOWNSTREAM_ONLY"})
                from .runner import safe_data
                artifact.update(evidence_bundle=safe_data(prepared.memory.bundle),
                                source_policy=safe_data(prepared.source_policy))
                return prepared, artifact
            except Exception as exc:
                from .llm import LLMRoleError
                if hasattr(runtime, "usage"):
                    runtime._finish_usage(started)
                provenance = exc.diagnostic() if isinstance(exc, LLMRoleError) else None
                step = getattr(runtime, "current_step", None)
                result = ComparativeCellResult(None, None, getattr(runtime, "usage", None),
                    {"events": getattr(runtime, "events", [])},
                    {"stage": step.kind.value if step is not None else "SHARED_PREPARATION",
                     "code": type(exc).__name__, "provider_provenance": provenance})
                raise SharedPreparationFailure(result) from None
            finally:
                self._close_runtime(runtime)

        def execute(cell, shared):
            runtime = build(cell)
            if cell["experiment_id"] == "E1":
                runtime = PairedArmRuntime(runtime, shared)
            try:
                result = runtime.run_recovery(sample_by_id[cell["question_id"]])
                resources = json.loads(result.resource_usage_json)
                trajectory = json.loads(result.trajectory_json)
                if result.status not in (SampleStatus.COMPLETED_ANSWER, SampleStatus.COMPLETED_ABSTAIN):
                    failures = [event["data"] for event in trajectory["events"] if event["name"] == "role.failure"]
                    failure = failures[-1] if failures else {}
                    return ComparativeCellResult(None, None, resources, trajectory,
                        {"stage": failure.get("controller_phase", "RUNTIME"), "code": result.prediction.diagnostic_code,
                         "provider_provenance": resources.get("provider_calls")}, runtime_mechanism(runtime))
                action = "ANSWER" if result.status is SampleStatus.COMPLETED_ANSWER else "ABSTAIN"
                return ComparativeCellResult(action, result.internal_output(), resources, trajectory,
                                             mechanism=runtime_mechanism(runtime))
            finally:
                self._close_runtime(runtime)
        return self._run(execute, prepare_group=prepare)

    @staticmethod
    def _close_runtime(runtime):
        client = getattr(runtime.actual_components["backend"].transport, "_client", None)
        if client is not None:
            client.close()

    def _write(self, relative, value):
        path = self.directory / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = (canonical(value) + "\n").encode("utf-8")
        with path.open("xb") as stream:
            stream.write(raw)
        return {"path": relative, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}

    def _run(self, execute_cell, *, prepare_group):
        if self._executed or self.directory.exists():
            raise ConfigurationError("UNIFIED_NO_RESUME_OR_OVERWRITE")
        self._executed = True
        self.directory.mkdir(parents=True, exist_ok=False)
        self._write("execution.started.json", {"graph_hash": self.graph.graph_hash, "mode": self.value["mode"]})
        pins, cells, shared_cache, shared_receipts = [], [], {}, []
        pins.append({"path": "execution.started.json",
                     "sha256": hashlib.sha256((self.directory / "execution.started.json").read_bytes()).hexdigest(),
                     "bytes": (self.directory / "execution.started.json").stat().st_size})
        failed = False
        for cell in self.value["schedule"]:
            row = {**cell, "state": CellState.UNATTEMPTED.value if failed else CellState.PLANNED.value,
                   "result": None, "shared_preparation_pin": None}
            if not failed:
                row["state"] = CellState.ATTEMPTED.value
                pins.append(self._write("attempts/" + cell["cell_id"] + ".json", row))
                try:
                    if self.authorization is not None:
                        self.authorization.validate()
                    group = cell["shared_preparation_group"]
                    if group and group not in shared_cache:
                        if prepare_group is None:
                            raise ConfigurationError("UNIFIED_E1_SHARED_PREPARATION_REQUIRED")
                        prepared, artifact = prepare_group(cell)
                        pin = self._write("shared/" + group + ".json", artifact)
                        pins.append(pin)
                        shared_cache[group] = (prepared, pin)
                        shared_receipts.append({"group": group, "artifact": artifact, "pin": pin})
                    shared = shared_cache[group][0] if group else None
                    row["shared_preparation_pin"] = shared_cache[group][1] if group else None
                    result = execute_cell(cell, shared)
                    if type(result) is not ComparativeCellResult:
                        raise ConfigurationError("UNIFIED_TYPED_CELL_RESULT_REQUIRED")
                except Exception as exc:
                    # No exception strings or request dumps; preserve structured
                    # provider provenance when the boundary supplies it.
                    from .llm import LLMRoleError
                    provenance = exc.diagnostic() if isinstance(exc, LLMRoleError) else None
                    result = exc.result if isinstance(exc, SharedPreparationFailure) else ComparativeCellResult(None, None, None, None,
                        {"stage": "SHARED_PREPARATION" if cell["shared_preparation_group"] not in shared_cache
                         and cell["shared_preparation_group"] else "CELL_EXECUTION",
                         "code": type(exc).__name__, "provider_provenance": provenance})
                row["result"] = result.to_dict()
                failed = result.failure is not None
                row["state"] = CellState.FAILED.value if failed else CellState.COMPLETED.value
            pins.append(self._write("cells/" + cell["cell_id"] + ".json", row))
            cells.append(row)
        state = {"schema_version": "phase4.unified-raw-state.v1", "execution_family": EXECUTION_FAMILY,
            "graph_hash": self.graph.graph_hash, "source_hash": self.value["source_hash"], "mode": self.value["mode"],
            "status": "FAILED_EXECUTION" if failed else "COMPLETED", "cells": cells,
            "shared_preparation": shared_receipts,
            "counts": {"planned": len(cells), "attempted": sum(r["state"] in ("COMPLETED", "FAILED") for r in cells),
                "completed": sum(r["state"] == "COMPLETED" for r in cells),
                "failed": sum(r["state"] == "FAILED" for r in cells),
                "unattempted": sum(r["state"] == "UNATTEMPTED" for r in cells)}}
        validate_raw_state(state, self.graph)
        pins.append(self._write("raw_state.json", state))
        freeze = {"schema_version": "phase4.unified-freeze.v1", "execution_family": EXECUTION_FAMILY,
            "graph_hash": self.graph.graph_hash, "source_hash": self.value["source_hash"], "mode": self.value["mode"],
            "status": state["status"], "raw_frozen_before_evaluation": True,
            "official_metrics_observed": 0, "test_policy": TEST_POLICY, "artifacts": pins,
            "counts": state["counts"]}
        self._write("freeze_receipt.json", freeze)
        return state


def validate_raw_state(value, graph):
    _closed(value, {"schema_version", "execution_family", "graph_hash", "source_hash", "mode", "status",
        "cells", "shared_preparation", "counts"}, "UNIFIED_CLOSED_RAW_STATE_REQUIRED")
    expected = graph.validate()
    if (value["schema_version"] != "phase4.unified-raw-state.v1" or value["execution_family"] != EXECUTION_FAMILY
            or value["graph_hash"] != graph.graph_hash or value["source_hash"] != expected["source_hash"]
            or value["mode"] != expected["mode"] or len(value["cells"]) != len(expected["schedule"])):
        raise ConfigurationError("UNIFIED_RAW_STATE_IDENTITY_DRIFT")
    failed = False
    for row, scheduled in zip(value["cells"], expected["schedule"]):
        _closed(row, {*scheduled, "state", "result", "shared_preparation_pin"}, "UNIFIED_CLOSED_CELL_REQUIRED")
        if {k: row[k] for k in scheduled} != scheduled:
            raise ConfigurationError("UNIFIED_RAW_CELL_SCHEDULE_DRIFT")
        if failed:
            if row["state"] != "UNATTEMPTED" or row["result"] is not None or row["shared_preparation_pin"] is not None:
                raise ConfigurationError("UNIFIED_FAIL_FAST_OR_MISSINGNESS_VIOLATION")
        else:
            if row["state"] not in ("COMPLETED", "FAILED") or type(row["result"]) is not dict:
                raise ConfigurationError("UNIFIED_INVALID_TERMINAL_CELL")
            _closed(row["result"], {"terminal_action", "raw_output", "resources", "trajectory", "failure", "mechanism"},
                    "UNIFIED_CLOSED_CELL_RESULT_REQUIRED")
            result = ComparativeCellResult(**row["result"])
            failed = result.failure is not None
            if (row["state"] == "FAILED") != failed:
                raise ConfigurationError("UNIFIED_FAILURE_STATE_MISMATCH")
    counts = {"planned": len(value["cells"]),
        "attempted": sum(r["state"] in ("COMPLETED", "FAILED") for r in value["cells"]),
        "completed": sum(r["state"] == "COMPLETED" for r in value["cells"]),
        "failed": sum(r["state"] == "FAILED" for r in value["cells"]),
        "unattempted": sum(r["state"] == "UNATTEMPTED" for r in value["cells"])}
    if value["counts"] != counts or value["status"] != ("FAILED_EXECUTION" if failed else "COMPLETED"):
        raise ConfigurationError("UNIFIED_FAILURE_ACCOUNTING_DRIFT")


def validate_raw_freeze(directory, expected_freeze_sha256, *, graph):
    """Mandatory hash preflight; parse no scientific outcomes before validation."""
    from .provider_reproducibility import load_qualification
    freeze = load_qualification(Path(directory) / "freeze_receipt.json", expected_freeze_sha256)
    _closed(freeze, {"schema_version", "execution_family", "graph_hash", "source_hash", "mode", "status",
        "raw_frozen_before_evaluation", "official_metrics_observed", "test_policy", "artifacts", "counts"},
        "UNIFIED_CLOSED_FREEZE_REQUIRED")
    if (freeze["schema_version"] != "phase4.unified-freeze.v1" or freeze["execution_family"] != EXECUTION_FAMILY
            or freeze["graph_hash"] != graph.graph_hash or freeze["source_hash"] != graph.validate()["source_hash"]
            or freeze["raw_frozen_before_evaluation"] is not True or freeze["official_metrics_observed"] != 0
            or freeze["test_policy"] != TEST_POLICY):
        raise ConfigurationError("UNIFIED_RAW_FREEZE_CONTRACT_DRIFT")
    root = Path(directory).resolve(strict=True)
    seen, validated = set(), {}
    for pin in freeze["artifacts"]:
        _closed(pin, {"path", "sha256", "bytes"}, "UNIFIED_CLOSED_ARTIFACT_PIN_REQUIRED")
        _sha(pin["sha256"])
        relative = Path(pin["path"])
        if relative.is_absolute() or ".." in relative.parts or pin["path"] in seen:
            raise ConfigurationError("UNIFIED_RAW_ARTIFACT_PATH_OR_DUPLICATE")
        path = (root / relative).resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file():
            raise ConfigurationError("UNIFIED_RAW_ARTIFACT_MISSING")
        raw = path.read_bytes()
        if len(raw) != pin["bytes"] or hashlib.sha256(raw).hexdigest() != pin["sha256"]:
            raise ConfigurationError("UNIFIED_RAW_ARTIFACT_HASH_OR_SIZE_DRIFT")
        seen.add(pin["path"])
        validated[pin["path"]] = raw
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    if actual != seen | {"freeze_receipt.json"} or "raw_state.json" not in validated:
        raise ConfigurationError("UNIFIED_UNEXPECTED_OR_MISSING_RAW_ARTIFACT")
    state = json.loads(validated["raw_state.json"])
    validate_raw_state(state, graph)
    if freeze["counts"] != state["counts"] or freeze["status"] != state["status"]:
        raise ConfigurationError("UNIFIED_FREEZE_INVENTORY_DRIFT")
    return state


def artifact_schemas():
    """Strict JSON schemas plus contextual production validation above.

    Hash/source/role authorization is always checked by the production reader;
    schema validity alone cannot grant scientific execution.
    """
    sha = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
    identifier = {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,100}$"}

    def closed(properties):
        return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}

    def array(items):
        return {"type": "array", "items": items}

    def nullable(schema):
        return {"anyOf": [schema, {"type": "null"}]}

    def const(value):
        return {"const": value}

    def base(version):
        return {"schema_version": const(version), "execution_family": const(EXECUTION_FAMILY)}

    pin = closed({"path": {"type": "string", "minLength": 1}, "sha256": sha,
                  "bytes": {"type": "integer", "minimum": 1}})
    cell = {"cell_id": identifier, "ordinal": {"type": "integer", "minimum": 0},
            "experiment_id": {"enum": list(EXPERIMENT_VARIANTS)}, "question_id": identifier,
            "replicate_id": {"enum": [1, 2, 3]}, "node_id": identifier,
            "variant_id": {"enum": sorted(AUTHORIZED_VARIANTS)}, "arm_order": {"enum": [0, 1, 2]},
            "shared_preparation_group": nullable(identifier)}
    counts = closed({k: {"type": "integer", "minimum": 0} for k in
                     ("planned", "attempted", "completed", "failed", "unattempted")})
    result = closed({"terminal_action": {"enum": ["ANSWER", "ABSTAIN", None]},
        "raw_output": nullable({"type": "object"}), "resources": nullable({"type": "object"}),
        "trajectory": nullable({"type": "object"}), "mechanism": nullable({"type": "object"}),
        "failure": nullable(closed({"stage": {"type": "string"}, "code": {"type": "string"},
                                      "provider_provenance": {}}))})
    raw_cell = closed({**cell, "state": {"enum": [s.value for s in CellState]},
                       "result": nullable(result), "shared_preparation_pin": nullable(pin)})
    endpoint = closed({"provider": const("openai"), "normalized_endpoint": {"type": "string"},
                       "policy": const("r6.5.qualified-endpoint.v1")})
    environment = closed({"schema_version": const("phase4.execution-environment.v1"),
        "versions": closed({"openai": const("3.15.0"), "httpx2": const("2.13.0"), "httpcore2": const("2.13.0")}),
        "sha256": sha})
    protocol = closed({**base("phase4.unified-protocol-amendment.v1"), "source_hash": sha,
        "primary_experiment": const("E1"), "supporting_experiments": const(["E2", "E3", "E4"]),
        "historical_E1_excluded": const(True), "comparative_outcomes_before_freeze": const(0),
        "test_policy": const(TEST_POLICY), "approved_preregistration": {"type": "object"},
        "experiment_matrix_hash": sha, "researcher_approval": {"type": "string", "minLength": 1}})
    pre = closed({**base("phase4.unified-pre-inference.v1"), "source_hash": sha, "graph_hash": sha,
        "protocol_hash": sha, "comparative_outcomes_observed": const(0), "official_metrics_observed": const(0),
        "provider_readiness": const("PASS"), "test_policy": const(TEST_POLICY),
        "timeout_seconds": const(30), "max_retries": const(0), "automatic_redirects": const(False)})
    nodes = {n["node_id"]: sha for n in graph_nodes()}
    definitions = {
        "protocol_amendment": protocol,
        "experiment_matrix": closed({**base("phase4.unified-experiment-matrix.v1"),
                                     "source_hash": sha, "experiments": const(experiment_matrix())}),
        "execution_graph": closed({**base(GRAPH_SCHEMA), "source_hash": sha, "mode": {"enum": ["DRY_RUN", "SCIENTIFIC_CAMPAIGN"]},
            "replicate_count": const(3), "question_ids": {**array(identifier), "uniqueItems": True, "minItems": 1},
            "experiments": const(experiment_matrix()), "nodes": const(graph_nodes()),
            "schedule": array(closed(cell)), "cross_experiment_FULL_reuse": const(False),
            "failure_policy": const(FAILURE_POLICY), "test_policy": const(TEST_POLICY)}),
        "schedule": closed({**base("phase4.unified-schedule.v1"), "source_hash": sha,
                            "graph_hash": sha, "cells": array(closed(cell))}),
        "pre_inference": pre,
        "authorization": closed({**base(AUTHORIZATION_SCHEMA), "mode": {"enum": ["DRY_RUN", "SCIENTIFIC_CAMPAIGN"]},
            "source_hash": sha, "graph": pin, "node_configs": closed(nodes), "qualification_inventory_hash": sha,
            "endpoint_identity": endpoint, "execution_environment": environment, "timeout_seconds": const(30),
            "max_retries": const(0), "automatic_redirects": const(False),
            "protocol_amendment": nullable(pin), "pre_inference": nullable(pin)}),
        "raw_cell": raw_cell,
        "raw_state": closed({**base("phase4.unified-raw-state.v1"), "graph_hash": sha, "source_hash": sha,
            "mode": {"enum": ["DRY_RUN", "SCIENTIFIC_CAMPAIGN"]}, "status": {"enum": ["COMPLETED", "FAILED_EXECUTION"]},
            "cells": array(raw_cell), "shared_preparation": array(closed({"group": identifier,
                "artifact": {"type": "object"}, "pin": pin})), "counts": counts}),
        "freeze_receipt": closed({**base("phase4.unified-freeze.v1"), "graph_hash": sha, "source_hash": sha,
            "mode": {"enum": ["DRY_RUN", "SCIENTIFIC_CAMPAIGN"]}, "status": {"enum": ["COMPLETED", "FAILED_EXECUTION"]},
            "raw_frozen_before_evaluation": const(True), "official_metrics_observed": const(0),
            "test_policy": const(TEST_POLICY), "artifacts": array(pin), "counts": counts}),
    }
    return {name: {"$schema": "https://json-schema.org/draft/2020-12/schema", **schema}
            for name, schema in definitions.items()}
