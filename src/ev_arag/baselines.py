"""Task 20 E0 and Google port of the frozen staged B2 workflow."""
from dataclasses import asdict
import json
from types import SimpleNamespace
import time

from .common import CONFIG, Failure, ROOT, digest
from .costs import ROUTES
from .method import _state, draft_answer, initial_context
from .release import LIMITATIONS, cited_ids, technical
from .retrieval import SOURCES, Scope
from dv_ogec_rag.contracts import EvidenceItem, Provenance, RetrievalMode, RetrievalResult
from dv_ogec_rag.dev_execution import DevSample
from dv_ogec_rag.experiment import ExecutionMode
from dv_ogec_rag.functional import DeterministicRulesPolicy
from dv_ogec_rag.authorization import AuthorizationProfile
from dv_ogec_rag.llm import (
    LLMUsage, LunaClaimDecomposer, LunaGenerator, LunaObligationPlanner, LunaPostVerifier, LunaPreVerifier,
    SharedLLMBackend, SharedRequestBudget, TransportResponse,
)
from dv_ogec_rag.member_post import VERSION as STAGED_B2
from dv_ogec_rag.research_protocol import exp0_budget_contract
from dv_ogec_rag.runner import ComposedRuntime, ConfiguredRetriever, ConfiguredRole, RoleResponse, SampleStatus, safe_data
from dv_ogec_rag.runner_workflow import StepKind
from dv_ogec_rag.runtime_contracts import m4_e1_backend_config
from dv_ogec_rag.t16.profile import corrections
from dv_ogec_rag.variants import get_variant

FROZEN_B2 = ROOT / "research_execution_task16/continuation_package_b/final_evaluation/protocol/locked_experiment_config.json"
B2_FLAGS = ("C1", "C2", "C3", "C5R", "C6", "C6P", "C7")
INPUT_LIMITS = {
    "planner": 8000, "pre_verifier": 12000, "generate": 24000, "revise": 32000,
    "claim_decomposer": 16000, "post_verifier_pair_refs": 72000,
    "post_verifier_diagnosis_refs": 120000, "post_verifier_remedies_refs": 120000,
}


class _B2Settings:
    """Keep the frozen role budgets, with an explicit Google model identity."""
    model_id = ROUTES["hydrogen"]["model"]
    provider_id = "openrouter"
    model_scope = "ALL_ROLES"
    reasoning_effort = "medium"
    request_budget_limit = 34

    def __init__(self):
        self.bounds = m4_e1_backend_config()

    def output_limit_for(self, role, operation):
        return self.bounds.output_limit_for(role, operation)


class _B2Transport:
    def __init__(self, cell):
        self.cell = cell
        self.audit_records = []
        self.campaign_identity_guard = SimpleNamespace(invalidated=False)
        self.failure = None

    def complete(self, request, config):
        stage = "b2_" + request.request_id + "_" + request.operation
        ceiling = INPUT_LIMITS.get(request.operation)
        if ceiling is None:
            raise Failure("UNKNOWN_B2_OPERATION")
        try:
            # The historical prompt already contains input_payload. Avoid repeating it.
            value = self.cell.chat(
                stage, "hydrogen", "Follow the structured B2 role instructions in the supplied prompt.",
                {"role_prompt": request.prompt}, request.schema,
                max_tokens=request.max_output_tokens, input_limit=4 * ceiling, effort=config.reasoning_effort,
                input_token_limit=ceiling,
            )
        except Failure as exc:
            self.failure = exc.code
            self.campaign_identity_guard.invalidated = exc.code in {
                "MODEL_PROVIDER_CONTRACT_MISMATCH", "PROVIDER_CHARGE_EXCEEDS_RESERVATION"}
            raise
        rows = self.cell.api.journal.telemetry(self.cell.cell) if hasattr(self.cell, "api") else []
        row = next((r for r in reversed(rows) if r["stage"] == stage), {})
        self.audit_records.append({"request_id": request.request_id, "operation": request.operation,
                                   "role": request.role.value, "usage": row})
        return TransportResponse(value, returned_model=row.get("returned_model") or config.model_id,
                                 usage=LLMUsage(row.get("input_tokens"), None, row.get("output_tokens"),
                                                row.get("reasoning_tokens")),
                                 latency_ms=row.get("latency_ms"))


