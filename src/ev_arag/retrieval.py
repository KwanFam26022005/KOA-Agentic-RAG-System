"""Task 20 public source resolver and the frozen Task 18 MiniLM ranking."""
from collections import defaultdict
from dataclasses import dataclass, asdict
import re
import sys
import unicodedata
from pathlib import Path

from .common import CONFIG, LIMITS, ROOT, PARENT, Failure, file_hash, read_jsonl

# Existing Task 18 runtime is read-only. Import its same authority registry.
sys.path.insert(0, str(PARENT))
from dv_ogec_rag.scoped_retrieval import resolve_authority, words
from dv_ogec_rag.t16.authority_resolution import CANONICAL_SOURCES, EXTERNAL_AUTHORITY_MARKERS

SOURCES = tuple(sorted(CANONICAL_SOURCES))
CORPUS_CONFIG = CONFIG["corpus"]
CORPUS = ROOT / CORPUS_CONFIG["path"]
RECORDS = ROOT / CORPUS_CONFIG["minilm_records"]
MODEL = Path.home() / ".cache/huggingface/hub" / (
    "models--" + CORPUS_CONFIG["encoder"].replace("/", "--")
) / "snapshots" / CORPUS_CONFIG["revision"]
EXTRA = {
    "vietnam s ministry of health": "byt_cxuongkhop_2014",
    "vietnam ministry of health": "byt_cxuongkhop_2014",
    "ministry of health of vietnam": "byt_cxuongkhop_2014",
    "ministry of health": "byt_cxuongkhop_2014",
    "vietnamese national guideline": "byt_cxuongkhop_2014",
    "vietnamese guideline": "byt_cxuongkhop_2014",
    "hướng dẫn quốc gia việt nam": "byt_cxuongkhop_2014",
    "hướng dẫn việt nam": "byt_cxuongkhop_2014",
    "bộ y tế việt nam": "byt_cxuongkhop_2014",
    "va and dod": "va_dod_oa_2026",
}
ALIASES = {
    " ".join(words(marker)): source for source, spec in CANONICAL_SOURCES.items()
    for marker in (source, *spec["markers"])
} | EXTRA
EXTERNAL = {" ".join(words(marker)) for marker in EXTERNAL_AUTHORITY_MARKERS}
NAMES = re.compile(r"\b(?:" + "|".join(re.escape(a) for a in sorted(
    ALIASES.keys() | EXTERNAL, key=lambda a: (-len(a), a)
)) + r")\b")
COMPARISON = re.compile(
    r"\b(?:compare|comparison|contrast|distinguish|between|versus|vs|agree|differ|"
    r"so sánh|đối chiếu|phân biệt|khác nhau|khác biệt|đồng thuận|cùng)\b"
)
SOURCE_CUE = re.compile(
    r"\b(?:according\s+to|under\s+(?:the|its)\b|per\s+the\b|theo(?:\s+hướng\s+dẫn)?(?!\s+dõi\b))\s+([^,;:?]{1,100})", re.I
)
GENERIC_SOURCE = re.compile(
    r"^(?:the\s+)?(?:frozen|local|guidelines?|the evidence|evidence|the corpus|corpus|sources?|"
    r"how|whether|which|age|severity|symptoms?|their needs|individual needs|"
    r"các\s+(?:nguồn|hướng dẫn|khuyến cáo)|tài liệu|hướng dẫn trong kho|nguồn trong kho|"
    r"chiều|phần|giai đoạn|mức|mức độ|nhu cầu|thời gian|từng|tình trạng|"
    r"ngày|tuần|tháng|năm|số|cm|trọng lượng|chuẩn kỹ thuật)\b",
    re.I,
)
EDITION = re.compile(r"\b(?:19|20)\d{2}\b")
VERSION_CUE = re.compile(r"\b(?:guidelines?|guidance|standard|edition|version|ng226|hướng dẫn|khuyến cáo|bản|năm)\b")
BYT_EDITION = re.compile(r"\bvietnam(?:ese| s)? (?:national )?(?:19|20)\d{2}\b")


@dataclass(frozen=True)
class Scope:
    ids: tuple[str, ...]
    status: str
    comparison: bool = False


def _mentions(question):
    normalized = " ".join(words(question))
    mentions = []
    for match in NAMES.finditer(normalized):
        alias = match[0]
        # English adjective 'nice' is not an authority without an attribution cue.
        if alias == "nice" and not re.search(r"\bNICE\b", question) and not (
            re.search(r"(?:to|from|by|does|per|under|in|theo|của) $", normalized[:match.start()])
            or re.match(r" (?:s |ng226 |22 |2022 )?(?:guidance|guideline|advise|recommend)", normalized[match.end():])
        ):
            continue
        mentions.append((match, ALIASES.get(alias)))
    for match in BYT_EDITION.finditer(normalized):
        if VERSION_CUE.search(normalized[match.end():match.end() + 42]) or re.search(
            r"\b(?:physiotherapy|knee injection|operati(?:ve|on))\b", normalized[match.end():match.end() + 36]
        ):
            mentions.append((match, "byt_cxuongkhop_2014"))
    mentions.sort(key=lambda item: item[0].start())
    return normalized, mentions


