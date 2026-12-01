"""Input-bundle judgement only; no retrieval, final-action inference or evaluator."""
from dataclasses import dataclass
from enum import Enum
import json
from time import perf_counter

from .benchmark_koa import SufficiencyBundleInput, PresentedEvidence, EvidenceCitation
from .contracts import EvidenceItem, Provenance, EvidenceBundle, VerificationStatus
from .functional import EvidenceMemory
from .runner import InfrastructureSample, RuntimeContractError, TokenBudgetUnverifiable, safe_data
from .runner_config import canonical, digest
from .runner_workflow import StepKind, WorkflowStep
from .variants import SUFFICIENCY_CAPABILITIES, SufficiencyCapability


class SufficiencyDecision(str, Enum):
    SUFFICIENT = "SUFFICIENT"
    INSUFFICIENT = "INSUFFICIENT"


class SufficiencyTaskStatus(str, Enum):
    COMPLETED = "COMPLETED"
    UNSUPPORTED_TASK = "UNSUPPORTED_TASK"
    FAILED_CONTRACT = "FAILED_CONTRACT"
    FAILED_PROVIDER = "FAILED_PROVIDER"


@dataclass(frozen=True)
class VisibleBundleBinding:
    """Immutable canonical copy of the R1 gold-free bundle, not corpus evidence."""
    pair_id: str
    bundle_json: str
    locale: str

    @classmethod
    def from_bundle(cls, pair_id, bundle, *, locale="en"):
        if (type(bundle) is not SufficiencyBundleInput or type(bundle.evidence) is not tuple
                or any(type(e) is not PresentedEvidence or type(e.citation) is not EvidenceCitation
                       for e in bundle.evidence)):
            raise RuntimeContractError("exact R1 projected bundle required")
        return cls(pair_id, canonical(safe_data(bundle)), locale)

    def __post_init__(self):
        raw = json.loads(self.bundle_json)
        safe_data(raw)
        if (type(self.pair_id) is not str or not self.pair_id.strip()
                or type(raw) is not dict
                or set(raw) != {"bundle_id", "presentation_id", "query_variants", "evidence"}
                or self.locale not in {"en", "vi"}):
            raise RuntimeContractError("invalid bundle identity")
        if self.bundle_json != canonical(raw):
            raise RuntimeContractError("canonical immutable bundle required")
        for key in ("bundle_id", "presentation_id"):
            if type(raw[key]) is not str or not raw[key].strip():
                raise RuntimeContractError("invalid bundle identity")
        queries = raw["query_variants"]
        if (type(queries) is not list or len(queries) != 2
                or any(type(q) is not list or len(q) != 2 for q in queries)
                or {q[0] for q in queries} != {"en", "vi"}
                or any(type(q[1]) is not str or not q[1].strip() for q in queries)):
            raise RuntimeContractError("invalid visible questions")
        evidence = raw["evidence"]
        if type(evidence) is not list or not evidence:
            raise RuntimeContractError("nonempty exact visible evidence required")
        for item in evidence:
            if type(item) is not dict or set(item) != {"evidence_id", "source_document_id", "text", "citation"}:
                raise RuntimeContractError("non-allowlisted evidence fields")
            if any(type(item[k]) is not str or not item[k].strip() for k in ("evidence_id", "source_document_id", "text")):
                raise RuntimeContractError("invalid evidence")
            citation = item["citation"]
            if (type(citation) is not dict or set(citation) != {
                    "pdf_page_start", "pdf_page_end", "selector", "source_file_sha256"}
                    or any(type(citation[k]) is not int for k in ("pdf_page_start", "pdf_page_end"))
                    or not 1 <= citation["pdf_page_start"] <= citation["pdf_page_end"]
                    or type(citation["selector"]) is not str or not citation["selector"].strip()
                    or type(citation["source_file_sha256"]) is not str
                    or len(citation["source_file_sha256"]) != 64
                    or any(c not in "0123456789abcdef" for c in citation["source_file_sha256"])):
                raise RuntimeContractError("invalid evidence citation")
        if len({e["evidence_id"] for e in evidence}) != len(evidence):
            raise RuntimeContractError("duplicate evidence identity")

    @property
    def bundle_id(self):
        return json.loads(self.bundle_json)["bundle_id"]

    @property
    def sample_id(self):
        return self.pair_id + "/" + self.bundle_id

    @property
    def question_text(self):
        return dict(json.loads(self.bundle_json)["query_variants"])[self.locale]

    @property
    def evidence_ids(self):
        return tuple(sorted(e["evidence_id"] for e in json.loads(self.bundle_json)["evidence"]))

    @property
    def evidence_set_hash(self):
        return digest(sorted(json.loads(self.bundle_json)["evidence"], key=lambda e: e["evidence_id"]))

    @property
    def content_hash(self):
        return digest({"pair_id": self.pair_id, "bundle": json.loads(self.bundle_json), "locale": self.locale})

    def memory(self):
        items = tuple(EvidenceItem(e["evidence_id"], e["text"], e["source_document_id"],
            Provenance("koa-visible-input-bundle", canonical(e["citation"]), 0))
            for e in json.loads(self.bundle_json)["evidence"])
        return EvidenceMemory.from_bundle(EvidenceBundle(items, 0))

    def verify_memory(self, memory):
        # IDs alone are insufficient: changed text/source/citation or added evidence fails.
        if safe_data(memory.bundle) != safe_data(self.memory().bundle):
            raise RuntimeContractError("visible evidence binding mismatch")