def _legacy_item(evidence, round_number, score=None):
    metadata = {"evidence_unit_id": evidence.evidence_id, "retrieval_id": evidence.evidence_id,
                "citation": {"document_id": evidence.source_id, "source_file_sha256": evidence.source_sha256,
                             "page_start": evidence.pages[0], "page_end": evidence.pages[1],
                             "selectors": [s["selector"] for s in evidence.spans]}}
    if score is not None:
        metadata["score"] = score
    return EvidenceItem(evidence.evidence_id, evidence.text, evidence.source_id,
                        Provenance("local-minilm", evidence.spans[0]["selector"], round_number), metadata)


class _B2Runtime(ComposedRuntime):
    def __init__(self, effective, roles, retriever, initial):
        super().__init__(effective, roles, retriever)
        self.shared_initial = initial

    def retrieve(self, step):
        if step.kind != StepKind.INITIAL_RETRIEVAL:
            return super().retrieve(step)
        # Every experimental arm ingests the identical initial MiniLM bundle.
        # Legacy authority checks still apply per obligation in PRE and POST.
        started = time.perf_counter()
        self.usage["initial_retrieval_calls"] += 1
        self.budget = self.budget.consume_retrieval(RetrievalMode.INITIAL)
        items = tuple(_legacy_item(e, 1) for e in self.shared_initial)
        self.memory = self.memory.add(items, retrieval_round=1).memory
        self.emit("retrieval.result", {"mode": "INITIAL", "shared_substrate": True,
                                      "items": safe_data(items)})
        self.usage["latency_seconds"]["retrieval"] += time.perf_counter() - started


def google_b2(cell, retriever, question_id, question, context):
    """The B2 arm retains the existing all-obligation PRE, staged POST and revision."""
    plan, scope, initial, hits = context
    if not initial:
        return _abstain(plan["language"]), {"initial_hits": hits, "scope": asdict(scope)}
    variant = get_variant("METHOD_FULL_DVOGEC")
    assignment = digest({"id": question_id, "question": question, "scope": scope.ids, "arm": "E1"})
    limits = exp0_budget_contract()
    with FROZEN_B2.open(encoding="utf-8") as inp:
        frozen = json.load(inp)["token_and_call_limits"]["native_budget_per_cell"]
    policy = json.dumps({"task": "koa_recovery_evidence_gating", "sample_assignment_hash": assignment})
    config = SimpleNamespace(execution_mode=ExecutionMode.SCIENTIFIC_DEV,
                             experiment_family="research.t20.google_b2", runner=SimpleNamespace(dev_policy_json=policy),
                             budget=SimpleNamespace(retrieval_rounds=frozen["retrieval_rounds"],
                                 revision_attempts=frozen["revisions"], model_calls=frozen["model_calls_limit"],
                                 max_steps=min(limits["controller_steps"], frozen["no_progress_limit"]),
                                 token_budget=None))
    effective = SimpleNamespace(config=config, variant=variant, scientific_hash=assignment,
                                medcpt_query_max_tokens=128)
    transport = _B2Transport(cell)
    backend = SharedLLMBackend(_B2Settings(), transport=transport,
                               request_budget=SharedRequestBudget(frozen["max_physical_calls_per_cell"]))
    with corrections(*B2_FLAGS):
        adapters = {
            "planner": LunaObligationPlanner(backend),
            "pre_verifier": LunaPreVerifier(backend),
            "generator": LunaGenerator(backend),
            "reviser": LunaGenerator(backend),
            "decomposer": LunaClaimDecomposer(backend),
            "post_verifier": LunaPostVerifier(backend, decision_contract_version=STAGED_B2,
                                              source_identity=CONFIG["corpus"]["sha256"]),
            "policy": DeterministicRulesPolicy(authorization_profile=AuthorizationProfile(variant)),
        }

        def invoke(name, role, **data):
            before = len(backend.trace.events)
            if name == "planner":
                value = role.plan(data["question"])
            elif name == "pre_verifier":
                value = role.verify(data["plan"], data["memory"], data["source_policy"],
                                    authority_bindings=data["authority_bindings"])
            elif name in ("generator", "reviser"):
                value = role.generate(
                    data["question"], data["plan"], data["memory"],
                    pre_verification=data["pre_verification"], answer=data["previous_answer"],
                    revision_claim_ids=data["revision_claim_ids"],
                    revision_post=data.get("revision_post"), source_policy=data.get("source_policy"),
                )
            elif name == "decomposer":
                value = role.decompose(data["plan"], data["generated_answer"], memory=data["memory"])
            elif name == "post_verifier":
                value = role.verify(data["question"], data["plan"], data["memory"], data["generated_answer"],
                                    data["claims"], source_policy=data["source_policy"], pre_ready=data["pre_ready"])
            else:
                value = role.propose(data["view"], data["valid_actions"])
            events = backend.trace.events[before:]
            def sum_usage(field):
                values = [getattr(e.usage, field, None) for e in events]
                return sum(values) if values and all(v is not None for v in values) else None
            return RoleResponse(value, sum_usage("input_tokens"), sum_usage("output_tokens"),
                                physical_requests=len(events), reasoning_tokens=sum_usage("reasoning_tokens"))

        settings = json.dumps({"settings": {"post_decision_contract_version": STAGED_B2},
                               "provider": "openrouter", "model": _B2Settings.model_id})
        roles = {name: ConfiguredRole(settings, lambda n=name, r=role, **kw: invoke(n, r, **kw),
                                     role, name != "policy") for name, role in adapters.items()}

        def retrieve(request):
            allowed = set(request.allowed_sources or scope.ids) & set(scope.ids)
            selected = Scope(tuple(sorted(allowed)), scope.status, scope.comparison and len(allowed) > 1)
            rank = retriever.search(request.query, selected, k=request.top_k)
            round_number = 1 if request.mode == RetrievalMode.INITIAL else 2
            return RetrievalResult(tuple(_legacy_item(e, round_number, score) for e, score in rank), round_number)

        retriever_adapter = SimpleNamespace(index=SimpleNamespace(sources=SOURCES))
        handle = ConfiguredRetriever("{}", "T20_FROZEN_MINILM", retrieve, retriever_adapter)
        runtime = _B2Runtime(effective, roles, handle, initial)
        runtime.actual_components = {"backend": backend}
        sample = DevSample(question_id, question, "koa_recovery_evidence_gating", assignment, scope.ids)
        result = runtime.run(sample)
    trace = {"stage": "native_b2", "native_b2_contract": STAGED_B2, "scope": asdict(scope),
             "initial_hits": hits, "evidence": [retriever.get(eid).wire() for eid in sorted(runtime.memory.ids())],
             "trajectory": json.loads(result.trajectory_json), "native_usage": json.loads(result.resource_usage_json)}
    if result.prediction.status == SampleStatus.COMPLETED_ANSWER:
        ids = tuple(runtime.answer.citation_evidence_ids)
        return {"disposition": "FULL", "text": runtime.answer.text, "unit_ids": [],
                "citation_ids": ids, "citations": [retriever.get(eid).wire() for eid in ids]}, trace
    if result.prediction.status == SampleStatus.COMPLETED_ABSTAIN:
        return _abstain(plan["language"]), trace
    return technical(transport.failure or result.prediction.status.value), trace


