"""Explicit runtime identities; construction defaults never reconstruct history.

The legacy backend is proven by the frozen S1 and V3 effective configurations.
Their native backend/role hashes are retained, without adding fields to the old
serialization. The versioned wrapper is a new identity, not a replacement pin.
"""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

from .experiment import ConfigurationError
from .llm import SharedBackendConfig
from .runner_config import canonical, digest


SCHEMA_VERSION = "runtime.resolved-contract.v1"
LEGACY_VERSION = "r6.backend-role-identity.v1"
PREVIOUS_E1_VERSION = "phase4.e1.runtime-identity.v1"
QUERY_256_E1_VERSION = "phase4.e1.runtime-identity.v2"
POST_V1_E1_VERSION = "phase4.e1.runtime-identity.v3"
BATCHED_E1_VERSION = "phase4.e1.runtime-identity.v4"
PAIR_SCOPE_E1_VERSION = "phase4.e1.runtime-identity.v5"
RESOLUTION_E1_VERSION = "phase4.e1.runtime-identity.v6"
GROUNDING_E1_VERSION = "phase4.e1.runtime-identity.v7"
E1_VERSION = "phase4.e1.runtime-identity.v8"
VERIFIER_MODEL_E1_VERSION = "phase4.e1.runtime-identity.v9"
CORRECTNESS_E1_VERSION = "m1e.prospective-runtime-identity.v2"
CORRECTNESS_VERIFIER_VERSION = "m1e.prospective-verifier-runtime-identity.v2"
STAGED_E1_VERSION = "m2.staged-post-runtime-identity.v1"
HISTORICAL_GROUNDING_V7_HASHES = frozenset({
    "d224bbde613a46aaf9fe6a746aa1231e9c6f3e2c1d96551b1fbbb47bfe666408",
    "ba30cd6efcea2002febbbbed7229ccff1c9a1f7d67f205d34d16ab49fd3db72d",
})
# Exact explicit manifests frozen before pair-semantic clarification. Historical
# deserialization does not reconstruct them from today's prompts or defaults.
HISTORICAL_BATCHED_V4_HASHES = frozenset({
    "3a02305bf33dab59d659bc06b688003abdf0c430049da9294b12acb3602c7f32",
    "1dc0382c7131c762fa056ee71565e5ef2dbbe2b26c833a67f0214afb13861639",
})
# Exact explicit pre-resolution-adjudication manifests; never rebuilt from a
# current semantic definition, prompt or schema.
HISTORICAL_PAIR_SCOPE_V5_HASHES = frozenset({
    "1bced0c5ec2bc1a64d0f9d4c10ad547c5d6883b2941e5c7118902369bf8a36a9",
    "5f35ef7b97d8f5e3e497defa2e968733b5a4cb156b28286660b0da02c440fac9",
})
HISTORICAL_RESOLUTION_V6_HASHES = frozenset({
    "2d4bba21af2fb06cdd4de9d19a367017434cf66d8bff2897c99cd78f10074b38",
    "8e2a39a519c938a374ed51be3a92cf2f11d0165dc4bc45ccb5ccc33c426a0add",
})
LEGACY_BACKEND_HASH = "8ceef2ce16fa11d4894308a2bd5d06c619b9b7cb1be280612b4998f43f1d4c4c"
LEGACY_PROOFS = {
    "artifacts/future_configs/exp0_r6_pending/effective_config.json":
        "fafe1f7c875eba637ce70f58f87c8ec5d416561a4861636655f9e6512b5c9e8e",
    "artifacts/future_configs/exp0_r63_qualified/effective_config.json":
        "9c5dd40bf9abcf7a8dd353b2a3202b6743ddf3454c7d59fd3334e253e95c6e91",
    "artifacts/future_configs/exp0_r65_qualified/effective_config.json":
        "42b64f61ca1664f7347738d17e01353b1884e54088addfba2642228bb56c0d86",
    "artifacts/future_configs/medcpt_128_s1_deterministic_ready_candidate/effective_config.json":
        "8ea83112892d82884fc0f0b7ff9b76e0ca9bf5d72ccb45f8014b8f9e403a7bc8",
    "artifacts/future_configs/medcpt_128_v3_grounded_discrepancy_authorized/effective_config.json":
        "fee0d979dbafc252bb2b3d7bc3f286ff0e76be476194c9e340d237b022ba78ef",
}
LEGACY_ROLE_SET_HASHES = frozenset({
    "b0697514a0e7821f8af6417964565b398b6db6b9b79bc8c974967794dbc40bf7",
    "3a04c179fc0bac212b2d6439c32c4c69512d87c4db14a2f49df05638a695074d",
    "f000ded2a68017c3dfd700f7577c7b9fdabcb40f616eb428b433200e27fc5fd6",
})


