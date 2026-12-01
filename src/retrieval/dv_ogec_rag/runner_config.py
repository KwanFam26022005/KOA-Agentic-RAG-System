"""Resolve the existing ExperimentConfig against immutable I4 identities."""
from dataclasses import dataclass
import hashlib
import json
from typing import Mapping

from .experiment import ConfigurationError, ExperimentConfig, ExecutionMode, IdentityRef, RuntimeComponentConfig
from .koa_medcpt import MEDCPT_QUERY_MAX_TOKENS, active_retrieval_config
from .variants import get_variant, task_capabilities

FROZEN_I4_MANIFEST = "902dcb37c7d038dc556c1854428dd9033d31c6f3cdee1510b2971fa70edc0acb"
# Immutable physical document-index build configuration (historical M64).
FROZEN_I4_BUILD_CONFIG = "8ad28c825e423a92c3bd03fd17e92ba46e30cbedee12628adfcd189c38f18e6c"
# Active scientific retrieval configuration: identical to the index build
# config except for the researcher-approved MedCPT query capacity.
ACTIVE_RETRIEVAL_CONFIG = "0b008a29cd87907172436d475ace37c5ff2c203990d54b028ccdb541e1a34edd"
HISTORICAL_ACTIVE_RETRIEVAL_CONFIG = "69aae85ee5cb6287fec2131bb0f2f89a58fc0df01d87964123e6a30234a6d4f5"
MODEL_ROLES = frozenset({"planner", "pre_verifier", "generic_judge", "generator",
                         "reviser", "decomposer", "post_verifier", "policy"})


def runtime_component_contracts():
    """Names of the actual composition boundaries instantiated by RuntimeFactory."""
    names = {"planner": "ConfiguredRole.planner", "retriever": "ConfiguredRetriever",
             "evidence_memory": "EvidenceMemory", "pre_verifier": "ConfiguredRole.pre_verifier",
             "generator": "ConfiguredRole.generator", "claim_decomposer": "ConfiguredRole.decomposer",
             "post_verifier": "ConfiguredRole.post_verifier", "decision_policy": "ConfiguredRole.policy",
             "policy_guard": "WorkflowPolicyGuard", "action_executor": "WorkflowActionExecutor"}
    return RuntimeComponentConfig(**{key: IdentityRef.known(value, version="i5.v1") for key, value in names.items()})


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def current_retrieval_contract():
    from .koa_medcpt import QUERY_MODEL, QUERY_REVISION, DOCUMENT_MODEL, DOCUMENT_REVISION
    from .retrieval_contracts import current_query_envelope
    return {"query_envelope": current_query_envelope().to_dict(),
        "retrieval_config_sha256": ACTIVE_RETRIEVAL_CONFIG,
        "index_manifest_sha256": FROZEN_I4_MANIFEST,
        "query_model": QUERY_MODEL, "query_model_revision": QUERY_REVISION,
        "query_tokenizer": QUERY_MODEL, "query_tokenizer_revision": QUERY_REVISION,
        "document_model": DOCUMENT_MODEL, "document_model_revision": DOCUMENT_REVISION,
        "top_k": 8, "reranker": "NONE", "index_type": "IndexFlatIP"}