def _abstain(language):
    return {"disposition": "ABSTAIN", "text": LIMITATIONS[language]["abstain"],
            "unit_ids": [], "citation_ids": [], "citations": []}


def vanilla(cell, question, context):
    plan, scope, evidence, hits = context
    state = _state(question, {"language": plan["language"], "obligations": []}, scope, evidence)
    draft = draft_answer(cell, state, stage="vanilla_draft") if evidence else ()
    trace = {"initial_hits": hits, "scope": asdict(scope), "evidence": state["evidence"], "draft": "\n".join(draft)}
    if not draft:
        return _abstain(plan["language"]), trace
    ids = set().union(*(set(cited_ids(line)) for line in draft))
    return {"disposition": "FULL", "text": "\n".join(draft), "unit_ids": [],
            "citation_ids": sorted(ids), "citations": [e.wire() for e in evidence if e.evidence_id in ids]}, trace


def run_baseline(cell, retriever, question_id, question, arm, *, initial=None):
    start = time.perf_counter()
    trace = {}
    try:
        context = initial if initial is not None else initial_context(cell, retriever, question)
        if arm == "E0":
            output, trace = vanilla(cell, question, context)
        elif arm == "E1":
            output, trace = google_b2(cell, retriever, question_id, question, context)
        else:
            raise Failure("UNKNOWN_BASELINE_ARM")
    except Failure as exc:
        output = technical(exc.code)
        trace["failure"] = exc.code
    return {"execution_kind": "end_to_end", "trace": trace, "shared": None,
            "outputs": {arm: output}, "wall_ms": round((time.perf_counter() - start) * 1000, 3)}