def exp0_backend_config():
    """Frozen EXP0 values, independent of every SharedBackendConfig default."""
    value = SharedBackendConfig(
        provider_id="openai", model_id="gpt-5.6-luna", reasoning_effort="medium",
        global_output_token_limit=8192,
        role_output_token_limits={"planner": 1024, "pre_verifier": 2048,
            "generator": 4096, "claim_decomposer": 2048, "post_verifier": 3072},
        timeout_seconds=30.0, max_retries=0, tools_enabled=False, request_budget_limit=9)
    if digest(value.to_dict()) != LEGACY_BACKEND_HASH:
        raise ConfigurationError("LEGACY_CONTRACT_IDENTITY_NOT_PROVABLE")
    return value


def current_e1_backend_config():
    """One prospective E1 backend, explicit for both arms and all roles."""
    return SharedBackendConfig(
        provider_id="openai", model_id="gpt-5.6-luna", reasoning_effort="medium",
        global_output_token_limit=8192,
        role_output_token_limits={"planner": 1024, "pre_verifier": 2048,
            "generator": 4096, "claim_decomposer": 4096, "post_verifier": 4096},
        timeout_seconds=120.0, max_retries=0, tools_enabled=False, request_budget_limit=None)


def terra_verifier_backend_config():
    """Explicit verifier-only model amendment; backbone defaults remain frozen."""
    from dataclasses import replace
    return replace(current_e1_backend_config(), model_id="gpt-5.6-terra",
                   model_scope="POST_VERIFIER_ONLY")


def recovered_e1_backend_config():
    """DEV-tuned reference runtime, distinct from the historical strict backend.

    Pairwise twice exhausted 4096 including 1634/1729 reasoning tokens. Compact
    code-owned output aliases reduce repeated IDs; 6144 grants stage-specific
    headroom without changing ten-pair coverage or the global 8192 ceiling.
    Diagnosis retains 6144; remedies/revision retain 4096. These bounds do not
    guarantee every future model output fits; exhaustion is never retried.
    """
    from dataclasses import replace
    from .referenced_post import PAIR_OPERATION,DIAGNOSIS_OPERATION,ASSESSMENT_OPERATION
    original=current_e1_backend_config()
    return replace(original,role_output_token_limits={**original.role_output_token_limits,'post_verifier':6144},
        operation_output_token_limits={PAIR_OPERATION:6144,DIAGNOSIS_OPERATION:6144,
            ASSESSMENT_OPERATION:4096,'generate':4096,'revise':4096})


def m4_e1_backend_config():
    """Prospective runtime: same model; Diagnosis/Remedies within global 8192.

    The operation cap is an upper ceiling. Actual <=8-target calls use 4096;
    larger requests use 8192. Diagnosis has an 8192 ceiling after observed
    6144-token exhaustion. Both can still fail explicitly without retry.
    """
    from dataclasses import replace
    from .referenced_post import ASSESSMENT_OPERATION, DIAGNOSIS_OPERATION
    previous=recovered_e1_backend_config()
    return replace(previous,role_output_token_limits={**previous.role_output_token_limits,'post_verifier':8192},operation_output_token_limits={
        **previous.operation_output_token_limits,ASSESSMENT_OPERATION:8192,DIAGNOSIS_OPERATION:8192})


