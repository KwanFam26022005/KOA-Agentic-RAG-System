"""C2 decomposition exhaustiveness and C6 qualifier fidelity (deterministic).

Each claim returned by the decomposer under C2 carries `answer_span_text`, an exact substring
of the answer. Checks:
  span_not_in_answer           span text not found verbatim
  uncovered_answer_sentence    a content sentence overlaps no claim span (exhaustiveness)
  qualifier_dropped            a negation / condition token or number present in the span is
                               missing from the claim text (fidelity, C6)
  claim_evidence_outside_segment (C1+C2) claim evidence IDs not attached to the cited line(s)

Language: the token lists are English. Spans with substantial non-ASCII letter content are
reported UNSUPPORTED_LANGUAGE (never PASS).
"""
import re

from . import citation_contract as cc

NEGATION = ["not", "no", "never", "avoid", "against", "insufficient", "unless", "without"]
# Orthographic / contraction negation groups: any member in claim satisfies any member in span.
NEGATION_EQUIV_GROUPS = [
    ("don't", "do not"),
    ("doesn't", "does not"),
    ("isn't", "is not"),
    ("aren't", "are not"),
    ("shouldn't", "should not"),
    ("can't", "cannot", "can not"),
    ("won't", "will not"),
]
CONDITION = ["if", "only", "when", "unless", "except", "conditional", "may", "for people with",
             "in people with", "who have", "with a bmi"]
# Conditional-strength modality group: 'should be considered' <-> 'consider' preserves conditional
# recommendation strength, whereas upgrading 'considered' -> 'recommended' fails closed.
# Note: 'considering' is intentionally excluded so 'when considering X' -> 'consider X' fails closed on 'when'.
CONDITION_EQUIV_GROUPS = [
    ("consider", "considered"),
]
NUMBER = re.compile(r"\d+(?:[.,]\d+)?\s*%?")
SENT = re.compile(r"[^.!?]+[.!?]?")


def _has(token, text):
    return re.search(r"(?<![a-z])" + re.escape(token) + r"(?![a-z])", text.casefold()) is not None


def _non_ascii_ratio(text):
    letters = [c for c in text if c.isalpha()]
    return 0 if not letters else sum(ord(c) > 127 for c in letters) / len(letters)


def content_sentences(answer_text):
    """(start, end) character ranges of content sentences, excluding trailing citation groups."""
    out, pos = [], 0
    for line in answer_text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        m = cc.TRAILING.search(body)
        content_end = m.start() if m else len(body)
        for s in SENT.finditer(body[:content_end]):
            if re.search(r"[A-Za-z0-9À-ỹ]", s.group()):
                out.append((pos + s.start(), pos + s.end()))
        pos += len(line)
    return out


def fidelity(span, claim_text):
    if _non_ascii_ratio(span) > 0.15:
        return "UNSUPPORTED_LANGUAGE", []
    dropped = [t for t in NEGATION + CONDITION if _has(t, span) and not _has(t, claim_text)]
    for group in NEGATION_EQUIV_GROUPS + CONDITION_EQUIV_GROUPS:
        present = [g for g in group if _has(g, span)]
        if present and not any(_has(g, claim_text) for g in group):
            dropped.append(present[0])
    # Deduplicate while preserving order (e.g. 'not' inside 'do not' if 'not' also dropped)
    seen = set()
    dropped = [x for x in dropped if not (x in seen or seen.add(x))]
    nums_span = {n.strip() for n in NUMBER.findall(span)}
    nums_claim = {n.strip() for n in NUMBER.findall(claim_text)}
    dropped += sorted(n for n in nums_span - nums_claim)
    return ("FAIL" if dropped else "PASS"), dropped


MIN_CONTENT_WORDS = 3  # sentences with fewer alphabetic words are connective/polar ("Yes.", "In summary:")


def _content_words(s):
    return len(re.findall(r"[A-Za-zÀ-ỹ]{2,}", s))


def check_claims(answer_text, claims, *, require_segment_grounding=False):
    """claims: iterable of dicts {claim_text, answer_span_text, evidence_ids}. Returns report.

    Continuation changes (live DEV smoke findings, locked before evaluation):
      * connective/polar sentences with < MIN_CONTENT_WORDS words are exempt from exhaustiveness and
        reported in `exempt_sentences` (sentence coverage is never proof of complete decomposition)
      * evidence IDs outside the claim's own prose segment are not fatal: they are reported in
        `grounding_adjustments` and removed by the caller (prose attribution is authoritative)
    """
    violations = []
    spans = []
    languages = []
    adjustments = []
    for i, c in enumerate(claims, 1):
        span = c.get("answer_span_text")
        if not isinstance(span, str) or not span.strip():
            violations.append(dict(code="span_missing", claim=i))
            continue
        start = answer_text.find(span)
        if start < 0:
            violations.append(dict(code="span_not_in_answer", claim=i))
            continue
        spans.append((start, start + len(span)))
        status, dropped = fidelity(span, c.get("claim_text", ""))
        languages.append(status)
        if status == "FAIL":
            violations.append(dict(code="qualifier_dropped", claim=i, tokens=dropped))
        if require_segment_grounding:
            allowed = cc.segment_ids_for_span(answer_text, span)
            ids = list(c.get("evidence_ids", []))
            if allowed and not set(ids) <= allowed:
                adjustments.append(dict(code="claim_evidence_outside_segment", claim=i,
                                        removed=[x for x in ids if x not in allowed],
                                        kept=[x for x in ids if x in allowed]))
    uncovered, exempt = [], []
    for a, b in content_sentences(answer_text):
        if any(s < b and a < e for s, e in spans):
            continue
        sentence = answer_text[a:b].strip()
        (exempt if _content_words(sentence) < MIN_CONTENT_WORDS else uncovered).append(sentence[:80])
    for u in uncovered:
        violations.append(dict(code="uncovered_answer_sentence", text=u))
    status = "FAIL" if violations else ("UNSUPPORTED_LANGUAGE" if "UNSUPPORTED_LANGUAGE" in languages else "PASS")
    return dict(status=status, violations=violations, n_claims=len(spans),
                n_sentences=len(content_sentences(answer_text)), uncovered_sentences=len(uncovered),
                exempt_sentences=exempt, grounding_adjustments=adjustments)
