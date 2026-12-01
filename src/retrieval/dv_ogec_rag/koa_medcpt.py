"""Offline, pinned MedCPT qualification for KOA. No evaluator or index imports.

PMC's raw encoder remains unchanged. Normalization is a separate, versioned
representation transform applied to both query and document vectors.
"""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from pathlib import Path
import statistics

from . import benchmark_koa_rc02 as release_contract
from .benchmark_koa import resolve_benchmark_root

QUERY_MODEL = "ncbi/MedCPT-Query-Encoder"
DOCUMENT_MODEL = "ncbi/MedCPT-Article-Encoder"
QUERY_REVISION = "d83a36cc6b8e3a5c5e9d9d6ba156808c1643dcbc"
DOCUMENT_REVISION = "d05a736da4bb84ee4057b7f7999485be6ed85465"
NORMALIZATION_VERSION = "koa.float32-l2.v1"
TEXT_RECIPE = "koa.native-quotations-newline.v1"
DIMENSION = 768
MEDCPT_DOCUMENT_MAX_TOKENS = 512
# Researcher-approved active scientific query capacity.  The frozen document
# index manifest remains an immutable record of its original M64 build config.
MEDCPT_QUERY_MAX_TOKENS = 256


def active_retrieval_config(index_build_config, *, query_envelope=None):
    """Project the immutable document-index config into the active runtime config.

    Query capacity is query-side only.  All model, document, representation,
    index and source-filter identities stay byte-for-byte inherited from the
    frozen index manifest.
    """
    if not isinstance(index_build_config, dict):
        raise ValueError("frozen index build config must be an object")
    config = deepcopy(index_build_config)
    try:
        query = config["models"]["query"]
        document = config["models"]["document"]
    except (KeyError, TypeError) as exc:
        raise ValueError("frozen MedCPT model identities required") from exc
    expected = (
        (query, QUERY_MODEL, QUERY_REVISION),
        (document, DOCUMENT_MODEL, DOCUMENT_REVISION),
    )
    for identity, model, revision in expected:
        if (identity.get("model") != model or identity.get("tokenizer") != model
                or identity.get("model_revision") != revision
                or identity.get("tokenizer_revision") != revision):
            raise ValueError("frozen MedCPT model/tokenizer identity drift")
    if document.get("effective_max_tokens") != MEDCPT_DOCUMENT_MAX_TOKENS:
        raise ValueError("frozen MedCPT document capacity drift")
    from .retrieval_contracts import QueryEnvelope, current_query_envelope, CURRENT_QUERY_VERSION
    envelope = current_query_envelope() if query_envelope is None else query_envelope
    if type(envelope) is not QueryEnvelope:
        raise ValueError("explicit query envelope required")
    query["effective_max_tokens"] = envelope.corrective_query_max_tokens
    # Legacy native serialization remains unchanged; only its proven hash may
    # resolve the implicit version on read. New contracts persist every value.
    if envelope.contract_version == CURRENT_QUERY_VERSION:
        config["query_envelope"] = envelope.to_dict()
    return config


