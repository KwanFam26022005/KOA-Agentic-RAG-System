"""Actual scientific adapter construction with explicitly offline transport.

No client creation, model download, evaluator import or scientific run occurs.
Model identity is not changed when transport is FAKE_OFFLINE.
"""
from dataclasses import dataclass
import json
from pathlib import Path
from types import MappingProxyType

from .contracts import SourcePolicy
from .authorization import AuthorizationProfile
from .control import DeterministicRulesPolicy
from .experiment import ConfigurationError, ExecutionMode
from .koa_medcpt import KOAMedCPT, active_retrieval_config
from .koa_retrieval import (KOARetriever, KOARetrievalRequest, FrozenKOAIndex, CorrectionTarget)
from .llm import (FakeLLMTransport, OpenAIResponsesTransport, SharedBackendConfig, SharedLLMBackend, SharedRequestBudget,
    LunaObligationPlanner, LunaPreVerifier, LunaGenerator, LunaClaimDecomposer, LunaPostVerifier,
    GenericSufficiencyJudge, adapter_prompt_identity)
from .role_profiles import (PlanProfile, VerificationProfile, GenericGap, ClaimCorrectionTarget)
from .runner_config import canonical, FROZEN_I4_MANIFEST
from .variants import PlannerTiming
from .runner_workflow import required_live_roles


@dataclass(frozen=True)
class ModelIdentity:
    provider: str
    model: str
    revision: str
    revision_status: str = "UNRESOLVED_PROVIDER_ALIAS"


@dataclass(frozen=True)
class TransportIdentity:
    kind: str = "FAKE_OFFLINE"
    implementation: str = "FakeLLMTransport"
    endpoint: str | None = None
    endpoint_qualification_hash: str | None = None


@dataclass(frozen=True)
class ExecutionEvidence:
    execution_mode: str
    transport_calls: int
    live_provider_calls: int = 0


@dataclass(frozen=True)
class RealConstructionDependencies:
    transport: FakeLLMTransport | OpenAIResponsesTransport
    encoder: KOAMedCPT
    index_root: Path
    qualification_path: Path | None = None
    endpoint_qualification_path: Path | None = None
    retrieval_qualification_path: Path | None = None
    retrieval_qualification_hash: str | None = None
    post_qualification_path: Path | None = None
    post_qualification_hash: str | None = None


ROLE_CLASSES = {
    "planner": LunaObligationPlanner, "pre_verifier": LunaPreVerifier,
    "generator": LunaGenerator, "reviser": LunaGenerator, "decomposer": LunaClaimDecomposer,
    "post_verifier": LunaPostVerifier, "generic_judge": GenericSufficiencyJudge,
}


def role_profiles(variant, role):
    verification = (VerificationProfile.OBLIGATION_AWARE if variant.obligation_answer_completeness
                    else VerificationProfile.ATOMIC_ONLY)
    plan = PlanProfile.REQUIRED
    if not variant.material_obligation_planner or role == "generic_judge":
        plan = PlanProfile.FORBIDDEN
    if role == "generator" and variant.planner_timing is PlannerTiming.POST_GENERATION:
        plan = PlanProfile.OPTIONAL_POSTHOC
    return plan, verification


