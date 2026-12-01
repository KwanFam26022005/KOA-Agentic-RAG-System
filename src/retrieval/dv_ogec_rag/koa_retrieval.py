"""Frozen KOA EvidenceUnit retrieval; no benchmark evaluation or gold loaders."""
from __future__ import annotations
from dataclasses import asdict, dataclass, replace
from enum import Enum
import json
from pathlib import Path

from .contracts import (
    EvidenceCoverage, EvidenceItem, MaterialObligation, Provenance, RetrievalMode,
    RetrievalResult, SourceValidity,
)
from .koa_medcpt import (
    DIMENSION, NORMALIZATION_VERSION, TEXT_RECIPE, canonical_bytes, file_hash,
    index_models_compatible_with_active_runtime, native_text, sha256,
)

REPRESENTATION_VERSION = "koa.evidence-unit-record.v1"
QUERY_BUILDER_VERSION = "koa.obligation-query.v1"


@dataclass(frozen=True)
class SafeCitation:
    document_id: str
    source_file_sha256: str
    page_start: int
    page_end: int
    selectors: tuple[str, ...]

    def __post_init__(self):
        if (not isinstance(self.document_id, str) or not self.document_id
                or not isinstance(self.source_file_sha256, str)
                or len(self.source_file_sha256) != 64
                or any(c not in "0123456789abcdef" for c in self.source_file_sha256)
                or type(self.page_start) is not int or type(self.page_end) is not int
                or not 1 <= self.page_start <= self.page_end
                or not all(isinstance(x, str) for x in self.selectors)):
            raise ValueError("malformed safe citation")
        object.__setattr__(self, "selectors", tuple(self.selectors))


@dataclass(frozen=True)
class RetrievalRecord:
    retrieval_id: str
    evidence_unit_id: str
    native_text: str
    language: str
    source_id: str
    citation: SafeCitation

    def __post_init__(self):
        if any(not isinstance(x, str) or not x.strip() for x in (
            self.retrieval_id, self.evidence_unit_id, self.native_text, self.language, self.source_id,
        )) or not isinstance(self.citation, SafeCitation):
            raise ValueError("malformed retrieval record")
        if self.retrieval_id != self.evidence_unit_id:
            raise ValueError("v1 preserves one record per EvidenceUnit")

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        payload = dict(data)
        payload["citation"] = SafeCitation(**payload["citation"])
        return cls(**payload)


def project_records(runtime_records):
    records = []
    for record in runtime_records:
        provenance = record["provenance"]
        records.append(RetrievalRecord(
            record["evidence_id"], record["evidence_id"], native_text(record), record["language"],
            record["source_id"], SafeCitation(
                provenance["document_id"], provenance["source_file_sha256"],
                provenance["pdf_page_start"], provenance["pdf_page_end"],
                tuple(q["selector"] for q in record["native_quotations"] if q["selector"] is not None),
            ),
        ))
    ordered = tuple(sorted(records, key=lambda r: r.retrieval_id))
    if not ordered or len({r.retrieval_id for r in ordered}) != len(ordered):
        raise ValueError("empty or duplicate retrieval identities")
    return ordered


def record_identity(records):
    ids = [r.retrieval_id for r in records]
    if ids != sorted(set(ids)):
        raise ValueError("records must have unique, sorted retrieval IDs")
    return {"record_count": len(records), "ordered_retrieval_ids": ids,
            "record_order_hash": sha256(canonical_bytes(ids)),
            "record_content_hash": sha256(canonical_bytes([r.to_dict() for r in records]))}