@dataclass(frozen=True)
class SufficiencyTaskInput:
    binding: VisibleBundleBinding
    split: str = "synthetic"

    def __post_init__(self):
        if (type(self.binding) is not VisibleBundleBinding or self.split != "synthetic"
                or not self.binding.pair_id.startswith("synthetic-")
                or not self.binding.bundle_id.startswith("synthetic-")):
            raise RuntimeContractError("I5 execution accepts synthetic bundle fixtures only")

    @property
    def sample_id(self):
        return self.binding.sample_id


@dataclass(frozen=True)
class EvidenceSufficiencyOutcomeSnapshot:
    sample_id: str
    pair_id: str
    bundle_id: str
    decision: SufficiencyDecision
    decision_basis: SufficiencyCapability
    evidence_ids: tuple[str, ...]
    evidence_set_hash: str
    input_bundle_hash: str
    verifier_profile: str
    method_variant: str
    task_type: str = "koa_evidence_sufficiency"
    decision_point: str = "INPUT_BUNDLE_VERIFICATION"

    def __post_init__(self):
        if (type(self.decision) is not SufficiencyDecision
                or type(self.decision_basis) is not SufficiencyCapability
                or self.decision_basis is SufficiencyCapability.UNSUPPORTED_TASK
                or SUFFICIENCY_CAPABILITIES.get(self.method_variant) is not self.decision_basis
                or self.task_type != "koa_evidence_sufficiency"
                or self.decision_point != "INPUT_BUNDLE_VERIFICATION"
                or self.sample_id != self.pair_id + "/" + self.bundle_id
                or not self.pair_id or not self.bundle_id or not self.verifier_profile
                or type(self.evidence_ids) is not tuple or not self.evidence_ids
                or any(type(e) is not str or not e for e in self.evidence_ids)
                or tuple(sorted(set(self.evidence_ids))) != self.evidence_ids):
            raise RuntimeContractError("invalid immutable sufficiency snapshot")
        for value in (self.evidence_set_hash, self.input_bundle_hash):
            if type(value) is not str or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
                raise RuntimeContractError("invalid evidence hash")

    def to_dict(self):
        return safe_data(self)

    @property
    def content_hash(self):
        return digest(self.to_dict())

    def verify_binding(self, binding):
        if (type(binding) is not VisibleBundleBinding or self.sample_id != binding.sample_id
                or self.pair_id != binding.pair_id or self.bundle_id != binding.bundle_id
                or self.evidence_ids != binding.evidence_ids
                or self.evidence_set_hash != binding.evidence_set_hash
                or self.input_bundle_hash != binding.content_hash):
            raise RuntimeContractError("snapshot does not match exact task bundle")


@dataclass(frozen=True)
class SufficiencyTaskResult:
    sample_id: str
    status: SufficiencyTaskStatus
    outcome: EvidenceSufficiencyOutcomeSnapshot | None
    diagnostic_code: str | None
    trajectory_json: str
    resource_usage_json: str

    def __post_init__(self):
        if (type(self.status) is not SufficiencyTaskStatus
                or (self.status is SufficiencyTaskStatus.COMPLETED) != (self.outcome is not None)
                or (self.outcome is not None and self.outcome.sample_id != self.sample_id)):
            raise RuntimeContractError("invalid task outcome")

    def internal_output(self):
        return {"sample_id": self.sample_id, "status": self.status.value,
                "outcome": None if self.outcome is None else self.outcome.to_dict(),
                "diagnostic_code": self.diagnostic_code}