def real_role_settings(backend_config, variant, *, model_revision,
                       post_decision_contract_version="postverifier.model-aggregate.legacy.v1",
                       verifier_backend_config=None, verifier_model_revision="UNRESOLVED_PROVIDER_ALIAS",
                       pre_input_contract=LunaPreVerifier.ORIGINAL_CONTRACT,
                       pre_output_wire_contract='e1.pre.observation-array.v1',
                       post_output_wire_contract=None):
    """Explicit config authoring helper; hashes bind actual adapter code prompts."""
    if type(backend_config) is not SharedBackendConfig or model_revision != "UNRESOLVED_PROVIDER_ALIAS":
        raise ConfigurationError("current backbone exposes an alias, not an immutable provider revision")
    if verifier_backend_config is not None:
        from .runtime_contracts import validate_verifier_backend
        validate_verifier_backend(verifier_backend_config, backend_config)
        if type(verifier_model_revision) is not str or not verifier_model_revision:
            raise ConfigurationError("EXPLICIT_VERIFIER_REVISION_REQUIRED")
    settings = {}
    if pre_input_contract != LunaPreVerifier.ORIGINAL_CONTRACT and variant.variant_id != 'METHOD_FULL_DVOGEC':
        raise ConfigurationError('A1_REQUIRES_FULL_PRE_WORKFLOW')
    from .pre_wire import LEGACY as LEGACY_PRE_WIRE
    if pre_output_wire_contract != LEGACY_PRE_WIRE and variant.variant_id != 'METHOD_FULL_DVOGEC':
        raise ConfigurationError('REQUIRED_PRE_SLOTS_REQUIRE_FULL_PRE_WORKFLOW')
    from .reference_integrity import contract as reference_integrity_contract
    for name, adapter in ROLE_CLASSES.items():
        plan, verification = role_profiles(variant, name)
        if name == "generic_judge" and variant.variant_id == "MATCHED_GENERIC_PRESTATE":
            from .generic_prestate import generic_prompt_identity
            identity = generic_prompt_identity()
        else:
            identity = adapter_prompt_identity(adapter, plan_profile=plan, verification_profile=verification,
                post_decision_contract_version=post_decision_contract_version,
                pre_input_contract=pre_input_contract if name == 'pre_verifier' else LunaPreVerifier.ORIGINAL_CONTRACT,
                pre_output_wire_contract=pre_output_wire_contract if name == 'pre_verifier' else LEGACY_PRE_WIRE,
                post_output_wire_contract=post_output_wire_contract if name == 'post_verifier' else None)
        settings[name] = {"model": backend_config.model_id, "revision": model_revision,
            "provider": backend_config.provider_id, "prompt_version": identity["prompt_version"],
            "settings": {"backend_config": backend_config.to_dict(), "prompt_identity": identity,
                         "reference_integrity": reference_integrity_contract(),
                         "plan_profile": plan.value, "verification_profile": verification.value}}
        if name == 'pre_verifier' and pre_input_contract != LunaPreVerifier.ORIGINAL_CONTRACT:
            settings[name]['settings']['input_contract'] = pre_input_contract
        if name == 'pre_verifier' and pre_output_wire_contract != LEGACY_PRE_WIRE:
            settings[name]['settings']['output_wire_contract'] = pre_output_wire_contract
        if name == "post_verifier" and post_decision_contract_version != "postverifier.model-aggregate.legacy.v1":
            settings[name]["settings"]["post_decision_contract_version"] = post_decision_contract_version
        if name == 'post_verifier' and post_output_wire_contract is not None:
            settings[name]['settings']['output_wire_contract'] = post_output_wire_contract
        if name == "post_verifier" and verifier_backend_config is not None:
            settings[name].update(model=verifier_backend_config.model_id, revision=verifier_model_revision)
            settings[name]["settings"]["backend_config"] = verifier_backend_config.to_dict()
    settings["policy"] = {"model": "DeterministicRulesPolicy", "revision": "canonical-rules-v1",
        "provider": "local", "prompt_version": "NOT_APPLICABLE",
        "settings": {"authorization_profile": variant.variant_id}}
    return settings