def validate_verifier_backend(config, backbone):
    if type(config) is not SharedBackendConfig or type(backbone) is not SharedBackendConfig:
        raise ConfigurationError("EXPLICIT_VERIFIER_CONFIGURATION_REQUIRED")
    value = config.to_dict()
    value.pop("model_scope", None)
    value["model_id"] = backbone.model_id
    if config.model_scope != "POST_VERIFIER_ONLY" or value != backbone.to_dict():
        raise ConfigurationError("VERIFIER_NON_MODEL_PARAMETER_DRIFT")
    return config


def explicit_backend(value):
    """Deserialize a complete closed contract, never supplying missing values."""
    fields = {"provider_id", "model_id", "reasoning_effort", "global_output_token_limit",
        "role_output_token_limits", "timeout_seconds", "max_retries", "tools_enabled",
        "request_budget_limit"}
    if type(value) is dict and value.get("model_scope") == "POST_VERIFIER_ONLY":
        fields |= {"model_scope"}
    if type(value) is dict and "operation_output_token_limits" in value:
        fields |= {"operation_output_token_limits"}
    if type(value) is not dict or set(value) != fields:
        raise ConfigurationError("EXPLICIT_RUNTIME_VALUES_REQUIRED")
    limits = value["role_output_token_limits"]
    if type(limits) is not dict or set(limits) != {
            "planner", "pre_verifier", "generator", "claim_decomposer", "post_verifier"}:
        raise ConfigurationError("EXPLICIT_ROLE_CEILINGS_REQUIRED")
    if (type(value["tools_enabled"]) is not bool
            or type(value["global_output_token_limit"]) is not int
            or type(value["max_retries"]) is not int
            or any(type(v) is not int for v in limits.values())
            or (value["request_budget_limit"] is not None
                and type(value["request_budget_limit"]) is not int)):
        raise ConfigurationError("INVALID_RUNTIME_VALUE_TYPE")
    try:
        config = SharedBackendConfig.from_dict(value)
    except (ValueError, TypeError, KeyError) as exc:
        raise ConfigurationError("INVALID_EXPLICIT_RUNTIME_VALUES") from exc
    if config.to_dict() != value:
        raise ConfigurationError("NONCANONICAL_RUNTIME_VALUES")
    return config