@dataclass(frozen=True)
class EffectiveRuntimeConfig:
    """Deeply immutable snapshots: properties return copies, never shared dicts."""
    config_json: str
    variant_json: str
    scientific_hash: str

    def __post_init__(self):
        config = ExperimentConfig.from_dict(json.loads(self.config_json))
        variant = get_variant(config.variant_id)
        if canonical(variant.to_dict()) != self.variant_json:
            raise ConfigurationError("effective variant differs from registered definition")
        if digest({"config_hash": config.config_hash(), "variant": variant.to_dict(),
                   "task_capabilities": task_capabilities(config.variant_id)}) != self.scientific_hash:
            raise ConfigurationError("effective configuration hash mismatch")
        if config.runner is None:
            raise ConfigurationError("I5 runner settings required")
        from .dev_execution import validate_execution_config
        validate_execution_config(config)
        if config.runtime_components != runtime_component_contracts():
            raise ConfigurationError("runtime component contract drift")
        retrieval = json.loads(config.runner.retrieval_config_json)
        if (config.runner.index_manifest_hash != FROZEN_I4_MANIFEST
                or digest(retrieval) not in {ACTIVE_RETRIEVAL_CONFIG, HISTORICAL_ACTIVE_RETRIEVAL_CONFIG}
                or config.budget.retrieval_top_k != 8
                or config.dataset.name != "KOA-GuidelineBench" or config.dataset.version != "rc0.2.0"
                or config.runner.corrective_retrieval_limit != variant.corrective_retrieval_limit):
            raise ConfigurationError("effective frozen-substrate or variant drift")
        from .retrieval_contracts import query_envelope_from_retrieval
        query_envelope_from_retrieval(retrieval)
        roles = json.loads(config.runner.role_settings_json)
        if set(roles) != MODEL_ROLES:
            raise ConfigurationError("effective role identities missing")
        if config.execution_mode is ExecutionMode.INFRA_VALIDATION_ONLY and config.runner.construction_mode == "SYNTHETIC_CALLBACKS":
            if any(role.get("provider") != "synthetic" for role in roles.values()):
                raise ConfigurationError("effective live provider forbidden")

    @property
    def config(self):
        return ExperimentConfig.from_dict(json.loads(self.config_json))

    @property
    def variant(self):
        return get_variant(self.config.variant_id)

    @property
    def medcpt_query_max_tokens(self):
        """The frozen active value from retrieval_config_json."""
        return json.loads(self.config.runner.retrieval_config_json)["models"]["query"][
            "effective_max_tokens"]

    @property
    def corrective_query_max_tokens(self):
        return self.config.runner.corrective_query_max_tokens

    def to_dict(self):
        return {"schema_version": "i5.effective-runtime-config.v1", "config": json.loads(self.config_json),
                "variant": json.loads(self.variant_json), "config_hash": self.scientific_hash,
                "task_capabilities": task_capabilities(self.config.variant_id)}

    @classmethod
    def resolve(cls, config: ExperimentConfig, *, index_manifest: Mapping,
                index_manifest_hash: str, benchmark, source):
        settings = config.runner
        if settings is None:
            raise ConfigurationError("I5 runner settings required")
        variant = get_variant(config.variant_id)
        if (config.dataset.name != "KOA-GuidelineBench" or config.dataset.version != "rc0.2.0"
                or benchmark.review_release != "rc0.2.0"
                or config.dataset.digest != benchmark.manifest_sha256
                or settings.runtime_manifest_hash != benchmark.runtime_manifest_sha256
                or settings.source_hash != source.source_hash):
            raise ConfigurationError("source/benchmark identity drift")
        if settings.index_manifest_hash != FROZEN_I4_MANIFEST or index_manifest_hash != settings.index_manifest_hash:
            raise ConfigurationError("frozen index manifest drift")
        expected_benchmark = index_manifest["benchmark"]
        if (expected_benchmark["benchmark_release"] != config.dataset.version
                or expected_benchmark["release_manifest_hash"] != config.dataset.digest
                or expected_benchmark["runtime_manifest_hash"] != settings.runtime_manifest_hash
                or expected_benchmark["evidence_asset_hash"] != settings.evidence_asset_hash
                or config.corpus.digest != settings.evidence_asset_hash
                or config.index.digest != index_manifest["index_hash"]):
            raise ConfigurationError("frozen corpus/index/benchmark drift")
        retrieval = json.loads(settings.retrieval_config_json)
        from .retrieval_contracts import query_envelope_from_retrieval
        envelope = query_envelope_from_retrieval(retrieval)
        if (digest(index_manifest["config"]) != FROZEN_I4_BUILD_CONFIG
                or retrieval != active_retrieval_config(index_manifest["config"], query_envelope=envelope)
                or digest(retrieval) not in {ACTIVE_RETRIEVAL_CONFIG, HISTORICAL_ACTIVE_RETRIEVAL_CONFIG}):
            raise ConfigurationError("active retrieval configuration drift")
        if (retrieval["top_k"] != 8 or config.budget.retrieval_top_k != 8
                or retrieval["reranker"] != "NONE" or retrieval["index_type"] != "IndexFlatIP"
                or retrieval["normalization_version"] != "koa.float32-l2.v1"):
            raise ConfigurationError("unsupported frozen retrieval profile")
        if (settings.initial_retrieval_limit != variant.initial_retrieval_limit
                or settings.corrective_retrieval_limit != variant.corrective_retrieval_limit):
            raise ConfigurationError("variant budget drift")
        if variant.revise_after_new_evidence and config.budget.revision_attempts < 1:
            raise ConfigurationError("posthoc workflow requires revision budget")
        roles = json.loads(settings.role_settings_json)
        if set(roles) != MODEL_ROLES:
            raise ConfigurationError("all model-role identities must be explicit")
        for name, value in roles.items():
            if set(value) != {"model", "revision", "provider", "prompt_version", "settings"}:
                raise ConfigurationError(f"closed role settings required: {name}")
            if any(not isinstance(value[key], str) or not value[key].strip()
                   for key in ("model", "revision", "provider", "prompt_version")) or not isinstance(value["settings"], dict):
                raise ConfigurationError(f"invalid role settings: {name}")
            if set(value["settings"]) & {"temperature", "max_tokens", "seed", "model", "revision", "provider", "prompt_version"}:
                raise ConfigurationError("nested role settings conflict with authoritative settings")
            if config.execution_mode is ExecutionMode.INFRA_VALIDATION_ONLY and settings.construction_mode == "SYNTHETIC_CALLBACKS" and value["provider"] != "synthetic":
                raise ConfigurationError("I5 requires synthetic model adapters")
            post_backend = value["settings"].get("backend_config", {})
            if name == "post_verifier" and post_backend.get("model_scope") == "POST_VERIFIER_ONLY":
                from .runtime_contracts import explicit_backend, validate_verifier_backend
                backbone = explicit_backend(roles["planner"]["settings"]["backend_config"])
                verifier = explicit_backend(post_backend)
                validate_verifier_backend(verifier, backbone)
                if (value["model"] != verifier.model_id or value["provider"] != verifier.provider_id
                        or config.model.name != backbone.model_id):
                    raise ConfigurationError("explicit verifier model binding disagrees")
            elif name != "policy" and (value["model"] != config.model.name or value["revision"] != config.model.version):
                raise ConfigurationError("role and backbone model identity disagree")
        return cls(canonical(config.to_dict()), canonical(variant.to_dict()),
                   digest({"config_hash": config.config_hash(), "variant": variant.to_dict(),
                           "task_capabilities": task_capabilities(config.variant_id)}))


def shared_substrate_identity(effective: EffectiveRuntimeConfig):
    """Configuration control, not a claim of statistical fairness."""
    config = effective.config
    settings = config.runner
    return digest({"benchmark": config.dataset.to_dict(), "runtime": settings.runtime_manifest_hash,
                   "corpus": config.corpus.to_dict(), "index": config.index.to_dict(),
                   "retrieval": json.loads(settings.retrieval_config_json),
                   "roles": json.loads(settings.role_settings_json), "seed": config.seed,
                   "temperature": settings.temperature, "max_tokens": settings.max_tokens})


def require_shared_substrate(*configs: EffectiveRuntimeConfig):
    if not configs or len({shared_substrate_identity(item) for item in configs}) != 1:
        raise ConfigurationError("comparison substrate differs")
