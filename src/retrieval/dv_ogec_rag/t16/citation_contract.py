"""C1 citation presence and provenance contract (citation-report-contract.v1).

Three properties are kept separate:
  structural validity  - tokens follow the machine-ID grammar; no unresolvable tags
  coverage/resolution  - every content segment carries >=1 ID; every ID is in EvidenceMemory;
                         inline IDs and the structured citation list are the same set
  semantic support     - NEVER evaluated here (requires reference review)

An empty citation set never passes when the answer has content (no vacuous success).
"""
import re

CONTRACT_VERSION = "citation-report-contract.v1"
ID_GRAMMAR = re.compile(r"^[a-z0-9_]+:[a-z_]+:(?:unit:)?[0-9a-f]{16}$")
# A trailing bracket group at the end of a rendered segment line.
TRAILING = re.compile(r"\s*\[([^\[\]]*)\]\s*$")
ANY_BRACKET = re.compile(r"\[([^\[\]]*)\]")
SEMANTIC = "NOT_EVALUATED_REQUIRES_REFERENCE"


class CitationContractError(ValueError):
    pass


def _ids_in(group):
    return [t.strip() for t in group.split(";") if t.strip()]


def validate_segments(raw_segments, memory_ids):
    """Validate generator segments; return [(text, (ids...))]. Raises on any violation."""
    if not isinstance(raw_segments, list) or not raw_segments:
        raise CitationContractError("citation_segments_missing")
    memory_ids = set(memory_ids)
    out = []
    for seg in raw_segments:
        if not isinstance(seg, dict) or set(seg) != {"text", "evidence_ids"}:
            raise CitationContractError("malformed_citation_segment")
        text, ids = seg["text"], seg["evidence_ids"]
        if not isinstance(text, str) or not text.strip() or "\n" in text:
            raise CitationContractError("malformed_citation_segment_text")
        if ANY_BRACKET.search(text):
            raise CitationContractError("segment_text_contains_bracketed_citation")
        if not isinstance(ids, list) or not ids:
            raise CitationContractError("segment_without_citation")
        if any(not isinstance(i, str) for i in ids) or len(set(ids)) != len(ids):
            raise CitationContractError("malformed_segment_evidence_ids")
        for i in ids:
            if not ID_GRAMMAR.match(i):
                raise CitationContractError("malformed_citation_token")
            if i not in memory_ids:
                raise CitationContractError("invalid_answer_evidence_reference")
        out.append((text.strip(), tuple(ids)))
    return out


def render(segments):
    """Canonical prose: one segment per line, inline machine IDs derived from the mapping."""
    return "\n".join(f"{text} [{'; '.join(ids)}]" for text, ids in segments)


def structured_ids(segments):
    seen = []
    for _, ids in segments:
        for i in ids:
            if i not in seen:
                seen.append(i)
    return seen


def parse(answer_text):
    """Return per-line records: (line, content_text, ids, malformed_tokens, tags)."""
    rows = []
    for line in (answer_text or "").splitlines():
        if not line.strip():
            continue
        ids, malformed = [], []
        content = line
        m = TRAILING.search(line)
        if m:
            content = line[:m.start()]
            for tok in _ids_in(m.group(1)):
                (ids if ID_GRAMMAR.match(tok) else malformed).append(tok)
        # any other bracket group inside content: human-readable tags or misplaced IDs
        tags = [g for g in ANY_BRACKET.findall(content)]
        rows.append(dict(line=line, content=content.strip(), ids=ids, malformed=malformed, tags=tags))
    return rows


def citation_report(answer_text, structured, memory_ids):
    """Deterministic report. status PASS only if all structural/coverage checks hold."""
    memory_ids = set(memory_ids)
    structured = list(structured or [])
    rows = parse(answer_text)
    content_rows = [r for r in rows if r["content"]]
    inline = [i for r in rows for i in r["ids"]]
    violations = []
    if not content_rows:
        return dict(contract=CONTRACT_VERSION, status="NOT_APPLICABLE_NO_ANSWER_TEXT", violations=[],
                    content_segments=0, cited_segments=0, coverage=None, inline_ids=[], structured_ids=structured,
                    semantic_support=SEMANTIC)
    uncited = [r["content"][:80] for r in content_rows if not r["ids"]]
    if uncited:
        violations.append(("segment_without_citation", len(uncited)))
    if not inline and not structured:
        violations.append(("empty_citation_set", 1))
    malformed = [t for r in rows for t in r["malformed"]]
    if malformed:
        violations.append(("malformed_citation_token", len(malformed)))
    tags = [t for r in rows for t in r["tags"]]
    if tags:
        violations.append(("unresolvable_or_misplaced_citation_tag", len(tags)))
    not_in_memory = sorted({i for i in inline + structured if i not in memory_ids})
    if not_in_memory:
        violations.append(("citation_not_in_evidence_memory", len(not_in_memory)))
    if set(inline) != set(structured):
        violations.append(("structured_inline_mismatch", len(set(inline) ^ set(structured))))
    if len(set(structured)) != len(structured):
        violations.append(("duplicate_structured_citation", len(structured) - len(set(structured))))
    cited = len(content_rows) - len(uncited)
    return dict(contract=CONTRACT_VERSION, status="FAIL" if violations else "PASS",
                violations=[dict(code=c, count=n) for c, n in violations],
                content_segments=len(content_rows), cited_segments=cited,
                coverage=round(cited / len(content_rows), 4), inline_ids=sorted(set(inline)),
                structured_ids=structured, not_in_memory=not_in_memory, semantic_support=SEMANTIC)


def segment_ids_for_span(answer_text, span_text):
    """IDs attached to the rendered line(s) that contain span_text (C1+C2 grounding)."""
    out = set()
    for r in parse(answer_text):
        if span_text and span_text in r["line"]:
            out.update(r["ids"])
    return out