def build_frozen_index(records, matrix, destination: Path, *, workspace: Path,
                       benchmark_root: Path, benchmark_identity, models, qualification):
    import faiss
    import numpy as np
    target, workspace, benchmark_root = destination.resolve(), workspace.resolve(), benchmark_root.resolve()
    if (not target.is_relative_to(workspace) or target.is_relative_to(benchmark_root)
            or benchmark_root.is_relative_to(target) or target.exists()):
        raise ValueError("index destination must be new, method-local and disjoint from benchmark")
    identities = record_identity(records)
    if identities["record_count"] != 276 or qualification["status"] != "I4_1_READY":
        raise ValueError("frozen KOA index requires qualified 276-record corpus")
    if qualification["benchmark"] != benchmark_identity or qualification["models"] != models:
        raise ValueError("qualification identity mismatch")
    vectors = np.ascontiguousarray(matrix, dtype=np.float32)
    if (vectors.shape != (276, DIMENSION) or not np.isfinite(vectors).all()
            or not np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-6, rtol=0)):
        raise ValueError("index requires qualified unit float32 vectors")
    matrix_hash = sha256(vectors.tobytes())
    if matrix_hash != qualification["embedding"]["normalized_hash"]:
        raise ValueError("embedding matrix differs from qualification")
    config = {"representation_version": REPRESENTATION_VERSION, "text_recipe": TEXT_RECIPE,
              "normalization_version": NORMALIZATION_VERSION, "models": models,
              "dimension": DIMENSION, "dtype": "float32", "index_type": "IndexFlatIP",
              "faiss_version": faiss.__version__, "top_k": 8, "reranker": "NONE",
              "source_filter_strategy": "exact-source-id-candidate-prefilter.v1",
              "encoder_settings": qualification["settings"]}
    index = faiss.IndexFlatIP(DIMENSION)
    index.add(vectors)
    target.mkdir(parents=True, exist_ok=False)
    with (target / "records.json").open("x", encoding="utf-8") as stream:
        json.dump([r.to_dict() for r in records], stream, ensure_ascii=False, sort_keys=True)
    with (target / "embeddings.npy").open("xb") as stream:
        np.save(stream, vectors, allow_pickle=False)
    faiss.write_index(index, str(target / "index.faiss"))
    manifest = {"schema_version": "koa.frozen-index.v1", "experiment_status": "INFRA_VALIDATION_ONLY",
                "benchmark": benchmark_identity, "records": identities, "config": config,
                "build_config_hash": sha256(canonical_bytes(config)),
                "embedding_matrix_hash": matrix_hash, "index_hash": file_hash(target / "index.faiss"),
                "artifact_hashes": {n: file_hash(target / n) for n in ("records.json", "embeddings.npy", "index.faiss")},
                "qualification_hash": sha256(canonical_bytes(qualification)),
                "scientific_experiments": False}
    with (target / "manifest.json").open("x", encoding="utf-8") as stream:
        json.dump(manifest, stream, ensure_ascii=False, sort_keys=True, indent=2)
    return manifest


class FrozenKOAIndex:
    def __init__(self, root: Path, *, expected_manifest_hash: str):
        import faiss
        import numpy as np
        root = Path(root).resolve(strict=True)
        if file_hash(root / "manifest.json") != expected_manifest_hash:
            raise ValueError("frozen index manifest identity mismatch")
        self.manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        for name in ("records.json", "embeddings.npy", "index.faiss"):
            path = (root / name).resolve(strict=True)
            if not path.is_relative_to(root) or file_hash(path) != self.manifest["artifact_hashes"][name]:
                raise ValueError("frozen index artifact integrity failure")
        config = self.manifest["config"]
        if (config["top_k"] != 8 or config["reranker"] != "NONE"
                or config["faiss_version"] != faiss.__version__
                or config["index_type"] != "IndexFlatIP"
                or config["normalization_version"] != NORMALIZATION_VERSION
                or sha256(canonical_bytes(config)) != self.manifest["build_config_hash"]):
            raise ValueError("unsupported frozen retrieval profile")
        self.records = tuple(RetrievalRecord.from_dict(r) for r in json.loads((root / "records.json").read_text(encoding="utf-8")))
        if record_identity(self.records) != self.manifest["records"] or len(self.records) != 276:
            raise ValueError("frozen record identity mismatch")
        self.vectors = np.load(root / "embeddings.npy", allow_pickle=False)
        self.index = faiss.read_index(str(root / "index.faiss"))
        if (type(self.index).__name__ != "IndexFlatIP" or self.index.ntotal != 276 or self.index.d != DIMENSION
                or self.vectors.shape != (276, DIMENSION) or self.vectors.dtype != np.float32
                or not np.isfinite(self.vectors).all()
                or not np.allclose(np.linalg.norm(self.vectors, axis=1), 1, atol=1e-6, rtol=0)
                or sha256(self.vectors.tobytes()) != self.manifest["embedding_matrix_hash"]
                or file_hash(root / "index.faiss") != self.manifest["index_hash"]
                or not np.array_equal(self.index.reconstruct_n(0, 276), self.vectors)):
            raise ValueError("frozen vector/index mismatch")
        self.sources = frozenset(r.source_id for r in self.records)

    def eligible(self, allowed_sources=None):
        if allowed_sources is not None and not set(allowed_sources) <= self.sources:
            raise ValueError("unknown source constraint; no unfiltered fallback")
        return tuple(i for i, r in enumerate(self.records)
                     if allowed_sources is None or r.source_id in allowed_sources)

    def search(self, query_vector, allowed_sources=None):
        return self.ranked(query_vector, allowed_sources)[:8]

    def ranked(self, query_vector, allowed_sources=None):
        """Complete frozen ranking of all eligible candidates (search() = first 8)."""
        import faiss
        import numpy as np
        candidates = self.eligible(allowed_sources)
        query = np.asarray(query_vector, dtype=np.float32)
        if query.shape != (1, DIMENSION) or not np.isfinite(query).all() or not np.allclose(np.linalg.norm(query), 1, atol=1e-6, rtol=0):
            raise ValueError("query must be one normalized vector")
        if not candidates:
            return ()
        # Filter before scoring, never global top_k followed by postfiltering.
        index = faiss.IndexFlatIP(DIMENSION)
        index.add(np.ascontiguousarray(self.vectors[list(candidates)]))
        scores, positions = index.search(query, len(candidates))
        hits = [(self.records[candidates[int(i)]], float(score)) for score, i in zip(scores[0], positions[0])]
        return tuple(sorted(hits, key=lambda hit: (-hit[1], hit[0].retrieval_id)))


