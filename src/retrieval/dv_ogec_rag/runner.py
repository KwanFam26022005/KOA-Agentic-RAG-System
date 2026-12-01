"""I5 synthetic-only execution of component-composed workflows.

No benchmark loader, evaluator, MLflow SDK or live provider is imported here.
Role adapters receive explicit frozen settings. Scientific DEV is representable
in config but cannot execute through this infrastructure entry point.
"""
from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
import json
from time import perf_counter
from types import MappingProxyType
from typing import Callable, Mapping

from .contracts import (
    ActionKind, AnswerCoverage, AnswerObservation, AtomicClaim, AuthorityBinding,
    AuthorityBindingStatus, BudgetState,
    ClaimSupport, DecisionProposal, DecisionView, MaterialObligation, Plan, PlanStatus,
    ObligationDecisionSummary, SourcePolicy, SourceValidity, EvidenceCoverage,
    PostVerificationObservation, PostVerificationStatus, PreVerificationObservation,
    ProposalStatus, RetrievalBudget, RetrievalMode, RetrievalResult, RuntimePhase,
    RuntimeQuestion, VerificationStatus,
)
from .control import PolicyGuard, Controller, ValidActionSet
from .contracts import ControllerState, RunManifest
from .authorization import AuthorizationProfile, ProfileAuthorizationState
from .experiment import ConfigurationError, ExecutionMode, reject_forbidden_runtime_fields
from .functional import EvidenceMemory, bind_plan_authorities
from .koa_retrieval import CorrectionPlanner, CorrectiveQueryBuilder, CorrectionStrategy
from .runner_config import EffectiveRuntimeConfig, MODEL_ROLES, canonical, digest
from .retrieval_errors import QueryLengthError, QueryConstructionError
from .runner_workflow import Condition, StepKind, WorkflowStep, compile_workflow, required_live_roles
from .variants import CorrectionKind, EvidenceGate
from .role_profiles import (GenericSufficiencyObservation, GenericGap, GenericGapQueryBuilder,
                            ClaimCorrectionTarget, ClaimCorrectiveQueryBuilder)


class RuntimeContractError(ValueError):
    pass


class TokenBudgetUnverifiable(RuntimeContractError):
    def __init__(self):
        super().__init__("TOKEN_BUDGET_UNVERIFIABLE")


class SampleStatus(str, Enum):
    COMPLETED_ANSWER = "COMPLETED_ANSWER"
    COMPLETED_ABSTAIN = "COMPLETED_ABSTAIN"
    FAILED_RUNTIME = "FAILED_RUNTIME"
    FAILED_PROVIDER = "FAILED_PROVIDER"
    FAILED_RETRIEVAL = "FAILED_RETRIEVAL"
    FAILED_QUERY_LENGTH = "FAILED_QUERY_LENGTH"
    FAILED_QUERY_CONSTRUCTION = "FAILED_QUERY_CONSTRUCTION"
    FAILED_CONTRACT = "FAILED_CONTRACT"


def safe_data(value):
    """Serialize dataclasses/mappings recursively before applying the firewall."""
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        result = {f.name: safe_data(getattr(value, f.name)) for f in fields(value)}
    elif isinstance(value, Mapping):
        result = {key: safe_data(item) for key, item in value.items()}
    elif isinstance(value, (tuple, list, set, frozenset)):
        result = [safe_data(item) for item in value]
        if isinstance(value, (set, frozenset)):
            result.sort(key=canonical)
    elif value is None or type(value) in (str, int, float, bool):
        result = value
    else:
        raise RuntimeContractError("unsupported runtime payload type")
    reject_forbidden_runtime_fields(result, path="i5_runtime")
    canonical(result)  # Reject nonfinite numbers and non-JSON values.
    return result


def exception_snapshot(exc):
    """Stack frames and validated error codes; never exception bodies or locals."""
    import traceback,re
    from pathlib import Path
    from .post_decision import PostDecisionContractError
    code=str(exc) if isinstance(exc,PostDecisionContractError) else ''
    if not re.fullmatch(r'(m1e_|post_v1_|pair_|SPAN_)[a-zA-Z0-9_]{1,120}',code):
        code='INTERRUPTED' if isinstance(exc,KeyboardInterrupt) else 'EXECUTION_ERROR_'+type(exc).__name__.upper()
    return {'exception_category':type(exc).__name__,'error_code':code,
        'stack':[{'file':Path(frame.filename).name,'line':frame.lineno,'function':frame.name}
            for frame in traceback.extract_tb(exc.__traceback__)]}


@dataclass(frozen=True)
class InfrastructureSample:
    sample_id: str
    question_text: str
    task_type: str = "synthetic_recovery"
    split: str = "synthetic"

    def __post_init__(self):
        if (not isinstance(self.sample_id, str) or not self.sample_id.startswith("synthetic-")
                or not isinstance(self.question_text, str) or not self.question_text.strip()
                or self.task_type != "synthetic_recovery" or self.split != "synthetic"):
            raise RuntimeContractError("I5 accepts explicitly synthetic samples only")


@dataclass(frozen=True)
class RoleResponse:
    value: object
    input_tokens: int | None = None
    output_tokens: int | None = None
    estimated_input_tokens: int | None = None
    estimated_output_tokens: int | None = None
    physical_requests: int = 1
    reasoning_tokens: int | None = None


@dataclass(frozen=True)
class ConfiguredRole:
    """Provider-neutral adapter; callback takes explicit typed role inputs."""
    settings_json: str
    invoke: Callable[..., RoleResponse]
    adapter: object = None
    uses_model: bool = True


@dataclass(frozen=True)
class RetrievalRequest:
    sample_id: str
    query: str
    mode: RetrievalMode
    top_k: int
    allowed_sources: tuple[str, ...] | None
    query_builder_version: str
    correction_strategy: str
    target_json: str | None = None
    original_question: str | None = None


