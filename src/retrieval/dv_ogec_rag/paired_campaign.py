"""Paired pre-control experiment boundary, independent of benchmark scoring.

Shared preparation is charged once. Live construction/execution requires a
hash-pinned, researcher-approved preregistration; a draft is not authorization.
"""
from dataclasses import dataclass
import json
from pathlib import Path
from time import perf_counter
from types import MappingProxyType

from .contracts import (ActionKind, AuthorityBindingStatus, Plan, PlanStatus,
                        RetrievalMode, SourcePolicy)
from .experiment import ConfigurationError, ExecutionMode
from .functional import EvidenceMemory, bind_plan_authorities
from .generic_prestate import GenericPreState, validate_generic_state
from .role_profiles import PreControlReadinessReceipt
from .runner import ComposedRuntime, RuntimeContractError, safe_data
from .runner_config import canonical, digest
from .runner_workflow import StepKind, WorkflowStep


ARM_A = "METHOD_FULL_DVOGEC"
ARM_B = "MATCHED_GENERIC_PRESTATE"
CAMPAIGN_SCHEMA = "phase4.paired-prestate-campaign.v1"
DOWNSTREAM_PROFILE = "phase4.common-minimal-ready.v1"
REPLICATES = 3
POPULATION_HASH = "35b8ac31801b2c91d3c3434c8b82c496f5a818acfe935933dc722d3f3e8132cd"


def role_maxima(variant_id):
    if variant_id not in (ARM_A, ARM_B):
        raise ConfigurationError("not an E1 arm")
    # Logical workflow invocations, NOT physical provider requests. Two Post
    # passes are the existing one-revision policy; each may execute all batches.
    # The single Planner draw is outside arm-level accounting.
    return {"planner": 0, "pre_verifier": 2 if variant_id == ARM_A else 0,
            "generic_judge": 2 if variant_id == ARM_B else 0, "generator": 1,
            "reviser": 1, "decomposer": 2, "post_verifier": 2}


def matched_config_invariants(effective):
    c = effective.config
    roles = json.loads(c.runner.role_settings_json)
    policy = json.loads(c.runner.dev_policy_json) if c.runner.dev_policy_json else None
    return {"dataset": safe_data(c.dataset), "split": safe_data(c.split),
        **({"scoped_retrieval_variant": policy["scoped_retrieval_variant"]}
           if policy and "scoped_retrieval_variant" in policy else {}),
        "corpus": safe_data(c.corpus), "index": safe_data(c.index), "model": safe_data(c.model),
        "source": c.runner.source_hash, "runtime": c.runner.runtime_manifest_hash,
        "evidence": c.runner.evidence_asset_hash, "index_manifest": c.runner.index_manifest_hash,
        "retrieval": json.loads(c.runner.retrieval_config_json), "budget": safe_data(c.budget),
        "temperature": c.runner.temperature, "seed": c.seed, "max_tokens": c.runner.max_tokens,
        "roles": {name: roles[name] for name in
                  ("planner", "generator", "reviser", "decomposer", "post_verifier")},
        "policy": None if policy is None else {name: policy[name] for name in
            ("task", "locale", "sample_assignment_hash", "replicate_count", "replicate_number",
             "campaign_id", "study_kind", "common_downstream_profile")}}


def validate_matched_configs(arm_a, arm_b):
    if (arm_a.variant.variant_id != ARM_A or arm_b.variant.variant_id != ARM_B
            or matched_config_invariants(arm_a) != matched_config_invariants(arm_b)):
        raise ConfigurationError("paired arm scientific substrate/downstream drift")