class CorrectionStrategy(str, Enum):
    GENERIC_CORRECTION = "generic_correction"
    OBLIGATION_TARGETED_CORRECTION = "obligation_targeted_correction"


@dataclass(frozen=True)
class CorrectionTarget:
    target_obligation_ids: tuple[str, ...]
    missing_requirements: tuple[str, ...]
    source_constraints: tuple[str, ...] = ()
    population_constraints: tuple[str, ...] = ()
    qualifier_constraints: tuple[str, ...] = ()
    temporal_constraints: tuple[str, ...] = ()
    discrepancy_context: tuple[str, ...] = ()

    def __post_init__(self):
        for name in self.__dataclass_fields__:
            value = getattr(self, name)
            if not isinstance(value, tuple) or any(not isinstance(x, str) or not x.strip() for x in value):
                raise ValueError("target fields must be immutable text tuples")
        if (not self.target_obligation_ids or len(self.target_obligation_ids) != len(self.missing_requirements)
                or len(set(self.target_obligation_ids)) != len(self.target_obligation_ids)):
            raise ValueError("empty or inconsistent correction target")


class CorrectionPlanner:
    def plan(self, question, obligations, observation, memory, *, authority_bindings=None):
        if not question.question_text.strip() or observation is None or observation.is_ready:
            raise ValueError("correction requires an unresolved pre-verification observation")
        by_id = {o.obligation_id: o for o in obligations if isinstance(o, MaterialObligation)}
        if len(by_id) != len(obligations):
            raise ValueError("invalid predicted obligations")
        missing = set(observation.uncovered_obligation_ids)
        for item in observation.observations:
            if item.obligation_id not in by_id or not set(item.evidence_ids) <= memory.ids():
                raise ValueError("pre-verification references do not resolve")
            if (item.coverage is not EvidenceCoverage.COVERED
                    or item.source_validity is not SourceValidity.VALID or item.discrepancy_ids):
                missing.add(item.obligation_id)
        if not missing or not missing <= by_id.keys():
            raise ValueError("cannot construct an obligation-targeted correction")
        selected = [obligation for obligation in obligations if obligation.obligation_id in missing]
        constraints = lambda attr: tuple(sorted({getattr(o, attr) for o in selected if getattr(o, attr)}))
        sources = constraints("source_constraint")
        if authority_bindings is not None:
            sources = tuple(sorted({authority_bindings[o.obligation_id].source_id for o in selected
                                    if authority_bindings[o.obligation_id].source_id}))
        return CorrectionTarget(tuple(o.obligation_id for o in selected), tuple(o.requirement for o in selected),
                                sources, constraints("population_constraint"),
                                constraints("qualifier"), constraints("temporal_constraint"),
                                tuple(sorted(set(observation.unresolved_discrepancy_ids))))