def run_evidence_sufficiency(runtime, sample):
    if type(sample) is not SufficiencyTaskInput:
        raise RuntimeContractError("explicit synthetic sufficiency task required")
    binding = sample.binding
    runtime._initialize(InfrastructureSample(sample.sample_id, binding.question_text))
    started = perf_counter()
    basis = SUFFICIENCY_CAPABILITIES[runtime.effective.variant.variant_id]
    outcome, diagnostic = None, None
    status = SufficiencyTaskStatus.COMPLETED
    runtime.emit("sufficiency.start", {"task_type": "koa_evidence_sufficiency",
        "sample_id": sample.sample_id, "input_bundle_hash": binding.content_hash,
        "decision_point": "INPUT_BUNDLE_VERIFICATION"})
    try:
        if basis is SufficiencyCapability.UNSUPPORTED_TASK:
            status = SufficiencyTaskStatus.UNSUPPORTED_TASK
            diagnostic = "VARIANT_HAS_NO_INPUT_BUNDLE_SUFFICIENCY_JUDGE"
        else:
            runtime.memory = binding.memory()
            steps = ((StepKind.PLAN_QUESTION_ONLY, StepKind.OBLIGATION_VERIFICATION)
                     if basis is SufficiencyCapability.OBLIGATION_PREVERIFICATION
                     else (StepKind.GENERIC_SUFFICIENCY,))
            for kind in steps:
                binding.verify_memory(runtime.memory)
                runtime.steps_used += 1
                if runtime.steps_used > runtime.effective.config.budget.max_steps:
                    raise RuntimeContractError("controller_step_limit")
                runtime.current_step = WorkflowStep(kind)
                runtime.action_executor.execute(runtime, runtime.current_step)
                binding.verify_memory(runtime.memory)
            # Delegate the scientific decision to its owner. Never runtime.sufficient().
            if basis is SufficiencyCapability.OBLIGATION_PREVERIFICATION:
                if (runtime.pre.status not in {VerificationStatus.READY, VerificationStatus.NOT_READY}
                        or len(runtime.pre.observations) != len(runtime.plan.obligations)):
                    raise RuntimeContractError("pre-verification failure is not insufficiency")
                ready, role = runtime.pre.is_ready, "pre_verifier"
            else:
                ready, role = runtime.generic.sufficient, "generic_judge"
            outcome = EvidenceSufficiencyOutcomeSnapshot(sample.sample_id, binding.pair_id, binding.bundle_id,
                SufficiencyDecision.SUFFICIENT if ready else SufficiencyDecision.INSUFFICIENT,
                basis, binding.evidence_ids, binding.evidence_set_hash, binding.content_hash,
                digest(json.loads(runtime.roles[role].settings_json)), runtime.effective.variant.variant_id)
            outcome.verify_binding(binding)
            runtime.emit("sufficiency.frozen", {"outcome": outcome.to_dict(), "content_hash": outcome.content_hash})
    except TokenBudgetUnverifiable:
        status, diagnostic = SufficiencyTaskStatus.FAILED_CONTRACT, "TOKEN_BUDGET_UNVERIFIABLE"
        outcome = None
    except (RuntimeContractError, ValueError, TypeError):
        status, diagnostic = SufficiencyTaskStatus.FAILED_CONTRACT, "INPUT_BUNDLE_CONTRACT_REJECTED"
        outcome = None
    except Exception as exc:
        status, diagnostic = SufficiencyTaskStatus.FAILED_PROVIDER, type(exc).__name__
        outcome = None
    runtime._finish_usage(started)
    runtime.emit("sample.final", {"sample_id": sample.sample_id, "status": status.value, "diagnostic_code": diagnostic})
    trajectory = {"schema_version": "i5.sufficiency-trajectory.v1", "sample_id": sample.sample_id,
        "experiment_status": "INFRA_VALIDATION_ONLY", "events": runtime.events,
        "trajectory_content_hash": digest([{k: v for k, v in e.items() if k != "operational"} for e in runtime.events])}
    return SufficiencyTaskResult(sample.sample_id, status, outcome, diagnostic,
                                 canonical(trajectory), canonical(runtime.usage))