def index_models_compatible_with_active_runtime(index_models, runtime_models, *, query_envelope=None):
    """Allow only the approved query-capacity delta for real MedCPT identities."""
    if runtime_models == index_models:
        query = runtime_models.get("query") if isinstance(runtime_models, dict) else None
        # Exact equality remains useful for closed synthetic index fixtures.  A
        # real MedCPT runtime must use the active capacity, never historical M64.
        return not isinstance(query, dict) or query.get("model") != QUERY_MODEL \
            or query.get("effective_max_tokens") == (
                query_envelope.corrective_query_max_tokens if query_envelope is not None
                else MEDCPT_QUERY_MAX_TOKENS)
    try:
        expected = active_retrieval_config({"models": index_models}, query_envelope=query_envelope)["models"]
    except ValueError:
        return False
    return runtime_models == expected


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_bytes(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verified_runtime_evidence(environment=None):
    """Use the benchmark-owned validator, never the connection's evaluator branch."""
    import os
    env = os.environ if environment is None else environment
    root = resolve_benchmark_root(env)
    pinned = json.loads(release_contract.IDENTITY_FILE.read_text(encoding="utf-8"))["rc0.2.0"]
    raw = release_contract._verified(root, "REVIEW_RELEASE_MANIFEST.json",
                                     pinned["release_manifest_sha256"])
    release = json.loads(raw)
    if release["review_release_version"] != "rc0.2.0":
        raise ValueError("KOA retrieval requires rc0.2.0")
    runtime_raw = release_contract._verified(root, "runtime/BENCHMARK_MANIFEST.json",
                                             pinned["runtime_manifest_sha256"])
    manifest = json.loads(runtime_raw)
    validation = release_contract.run_deep_validation(root, release, env)
    relative = "data/knowledge/evidence_units.jsonl"
    asset = release_contract._verified(root, "runtime/" + relative,
                                       manifest["asset_sha256"][relative])
    records = [json.loads(line) for line in asset.decode("utf-8").splitlines() if line.strip()]
    if len(records) != 276 or len({r["evidence_id"] for r in records}) != 276:
        raise ValueError("expected 276 unique runtime EvidenceUnits")
    return root, sorted(records, key=lambda r: r["evidence_id"]), {
        "benchmark_release": "rc0.2.0", "release_manifest_hash": sha256(raw),
        "runtime_manifest_hash": sha256(runtime_raw), "evidence_asset_hash": sha256(asset),
        "runtime_contract_status": validation["status"],
    }


def native_text(record: dict) -> str:
    # rc0.2.0 has no native_text field: use only the released quotation texts,
    # in their original order, separated by a literal newline. No prefix/title.
    text = "\n".join(q["text"] for q in record["native_quotations"])
    if not text.strip():
        raise ValueError("empty native EvidenceUnit text")
    return text


def normalize_float32(vectors):
    import numpy as np
    with np.errstate(over="ignore", invalid="ignore"):
        matrix = np.asarray(vectors, dtype=np.float32)
    if matrix.ndim != 2 or matrix.shape[0] == 0 or matrix.shape[1] != DIMENSION:
        raise ValueError("embedding matrix must have shape (N, 768), N > 0")
    if not np.isfinite(matrix).all():
        raise ValueError("non-finite embedding")
    norms = np.linalg.norm(matrix.astype(np.float64), axis=1, keepdims=True)
    if (norms <= 0).any():
        raise ValueError("zero embedding norm")
    normalized = np.ascontiguousarray((matrix / norms).astype(np.float32))
    if not np.isfinite(normalized).all() or not np.allclose(
        np.linalg.norm(normalized, axis=1), 1.0, atol=1e-6, rtol=0,
    ):
        raise ValueError("normalization failed")
    return normalized


def distribution(values):
    ordered = sorted(values)
    if not ordered:
        raise ValueError("empty token population")
    return {"count": len(ordered), "min": ordered[0], "median": statistics.median(ordered),
            "p95_nearest_rank": ordered[(95 * len(ordered) + 99) // 100 - 1], "max": ordered[-1]}


class KOAMedCPT:
    """Pinned CPU float32 CLS encoder, no network fallback or silent truncation."""

    def __init__(self, cache: Path, *, batch_size: int = 8, query_envelope=None):
        import torch
        from transformers import AutoModel, AutoTokenizer
        from .retrieval_contracts import QueryEnvelope, current_query_envelope
        if type(batch_size) is not int or batch_size < 1:
            raise ValueError("batch size must be positive")
        self.torch, self.batch_size = torch, batch_size
        self.query_envelope = current_query_envelope() if query_envelope is None else query_envelope
        if type(self.query_envelope) is not QueryEnvelope:
            raise ValueError("explicit versioned query envelope required")
        torch.set_num_threads(2)
        torch.use_deterministic_algorithms(True)
        self.models, self.tokenizers, self.identities = {}, {}, {}
        for role, name, revision, limit in (
            ("document", DOCUMENT_MODEL, DOCUMENT_REVISION, MEDCPT_DOCUMENT_MAX_TOKENS),
            ("query", QUERY_MODEL, QUERY_REVISION, self.query_envelope.corrective_query_max_tokens),
        ):
            snapshot = Path(cache) / ("models--" + name.replace("/", "--")) / "snapshots" / revision
            required = ("model.safetensors", "config.json", "tokenizer.json", "tokenizer_config.json",
                        "special_tokens_map.json", "added_tokens.json", "vocab.txt")
            hashes = {p: file_hash(snapshot / p) for p in required}
            tokenizer = AutoTokenizer.from_pretrained(str(snapshot), local_files_only=True, trust_remote_code=False)
            model = AutoModel.from_pretrained(str(snapshot), local_files_only=True,
                                             trust_remote_code=False, use_safetensors=True,
                                             attn_implementation="eager").to(device="cpu", dtype=torch.float32).eval()
            if model.config.hidden_size != DIMENSION or model.config.max_position_embeddings < limit:
                raise ValueError("incompatible MedCPT shape/position limit")
            self.models[role], self.tokenizers[role] = model, tokenizer
            self.identities[role] = {
                "model": name, "model_revision": revision, "tokenizer": name,
                "tokenizer_revision": revision, "tokenizer_class": type(tokenizer).__name__,
                "tokenizer_model_max_length": tokenizer.model_max_length,
                "model_max_positions": model.config.max_position_embeddings,
                "effective_max_tokens": limit, "dimension": DIMENSION, "dtype": "float32",
                "pooling": "last_hidden_state.CLS", "file_hashes": hashes,
            }

    def audit(self, records):
        lengths, errors, empty = [], [], []
        for record in records:
            try:
                ids = self.tokenizers["document"](native_text(record), truncation=False,
                                                   add_special_tokens=True)["input_ids"]
                content = self.tokenizers["document"](native_text(record), truncation=False,
                                                       add_special_tokens=False)["input_ids"]
                if not content:
                    empty.append(record["evidence_id"])
                lengths.append((record["language"], len(ids)))
            except Exception as exc:
                errors.append({"evidence_id": record["evidence_id"], "error_type": type(exc).__name__})
        overflow = sum(n > 512 for _, n in lengths)
        return {
            "overall": distribution([n for _, n in lengths]) if lengths else None,
            "by_language": {lang: distribution([n for l, n in lengths if l == lang])
                            for lang in sorted({l for l, _ in lengths})},
            "overflow_count": overflow, "overflow_policy": "REJECT_NO_TRUNCATION_NO_RECHUNK",
            "truncation_count": 0, "truncation_rate": 0.0,
            "empty_tokenizations": empty, "tokenizer_failures": errors,
            "ready": len(lengths) == 276 and not overflow and not errors and not empty,
        }

    @property
    def query_budget(self):
        from .query_budget import RetrievalQueryBudget
        return RetrievalQueryBudget(self.tokenizers["query"], self.identities["query"]["effective_max_tokens"])

    @property
    def initial_query_budget(self):
        from .query_budget import RetrievalQueryBudget
        return RetrievalQueryBudget(self.tokenizers["query"], self.query_envelope.initial_query_max_tokens)

    def encode_raw(self, texts, *, role="document"):
        import numpy as np
        if role not in self.models or not texts or any(not isinstance(t, str) or not t.strip() for t in texts):
            raise ValueError("invalid encoder input")
        arrays = []
        for start in range(0, len(texts), self.batch_size):
            batch_texts = list(texts[start:start + self.batch_size])
            batch = (self.query_budget.tokenize(batch_texts) if role == "query" else
                     self.tokenizers[role](batch_texts, truncation=False, padding=True, return_tensors="pt"))
            if batch["input_ids"].shape[1] > self.identities[role]["effective_max_tokens"]:
                if role == "query":
                    from .retrieval_errors import QueryLengthError
                    raise QueryLengthError(token_count=int(batch["input_ids"].shape[1]),
                                           token_limit=self.identities[role]["effective_max_tokens"])
                raise ValueError(f"{role} token overflow: no truncation or fallback")
            with self.torch.inference_mode():
                values = self.models[role](**batch).last_hidden_state[:, 0, :]
            arrays.append(values.cpu().numpy().astype(np.float32))
        matrix = np.ascontiguousarray(np.concatenate(arrays))
        if matrix.shape != (len(texts), DIMENSION):
            raise ValueError("unexpected encoder output shape")
        # Validate without changing the raw representation.
        normalize_float32(matrix)
        return matrix

    def encode(self, texts, *, role="document"):
        return normalize_float32(self.encode_raw(texts, role=role))