class CorrectiveQueryBuilder:
    version = QUERY_BUILDER_VERSION

    def build(self, question, target, strategy=CorrectionStrategy.OBLIGATION_TARGETED_CORRECTION):
        if not isinstance(target, CorrectionTarget) or not question.question_text.strip():
            raise ValueError("valid CorrectionTarget and question required")
        if strategy is CorrectionStrategy.GENERIC_CORRECTION:
            return question.question_text + "\nFind additional supporting evidence."
        if strategy is not CorrectionStrategy.OBLIGATION_TARGETED_CORRECTION:
            raise ValueError("unknown correction strategy")
        additions = (*target.missing_requirements, *target.population_constraints,
                     *target.qualifier_constraints, *target.temporal_constraints)
        return question.question_text + "\nMissing requirements: " + "; ".join(additions)

    def compile(self, target, budget, *, original_question=None, source_scope=None):
        """Keep whole semantic fields; only the anchor and labels are optional.

        Source constraints also remain enforced by the existing exact prefilter.
        A multi-obligation target is indivisible: never select a smaller target.
        """
        from .query_budget import RetrievalQueryBudget
        from .retrieval_errors import QueryConstructionError
        if type(target) is not CorrectionTarget or type(budget) is not RetrievalQueryBudget:
            raise ValueError("typed correction target and encoder query budget required")
        if original_question is not None and (type(original_question) is not str or not original_question.strip()):
            raise ValueError("optional question anchor must be nonempty text")
        fields = (
            ("missing_requirements", "Requirements", target.missing_requirements),
            ("source_constraints", "Sources", target.source_constraints),
            ("population_constraints", "Population", target.population_constraints),
            ("qualifier_constraints", "Qualifiers", target.qualifier_constraints),
            ("temporal_constraints", "Time", target.temporal_constraints),
        )
        labelled = "\n".join(label + ": " + "; ".join(values) for _, label, values in fields if values)
        query = labelled + ("\nQuestion: " + original_question if original_question else "")
        omitted = []
        if budget.count(query) > budget.token_limit and original_question:
            query = labelled
            omitted.append("original_question_anchor")
        if budget.count(query) > budget.token_limit:
            query = "; ".join(value for _, _, values in fields for value in values)
            omitted.append("labels_and_scaffolding")
        count = budget.count(query)
        observation = {
            "query_kind": "CORRECTIVE", "compiler_version": "koa.corrective-budget.v1",
            "raw_semantic_components": {**{name: list(values) for name, _, values in fields},
                                        "original_question_anchor": original_question},
            "compiled_query": query, "token_count": count, "token_limit": budget.token_limit,
            "omitted_optional_components": omitted,
            "target_obligation_ids": list(target.target_obligation_ids),
            "source_scope": None if source_scope is None else list(source_scope),
            "status": "COMPILED" if count <= budget.token_limit else "FAILED_QUERY_CONSTRUCTION",
        }
        if count > budget.token_limit:
            raise QueryConstructionError(observation)
        return observation


@dataclass(frozen=True)
class KOARetrievalRequest:
    sample_id: str
    query_text: str
    retrieval_mode: RetrievalMode
    source_scope: tuple[str, ...] | None = None
    top_k: int = 8
    correction_context: object = None
    query_builder_version: str = "koa.question-only.v1"
    correction_strategy: str = "NONE"
    original_question: str | None = None

    def __post_init__(self):
        from .role_profiles import GenericGap, ClaimCorrectionTarget
        if (type(self.sample_id) is not str or not self.sample_id.strip()
                or type(self.query_text) is not str or not self.query_text.strip()
                or not isinstance(self.retrieval_mode, RetrievalMode) or type(self.top_k) is not int or self.top_k != 8):
            raise ValueError("invalid frozen retrieval request")
        if self.source_scope is not None and (type(self.source_scope) is not tuple
                or any(type(x) is not str or not x.strip() for x in self.source_scope)):
            raise ValueError("source scope must be an immutable text tuple")
        if self.retrieval_mode is RetrievalMode.INITIAL:
            if self.correction_context is not None:
                raise ValueError("initial request cannot contain corrective context")
        elif type(self.correction_context) not in {CorrectionTarget, GenericGap, ClaimCorrectionTarget}:
            raise ValueError("corrective request requires a typed context; no generic fallback")
        else:
            families = {
                CorrectionTarget: {"GENERIC_CORRECTION", "OBLIGATION_TARGETED_CORRECTION", "generic_correction", "obligation_targeted_correction"},
                GenericGap: {"GENERIC_GAP"}, ClaimCorrectionTarget: {"VERSION1_CLAIM_TRIGGERED"},
            }
            if self.correction_strategy not in families[type(self.correction_context)]:
                raise ValueError("correction context and scientific strategy disagree")