@dataclass(frozen=True)
class ConfiguredRetriever:
    settings_json: str
    execution_substrate: str
    retrieve: Callable[[RetrievalRequest], RetrievalResult]
    adapter: object = None


@dataclass(frozen=True)
class RuntimeDependencies:
    role_builder: Callable[[str, str], ConfiguredRole]
    retriever_builder: Callable[[str], ConfiguredRetriever]


@dataclass(frozen=True)
class FrozenPrediction:
    sample_id: str
    status: SampleStatus
    answer_text: str | None
    evidence_unit_ids: tuple[str, ...]
    corrective_retrieval_used: bool
    diagnostic_code: str | None = None

    def __post_init__(self):
        if not isinstance(self.status, SampleStatus) or type(self.evidence_unit_ids) is not tuple:
            raise RuntimeContractError("immutable typed prediction required")
        if len(set(self.evidence_unit_ids)) != len(self.evidence_unit_ids):
            raise RuntimeContractError("duplicate prediction evidence IDs")
        if (self.status is SampleStatus.COMPLETED_ANSWER) != bool(self.answer_text):
            raise RuntimeContractError("only completed answers contain generated text")
        if self.status.value.startswith("FAILED") != bool(self.diagnostic_code):
            raise RuntimeContractError("failure and diagnostic code disagree")
        safe_data({f.name: getattr(self, f.name) for f in fields(self)})

    def to_dict(self):
        return safe_data(self)

    def recovery_output(self, *, case_id: str):
        """External handoff shape; failures cannot be fabricated as ABSTAIN.

        This projection does not load or invoke the benchmark evaluator.
        Infrastructure runner never calls this with benchmark case IDs.
        """
        if self.status not in {SampleStatus.COMPLETED_ANSWER, SampleStatus.COMPLETED_ABSTAIN}:
            raise RuntimeContractError("runtime failure is not a benchmark prediction")
        if not isinstance(case_id, str) or not case_id.strip():
            raise RuntimeContractError("case_id required for external recovery output")
        return {"case_id": case_id,
                "final_action": "ANSWER" if self.status is SampleStatus.COMPLETED_ANSWER else "ABSTAIN",
                "retrieved_evidence_ids": list(self.evidence_unit_ids),
                "corrective_retrieval_used": self.corrective_retrieval_used}


@dataclass(frozen=True)
class SampleResult:
    prediction: FrozenPrediction
    trajectory_json: str
    resource_usage_json: str

    @property
    def sample_id(self):
        return self.prediction.sample_id

    @property
    def status(self):
        return self.prediction.status

    def internal_output(self):
        return self.prediction.to_dict()


class WorkflowPolicyGuard:
    """Projection-only bridge to the single canonical authorization engine."""
    def __init__(self):
        self.canonical = PolicyGuard()

    def check(self, state, proposal, valid_actions):
        if isinstance(state, ControllerState):
            return self.canonical.check(state, proposal, valid_actions)
        return self.canonical.check_profile(state, proposal, valid_actions)

    def actions(self, state):
        if isinstance(state, ControllerState):
            return ValidActionSet.compute(state)
        return self.canonical.profile_actions(state)

    def project(self, runtime):
        variant = runtime.effective.variant
        profile = AuthorizationProfile(variant)
        kind = runtime.current_step.kind
        phase = RuntimePhase.POST_VERIFICATION
        if kind is StepKind.INITIAL_RETRIEVAL:
            phase = RuntimePhase.EVIDENCE_ACQUISITION
        elif kind in {StepKind.CORRECTIVE_RETRIEVAL, StepKind.PRE_EVIDENCE_GATE}:
            phase = (RuntimePhase.POST_VERIFICATION
                     if variant.correction_strategy is CorrectionKind.VERSION1_CLAIM_TRIGGERED
                     else RuntimePhase.PRE_VERIFICATION)
        elif kind is StepKind.GENERATE:
            phase = RuntimePhase.PRE_VERIFICATION if profile.canonical_full else RuntimePhase.GENERATION
        elif kind is StepKind.REVISE and variant.revise_after_new_evidence:
            phase = RuntimePhase.PRE_VERIFICATION
        values = dict(phase=phase, budget=runtime.budget, evidence=runtime.memory.bundle,
            plan=runtime.plan, pre_verification=runtime.pre, answer=runtime.answer,
            claims=runtime.claims, post_verification=runtime.post,
            source_policy=runtime.source_policy,
            authority_bindings=runtime.authority_bindings)
        if profile.canonical_full:
            if runtime.plan is None:
                raise RuntimeContractError("canonical FULL requires a real predicted plan")
            return ControllerState(manifest=RunManifest(runtime.sample.sample_id, "i5", "rules"),
                                   question=runtime.question, **values)
        return ProfileAuthorizationState(profile=profile, step=runtime.current_step,
            generic=runtime.generic, new_evidence=runtime.new_evidence, **values)