@dataclass(frozen=True)
class FrozenRuntimeContract:
    """Immutable canonical bytes contain resolved values, never symbolic DEFAULT."""
    serialized: str

    def __post_init__(self):
        try:
            value = json.loads(self.serialized)
        except (ValueError, TypeError) as exc:
            raise ConfigurationError("INVALID_RUNTIME_CONTRACT") from exc
        fields = {"schema_version", "contract_version", "backend_config", "roles",
                  "transport_contract", "boundary_contracts"}
        if type(value) is not dict or set(value) != fields:
            raise ConfigurationError("RUNTIME_CONTRACT_VERSION_AND_VALUES_REQUIRED")
        if (value["schema_version"] != SCHEMA_VERSION
                or value["contract_version"] not in {LEGACY_VERSION, PREVIOUS_E1_VERSION, QUERY_256_E1_VERSION, POST_V1_E1_VERSION, BATCHED_E1_VERSION, PAIR_SCOPE_E1_VERSION, RESOLUTION_E1_VERSION, GROUNDING_E1_VERSION, E1_VERSION, VERIFIER_MODEL_E1_VERSION, CORRECTNESS_E1_VERSION, CORRECTNESS_VERIFIER_VERSION, STAGED_E1_VERSION}):
            raise ConfigurationError("UNKNOWN_RUNTIME_CONTRACT_VERSION")
        backend = explicit_backend(value["backend_config"])
        roles = value["roles"]
        if type(roles) is not dict or not roles:
            raise ConfigurationError("EXPLICIT_RUNTIME_ROLES_REQUIRED")
        for name, role in roles.items():
            if type(name) is not str or not name or type(role) is not dict:
                raise ConfigurationError("INVALID_RUNTIME_ROLE_IDENTITY")
            if name != "policy":
                try:
                    role_backend = explicit_backend(role["settings"]["backend_config"])
                    prompt = role["settings"]["prompt_identity"]
                except (KeyError, TypeError) as exc:
                    raise ConfigurationError("EXPLICIT_RUNTIME_ROLE_VALUES_REQUIRED") from exc
                override = value["contract_version"] in {VERIFIER_MODEL_E1_VERSION, CORRECTNESS_VERIFIER_VERSION} and name == "post_verifier"
                if override:
                    validate_verifier_backend(role_backend, backend)
                if (not override and role_backend != backend) or type(prompt) is not dict or not {
                        "prompt_content_hash", "output_schema_hash", "prompt_version"} <= set(prompt):
                    raise ConfigurationError("RUNTIME_ROLE_BACKEND_OR_PROMPT_MISMATCH")
                role["settings"]["backend_config"] = role_backend.to_dict()
        value["backend_config"] = backend.to_dict()
        if value["contract_version"] == LEGACY_VERSION:
            if (digest(backend.to_dict()) != LEGACY_BACKEND_HASH
                    or digest(roles) not in LEGACY_ROLE_SET_HASHES
                    or value["transport_contract"] is not None or value["boundary_contracts"] != {}):
                raise ConfigurationError("LEGACY_RUNTIME_CONTRACT_MISMATCH")
        elif type(value["transport_contract"]) is not dict or type(value["boundary_contracts"]) is not dict:
            raise ConfigurationError("CURRENT_RUNTIME_BINDINGS_REQUIRED")
        if value["contract_version"] in {QUERY_256_E1_VERSION, POST_V1_E1_VERSION, BATCHED_E1_VERSION, PAIR_SCOPE_E1_VERSION, RESOLUTION_E1_VERSION, GROUNDING_E1_VERSION, E1_VERSION, VERIFIER_MODEL_E1_VERSION, CORRECTNESS_E1_VERSION, CORRECTNESS_VERIFIER_VERSION, STAGED_E1_VERSION}:
            from .retrieval_contracts import QueryEnvelope, CURRENT_QUERY_VERSION
            try:
                retrieval = value["boundary_contracts"]["retrieval_contract"]
                envelope = QueryEnvelope.from_dict(retrieval["query_envelope"])
            except (KeyError, TypeError) as exc:
                raise ConfigurationError("CURRENT_RETRIEVAL_CONTRACT_REQUIRED") from exc
            if envelope.contract_version != CURRENT_QUERY_VERSION:
                raise ConfigurationError("CURRENT_QUERY_ENVELOPE_REQUIRED")
        if value["contract_version"] == POST_V1_E1_VERSION:
            from .post_decision import VERSION, contract
            from .llm import LunaPostVerifier, adapter_prompt_identity
            from .role_profiles import VerificationProfile
            post = roles.get("post_verifier", {})
            if (value["boundary_contracts"].get("post_verifier_decision") != contract()
                    or post.get("settings", {}).get("post_decision_contract_version") != VERSION
                    or post.get("prompt_version") != VERSION
                    or post.get("settings", {}).get("prompt_identity") != adapter_prompt_identity(
                        LunaPostVerifier, verification_profile=VerificationProfile.OBLIGATION_AWARE,
                        post_decision_contract_version=VERSION)):
                raise ConfigurationError("CURRENT_POSTVERIFIER_V1_CONTRACT_REQUIRED")
        if value["contract_version"] == BATCHED_E1_VERSION:
            if digest(value) not in HISTORICAL_BATCHED_V4_HASHES:
                raise ConfigurationError("HISTORICAL_BATCHED_CONTRACT_IDENTITY_NOT_PROVABLE")
        if value["contract_version"] == PAIR_SCOPE_E1_VERSION:
            if digest(value) not in HISTORICAL_PAIR_SCOPE_V5_HASHES:
                raise ConfigurationError("HISTORICAL_PAIR_SCOPE_CONTRACT_IDENTITY_NOT_PROVABLE")
        if value["contract_version"] == RESOLUTION_E1_VERSION:
            if digest(value) not in HISTORICAL_RESOLUTION_V6_HASHES:
                raise ConfigurationError("HISTORICAL_RESOLUTION_CONTRACT_IDENTITY_NOT_PROVABLE")
        if value["contract_version"] == GROUNDING_E1_VERSION:
            if digest(value) not in HISTORICAL_GROUNDING_V7_HASHES:
                raise ConfigurationError("HISTORICAL_GROUNDING_CONTRACT_IDENTITY_NOT_PROVABLE")
        if value["contract_version"] in {E1_VERSION, VERIFIER_MODEL_E1_VERSION, CORRECTNESS_E1_VERSION, CORRECTNESS_VERIFIER_VERSION, STAGED_E1_VERSION}:
            from .post_decision import contract as decision_contract
            from .scoped_pairs import VERSION as PAIR_VERSION, contract as pair_contract
            from .llm import LunaPostVerifier, adapter_prompt_identity
            from .role_profiles import VerificationProfile
            from .answer_correctness import VERSION as CORRECTNESS_VERSION, contract as correctness_contract
            from .staged_post import VERSION as STAGED_VERSION, contract as staged_contract
            staged = value["contract_version"] == STAGED_E1_VERSION
            prospective = value["contract_version"] in {CORRECTNESS_E1_VERSION, CORRECTNESS_VERIFIER_VERSION, STAGED_E1_VERSION}
            selected_post = STAGED_VERSION if staged else CORRECTNESS_VERSION if prospective else PAIR_VERSION
            post = roles.get("post_verifier", {})
            if (backend != current_e1_backend_config()
                    or value["boundary_contracts"].get("post_verifier_decision") != decision_contract()
                    or value["boundary_contracts"].get("pair_verification") != pair_contract()
                    or post.get("settings", {}).get("post_decision_contract_version") != selected_post
                    or post.get("prompt_version") != selected_post
                    or post.get("settings", {}).get("prompt_identity") != adapter_prompt_identity(
                        LunaPostVerifier, verification_profile=VerificationProfile.OBLIGATION_AWARE,
                        post_decision_contract_version=selected_post)):
                raise ConfigurationError("CURRENT_BATCHED_POSTVERIFIER_CONTRACT_REQUIRED")
            if prospective:
                from .llm import LunaGenerator
                if value["boundary_contracts"].get("question_correctness") != (staged_contract() if staged else correctness_contract()):
                    raise ConfigurationError("CURRENT_QUESTION_CORRECTNESS_CONTRACT_REQUIRED")
                for name in ("generator", "reviser"):
                    if roles[name]["settings"]["prompt_identity"] != adapter_prompt_identity(
                            LunaGenerator, post_decision_contract_version=selected_post):
                        raise ConfigurationError("CURRENT_REVISION_FEEDBACK_CONTRACT_REQUIRED")
            if value["contract_version"] in {VERIFIER_MODEL_E1_VERSION, CORRECTNESS_VERIFIER_VERSION}:
                verifier = explicit_backend(post["settings"]["backend_config"])
                if (verifier != terra_verifier_backend_config() or post["model"] != verifier.model_id
                        or post["provider"] != verifier.provider_id
                        or value["boundary_contracts"].get("verifier_model") != verifier_identity(verifier, post["revision"])):
                    raise ConfigurationError("CURRENT_VERIFIER_MODEL_BINDING_REQUIRED")
        object.__setattr__(self, "serialized", canonical(value))

    @classmethod
    def from_dict(cls, value):
        return cls(canonical(value))

    def to_dict(self):
        return json.loads(self.serialized)

    @property
    def fingerprint(self):
        return digest(self.to_dict())

    @property
    def contract_version(self):
        return self.to_dict()["contract_version"]

    @property
    def backend_config(self):
        return explicit_backend(self.to_dict()["backend_config"])