def draft_preregistration():
    """Design proposals only: numeric values cannot silently become approved."""
    return {"primary_endpoint": "recovery.evidence_found_action.false_abstention_rate",
        "direction": "LOWER_IS_BETTER", "meaningful_effect": None,
        "margin_approval_reference": None, "equivalence_noninferiority_margin": None,
        "statistical_unit": "QUESTION", "replicate_aggregation": "WITHIN_QUESTION_MEAN",
        "replicate_count": REPLICATES, "multiplicity": "ONE_PRIMARY_E1_ENDPOINT",
        "ci": {"method": "PAIRED_QUESTION_CLUSTER_BOOTSTRAP", "level": 0.95,
               "resamples": 20000, "seed": 401},
        "failure_policy": "NO_DROPS_NO_RETRIES_FAIL_CLOSED_PRESERVE_ALL_PLANNED_DENOMINATORS",
        "missing_prediction": "NO_FABRICATED_ABSTENTION_REPORT_IDENTIFICATION_BOUNDS",
        "abstention": "VALID_ACTION_NOT_EXECUTION_FAILURE_NOT_CONTENT_QUALITY",
        "resources": "SHARED_PREPARATION_SEPARATE_ALLOCATED_AND_ACTUAL",
        "evaluator_dev_gold_isolation_approved": False,
        "evaluator_identity": None, "researcher_approval_reference": None,
        "supporting_hypotheses": {"E2": "TARGETED_VS_GENERIC_CORRECTION",
            "E3": "SOURCE_AWARE_VS_NO_SOURCE_AWARE", "E4": "DUAL_VS_PRE_VS_POST"}}


def validate_preregistration(value):
    expected = draft_preregistration()
    if type(value) is not dict or set(value) != set(expected):
        raise ConfigurationError("closed preregistration required")
    effect = value["meaningful_effect"]
    if (type(effect) not in (float, int) or not 0 < effect <= 1
            or not value["margin_approval_reference"]):
        raise ConfigurationError("PHASE4_PREREGISTRATION_NUMERIC_MARGIN_REQUIRED")
    for name in ("primary_endpoint", "direction", "statistical_unit", "replicate_aggregation",
                 "replicate_count", "multiplicity", "ci", "failure_policy", "missing_prediction",
                 "abstention", "resources", "supporting_hypotheses"):
        if value[name] != expected[name]:
            raise ConfigurationError("preregistration design requires adjudication: " + name)
    if value["equivalence_noninferiority_margin"] is not None:
        raise ConfigurationError("equivalence/noninferiority not approved for E1")
    if (value["evaluator_dev_gold_isolation_approved"] is not True
            or not value["evaluator_identity"] or not value["researcher_approval_reference"]):
        raise ConfigurationError("DEV_EVALUATOR_ISOLATION_AND_PREREGISTRATION_APPROVAL_REQUIRED")


@dataclass(frozen=True)
class PairedCampaignAuthorization:
    """Immutable decoded manifest. Every use revalidates all execution gates."""
    manifest_json: str

    @classmethod
    def load(cls, path, expected_sha256):
        from .provider_reproducibility import load_qualification
        value = load_qualification(Path(path), expected_sha256)
        result = cls(canonical(value))
        result.validate()
        return result

    def validate(self):
        value = json.loads(self.manifest_json)
        fields = {"schema_version", "campaign_id", "source_hash", "benchmark_release_hash",
            "population_ids", "population_hash", "assignment_hash", "arm_configs", "replicate_count",
            "shared_plan", "shared_initial_retrieval", "common_downstream_profile", "preregistration",
            "test_policy", "execution_order", "provider_authorized"}
        if type(value) is not dict or set(value) != fields or value["schema_version"] != CAMPAIGN_SCHEMA:
            raise ConfigurationError("closed paired campaign manifest required")
        validate_preregistration(value["preregistration"])
        if (value["replicate_count"] != REPLICATES or value["shared_plan"] != "ONCE_PER_PAIRED_BLOCK"
                or value["shared_initial_retrieval"] != "ONCE_PER_PAIRED_BLOCK"
                or value["common_downstream_profile"] != DOWNSTREAM_PROFILE
                or value["test_policy"] != "NO_INFERENCE_NO_SCORING_NO_GOLD"
                or value["execution_order"] != "SORTED_QUESTION_REPLICATE_ALTERNATING_AB_BA"
                or value["provider_authorized"] is not True
                or value["population_ids"] != sorted(set(value["population_ids"]))
                or len(value["population_ids"]) != 16
                or digest(value["population_ids"]) != POPULATION_HASH
                or value["population_hash"] != POPULATION_HASH
                or set(value["arm_configs"]) != {ARM_A, ARM_B}):
            raise ConfigurationError("paired campaign execution contract drift")
        for name in ("source_hash", "benchmark_release_hash", "assignment_hash"):
            if type(value[name]) is not str or len(value[name]) != 64:
                raise ConfigurationError("missing campaign identity")
        return value

    def validate_arm(self, effective):
        value = self.validate()
        c = effective.config
        policy = json.loads(c.runner.dev_policy_json)
        if (effective.scientific_hash != value["arm_configs"].get(c.variant_id)
                or c.runner.source_hash != value["source_hash"]
                or c.dataset.digest != value["benchmark_release_hash"]
                or policy["sample_assignment_hash"] != value["assignment_hash"]
                or policy["campaign_id"] != value["campaign_id"]
                or policy["common_downstream_profile"] != DOWNSTREAM_PROFILE
                or policy["preregistration_hash"] != digest(value["preregistration"])):
            raise ConfigurationError("arm does not bind approved paired campaign")