def source_scope(question, planner_request=None):
    """Bind known public mentions first, then exact planner spans for unresolved phrasing."""
    normalized, mentions = _mentions(question)
    comparison = bool(COMPARISON.search(normalized))
    if any(source is None for _, source in mentions):
        return Scope((), "external_authority", comparison)
    matched = {source for _, source in mentions}
    if len(matched) > 1 and not comparison:
        comparison = any(left_source != right_source and (
            re.search(r"\b(?:and|và|với|from)\b", normalized[left.end():right.start()])
            or (right.start() - left.end() < 100 and
                re.search(r"\b(?:how|what|which|ra sao|thế nào)\b", normalized))
        ) for (left, left_source), (right, right_source) in zip(mentions, mentions[1:]))
    years = list(EDITION.finditer(normalized))
    if matched and years:
        for year in years:
            match, source = min(mentions, key=lambda pair: min(
                abs(pair[0].end() - year.start()), abs(pair[0].start() - year.end())
            ))
            distance = min(abs(match.end() - year.start()), abs(match.start() - year.end()))
            intervening = normalized[min(match.end(), year.end()):max(match.start(), year.start())]
            version = distance <= 11 or (len(matched) == 1 and VERSION_CUE.search(normalized)) or (
                distance <= 34 and VERSION_CUE.search(intervening)
            )
            if version and year[0] not in CANONICAL_SOURCES[source]["years"]:
                return Scope((), "version_unavailable", comparison)
    # A known name must not mask a second authority in an explicit source list.
    if comparison and len(matched) == 1 and re.search(
        r"\b(?:versus|vs|with|với|and|và)\s+(?:the\s+)?[A-Z][A-Z/\d.-]{1,}\b", question
    ):
        other = re.findall(r"\b(?:versus|vs|with|với|and|và)\s+(?:the\s+)?([A-Z][A-Z/\d.-]{1,})\b", question)
        if any(" ".join(words(raw)) not in ALIASES for raw in other):
            return Scope((), "unresolved_comparison_authority", True)
    for phrase in SOURCE_CUE.findall(question):
        if not _mentions(phrase)[1] and not GENERIC_SOURCE.match(phrase):
            # Treat explicit unknown attribution as unknown, including when another clause names a source.
            return Scope((), "unknown_attribution", comparison)
    if planner_request:
        kind = planner_request["kind"]
        phrases = planner_request["phrases"]
        for phrase in phrases:
            if phrase not in question:
                raise Failure("SOURCE_PHRASE_NOT_IN_QUESTION")
        if kind == "ambiguous":
            return Scope((), "ambiguous_attribution", comparison)
        if kind == "explicit":
            if not phrases:
                raise Failure("MISSING_SOURCE_PHRASES")
            for phrase in phrases:
                binding = resolve_authority(phrase)
                _, names = _mentions(phrase)
                phrase_ids = {source for _, source in names}
                if binding.source_id:
                    phrase_ids.add(binding.source_id)
                if not phrase_ids or None in phrase_ids:
                    return Scope((), "unresolved_planner_authority", comparison)
                if any(not any(year in CANONICAL_SOURCES[source]["years"] for source in phrase_ids)
                       for year in EDITION.findall(phrase)):
                    return Scope((), "version_unavailable", comparison)
                matched.update(phrase_ids)
        elif phrases:
            raise Failure("UNEXPECTED_SOURCE_PHRASES")
    if len(matched) > 1 and not (comparison or re.search(r"\b(?:according to|theo)\b", normalized)):
        return Scope((), "ambiguous_multiple_authorities")
    return Scope(tuple(sorted(matched)) or SOURCES, "explicit" if matched else "corpus",
                 len(matched) > 1)


@dataclass(frozen=True)
class Evidence:
    evidence_id: str
    source_id: str
    text: str
    spans: tuple[dict, ...]
    heading: tuple[str, ...]
    pages: tuple[int, int]
    source_sha256: str
    parent_context: dict | None = None

    def wire(self):
        return asdict(self)


def load_corpus():
    if file_hash(CORPUS) != CORPUS_CONFIG["sha256"]:
        raise Failure("FROZEN_CORPUS_MISMATCH")
    return {r["evidence_id"]: r for r in read_jsonl(CORPUS)}