def legacy_contract_from_snapshot(workspace, relative_path, *, contract_version):
    """Compatibility requires a known version AND an exact immutable proof pin.

    Legacy roles are copied from the owner config, not regenerated by today's
    adapter prompts. Transport/boundaries absent from native legacy role hashes
    remain explicitly unrepresented, rather than guessed.
    """
    if contract_version != LEGACY_VERSION or relative_path not in LEGACY_PROOFS:
        raise ConfigurationError("LEGACY_CONTRACT_IDENTITY_NOT_PROVABLE")
    root = Path(workspace).resolve(strict=True)
    path = (root / relative_path).resolve(strict=True)
    if not path.is_relative_to(root):
        raise ConfigurationError("LEGACY_CONTRACT_OUTSIDE_WORKSPACE")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != LEGACY_PROOFS[relative_path]:
        raise ConfigurationError("LEGACY_CONTRACT_PROOF_DRIFT")
    try:
        roles = json.loads(json.loads(raw)["config"]["runner"]["role_settings_json"])
        backend = explicit_backend(roles["planner"]["settings"]["backend_config"])
    except (KeyError, ValueError, TypeError) as exc:
        raise ConfigurationError("LEGACY_CONTRACT_IDENTITY_NOT_PROVABLE") from exc
    return FrozenRuntimeContract.from_dict({"schema_version": SCHEMA_VERSION,
        "contract_version": LEGACY_VERSION, "backend_config": backend.to_dict(),
        "roles": roles, "transport_contract": None, "boundary_contracts": {}})