def build_real_runtime(effective, dependencies, *, paired_campaign=None, unified_campaign=None, exploratory=None):
    from .runner import ComposedRuntime, ConfiguredRole, ConfiguredRetriever, RoleResponse
    config, variant = effective.config, effective.variant
    policy = (json.loads(config.runner.dev_policy_json)
              if config.runner.dev_policy_json is not None else {})
    from .dev_execution import validate_execution_config, require_live_authorization
    validate_execution_config(config)
    live = config.execution_mode is ExecutionMode.SCIENTIFIC_DEV
    prospective = config.experiment_family in {'research.e1.dev-exploratory.v1', 'research.e1.dev-exploratory.v2','research.e1.dev-exploratory.v3','research.e1.dev-exploratory.m4','research.e1-v2.question-visibility.v1'}
    if prospective:
        from research.e1_runtime import ExecutionPermit
        if type(exploratory) is not ExecutionPermit:
            raise ConfigurationError('EXPLICIT_RESEARCH_E1_EXECUTION_CAPABILITY_REQUIRED')
        exploratory.validate(effective,dependencies)
    elif exploratory is not None:
        raise ConfigurationError('EXPLORATORY_CAPABILITY_CANNOT_ENTER_FORMAL_FAMILY')
    from .unified_campaign import DEV_NAMESPACE, UnifiedCampaignAuthorization, validate_provider_contract
    unified = config.experiment_family == DEV_NAMESPACE
    if unified:
        if type(unified_campaign) is not UnifiedCampaignAuthorization:
            raise ConfigurationError("UNIFIED_CAMPAIGN_ENTRYPOINT_REQUIRED")
        unified_campaign.validate_runtime(effective)
    elif unified_campaign is not None:
        raise ConfigurationError("UNIFIED_AUTHORIZATION_CANNOT_ENTER_HISTORICAL_FAMILY")
    if config.experiment_family == "koa_rc0.2.0_dev_method_comparison":
        if paired_campaign is None:
            raise ConfigurationError("PAIRED_CAMPAIGN_ENTRYPOINT_REQUIRED")
        paired_campaign.validate_arm(effective)
    if type(dependencies) is not RealConstructionDependencies or type(dependencies.encoder) is not KOAMedCPT:
        raise ConfigurationError("actual MedCPT and closed real dependencies required; evaluator forbidden")
    if live and not prospective:
        if type(dependencies.transport) is not OpenAIResponsesTransport or dependencies.transport.injected_client:
            raise ConfigurationError("DEV requires real provider transport; fake/injected clients forbidden")
        require_live_authorization(config)
    elif not prospective and (type(dependencies.transport) is not FakeLLMTransport or dependencies.qualification_path is not None):
        raise ConfigurationError("infrastructure requires explicitly FakeLLMTransport; live transport forbidden")
    # The current live transport passes neither temperature nor seed. Even an
    # offline qualification must not claim that a non-null value would apply.
    if config.runner.temperature is not None or config.seed is not None:
        raise ConfigurationError("active scientific transport does not support temperature/seed; require null")
    settings = json.loads(config.runner.role_settings_json)
    raw_backend = settings["planner"]["settings"]["backend_config"]
    backend_config = SharedBackendConfig.from_dict(raw_backend)
    if backend_config.to_dict() != raw_backend:
        raise ConfigurationError("closed exact shared backend configuration required")
    from .scoped_pairs import VERSION as PAIR_VERSION
    from .answer_correctness import VERSION as CORRECTNESS_VERSION
    from .staged_post import VERSION as STAGED_VERSION
    from .referenced_post import VERSION as REFERENCE_VERSION
    from .compact_post import VERSION as COMPACT_VERSION
    from .member_post import VERSION as M4_VERSION
    batched = settings["post_verifier"]["settings"].get("post_decision_contract_version") in {PAIR_VERSION, CORRECTNESS_VERSION, STAGED_VERSION, REFERENCE_VERSION,COMPACT_VERSION,M4_VERSION}
    if (backend_config.global_output_token_limit != config.runner.max_tokens
            or (not batched and backend_config.request_budget_limit != config.budget.model_calls)
            or (batched and backend_config.request_budget_limit is not None)):
        raise ConfigurationError("shared backend limits disagree with EffectiveRuntimeConfig")
    post_version = settings["post_verifier"]["settings"].get("post_decision_contract_version",
        "postverifier.model-aggregate.legacy.v1")
    from .runtime_contracts import explicit_backend
    verifier_config = explicit_backend(settings["post_verifier"]["settings"]["backend_config"])
    verifier_override = verifier_config if verifier_config != backend_config else None
    expected = real_role_settings(backend_config, variant, model_revision=config.model.version,
                                 post_decision_contract_version=post_version, verifier_backend_config=verifier_override,
                                 verifier_model_revision=settings["post_verifier"]["revision"],
                                 pre_input_contract=settings['pre_verifier']['settings'].get('input_contract', LunaPreVerifier.ORIGINAL_CONTRACT),
                                 pre_output_wire_contract=settings['pre_verifier']['settings'].get('output_wire_contract', 'e1.pre.observation-array.v1'),
                                 post_output_wire_contract=settings['post_verifier']['settings'].get('output_wire_contract'))
    if ('output_wire_contract' in settings['post_verifier']['settings']
            and config.experiment_family != 'research.e1-v2.question-visibility.v1'):
        raise ConfigurationError('POST_OUTPUT_WIRE_REQUIRES_VERSIONED_STUDY')
    if ('input_contract' in settings['pre_verifier']['settings']
            and config.experiment_family != 'research.e1-v2.question-visibility.v1'):
        raise ConfigurationError('QUESTION_VISIBLE_PRE_REQUIRES_VERSIONED_STUDY')
    if ('output_wire_contract' in settings['pre_verifier']['settings']
            and config.experiment_family != 'research.e1-v2.question-visibility.v1'):
        raise ConfigurationError('REQUIRED_PRE_SLOTS_REQUIRE_VERSIONED_STUDY')
    if settings != expected or config.model.name != backend_config.model_id:
        raise ConfigurationError("role/model/prompt/profile configuration drift")
    # Static validation above covers every configured role, including inactive
    # slots. Live coverage and adapter construction share the compiled role set.
    active_roles = required_live_roles(variant)
    if unified:
        validate_provider_contract(backend_config, experiment_id=policy["experiment_id"])
    if live and not prospective:
        from .provider_reproducibility import validate_endpoint_artifact, ProviderEndpointMismatch
        from .provider_reproducibility import validate_qualification_artifact
        if dependencies.qualification_path is None:
            raise ConfigurationError("LIVE_PROVIDER_QUALIFICATION_REQUIRED")
        from .runtime_contracts import current_e1_backend_config, current_e1_contract
        runtime_contract = None
        if (variant.variant_id in {"METHOD_FULL_DVOGEC", "MATCHED_GENERIC_PRESTATE"}
                and backend_config == current_e1_backend_config()):
            runtime_contract = current_e1_contract(variant.variant_id, backend_config=backend_config,
                verifier_backend_config=verifier_override, verifier_model_revision=settings["post_verifier"]["revision"],
                post_decision_contract_version=STAGED_VERSION if post_version == STAGED_VERSION else None)
            from .runner_config import ACTIVE_RETRIEVAL_CONFIG, digest
            if digest(json.loads(config.runner.retrieval_config_json)) != ACTIVE_RETRIEVAL_CONFIG:
                raise ConfigurationError("CURRENT_E1_RETRIEVAL_CONTRACT_REQUIRED")
            from .retrieval_contracts import validate_retrieval_qualification_artifact
            if (dependencies.retrieval_qualification_path is None
                    or dependencies.retrieval_qualification_hash is None):
                raise ConfigurationError("CURRENT_RETRIEVAL_QUALIFICATION_REQUIRED")
            from .qualification_admission_v2 import validate_post_artifact as validate_post_qualification
            if dependencies.post_qualification_path is None or dependencies.post_qualification_hash is None:
                raise ConfigurationError("POSTVERIFIER_V1_IMPACT_QUALIFICATION_REQUIRED")
            admitted_post_qualification = validate_post_qualification(dependencies.post_qualification_path, dependencies.post_qualification_hash,
                workspace=Path(__file__).resolve().parents[1], expected_source=config.runner.source_hash,
                contracts={a:current_e1_contract(a, backend_config=backend_config,
                    verifier_backend_config=verifier_override,verifier_model_revision=settings["post_verifier"]["revision"])
                    for a in ("METHOD_FULL_DVOGEC", "MATCHED_GENERIC_PRESTATE")})
            from .paired_campaign import ARM_A, ARM_B
            validate_retrieval_qualification_artifact(dependencies.retrieval_qualification_path,
                dependencies.retrieval_qualification_hash, workspace=Path(__file__).resolve().parents[1],
                expected_source=config.runner.source_hash,
                contracts={a: current_e1_contract(a, backend_config=backend_config,
                    verifier_backend_config=verifier_override,verifier_model_revision=settings["post_verifier"]["revision"]) for a in (ARM_A,ARM_B)})
        # Environment authorization precedes client construction and index loading.
        dependencies.transport.campaign_identity_guard = validate_qualification_artifact(
            dependencies.qualification_path, policy["qualification_hash"],
            roles={name: settings[name] for name in active_roles},
            backend_config=backend_config, source_hash=config.runner.source_hash,
            runtime_contract=runtime_contract)
        if runtime_contract is not None:
            from .qualification_contract_v2 import RECEIPT_SCHEMA as V2_POST_RECEIPT_SCHEMA
            from .post_qualification import CORRECTNESS_SCHEMA
            if (variant.variant_id == "MATCHED_GENERIC_PRESTATE"
                    and admitted_post_qualification.get("schema_version") in {V2_POST_RECEIPT_SCHEMA, CORRECTNESS_SCHEMA}):
                from .qualification_admission_v2 import validate_generic_binding
                validate_generic_binding(dependencies.qualification_path,
                    workspace=Path(__file__).resolve().parents[1],
                    expected_source=config.runner.source_hash,
                    post_receipt=admitted_post_qualification)
        if unified:
            unified_campaign.validate_role_bindings(effective, dependencies.qualification_path)
        if dependencies.endpoint_qualification_path is None or "endpoint_identity" not in policy:
            raise ProviderEndpointMismatch()
        validate_endpoint_artifact(dependencies.endpoint_qualification_path,
            policy["endpoint_qualification_hash"], contract_hash=policy["qualification_hash"],
            identity=policy["endpoint_identity"])
        if unified:
            from .unified_campaign import validate_transport_preflight
            validate_transport_preflight(dependencies.transport, backend_config, policy["endpoint_identity"],
                                         experiment_id=policy["experiment_id"])
        dependencies.transport.bind_qualified_endpoint(backend_config, policy["endpoint_identity"])
    from .experiment_runner import load_frozen_manifest
    from .retrieval_contracts import query_envelope_from_retrieval
    manifest, manifest_hash = load_frozen_manifest(dependencies.index_root)
    resolved_retrieval = json.loads(config.runner.retrieval_config_json)
    envelope = query_envelope_from_retrieval(resolved_retrieval)
    if (manifest_hash != config.runner.index_manifest_hash or manifest_hash != FROZEN_I4_MANIFEST
            or active_retrieval_config(manifest["config"], query_envelope=envelope) != resolved_retrieval
            or dependencies.encoder.query_envelope != envelope):
        raise ConfigurationError("frozen retrieval drift")
    index = FrozenKOAIndex(dependencies.index_root, expected_manifest_hash=manifest_hash)
    variant_name = policy.get("scoped_retrieval_variant")
    scoped_index = None
    if variant_name is not None:
        from .scoped_retrieval import ACTIVE_VARIANT, ScopedIndex
        if exploratory is None or ACTIVE_VARIANT.get() != variant_name:
            raise ConfigurationError("scope policy and retrieval method differ")
        scoped_index = ScopedIndex(index, exploratory.bundle.evidence)
    retriever = KOARetriever(index, dependencies.encoder, scoped_index=scoped_index, variant=variant_name)
    paired_arm = (prospective or paired_campaign is not None or (unified and policy["experiment_id"] == "E1"))
    from .execution_capacity import request_capacity
    physical_limit = (request_capacity(post_version, paired_arm=paired_arm)["physical_calls_per_arm"]
                      if batched else config.budget.model_calls)
    backend = SharedLLMBackend(backend_config, transport=dependencies.transport,
                              request_budget=SharedRequestBudget(physical_limit))
    verifier_backend = (SharedLLMBackend(verifier_override, transport=dependencies.transport,
        request_budget=backend.request_budget) if verifier_override is not None else backend)
    names = active_roles | {"policy"}
    adapters, roles = {}, {}
    for name in sorted(names):
        plan, verification = role_profiles(variant, name)
        if name == "policy":
            adapter = DeterministicRulesPolicy(authorization_profile=AuthorizationProfile(variant))
        elif name == "post_verifier":
            adapter = LunaPostVerifier(verifier_backend, verification_profile=verification,
                                       decision_contract_version=post_version,
                                       source_identity=config.runner.source_hash if post_version in {STAGED_VERSION, REFERENCE_VERSION,COMPACT_VERSION,M4_VERSION} else None,
                                       output_wire_contract=settings[name]['settings'].get('output_wire_contract'))
        elif name == "generic_judge":
            if variant.variant_id == "MATCHED_GENERIC_PRESTATE":
                from .generic_prestate import MatchedGenericPreVerifier
                adapter = MatchedGenericPreVerifier(backend)
            else:
                adapter = GenericSufficiencyJudge(backend)
        elif name == 'pre_verifier':
            adapter = LunaPreVerifier(backend, plan_profile=plan,
                input_contract=settings[name]['settings'].get('input_contract', LunaPreVerifier.ORIGINAL_CONTRACT),
                output_wire_contract=settings[name]['settings'].get('output_wire_contract', 'e1.pre.observation-array.v1'))
        else:
            adapter = ROLE_CLASSES[name](backend, plan_profile=plan)
        adapters[name] = adapter

        def invoke(_role=name, _adapter=adapter, **inputs):
            if unified:
                unified_campaign.require_scientific_execution()
                if policy["experiment_id"] == "E1" and _role in {"generator", "reviser"}:
                    from .role_profiles import PreControlReadinessReceipt
                    if type(inputs.get("pre_verification")) is not PreControlReadinessReceipt:
                        raise ConfigurationError("UNIFIED_E1_MINIMAL_DOWNSTREAM_REQUIRED")
            role_backend = getattr(_adapter, "backend", backend)
            before = len(role_backend.trace.events)
            if _role == "policy":
                value = _adapter.propose(inputs["view"], inputs["valid_actions"])
            elif _role == "planner":
                value = _adapter.plan(inputs["question"])
            elif _role == "pre_verifier":
                value = _adapter.verify(inputs["plan"], inputs["memory"],
                    inputs.get("source_policy", SourcePolicy()),
                    authority_bindings=inputs.get("authority_bindings"),
                    **({'question': inputs.get('question')} if _adapter.input_contract == LunaPreVerifier.QUESTION_VISIBLE_CONTRACT else {}))
            elif _role == "generic_judge":
                if variant.variant_id == "MATCHED_GENERIC_PRESTATE":
                    value = _adapter.judge(inputs["question"], inputs["memory"],
                        inputs["source_policy"], inputs.get("previous"))
                else:
                    value = _adapter.judge(inputs["question"], inputs["memory"])
            elif _role in {"generator", "reviser"}:
                if _role == "reviser" and post_version in {CORRECTNESS_VERSION, STAGED_VERSION, REFERENCE_VERSION,COMPACT_VERSION,M4_VERSION} and inputs.get("revision_post") is None:
                    raise ConfigurationError("BOUND_REVISION_FEEDBACK_REQUIRED")
                value = _adapter.generate(inputs["question"], inputs["plan"], inputs["memory"],
                    pre_verification=inputs.get("pre_verification"), answer=inputs.get("previous_answer"),
                    revision_claim_ids=inputs.get("revision_claim_ids", ()),
                    revision_post=inputs.get("revision_post"), source_policy=inputs.get("source_policy"))
            elif _role == "decomposer":
                value = (_adapter.decompose(inputs["plan"], inputs["generated_answer"], memory=inputs["memory"])
                         if "memory" in inputs else _adapter.decompose(inputs["plan"], inputs["generated_answer"]))
            else:
                value = _adapter.verify(inputs["question"], inputs["plan"], inputs["memory"],
                                        inputs["generated_answer"], inputs["claims"],
                                        source_policy=inputs.get("source_policy", SourcePolicy()),
                                        pre_ready=inputs.get("pre_ready", True))
            events = role_backend.trace.events[before:]
            def total(field):
                values = [getattr(e.usage, field, None) for e in events]
                return sum(values) if values and all(v is not None for v in values) else None
            return RoleResponse(value, total("input_tokens"), total("output_tokens"),
                                physical_requests=len(events), reasoning_tokens=total("reasoning_tokens"))

        roles[name] = ConfiguredRole(canonical(settings[name]), invoke, adapter, name != "policy")

    def retrieve(request):
        if unified:
            unified_campaign.require_scientific_execution()
        from .functional import EvidenceMemory
        # Dedup remains owned by the runner; each call gives the core an empty
        # view so repeated hits are observable and retain original IDs in traces.
        context = None
        if request.target_json is not None:
            raw = json.loads(request.target_json)
            types = {"GENERIC_GAP": GenericGap, "VERSION1_CLAIM_TRIGGERED": ClaimCorrectionTarget,
                     "GENERIC_CORRECTION": CorrectionTarget, "OBLIGATION_TARGETED_CORRECTION": CorrectionTarget}
            cls = types.get(request.correction_strategy)
            if cls is None:
                raise ConfigurationError("unknown typed correction family")
            context = cls(**{key: tuple(value) for key, value in raw.items()})
        typed = KOARetrievalRequest(request.sample_id, request.query, request.mode, request.allowed_sources,
            request.top_k, context, request.query_builder_version, request.correction_strategy,
            request.original_question)
        return retriever.retrieve_request(typed, EvidenceMemory())

    handle = ConfiguredRetriever(config.runner.retrieval_config_json, "FROZEN_KOA_TECHNICAL", retrieve, retriever)
    if unified:
        from .unified_campaign import authorized_runtime
        runtime = authorized_runtime(effective, roles, handle, unified_campaign)
    else:
        runtime = ComposedRuntime(effective, roles, handle)
    runtime.actual_components = MappingProxyType({**adapters, "retriever": retriever, "backend": backend,
                                                 "verifier_backend": verifier_backend})
    runtime.model_identity = ModelIdentity(backend_config.provider_id, backend_config.model_id, config.model.version)
    runtime.transport_identity = (TransportIdentity('MOCK_INFRASTRUCTURE' if exploratory.context.execution_kind=='MOCK' else 'OPENAI_LIVE',
        'AccountedTransport',exploratory.context.environment.endpoint,None) if prospective else
        TransportIdentity("OPENAI_LIVE", "OpenAIResponsesTransport",
        policy["endpoint_identity"]["normalized_endpoint"], policy["endpoint_qualification_hash"]) if live else TransportIdentity())
    runtime.execution_evidence = ExecutionEvidence(config.execution_mode.value, 0, 0)
    runtime.unsupported_settings = ("temperature", "seed")
    return runtime