class RuntimeFactory:
    @staticmethod
    def build(effective: EffectiveRuntimeConfig, dependencies: RuntimeDependencies):
        if effective.config.runner.construction_mode in {"REAL_ADAPTERS_FAKE_OFFLINE", "REAL_ADAPTERS_LIVE"}:
            from .real_construction import build_real_runtime
            return build_real_runtime(effective, dependencies)
        config = effective.config
        if (config.execution_mode is not ExecutionMode.INFRA_VALIDATION_ONLY
                or config.split.name != "synthetic" or config.experiment_family != "dvogec_infra_validation"):
            raise ConfigurationError("I5 execution is INFRA_VALIDATION_ONLY; scientific DEV/TEST disabled")
        if type(dependencies) is not RuntimeDependencies:
            raise ConfigurationError("closed dependency handles required; evaluator injection forbidden")
        variant = effective.variant
        names = required_live_roles(variant) | {"policy"}
        configured = json.loads(config.runner.role_settings_json)
        roles = {}
        for name in sorted(names):
            settings = {**configured[name], "temperature": config.runner.temperature,
                        "max_tokens": config.runner.max_tokens, "seed": config.seed,
                        "runtime_component_contract": config.runtime_components.to_dict()}
            if settings["provider"] != "synthetic":
                raise ConfigurationError("live provider adapters disabled")
            encoded = canonical(settings)
            role = dependencies.role_builder(name, encoded)
            if type(role) is not ConfiguredRole or role.settings_json != encoded:
                raise ConfigurationError("constructed model role settings drift")
            roles[name] = role
        retrieval = dependencies.retriever_builder(config.runner.retrieval_config_json)
        if (type(retrieval) is not ConfiguredRetriever
                or retrieval.settings_json != config.runner.retrieval_config_json
                or retrieval.execution_substrate != "SYNTHETIC_FIXTURE"):
            raise ConfigurationError("I5 execution requires explicit synthetic retrieval fixture")
        return ComposedRuntime(effective, roles, retrieval)


class WorkflowActionExecutor:
    """Closed compiled-step dispatch; effectful actions authorize before acting."""
    def execute(self, runtime, step):
        if step != runtime.current_step:
            raise RuntimeContractError("stale or forged workflow step")
        return runtime.execute_step(step)