@dataclass(frozen=True)
class SharedPreparation:
    sample_id: str
    question_text: str
    replicate: int
    plan: Plan
    memory: EvidenceMemory
    source_policy: SourcePolicy
    plan_hash: str
    evidence_hash: str
    substrate_hash: str
    resource_usage_json: str

    def artifact(self):
        projection = safe_data(self.plan)
        if digest(projection) != self.plan_hash:
            raise RuntimeContractError("shared plan changed before persistence")
        return {"sample_id": self.sample_id, "replicate": self.replicate,
            "plan_hash": self.plan_hash, "plan": projection,
            "evidence_hash": self.evidence_hash, "usage": json.loads(self.resource_usage_json)}

    def validate(self, sample, effective):
        if (self.sample_id != sample.sample_id or self.question_text != sample.question_text
                or self.plan.run_id != sample.sample_id or self.plan.status is not PlanStatus.COMPLETE
                or not self.plan.obligations or self.plan_hash != digest(safe_data(self.plan))
                or self.memory.retrieval_round != 1 or self.evidence_hash != digest(safe_data(self.memory.bundle))
                or self.substrate_hash != digest(matched_config_invariants(effective))
                or self.replicate not in (1, 2, 3)
                or self.source_policy.allowed_source_refs != (
                    frozenset(sample.locked_source_scope) if getattr(sample, "locked_source_scope", ()) else None)):
            raise RuntimeContractError("paired preparation identity/snapshot mismatch")
        if len({o.obligation_id for o in self.plan.obligations}) != len(self.plan.obligations):
            raise RuntimeContractError("duplicate shared obligation identity")


def prepare_shared_block(runtime, sample, replicate):
    """One Planner call BEFORE one question/task-scoped initial retrieval.

    The existing retrieval/reference/provenance validator is reused. Plan is
    intentionally not attached during retrieval: it cannot condition E0.
    """
    if runtime.effective.variant.variant_id != ARM_A or replicate not in (1, 2, 3):
        raise RuntimeContractError("FULL preparation runtime and paired replicate required")
    runtime._initialize(sample)
    runtime.current_step = WorkflowStep(StepKind.PLAN_QUESTION_ONLY)
    started = perf_counter()
    # Preparation has one explicit allowance; arm runtimes allow zero Planner calls.
    role = runtime.roles["planner"]
    runtime.usage["calls"]["planner"] = 1
    runtime.budget = runtime.budget.consume_model_call()
    call_started = perf_counter()
    try:
        result = role.invoke(question=runtime.question)
    finally:
        runtime.usage["latency_seconds"]["planner"] += perf_counter() - call_started
    from .runner import RoleResponse
    if (type(result) is not RoleResponse or type(result.value) is not Plan
            or result.value.status is not PlanStatus.COMPLETE or not result.value.obligations
            or result.value.constraints or result.value.run_id != sample.sample_id):
        raise RuntimeContractError("invalid shared question-only plan")
    plan = result.value
    runtime.record_token_usage("planner", result)
    runtime.current_step = WorkflowStep(StepKind.INITIAL_RETRIEVAL)
    runtime.retrieve(runtime.current_step)
    runtime._finish_usage(started)
    runtime.usage["accounting_category"] = "SHARED_PREPARATION_COST"
    prepared = SharedPreparation(sample.sample_id, sample.question_text, replicate, plan,
        runtime.memory, runtime.source_policy, digest(safe_data(plan)), digest(safe_data(runtime.memory.bundle)),
        digest(matched_config_invariants(runtime.effective)), canonical(runtime.usage))
    prepared.validate(sample, runtime.effective)
    return prepared