class KOARetriever:
    backend_id = "koa-frozen-medcpt-v1"

    def __init__(self, index: FrozenKOAIndex, encoder, *, strategy=CorrectionStrategy.OBLIGATION_TARGETED_CORRECTION,
                 scoped_index=None, variant=None):
        if not index_models_compatible_with_active_runtime(
                index.manifest["config"]["models"], encoder.identities,
                query_envelope=getattr(encoder, "query_envelope", None)):
            raise ValueError("query encoder differs from frozen configuration")
        if not isinstance(strategy, CorrectionStrategy):
            raise ValueError("unknown correction strategy")
        if scoped_index is not None or variant is not None:
            from .scoped_retrieval import VARIANTS, VERSION
            if scoped_index is None or scoped_index.index is not index or variant not in VARIANTS:
                raise ValueError("invalid scoped retrieval configuration")
            self.backend_id = f"{VERSION}/{variant}"
        self.scoped_index, self.variant = scoped_index, variant
        self.index, self.encoder, self.strategy = index, encoder, strategy
        self.requests = []
        self._used = {}

    def attach_shared_initial(self, sample_id, memory, expected_snapshot_hash):
        """Reserve a hash-verified paired E0 without another encoder/search call."""
        from .runner import safe_data
        from .runner_config import digest
        if (self._used.get(sample_id) or memory.retrieval_round != 1
                or digest(safe_data(memory.bundle)) != expected_snapshot_hash
                or any(item.evidence_id not in {r.evidence_unit_id for r in self.index.records}
                       for item in memory.items)):
            raise ValueError("invalid/repeated shared initial snapshot attachment")
        self._used[sample_id] = [RetrievalMode.INITIAL]

    def retrieve(self, question, plan, target_obligation_ids, memory, source_policy=None):
        raise ValueError("KOA retrieval requires explicit mode and pre-verification boundary")

    def retrieve_with_observation(self, question, plan, memory, source_policy, *, mode, observation):
        used = self._used.get(question.run_id, [])
        expected = RetrievalMode.INITIAL if not used else RetrievalMode.CORRECTIVE
        if mode is not expected or len(used) >= 2:
            raise ValueError("initial <=1 and corrective <=1; no silent retry")
        if plan.run_id != question.run_id:
            raise ValueError("plan belongs to a different run")
        # Reserve before any encoder call. Failure cannot hide an extra call.
        self._used[question.run_id] = [*used, mode]
        target = None
        query = question.question_text
        constraints = {o.source_constraint for o in plan.obligations if o.source_constraint}
        if mode is RetrievalMode.CORRECTIVE:
            target = CorrectionPlanner().plan(question, plan.obligations, observation, memory)
            query = CorrectiveQueryBuilder().build(question, target, self.strategy)
            constraints = set(target.source_constraints)
        allowed = None if source_policy is None else source_policy.allowed_source_refs
        if constraints:
            if not constraints <= self.index.sources:
                raise ValueError("unknown structured source constraint")
            allowed = frozenset(constraints) if allowed is None else allowed & constraints
        eligible = self.index.eligible(allowed)
        return self._execute_request(KOARetrievalRequest(
            question.run_id, query, mode, None if allowed is None else tuple(sorted(allowed)), 8,
            target, QUERY_BUILDER_VERSION if target else "koa.question-only.v1", self.strategy.value,
            question.question_text), memory, used, eligible)

    def retrieve_request(self, request: KOARetrievalRequest, memory):
        """Plan-neutral core; does not construct or infer any obligation Plan."""
        if type(request) is not KOARetrievalRequest:
            raise ValueError("typed KOA request required")
        used = self._used.get(request.sample_id, [])
        expected = RetrievalMode.INITIAL if not used else RetrievalMode.CORRECTIVE
        if request.retrieval_mode is not expected or len(used) >= 2:
            raise ValueError("initial <=1 and corrective <=1; no silent retry")
        self._used[request.sample_id] = [*used, request.retrieval_mode]
        eligible = self.index.eligible(request.source_scope)
        return self._execute_request(request, memory, used, eligible)

    def _execute_request(self, typed, memory, used, eligible):
        scope_status = None
        if self.scoped_index is not None:
            from .scoped_retrieval import public_scope
            scope = public_scope(typed.original_question or typed.query_text, typed.source_scope)
            typed = replace(typed, source_scope=scope.allowed_sources)
            eligible = self.index.eligible(typed.source_scope)
            scope_status = scope.status
        query, mode, allowed, target = typed.query_text, typed.retrieval_mode, typed.source_scope, typed.correction_context
        request = {"run_id": typed.sample_id, "mode": mode.value, "query": query,
                   "query_builder_version": typed.query_builder_version,
                   "target": None if target is None else asdict(target), "strategy": typed.correction_strategy,
                   "allowed_sources": None if allowed is None else sorted(allowed),
                   "eligible_retrieval_ids": [self.index.records[i].retrieval_id for i in eligible],
                   "top_k": 8, "hits": [], "status": "REQUESTED"}
        self.requests.append(request)
        if self.scoped_index is not None:
            request.update(retrieval_variant=self.variant, scope_status=scope_status)
        try:
            from .retrieval_errors import QueryConstructionError
            # Encoder capacity accommodates CORRECTIVE; INITIAL retains its
            # frozen 128 envelope. Synthetic encoders retain their explicit budget.
            budget = (getattr(self.encoder, "initial_query_budget", self.encoder.query_budget)
                      if mode is RetrievalMode.INITIAL else self.encoder.query_budget)
            if typed.query_builder_version == "phase4.generic-gap-budget.v1":
                from .generic_prestate import MatchedGenericQueryBuilder
                observation = MatchedGenericQueryBuilder().compile(target, budget,
                    original_question=typed.original_question, source_scope=allowed)
                request["compilation"] = observation
                query = observation["compiled_query"]
                request["query"] = query
                request["query_builder_version"] = observation["compiler_version"]
            if (mode is RetrievalMode.CORRECTIVE and type(target) is CorrectionTarget
                    and typed.correction_strategy in {"OBLIGATION_TARGETED_CORRECTION", "obligation_targeted_correction"}):
                try:
                    observation = CorrectiveQueryBuilder().compile(target, budget,
                        original_question=typed.original_question, source_scope=allowed)
                except QueryConstructionError as exc:
                    request["compilation"] = exc.observation
                    raise
                request["compilation"] = observation
                query = observation["compiled_query"]
                request["query"] = query
                request["query_builder_version"] = observation["compiler_version"]
            # Same tokenizer, specials and frozen limit as the encoder. No
            # encoder forward/search is attempted for an invalid request.
            budget.validate(query)
            from .t16 import profile as _t16
            c3 = _t16.enabled("C3") and mode is RetrievalMode.CORRECTIVE
            c4 = _t16.enabled("C4")
            if self.scoped_index is not None or ((c3 or c4) and hasattr(self.index, "ranked")):
                from .t16.roots import select as _t16_select
                if self.scoped_index is not None:
                    ranked = self.scoped_index.ranked(self.variant, query, self.encoder, allowed)
                else:
                    ranked = self.index.ranked(self.encoder.encode([query], role="query"), allowed)
                hits, selection = _t16_select(ranked, exclude_ids=memory.ids() if c3 else frozenset(),
                                              group_roots=c4)
                request["t16_selection"] = {**selection, "flags": sorted(_t16.active()),
                    "exclusion_basis": "EVIDENCE_MEMORY_IDS" if c3 else None,
                    "excluded_ids": sorted(memory.ids()) if c3 else []}
            else:
                hits = self.index.search(self.encoder.encode([query], role="query"), allowed)
        except Exception:
            request["status"] = "FAILED"
            raise
        items = []
        for record, score in hits:
            request["hits"].append({"retrieval_id": record.retrieval_id, "evidence_unit_id": record.evidence_unit_id,
                                    "score": score, "source_id": record.source_id, "citation": asdict(record.citation)})
            if record.evidence_unit_id in memory.ids():
                continue  # retain original memory entry; repeat hit remains in this request trace
            items.append(EvidenceItem(
                record.evidence_unit_id, record.native_text, record.source_id,
                Provenance(self.backend_id, record.citation.document_id + f"#pages={record.citation.page_start}-{record.citation.page_end}", len(used) + 1),
                {"retrieval_id": record.retrieval_id, "evidence_unit_id": record.evidence_unit_id,
                 "score": score, "retrieval_mode": mode.value, "citation": asdict(record.citation)},
            ))
        request["status"] = "COMPLETED"
        return RetrievalResult(tuple(items), len(used) + 1)