def verifier_identity(config, revision):
    return {"provider":config.provider_id,"model_id":config.model_id,"revision":revision,
            "reasoning_effort":config.reasoning_effort,"temperature":None,"top_p":None,"seed":None}


def current_e1_contract(arm, *, backend_config, verifier_backend_config=None,
                         verifier_model_revision="UNRESOLVED_PROVIDER_ALIAS", post_decision_contract_version=None):
    """Capture current prompt/schema/policy values once, with explicit runtime."""
    from .real_construction import real_role_settings
    from .provider_reproducibility import endpoint_identity, alias_policy
    from .reference_integrity import contract as references
    from .source_eligibility import contract as sources
    from .evaluator_boundary import boundary_contract
    from .paired_campaign import ARM_A, ARM_B, DOWNSTREAM_PROFILE
    from .variants import get_variant
    from .runner_config import current_retrieval_contract
    from .post_decision import VERSION, contract as post_decision_contract
    from .scoped_pairs import VERSION as PAIR_VERSION, contract as pair_contract
    from .answer_correctness import VERSION as CORRECTNESS_VERSION, contract as correctness_contract
    from .staged_post import VERSION as STAGED_VERSION, contract as staged_contract
    selected_post = CORRECTNESS_VERSION if post_decision_contract_version is None else post_decision_contract_version
    if selected_post not in {CORRECTNESS_VERSION, STAGED_VERSION} or (selected_post == STAGED_VERSION and verifier_backend_config is not None):
        raise ConfigurationError("EXPLICIT_SUPPORTED_POST_RUNTIME_REQUIRED")
    if arm not in {ARM_A, ARM_B} or type(backend_config) is not SharedBackendConfig:
        raise ConfigurationError("CURRENT_E1_EXPLICIT_CONTRACT_REQUIRED")
    value = {"schema_version": SCHEMA_VERSION,
        "contract_version": STAGED_E1_VERSION if selected_post == STAGED_VERSION else CORRECTNESS_VERIFIER_VERSION if verifier_backend_config is not None else CORRECTNESS_E1_VERSION, "backend_config": backend_config.to_dict(),
        "roles": real_role_settings(backend_config, get_variant(arm),
            model_revision="UNRESOLVED_PROVIDER_ALIAS", post_decision_contract_version=selected_post,
            verifier_backend_config=verifier_backend_config, verifier_model_revision=verifier_model_revision),
        "transport_contract": {"endpoint_identity": endpoint_identity("https://api.openai.com/v1"),
            "timeout_semantics": "TRANSPORT_PHASE", "automatic_redirects": False,
            "alias_policy": alias_policy()},
        "boundary_contracts": {"source_policy": sources(), "reference_integrity": references(),
            "evaluator_boundary": boundary_contract(), "downstream_profile": DOWNSTREAM_PROFILE,
            "retrieval_contract": current_retrieval_contract(),
            "post_verifier_decision": post_decision_contract(),
            "pair_verification": pair_contract(),
            "question_correctness": staged_contract() if selected_post == STAGED_VERSION else correctness_contract(),
            "generic_O_blind": "QUESTION_EVIDENCE_PUBLIC_SOURCE_POLICY_PREVIOUS_GAPS_ONLY"}}
    if verifier_backend_config is not None:
        value["boundary_contracts"]["verifier_model"] = verifier_identity(verifier_backend_config, verifier_model_revision)
    return FrozenRuntimeContract.from_dict(value)