class PairedArmRuntime(ComposedRuntime):
    """Only paired seeding, generic pre-control and approved downstream projection.

    FULL preverification, reducer, correction, post path and guard are inherited.
    Never manufacture obligation coverage to authorize the generic arm.
    """
    def __init__(self, base_runtime, prepared):
        super().__init__(base_runtime.effective, base_runtime.roles, base_runtime.retriever)
        self.prepared = prepared
        for name in ("actual_components", "model_identity", "transport_identity",
                     "execution_evidence", "unsupported_settings"):
            if hasattr(base_runtime, name):
                setattr(self, name, getattr(base_runtime, name))

    def _initialize(self, sample):
        self.prepared.validate(sample, self.effective)
        super()._initialize(sample)
        self.usage["accounting_category"] = "ARM_ONLY_EXCLUDES_SHARED_PREPARATION"
        self.usage["allocated_role_maxima"] = role_maxima(self.effective.variant.variant_id)
        self.usage["shared_initial_snapshot_attached"] = 0

    def call(self, role, **inputs):
        if role == "planner":
            raise RuntimeContractError("no per-arm Planner call permitted")
        if role in ("pre_verifier", "generic_judge"):
            if digest(safe_data(self.plan)) != self.prepared.plan_hash:
                raise RuntimeContractError('shared plan changed before PRE')
            if role == 'pre_verifier':
                from .llm import LunaPreVerifier
                settings = json.loads(self.roles[role].settings_json)['settings']
                if settings.get('input_contract') == LunaPreVerifier.QUESTION_VISIBLE_CONTRACT:
                    if (self.question.run_id != self.prepared.sample_id
                            or self.question.question_text != self.prepared.question_text):
                        raise RuntimeContractError('A1_SHARED_QUESTION_MISMATCH')
                    inputs['question'] = self.question
            from .source_eligibility import eligible_pre_evidence
            support_memory, public_policy, authority_blocker = eligible_pre_evidence(
                self.question, inputs["memory"], self.source_policy)
            inputs["memory"] = support_memory
            inputs["source_policy"] = public_policy
            self.emit("paired.source_eligibility", {
                "public_policy": safe_data(public_policy),
                "eligible_evidence_ids": sorted(support_memory.ids()),
                "eligible_evidence_projection_hash": digest(safe_data(support_memory.bundle)),
                "original_memory_hash": digest(safe_data(self.memory.bundle)),
                "stored_evidence_count": len(self.memory.items),
                "authority_blocker": authority_blocker})
        if role in ("generator", "reviser"):
            if not (self.generic.sufficient if self.generic is not None else self.pre and self.pre.is_ready):
                raise RuntimeContractError("downstream projection before authoritative readiness")
            inputs["pre_verification"] = PreControlReadinessReceipt()
        if role == "post_verifier":
            inputs["source_awareness"] = True
        if self.usage["calls"].get(role, 0) >= role_maxima(self.effective.variant.variant_id).get(role, 0) and role != "policy":
            raise RuntimeContractError("PAIRED_ROLE_CALL_LIMIT")
        return super().call(role, **inputs)

    def authorize(self, action):
        if self.generic is not None:
            validate_generic_state(self.generic, self.question, self.memory, self.source_policy)
        return super().authorize(action)

    def execute_step(self, step):
        kind = step.kind
        if kind is StepKind.PLAN_QUESTION_ONLY:
            self.plan = self.prepared.plan
            self.plan_identity = self.prepared.plan_hash
            registry = getattr(getattr(self.retriever.adapter, "index", None), "sources", ())
            # Shared downstream bindings exist locally, but never enter B's pre payload.
            self.authority_bindings = MappingProxyType(bind_plan_authorities(self.plan, registry))
            self.emit("paired.plan_attached", {"plan_hash": self.plan_identity,
                "replicate": self.prepared.replicate, "cost_category": "SHARED_PREPARATION_COST"})
            return True
        if kind is StepKind.INITIAL_RETRIEVAL:
            if not self.authorize(ActionKind.RETRIEVE):
                raise RuntimeContractError("shared initial attachment not authorized")
            self.budget = self.budget.consume_retrieval(RetrievalMode.INITIAL)
            self.memory = EvidenceMemory.from_bundle(self.prepared.memory.bundle)
            self.usage["shared_initial_snapshot_attached"] = 1
            if self.retriever.adapter is not None:
                attach = getattr(self.retriever.adapter, "attach_shared_initial", None)
                if attach is None:
                    raise RuntimeContractError("retriever requires explicit shared snapshot attachment")
                attach(self.sample.sample_id, self.memory, self.prepared.evidence_hash)
            self.emit("paired.initial_attached", {"evidence_hash": self.prepared.evidence_hash,
                                                  "physical_retrieval_calls": 0})
            return True
        if kind is StepKind.GENERIC_SUFFICIENCY:
            if self.effective.variant.variant_id != ARM_B:
                raise RuntimeContractError("generic pre-control outside comparator")
            if digest(safe_data(self.plan)) != self.plan_identity:
                raise RuntimeContractError("frozen paired plan mutated")
            self.generic = self.call("generic_judge", question=self.question, memory=self.memory,
                source_policy=self.source_policy, previous=self.generic)
            validate_generic_state(self.generic, self.question, self.memory, self.source_policy)
            self.emit("generic_prestate.derived", safe_data(self.generic))
            return True
        return super().execute_step(step)