def _verified_spans(row):
    import hashlib

    spans = []
    for ordinal, s in enumerate(row["native_quotations"]):
        sha = hashlib.sha256(s["text"].encode("utf-8")).hexdigest()
        if not s["text"] or (s["selector"] is not None and s["sha256"] != sha):
            raise Failure("FROZEN_SOURCE_SPAN_MISMATCH")
        # Aggregate guidance has no single upstream selector. Bind the exact
        # quotation in the hashed corpus and retain its original source blocks.
        spans.append({"text": s["text"], "sha256": sha,
                      "selector": s["selector"] or f"{row['evidence_id']}#native_quotations/{ordinal}",
                      "selector_kind": "source_block" if s["selector"] else "frozen_corpus_record",
                      "source_blocks": row["provenance"]["source_block_ids"],
                      "start": 0, "end": len(s["text"])})
    return tuple(spans)


def evidence_record(records, evidence_id):
    row = records[evidence_id]
    spans = _verified_spans(row)
    parent = records.get(row["parent_id"])
    context = None
    if parent and parent["source_id"] == row["source_id"] and parent["evidence_id"] != evidence_id:
        p = _verified_spans(parent)[0]
        excerpt = p["text"].encode("utf-8")[:LIMITS["parent_context_utf8_bytes"]].decode("utf-8", "ignore")
        context = {"evidence_id": parent["evidence_id"], "selector": p["selector"], "sha256": p["sha256"],
                   "start": 0, "end": len(excerpt), "text": excerpt, "citable": False}
    pages = row["page_locator"]
    return Evidence(
        evidence_id, row["source_id"], "\n".join(s["text"] for s in spans), spans,
        tuple(row["section_locator"] or (parent or {}).get("section_locator") or ()),
        (pages["start"], pages["end"]), row["source_file_sha256"], context,
    )


def select_ranked(ranked, scope, k, exclude=()):
    """Allocate slots to each requested authority before filling from the global ranking."""
    excluded = set(exclude)
    ranked = [hit for hit in ranked if hit[1] in scope.ids and hit[0] not in excluded]
    if not scope.comparison:
        return ranked[:k]
    by_source = defaultdict(list)
    for item in ranked:
        by_source[item[1]].append(item)
    minimum = k // len(scope.ids)
    slots = {item[0] for rows in by_source.values() for item in rows[:minimum]}
    for item in ranked:
        if len(slots) == k:
            break
        slots.add(item[0])
    return [item for item in ranked if item[0] in slots]


class MiniLM:
    def __init__(self):
        import json
        import numpy as np
        import torch
        from transformers import AutoModel, AutoTokenizer

        self.records = load_corpus()
        if file_hash(RECORDS) != CORPUS_CONFIG["records_sha256"]:
            raise Failure("FROZEN_MINILM_RECORDS_MISMATCH")
        model_hashes = CONFIG["corpus"]["encoder_sha256"]
        if any(not (MODEL / rel).is_file() or file_hash(MODEL / rel) != sha for rel, sha in model_hashes.items()):
            raise Failure("FROZEN_MINILM_MODEL_MISMATCH")
        with RECORDS.open(encoding="utf-8") as inp:
            index = json.load(inp)
        self.ids = tuple(r["evidence_unit_id"] for r in index)
        if len(self.ids) != len(self.records) or set(self.ids) != self.records.keys():
            raise Failure("FROZEN_RETRIEVAL_ID_MISMATCH")
        self.by_source = defaultdict(list)
        for position, item in enumerate(index):
            source = item["source_id"]
            if source != self.records[self.ids[position]]["source_id"]:
                raise Failure("FROZEN_RETRIEVAL_SOURCE_MISMATCH")
            self.by_source[source].append(position)
        torch.set_num_threads(2)
        tokenizer = AutoTokenizer.from_pretrained(str(MODEL), local_files_only=True)
        model = AutoModel.from_pretrained(str(MODEL), local_files_only=True).eval()

        @torch.inference_mode()
        def embed(texts):
            inputs = tokenizer(texts, max_length=CORPUS_CONFIG["max_encoder_tokens"], padding=True,
                               truncation=True, return_tensors="pt")
            states = model(**inputs).last_hidden_state
            mask = inputs.attention_mask.unsqueeze(-1)
            means = (states * mask).sum(1) / mask.sum(1).clamp_min(1)
            return torch.nn.functional.normalize(means).numpy()

        self.embed = embed
        self.embeddings = np.concatenate(
            [embed([r["native_text"] for r in index[i:i + 12]]) for i in range(0, len(index), 12)]
        )

    def get(self, evidence_id):
        if evidence_id not in self.records:
            raise Failure("UNKNOWN_EVIDENCE_ID")
        return evidence_record(self.records, evidence_id)

    def search(self, query, scope, *, k=LIMITS["evidence"], exclude=()):
        positions = [p for source in scope.ids for p in self.by_source[source]]
        if not positions:
            return ()
        scores = (self.embeddings[positions] @ self.embed([query])[0]).tolist()
        ranking = sorted(
            ((self.ids[p], self.records[self.ids[p]]["source_id"], score) for p, score in zip(positions, scores)),
            key=lambda hit: (-hit[2], hit[0]),
        )
        return tuple((self.get(eid), score) for eid, _, score in select_ranked(ranking, scope, k, exclude))