def validate_runtime_contract_binding(value, expected):
    if type(expected) is not FrozenRuntimeContract:
        raise ConfigurationError("EXPLICIT_EXPECTED_RUNTIME_CONTRACT_REQUIRED")
    observed = FrozenRuntimeContract.from_dict(value)
    if observed.fingerprint != expected.fingerprint:
        raise ConfigurationError("RUNTIME_CONTRACT_IDENTITY_MISMATCH")
    return observed


def validate_role_runtime_binding(contract, *, roles, backend_config):
    if type(contract) is not FrozenRuntimeContract:
        raise ConfigurationError("EXPLICIT_RUNTIME_CONTRACT_REQUIRED")
    frozen = contract.to_dict()
    if (frozen["backend_config"] != backend_config.to_dict()
            or any(frozen["roles"].get(name) != settings for name, settings in roles.items())):
        raise ConfigurationError("ROLE_RUNTIME_CONTRACT_MISMATCH")
    return contract


def validate_historical_receipt_identity(receipt, *, contract):
    """Historical native hashes only; explicitly NOT live/source authorization.

    Older receipts lack today's environment/source/version fields. They remain
    identifiable against their exact proven snapshot, never upgraded to a new
    qualification receipt by inserting defaults or missing evidence.
    """
    if type(contract) is not FrozenRuntimeContract or contract.contract_version != LEGACY_VERSION:
        raise ConfigurationError("HISTORICAL_CONTRACT_REQUIRED")
    frozen = contract.to_dict()
    if (type(receipt) is not dict or receipt.get("schema_version") != "r6.provider-qualification.v1"
            or receipt.get("backend_config_hash") != digest(frozen["backend_config"])):
        raise ConfigurationError("HISTORICAL_RECEIPT_IDENTITY_MISMATCH")
    names = receipt.get("logical_roles")
    if type(names) is not list or not names or len(names) != len(set(names)):
        raise ConfigurationError("HISTORICAL_RECEIPT_ROLES_REQUIRED")
    for name in names:
        settings = frozen["roles"].get(name)
        if (settings is None or receipt.get("role_to_contract", {}).get(name) != digest(settings)
                or digest(settings) not in receipt.get("contracts", {})):
            raise ConfigurationError("HISTORICAL_ROLE_IDENTITY_MISMATCH")
    return {"historical_identity": "PASS", "current_authorized": False,
            "validation_scope": "IDENTITY_ONLY_NOT_LIVE_AUTHORIZATION"}