def execution_order(sample_ids, replicates=REPLICATES):
    if replicates != REPLICATES or len(sample_ids) != len(set(sample_ids)):
        raise ConfigurationError("fixed independent paired block contract required")
    return tuple((sid, r, (ARM_A, ARM_B) if (i + r) % 2 else (ARM_B, ARM_A))
                 for i, sid in enumerate(sorted(sample_ids)) for r in range(1, replicates + 1))


class PairedCampaignRunner:
    """One fail-fast paired campaign, canonical store, no scorer/gold handle.

    Nothing constructs a client, reads a DEV row, or creates a run until the
    frozen manifest and matched arm/source checks have passed.
    """
    def __init__(self, workspace, authorization, arm_a, arm_b, dependency_builder, prediction_adapter):
        from .experiment import build_source_identity
        self.workspace = Path(workspace).resolve(strict=True)
        self.authorization = authorization
        self.arm_configs = {ARM_A: arm_a, ARM_B: arm_b}
        authorization.validate_arm(arm_a)
        authorization.validate_arm(arm_b)
        validate_matched_configs(arm_a, arm_b)
        self.source = build_source_identity(self.workspace)
        if self.source.source_hash != arm_a.config.runner.source_hash:
            raise ConfigurationError("CAMPAIGN_SOURCE_DRIFT")
        if any(e.config.execution_mode is not ExecutionMode.SCIENTIFIC_DEV
               for e in self.arm_configs.values()):
            raise ConfigurationError("paired scientific runner requires authorized DEV configs")
        from .benchmark_prediction import BenchmarkPredictionAdapter
        if type(prediction_adapter) is not BenchmarkPredictionAdapter:
            raise ConfigurationError("external prediction serializer required; evaluator injection forbidden")
        self.dependency_builder = dependency_builder
        self.prediction_adapter = prediction_adapter

    def _runtime(self, arm, *, durability=None, cell_id=None):
        from .real_construction import build_real_runtime, RealConstructionDependencies
        effective = self.arm_configs[arm]
        deps = self.dependency_builder(effective)
        if type(deps) is not RealConstructionDependencies:
            raise ConfigurationError("closed actual runtime dependencies required")
        runtime = build_real_runtime(effective, deps, paired_campaign=self.authorization)
        if durability is not None:
            transport = runtime.actual_components["backend"].transport
            # A dependency builder may reuse one sequential SDK transport across
            # arm runtimes. Never wrap a previous arm's journal wrapper again.
            if not hasattr(transport, "_durability_original_complete"):
                transport._durability_original_complete = transport.complete
            original_complete = transport._durability_original_complete
            logical_calls = []

            def journaled_complete(request, config):
                logical_call_id = f"{cell_id}/provider/{len(logical_calls) + 1:03d}"
                logical_calls.append(logical_call_id)
                identity = {"request": request.to_dict(), "backend_config": config.to_dict(),
                            "source_hash": self.source.source_hash}
                previous_hook = getattr(transport, "response_capture_hook", None)
                def capture_sdk(received_request, sdk_response):
                    if received_request.to_dict() != request.to_dict():
                        raise ConfigurationError("DURABLE_SDK_REQUEST_IDENTITY_MISMATCH")
                    durability.capture_sdk_response(logical_call_id, identity, sdk_response)
                    if previous_hook is not None:
                        previous_hook(received_request, sdk_response)
                transport.response_capture_hook = capture_sdk
                try:
                    response = durability.provider_call(logical_call_id, cell_id, identity,
                        lambda: original_complete(request, config))
                finally:
                    transport.response_capture_hook = previous_hook
                if durability.call_state(logical_call_id) == "RESPONSE_CAPTURED":
                    durability.artifact_commit(logical_call_id,
                        "provider/" + digest(logical_call_id) + ".json", safe_data(response))
                return response

            transport.complete = journaled_complete
            runtime.durable_logical_calls = logical_calls
        return runtime

    def run(self, run_id, adapter):
        from .benchmark_koa import KOABenchmarkAdapter
        from .dev_execution import recovery_dev_inputs
        from .experiment import (ExperimentRunManifest, RunArtifactStore, build_source_identity)
        if type(adapter) is not KOABenchmarkAdapter or not adapter.connection.runtime_contract_ready:
            raise ConfigurationError("R1 DEV benchmark adapter required")
        manifest = self.authorization.validate()
        if adapter.connection.identity.manifest_sha256 != manifest["benchmark_release_hash"]:
            raise ConfigurationError("campaign benchmark release drift")
        samples = recovery_dev_inputs(adapter)
        if ([s.sample_id for s in samples] != manifest["population_ids"]
                or any(s.assignment_hash != manifest["assignment_hash"] for s in samples)):
            raise ConfigurationError("campaign DEV population drift")
        from .execution_metadata import execution_environment, validate_execution_environment
        environment = validate_execution_environment(execution_environment())
        backend_settings = [json.loads(e.config.runner.role_settings_json)["planner"]["settings"]["backend_config"]
                            for e in self.arm_configs.values()]
        transport_settings = {(cfg["timeout_seconds"], cfg["max_retries"]) for cfg in backend_settings}
        if len(transport_settings) != 1:
            raise ConfigurationError("PAIRED_TRANSPORT_SETTINGS_DRIFT")
        timeout_seconds, max_retries = transport_settings.pop()
        store = RunArtifactStore(self.workspace / "experiments")
        store.prepare(ExperimentRunManifest.prepared(run_id, self.arm_configs[ARM_A].config, self.source))
        planned = execution_order(manifest["population_ids"])
        by_id = {s.sample_id: s for s in samples}
        results = []
        pending_runtime = None
        from .campaign_durability import DurableCampaign
        durability = DurableCampaign(self.workspace / "experiments" / run_id / "durability", run_id,
            {"source_hash": self.source.source_hash, "campaign_manifest_hash": digest(manifest),
             "planned_blocks_hash": digest(safe_data(planned)), "environment": environment,
             "timeout_seconds": timeout_seconds, "max_retries": max_retries,
             "automatic_redirects": False})

        def workflow():
            nonlocal pending_runtime
            store.mark_running(run_id)
            store.write_json(run_id, "paired_campaign.json", manifest)
            store.write_json(run_id, "arm_configs.json", {arm: e.to_dict() for arm, e in self.arm_configs.items()})
            store.write_json(run_id, "execution_preflight.json", {"execution_environment": environment,
                "timeout_seconds": timeout_seconds, "max_retries": max_retries, "automatic_redirects": False})
            store.write_json(run_id, "planned_blocks.json", {"blocks": safe_data(planned),
                "planned_arm_runs": len(planned) * 2, "planned_questions": len(samples)})
            for block, (sid, replicate, arms) in enumerate(planned):
                if build_source_identity(self.workspace).source_hash != self.source.source_hash:
                    raise ConfigurationError("CAMPAIGN_SOURCE_DRIFT")
                preparation_id = f"block/{block:03d}/shared"
                pending_runtime = self._runtime(ARM_A, durability=durability, cell_id=preparation_id)
                prepared = prepare_shared_block(pending_runtime, by_id[sid], replicate)
                store.write_json(run_id, f"blocks/{block:03d}/shared_preparation.json", prepared.artifact())
                durability.commit_cell(preparation_id, prepared.artifact(),
                    logical_call_ids=pending_runtime.durable_logical_calls)
                for arm in arms:
                    cell_id = f"block/{block:03d}/{arm}"
                    base_runtime = self._runtime(arm, durability=durability, cell_id=cell_id)
                    pending_runtime = PairedArmRuntime(base_runtime, prepared)
                    result = pending_runtime.run_recovery(by_id[sid])
                    record = {"question_id": sid, "replicate": replicate, "arm": arm,
                        "status": result.status.value, "trajectory": json.loads(result.trajectory_json),
                        "resource_usage": json.loads(result.resource_usage_json),
                        "internal_output": result.internal_output()}
                    results.append(record)
                    store.write_json(run_id, f"blocks/{block:03d}/{arm}.json", record)
                    if result.status.value.startswith("FAILED"):
                        raise ConfigurationError("PAIRED_ARM_EXECUTION_FAILURE")
                    prediction = self.prediction_adapter.serialize_recovery(result.prediction,
                        case_id=sid, method_variant=arm)
                    store.write_json(run_id, f"predictions/{arm}/{replicate}/{sid}.json", {
                        "prediction": json.loads(prediction.payload_json), "identity": prediction.identity()})
                    durability.commit_cell(cell_id, record, logical_call_ids=base_runtime.durable_logical_calls)
            if build_source_identity(self.workspace).source_hash != self.source.source_hash:
                raise ConfigurationError("CAMPAIGN_SOURCE_DRIFT")
            store.write_jsonl(run_id, "paired_results.jsonl", results)
        try:
            durability.run(workflow)
            return store.complete(run_id)
        except BaseException as exc:
            # Failed attempts remain in accounting, never fabricated as ABSTAIN.
            calls = []
            if pending_runtime is not None and hasattr(pending_runtime, "actual_components"):
                calls = pending_runtime.actual_components["backend"].transport.audit_records
            failure = {"failure_type": type(exc).__name__,
                "completed_or_failed_arm_records": len(results), "planned_arm_runs": len(planned) * 2,
                "unattempted_arm_runs": len(planned) * 2 - len(results), "last_provider_calls": safe_data(calls)}
            # Each action is best effort so a storage/reporting failure cannot
            # suppress later inventory attempts or replace the original error.
            for operation in (
                    lambda: durability.finalize("BLOCKED", original_error=exc),
                    lambda: store.write_json(run_id, "failure.json", failure),
                    lambda: store.write_jsonl(run_id, "partial_results.jsonl", results),
                    lambda: store.fail(run_id, "PAIRED_CAMPAIGN_FAILED_NO_RETRY_NO_DROPS")):
                try:
                    operation()
                except BaseException as finalization_error:
                    if hasattr(exc, "add_note"):
                        exc.add_note("Campaign finalization failed: " + type(finalization_error).__name__)
            raise