class ComposedRuntime:
    """One-shot per-sample runtime with a mandatory deterministic action guard."""
    def __init__(self, effective, roles, retriever):
        self.effective = effective
        self.roles = MappingProxyType(dict(roles))
        self.retriever = retriever
        self.guard = WorkflowPolicyGuard()
        self.action_executor = WorkflowActionExecutor()
        self._executed = False

    def _initialize(self, sample: InfrastructureSample):
        if self._executed:
            raise RuntimeContractError("sample runtime is one-shot; no silent resume")
        from .dev_execution import DevSample
        live = self.effective.config.execution_mode is ExecutionMode.SCIENTIFIC_DEV
        if live:
            policy = json.loads(self.effective.config.runner.dev_policy_json)
            if (type(sample) is not DevSample or sample.task_type != policy["task"]
                    or sample.assignment_hash != policy["sample_assignment_hash"]):
                raise RuntimeContractError("DEV task/assignment binding mismatch")
        elif type(sample) is not InfrastructureSample:
            raise RuntimeContractError("benchmark inputs cannot enter infra runner")
        self._executed = True
        self._provider_record_start = (len(self.actual_components["backend"].transport.audit_records)
            if live else 0)
        config, variant = self.effective.config, self.effective.variant
        self.events = []
        self.usage = {"calls": {name: 0 for name in MODEL_ROLES},
                      "latency_seconds": {name: 0.0 for name in (*sorted(MODEL_ROLES), "retrieval")},
                      "token_usage": [], "initial_retrieval_calls": 0, "corrective_retrieval_calls": 0,
                      "execution_substrate": self.retriever.execution_substrate}
        self.budget = BudgetState(retrieval=RetrievalBudget(1, variant.corrective_retrieval_limit),
            retrieval_rounds_limit=config.budget.retrieval_rounds,
            revision_attempts_limit=config.budget.revision_attempts,
            model_calls_limit=config.budget.model_calls, no_progress_limit=config.budget.max_steps)
        self.memory = EvidenceMemory()
        self.plan = None
        self.plan_identity = None
        self.authority_bindings = MappingProxyType({})
        locked_scope = getattr(sample, "locked_source_scope", ())
        self.source_policy = SourcePolicy(
            allowed_source_refs=frozenset(locked_scope) if locked_scope else None)
        self.pre = None
        self.generic = None
        self.answer = None
        self.claims = ()
        self.post = None
        self.corrected = False
        self.new_evidence = False
        self.active_role = None
        self.steps_used = 0
        self.sample = sample
        # Planner's question object is fresh, immutable at the top level and has
        # no generated answer, benchmark payload or arbitrary sample metadata.
        self.question = RuntimeQuestion(sample.sample_id, sample.question_text)

    def run_recovery(self, sample: InfrastructureSample) -> SampleResult:
        from .dev_execution import DevSample
        if type(sample) is DevSample and sample.task_type != "koa_recovery_evidence_gating":
            raise RuntimeContractError("wrong task execution boundary")
        return self.run(sample)

    def run_evidence_sufficiency(self, sample):
        from .sufficiency_outcome import run_evidence_sufficiency
        return run_evidence_sufficiency(self, sample)

    def run(self, sample: InfrastructureSample) -> SampleResult:
        from .dev_execution import DevSample
        if type(sample) is DevSample and sample.task_type != "koa_recovery_evidence_gating":
            raise RuntimeContractError("wrong task execution boundary")
        self._initialize(sample)
        config, variant = self.effective.config, self.effective.variant
        started = perf_counter()
        status, diagnostic = SampleStatus.COMPLETED_ANSWER, None
        self.emit("sample.start", {"sample": safe_data(sample), "config_hash": self.effective.scientific_hash,
                                  "execution_substrate": self.retriever.execution_substrate})
        try:
            for step in compile_workflow(variant):
                if step.condition is Condition.AFTER_CORRECTION and not self.corrected:
                    continue
                if step.condition is Condition.NEW_EVIDENCE_ACQUIRED and not self.new_evidence:
                    continue
                if step.condition is Condition.INSUFFICIENT and self.sufficient():
                    continue
                if step.condition is Condition.REVISION_POSSIBLE and not (
                        self.post is not None and self.post.status == PostVerificationStatus.NEEDS_REVISION
                        and self.post.revision_possible):
                    continue
                self.steps_used += 1
                self.current_step = step
                if self.steps_used > config.budget.max_steps:
                    raise RuntimeContractError("controller_step_limit")
                if not self.action_executor.execute(self, step):
                    status = SampleStatus.COMPLETED_ABSTAIN
                    break
        except QueryLengthError as exc:
            limit = exc.token_limit or self.effective.medcpt_query_max_tokens
            status, diagnostic = SampleStatus.FAILED_QUERY_LENGTH, f"QUERY_TOKEN_LIMIT_{limit}_NO_TRUNCATION"
        except QueryConstructionError:
            status, diagnostic = SampleStatus.FAILED_QUERY_CONSTRUCTION, "MANDATORY_QUERY_CONTENT_EXCEEDS_FROZEN_BUDGET"
        except TokenBudgetUnverifiable:
            status, diagnostic = SampleStatus.FAILED_CONTRACT, "TOKEN_BUDGET_UNVERIFIABLE"
        except (RuntimeContractError, ConfigurationError, TypeError, ValueError) as exc:
            status, diagnostic = SampleStatus.FAILED_CONTRACT, "RUNTIME_CONTRACT_REJECTED"
            from .post_decision import PostDecisionContractError
            if isinstance(exc,PostDecisionContractError):
                self.emit('runtime.contract_failure',exception_snapshot(exc))
        except KeyboardInterrupt:
            # The owning experiment persists the interrupted cell and rethrows.
            # Preserve attempts made inside an unfinished role before it reads
            # runtime.usage; do not publish a successful/abstained prediction.
            self._finish_usage(started)
            raise
        except Exception as exc:
            status = SampleStatus.FAILED_RETRIEVAL if self.active_role == "retrieval" else SampleStatus.FAILED_PROVIDER
            diagnostic = type(exc).__name__  # No exception strings, credentials or raw payloads.
        self._finish_usage(started)
        prediction = FrozenPrediction(sample.sample_id, status,
            self.answer.text if status is SampleStatus.COMPLETED_ANSWER and self.answer else None,
            tuple(sorted(self.memory.ids())), self.budget.retrieval.corrective_retrievals_used > 0, diagnostic)
        self.emit("sample.final", {"prediction": prediction.to_dict(), "budget": safe_data(self.budget)})
        scientific_events = [{k: v for k, v in event.items() if k != "operational"} for event in self.events]
        trajectory = {"schema_version": "i5.trajectory.v1", "sample_id": sample.sample_id,
                      "experiment_status": self.experiment_status, "events": self.events,
                      "trajectory_content_hash": digest(scientific_events)}
        return SampleResult(prediction, canonical(trajectory), canonical(self.usage))

    def _finish_usage(self, started):
        self.usage["total_wall_seconds"] = perf_counter() - started
        self.usage["budgets"] = safe_data(self.budget)
        self.usage["model_calls"] = self.budget.model_calls_used
        if hasattr(self, "actual_components"):
            from .real_construction import ExecutionEvidence
            backend = self.actual_components["backend"]
            live = self.effective.config.execution_mode is ExecutionMode.SCIENTIFIC_DEV
            count = len(backend.trace.events)
            records = backend.transport.audit_records[self._provider_record_start:] if live else []
            self.execution_evidence = ExecutionEvidence(self.effective.config.execution_mode.value, count,
                len(records))
            self.usage["execution_evidence"] = safe_data(self.execution_evidence)
            if live:
                self.usage["provider_calls"] = safe_data(records)
                self.usage["campaign_invalid"] = backend.transport.campaign_identity_guard.invalidated
                # A role can fail after several settled physical requests.
                # RoleResult counts only exist after a complete role return;
                # the transport audit owns attempted request counts, including
                # the failed final batch. Keep both measurements explicit.
                completed = dict(self.usage.get("physical_calls", {}))
                attempted = {role: 0 for role in completed}
                for record in records:
                    operation = record.get("operation")
                    role = ({"revise": "reviser", "matched_generic_prestate": "generic_judge"}
                            .get(operation, record.get("role")))
                    role = {"claim_decomposer": "decomposer"}.get(role, role)
                    if not isinstance(role, str) or not role:
                        role = "unknown_provider_role"
                    attempted[role] = attempted.get(role, 0) + 1
                self.usage["completed_role_physical_calls"] = completed
                self.usage["physical_calls"] = attempted
                self.usage["physical_calls_measurement"] = {
                    "version": "research.physical-attempt-audit.v2",
                    "source": "TRANSPORT_AUDIT_CURRENT_SAMPLE_ONLY",
                    "includes_failed_attempts": True,
                    "completed_role_tokens_include_partial_failed_role": False}
        self.usage["controller_steps_used"] = self.steps_used

    @property
    def experiment_status(self):
        from .dev_execution import experiment_status
        return experiment_status(self.effective.config)

    def emit(self, name, data, *, elapsed=None):
        event = {"sequence": len(self.events), "name": name, "data": safe_data(data)}
        if elapsed is not None:
            event["operational"] = {"elapsed_seconds": elapsed}
        self.events.append(event)
        progress=getattr(self,'progress',None)
        if progress is not None:progress.runtime_event(name,data)

    def call(self, role, **inputs):
        from .llm import LLMRoleError
        uses_model = self.roles[role].uses_model
        if self.effective.config.execution_mode is ExecutionMode.SCIENTIFIC_DEV and uses_model:
            from .research_protocol import exp0_budget_contract
            maxima = exp0_budget_contract()["role_maxima"]
            if self.effective.config.experiment_family in {"koa_rc0.2.0_dev_method_comparison", "research.e1.dev-exploratory.v1", "research.e1.dev-exploratory.v2", "research.e1.dev-exploratory.v3", "research.e1.dev-exploratory.m4", "research.e1-v2.question-visibility.v1"}:
                from .paired_campaign import role_maxima
                maxima = role_maxima(self.effective.variant.variant_id)
            elif self.effective.config.experiment_family == "koa_rc0.2.0_dev_unified_comparative":
                policy = json.loads(self.effective.config.runner.dev_policy_json)
                if policy["experiment_id"] == "E1":
                    from .paired_campaign import role_maxima
                    maxima = role_maxima(self.effective.variant.variant_id)
            if self.usage["calls"][role] >= maxima.get(role, 0):
                raise RuntimeContractError("EXP0_ROLE_CALL_LIMIT")
        if uses_model and not self.budget.can_model_call():
            raise RuntimeContractError("model_call_limit")
        if uses_model:
            self.budget = self.budget.consume_model_call()
        self.usage["calls"][role] += 1
        self.active_role = role
        started = perf_counter()
        try:
            result = self.roles[role].invoke(**inputs)
            if type(result) is not RoleResponse:
                raise RuntimeContractError("role must return typed usage envelope")
            expected_types = {"planner": Plan, "pre_verifier": PreVerificationObservation,
                "generic_judge": GenericSufficiencyObservation, "generator": AnswerObservation,
                "reviser": AnswerObservation, "decomposer": tuple,
                "post_verifier": PostVerificationObservation, "policy": DecisionProposal}
            if self.effective.variant.variant_id == "MATCHED_GENERIC_PRESTATE":
                from .generic_prestate import GenericPreState
                expected_types["generic_judge"] = GenericPreState
            if role == "post_verifier":
                from .post_decision import VERSION, CanonicalPostVerificationObservation
                from .scoped_pairs import VERSION as PAIR_VERSION, BatchedPostVerificationObservation
                from .answer_correctness import VERSION as CORRECTNESS_VERSION, CorrectnessPostObservation
                from .staged_post import VERSION as STAGED_VERSION, StagedPostObservation
                post_version = json.loads(self.roles[role].settings_json).get("settings", {}).get("post_decision_contract_version")
                if post_version == VERSION:
                    expected_types[role] = CanonicalPostVerificationObservation
                elif post_version == PAIR_VERSION:
                    expected_types[role] = BatchedPostVerificationObservation
                elif post_version == CORRECTNESS_VERSION:
                    expected_types[role] = CorrectnessPostObservation
                elif post_version in {STAGED_VERSION, "e1.reference-grounded-staged-post.v2", "e1.compact-grounded-staged-post.v3", "e1.member-bound-staged-post.v4"}:
                    expected_types[role] = StagedPostObservation
            if type(result.value) is not expected_types[role]:
                raise RuntimeContractError("role output does not match the closed contract")
            if role == "planner" and result.value.constraints:
                raise RuntimeContractError("unstructured plan metadata forbidden; use typed obligation constraints")
            if role == "decomposer" and any(type(claim) is not AtomicClaim or claim.metadata for claim in result.value):
                raise RuntimeContractError("claims require closed typed fields without arbitrary metadata")
            if role == "policy":
                for scores in (result.value.scores, result.value.probabilities):
                    if any(key not in {action.value for action in ActionKind} or type(value) not in (int, float)
                           for key, value in scores.items()):
                        raise RuntimeContractError("policy score metadata is not an action/number mapping")
            usage = self.record_token_usage(role, result)
            self.emit("role." + role, {"output": safe_data(result.value), "usage": usage,
                                      "identity": json.loads(self.roles[role].settings_json)})
            return result.value
        except LLMRoleError as exc:
            self.emit("role.failure", {"runtime_role": role,
                "controller_phase": self.current_step.kind.value,
                "logical_model_call_number": self.budget.model_calls_used,
                **exc.diagnostic()})
            raise
        finally:
            elapsed = perf_counter() - started
            self.usage["latency_seconds"][role] += elapsed
            self.emit("role.timing", {"role": role}, elapsed=elapsed)

    def record_token_usage(self, role, result):
        """Finite budgets require measured input/output for every model call."""
        usage = {name: getattr(result, name) for name in (
            "input_tokens", "output_tokens", "estimated_input_tokens", "estimated_output_tokens")}
        if type(result.physical_requests) is not int or result.physical_requests < 0:
            raise RuntimeContractError("invalid physical request accounting")
        self.usage.setdefault("physical_calls", {}).setdefault(role, 0)
        self.usage["physical_calls"][role] += result.physical_requests
        if any(count is not None and (type(count) is not int or count < 0)
               for count in usage.values()):
            raise RuntimeContractError("invalid token accounting")
        self.usage["token_usage"].append({"role": role,
            "uses_model": self.roles[role].uses_model, **usage})
        ceiling = self.effective.config.budget.token_budget
        if ceiling is not None:
            required = [entry for entry in self.usage["token_usage"] if entry["uses_model"]]
            if any(entry["input_tokens"] is None or entry["output_tokens"] is None
                   for entry in required):
                raise TokenBudgetUnverifiable()
            if sum(entry["input_tokens"] + entry["output_tokens"] for entry in required) > ceiling:
                raise RuntimeContractError("observed_token_budget_exhausted")
        return usage

    def authorize(self, action):
        variant = self.effective.variant
        state = self.guard.project(self)
        legal = self.guard.actions(state)
        phase = state.phase
        summaries = () if self.pre is None else tuple(ObligationDecisionSummary(
            o.obligation_id, o.coverage, o.source_validity, o.evidence_ids, o.discrepancy_ids)
            for o in self.pre.observations)
        view = DecisionView(phase, legal, obligation_summaries=summaries,
                            pre_status=None if self.pre is None else self.pre.status,
                            pre_ready=(self.generic.sufficient if self.generic is not None
                                       else self.pre is not None and self.pre.is_ready), post_verification=self.post,
                            answer_exists=self.answer is not None, claims_exist=bool(self.claims), budget=self.budget)
        if isinstance(state, ControllerState):
            view = Controller.decision_view(state, legal)
        proposal = self.call("policy", view=view, valid_actions=legal)
        # Refresh the budget after policy accounting; policy never receives state.
        from dataclasses import replace
        current_state = replace(state, budget=self.budget)
        result = self.guard.check(current_state, proposal, self.guard.actions(current_state))
        passed, reason = result.allowed, result.reason_code
        if passed and proposal.action not in {action, ActionKind.ABSTAIN}:
            passed, reason = False, "authorized_action_does_not_match_executor"
        self.emit("control.authorization", {"decision_view": safe_data(view),
            "valid_actions": safe_data(legal), "proposal": safe_data(proposal),
            "guard_passed": passed, "reason_code": reason, "budget": safe_data(self.budget)})
        if not passed:
            raise RuntimeContractError("policy_guard_rejected")
        return proposal.action is not ActionKind.ABSTAIN

    def sufficient(self):
        if self.post is not None:
            from .post_decision import CanonicalPostVerificationObservation, validate_canonical_post
            canonical_post = isinstance(self.post, CanonicalPostVerificationObservation)
            if canonical_post:
                from .answer_correctness import CorrectnessPostObservation
                from .staged_post import StagedPostObservation
                current_inputs = ({"question": self.question, "answer": self.answer,
                                   "source_policy": self.source_policy}
                                  if type(self.post) in {CorrectnessPostObservation, StagedPostObservation} else {})
                validate_canonical_post(self.post, plan=self.plan, claims=self.claims, memory=self.memory,
                    **current_inputs)
            if self.effective.variant.evidence_obligation_mapper and self.pre is not None and not self.pre.is_ready:
                return False
            if (self.post.status != PostVerificationStatus.PASS or self.post.unresolved_hard_failure_ids
                    or not self.claims or {o.claim_id for o in self.post.claim_observations} != {c.claim_id for c in self.claims}
                    or any(o.support is not ClaimSupport.SUPPORTED or not o.evidence_ids
                           or not set(o.evidence_ids) <= self.memory.ids() or (o.discrepancy_ids and not canonical_post)
                           for o in self.post.claim_observations)):
                return False
            if self.effective.variant.obligation_answer_completeness:
                planned = {o.obligation_id for o in self.plan.obligations}
                mapped = {oid for claim in self.claims for oid in claim.obligation_ids}
                return (self.post.answer_coverage is AnswerCoverage.ADDRESSED
                        and not self.post.unaddressed_obligation_ids and planned <= mapped)
            return True
        if self.generic is not None:
            return self.generic.sufficient
        return self.pre is not None and self.pre.is_ready

    def execute_step(self, step):
        kind = step.kind
        if self.plan is not None and kind is not StepKind.PLAN_QUESTION_ONLY:
            if digest(safe_data(self.plan)) != self.plan_identity:
                raise RuntimeContractError("frozen plan identity changed")
        if kind is StepKind.PLAN_QUESTION_ONLY:
            self.plan = self.call("planner", question=RuntimeQuestion(self.sample.sample_id, self.sample.question_text))
            if (not isinstance(self.plan, Plan) or self.plan.status is not PlanStatus.COMPLETE
                    or self.plan.run_id != self.sample.sample_id or not self.plan.obligations
                    or any(not isinstance(o, MaterialObligation) for o in self.plan.obligations)
                    or len({o.obligation_id for o in self.plan.obligations}) != len(self.plan.obligations)):
                raise RuntimeContractError("invalid predicted plan")
            registry = getattr(getattr(self.retriever.adapter, "index", None), "sources", ())
            bindings = (bind_plan_authorities(self.plan, registry)
                if self.effective.variant.source_aware_obligation_state else
                {o.obligation_id: AuthorityBinding(None, AuthorityBindingStatus.NONE_REQUIRED)
                 for o in self.plan.obligations})
            self.authority_bindings = MappingProxyType(bindings)
            self.plan_identity = digest(safe_data(self.plan))
            self.emit("plan.frozen", {"plan_identity": self.plan_identity,
                "obligation_ids": [o.obligation_id for o in self.plan.obligations],
                "source_constraint_count": sum(o.source_constraint is not None for o in self.plan.obligations),
                "authority_bindings": safe_data(self.authority_bindings)})
        elif kind in {StepKind.INITIAL_RETRIEVAL, StepKind.CORRECTIVE_RETRIEVAL}:
            if not self.authorize(ActionKind.RETRIEVE):
                return False
            self.retrieve(step)
        elif kind is StepKind.OBLIGATION_VERIFICATION:
            self.pre = self.call("pre_verifier", plan=self.plan, memory=self.memory,
                                 source_awareness=self.effective.variant.source_aware_obligation_state,
                                 source_policy=self.source_policy,
                                 authority_bindings=self.authority_bindings)
            if (not isinstance(self.pre, PreVerificationObservation) or self.pre.status is VerificationStatus.ERROR
                    or {o.obligation_id for o in self.pre.observations} != {o.obligation_id for o in self.plan.obligations}
                    or any(not set(o.evidence_ids) <= self.memory.ids() for o in self.pre.observations)):
                raise RuntimeContractError("invalid pre-verification observation")
            self.emit("pre_verification.derived", {"plan_identity": self.plan_identity,
                "status": self.pre.status.value,
                "uncovered_obligation_ids": list(self.pre.uncovered_obligation_ids),
                "unresolved_discrepancy_ids": list(self.pre.unresolved_discrepancy_ids),
                "coverage_distribution": {value.value: sum(o.coverage is value for o in self.pre.observations)
                                          for value in EvidenceCoverage},
                "source_validity_distribution": {value.value: sum(o.source_validity is value for o in self.pre.observations)
                                                 for value in SourceValidity}})
        elif kind is StepKind.GENERIC_SUFFICIENCY:
            if self.effective.variant.variant_id == "MATCHED_GENERIC_PRESTATE":
                from .generic_prestate import GenericPreState, validate_generic_state
                self.generic = self.call("generic_judge", question=self.question, memory=self.memory,
                    source_policy=self.source_policy, previous=self.generic)
                validate_generic_state(self.generic, self.question, self.memory, self.source_policy)
                expected = GenericPreState
            else:
                self.generic = self.call("generic_judge", question=self.question, memory=self.memory)
                expected = GenericSufficiencyObservation
            if type(self.generic) is not expected:
                raise RuntimeContractError("generic judge cannot return obligation state")
        elif kind in {StepKind.GENERATE, StepKind.REVISE}:
            action = ActionKind.REVISE if kind is StepKind.REVISE else ActionKind.GENERATE
            if not self.authorize(action):
                return False
            if kind is StepKind.REVISE:
                self.budget = self.budget.consume_revision()
            previous = self.answer
            from .answer_correctness import CorrectnessPostObservation, validate_correctness_post
            from .staged_post import StagedPostObservation
            from .post_decision import validate_canonical_post
            bound_revision = kind is StepKind.REVISE and type(self.post) in {CorrectnessPostObservation, StagedPostObservation}
            revision_inputs = {}
            if bound_revision:
                validate_canonical_post(self.post, question=self.question, plan=self.plan,
                    memory=self.memory, answer=previous, claims=self.claims, source_policy=self.source_policy)
                revision_inputs = {"revision_post": self.post, "source_policy": self.source_policy}
            self.answer = self.call("reviser" if kind is StepKind.REVISE else "generator",
                question=self.question, plan=self.plan, memory=self.memory, previous_answer=previous,
                pre_verification=self.pre,
                revision_claim_ids=tuple(t.target_id for t in getattr(self.post, "revision_targets", ())
                    if t.kind == "claim") if kind is StepKind.REVISE and not bound_revision else (),
                **revision_inputs)
            if (not isinstance(self.answer, AnswerObservation) or not self.answer.text.strip()
                    or not set(self.answer.citation_evidence_ids) <= self.memory.ids()):
                raise RuntimeContractError("invalid generated answer or citations")
            if previous is not None and self.answer.revision_of != previous.answer_id:
                raise RuntimeContractError("revision must reference previous candidate")
            if previous is not None and self.answer.answer_id == previous.answer_id:
                raise RuntimeContractError("revision requires a new answer identity")
            if bound_revision:
                # No old claims/POST remain eligible while fresh verification is pending.
                self.claims, self.post = (), None
        elif kind is StepKind.DECOMPOSE:
            from .t16 import profile as _t16
            self.claims = self.call("decomposer", plan=self.plan, generated_answer=self.answer,
                                    **({"memory": self.memory} if _t16.enabled("C2") else {}))
            if (type(self.claims) is not tuple or not self.claims or any(not isinstance(c, AtomicClaim) for c in self.claims)
                    or len({c.claim_id for c in self.claims}) != len(self.claims)):
                raise RuntimeContractError("invalid atomic claims")
        elif kind is StepKind.REVISION_CYCLE:
            while (self.post.status == PostVerificationStatus.NEEDS_REVISION
                   and self.post.revision_possible and self.budget.can_revise()):
                for revision_step in (StepKind.REVISE, StepKind.DECOMPOSE, StepKind.ATOMIC_VERIFICATION):
                    self.steps_used += 1
                    if self.steps_used > self.effective.config.budget.max_steps:
                        raise RuntimeContractError("controller_step_limit")
                    self.current_step = WorkflowStep(revision_step)
                    if not self.action_executor.execute(self, self.current_step):
                        return False
            self.current_step = step
        elif kind is StepKind.ATOMIC_VERIFICATION:
            self.post = self.call("post_verifier", question=self.question, plan=self.plan,
                memory=self.memory, generated_answer=self.answer, claims=self.claims,
                obligation_answer_completeness=self.effective.variant.obligation_answer_completeness,
                source_awareness=self.effective.variant.source_aware_obligation_state,
                source_policy=self.source_policy,
                pre_ready=(not self.effective.variant.evidence_obligation_mapper or self.pre is None or self.pre.is_ready))
            if not isinstance(self.post, PostVerificationObservation) or self.post.status is PostVerificationStatus.ERROR:
                raise RuntimeContractError("invalid post-verification")
            if (len(self.post.claim_observations) != len(self.claims)
                    or {item.claim_id for item in self.post.claim_observations} != {claim.claim_id for claim in self.claims}
                    or any(not set(item.evidence_ids) <= self.memory.ids() for item in self.post.claim_observations)):
                raise RuntimeContractError("post-verification references do not resolve")
        elif kind in {StepKind.PRE_EVIDENCE_GATE, StepKind.POST_EVIDENCE_GATE}:
            ready = self.sufficient()
            self.emit("control.evidence_gate", {"gate": kind.value, "sufficient": ready})
            if not ready:
                self.authorize(ActionKind.ABSTAIN)
                return False
        elif kind is StepKind.EMIT_ANSWER:
            if self.answer is None:
                raise RuntimeContractError("cannot accept without generation")
            return self.authorize(ActionKind.ACCEPT)
        else:
            raise RuntimeContractError("unknown compiled step")
        return True

    def retrieve(self, step):
        mode = RetrievalMode.INITIAL if step.kind is StepKind.INITIAL_RETRIEVAL else RetrievalMode.CORRECTIVE
        self.budget = self.budget.consume_retrieval(mode)
        counter = "initial_retrieval_calls" if mode is RetrievalMode.INITIAL else "corrective_retrieval_calls"
        query, target, version = self.sample.question_text, None, "koa.question-only.v1"
        constraints = tuple(sorted({binding.source_id for binding in self.authority_bindings.values()
                                    if binding.source_id})) if self.plan else ()
        if mode is RetrievalMode.CORRECTIVE:
            strategy = step.correction_strategy
            if strategy in {CorrectionKind.OBLIGATION_TARGETED_CORRECTION, CorrectionKind.GENERIC_CORRECTION}:
                target = CorrectionPlanner().plan(self.question, self.plan.obligations, self.pre, self.memory,
                                                  authority_bindings=self.authority_bindings)
                mapped = (CorrectionStrategy.GENERIC_CORRECTION if strategy is CorrectionKind.GENERIC_CORRECTION
                          else CorrectionStrategy.OBLIGATION_TARGETED_CORRECTION)
                builder = CorrectiveQueryBuilder()
                query, version = builder.build(self.question, target, mapped), builder.version
                constraints = target.source_constraints
            elif strategy is CorrectionKind.GENERIC_GAP:
                if self.generic is None or not self.generic.missing_information:
                    raise RuntimeContractError("generic gap missing; no original-query fallback")
                target = GenericGap(self.generic.missing_information)
                if self.effective.variant.variant_id == "MATCHED_GENERIC_PRESTATE":
                    from .generic_prestate import MatchedGenericQueryBuilder
                    builder = MatchedGenericQueryBuilder()
                else:
                    builder = GenericGapQueryBuilder()
                query, version = builder.build(self.question, target), builder.version
            elif strategy is CorrectionKind.VERSION1_CLAIM_TRIGGERED:
                supported = {o.claim_id for o in self.post.claim_observations if o.support is ClaimSupport.SUPPORTED}
                missing = tuple(c for c in self.claims if c.claim_id not in supported)
                if not missing:
                    raise RuntimeContractError("no unsupported claim target; no fallback")
                target = ClaimCorrectionTarget(tuple(c.claim_id for c in missing), tuple(c.text for c in missing))
                builder = ClaimCorrectiveQueryBuilder()
                query, version = builder.build(self.question, target), builder.version
            else:
                raise RuntimeContractError("missing correction strategy")
        allowed = constraints or None if self.effective.variant.source_aware_obligation_state else None
        if self.effective.variant.variant_id == "MATCHED_GENERIC_PRESTATE":
            from .generic_prestate import public_question_source_policy
            public_policy, _ = public_question_source_policy(self.question, self.source_policy)
            allowed = (None if public_policy.allowed_source_refs is None
                       else tuple(sorted(public_policy.allowed_source_refs)))
        # Benchmark task scope is input eligibility, not an ablated obligation
        # source-aware feature. Never remove the released task's locked scope.
        locked = getattr(self.sample, "locked_source_scope", ())
        if locked:
            allowed = tuple(sorted(set(locked) if allowed is None else set(locked).intersection(allowed)))
            if not allowed:
                raise RuntimeContractError("empty task/obligation source intersection")
        request = RetrievalRequest(self.sample.sample_id, query, mode, 8, allowed, version,
            step.correction_strategy.value, None if target is None else canonical(safe_data(target)),
            self.sample.question_text)
        self.emit("retrieval.request", safe_data(request))
        self.active_role = "retrieval"
        started = perf_counter()
        self.usage[counter] += 1
        adapter_requests = getattr(self.retriever.adapter, "requests", ())
        request_count = len(adapter_requests)
        try:
            result = self.retriever.retrieve(request)
            if (not isinstance(result, RetrievalResult) or result.error is not None
                    or result.retrieval_round != self.budget.retrieval_rounds_used or len(result.items) > request.top_k):
                raise RuntimeContractError("invalid retrieval result")
            for item in result.items:
                if set(item.metadata) - {"retrieval_id", "evidence_unit_id", "score", "retrieval_mode", "citation"}:
                    raise RuntimeContractError("unallowlisted evidence metadata")
                citation = item.metadata.get("citation")
                if isinstance(citation, dict):
                    if set(citation) - {"document_id", "source_file_sha256", "page_start", "page_end", "selectors"}:
                        raise RuntimeContractError("unallowlisted citation metadata")
                    if any(type(value) not in (str, int, tuple, list) for value in citation.values()):
                        raise RuntimeContractError("nested citation metadata forbidden")
                    if any(not isinstance(value, str) for value in citation.get("selectors", ())):
                        raise RuntimeContractError("citation selectors must be text")
                elif citation is not None and not isinstance(citation, str):
                    raise RuntimeContractError("citation must be safe locator text or closed fields")
                if (item.provenance is None or not item.provenance.locator or not item.provenance.provider_id
                        or (allowed is not None and item.source_ref not in allowed)):
                    raise RuntimeContractError("retrieval provenance/source constraint violation")
            self.emit("retrieval.result", {"mode": mode.value, "result": safe_data(result)})
            existing = {item.evidence_id: item for item in self.memory.items}
            for item in result.items:
                previous = existing.get(item.evidence_id)
                if previous is not None and (item.text != previous.text or item.source_ref != previous.source_ref):
                    raise RuntimeContractError("frozen EvidenceUnit identity changed across retrievals")
            # A repeated EU remains in the request trace but must not replace its
            # INITIAL provenance or count as newly acquired corrective evidence.
            incoming = tuple(item for item in result.items if item.evidence_id not in existing)
            update = self.memory.add(incoming, retrieval_round=self.budget.retrieval_rounds_used)
            self.memory = update.memory
            if mode is RetrievalMode.CORRECTIVE:
                self.corrected, self.new_evidence = True, bool(update.added_ids)
        finally:
            if len(adapter_requests) > request_count and "compilation" in adapter_requests[-1]:
                self.emit("retrieval.query_compilation", adapter_requests[-1]["compilation"])
            elapsed = perf_counter() - started
            self.usage["latency_seconds"]["retrieval"] += elapsed
            self.emit("retrieval.timing", {"mode": mode.value}, elapsed=elapsed)
