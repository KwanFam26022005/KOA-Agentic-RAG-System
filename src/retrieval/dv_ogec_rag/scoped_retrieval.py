"""Question-scoped retrieval over the frozen KOA evidence index."""
from __future__ import annotations

from collections import Counter
from contextvars import ContextVar
from dataclasses import dataclass
from math import log1p
import re
import unicodedata

from .contracts import AuthorityBinding, AuthorityBindingStatus
from .functional import _KOA_AUTHORITY_ALIASES
from .koa_medcpt import native_text
from .t16.authority_resolution import CANONICAL_SOURCES, EXTERNAL_AUTHORITY_MARKERS, YEAR_RE

VARIANTS = ("dense", "bm25_heading", "rrf_text", "rrf_heading")
VERSION = "koa.scoped-retrieval.v1"
ACTIVE_VARIANT = ContextVar("koa_scoped_retrieval_variant", default=None)


def words(text):
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold())


def _normalize_authority(text):
    phrase = " ".join(words(text))
    # Keep edition information until the caller checks it.
    phrase = re.sub(r"^(?:the |hướng dẫn của |khuyến cáo của |hướng dẫn |khuyến cáo )", "", phrase)
    phrase = re.sub(r"\b(?:19|20)\d{2}\b", "", phrase)
    phrase = " ".join(phrase.split()).strip()
    phrase = re.sub(r"\s+(?:clinical practice guidelines?|guidelines?|recommendations?|guidance|hướng dẫn)$", "", phrase)
    return phrase


_ALIASES = {
    source: {
        _normalize_authority(alias)
        for alias in (source, *_KOA_AUTHORITY_ALIASES[source], *spec["markers"])
    }
    for source, spec in CANONICAL_SOURCES.items()
}
# The frozen corpus contains exactly one Vietnamese national KOA guideline.
# The country adjective alone does not identify an authority.
_ALIASES["byt_cxuongkhop_2014"].update(
    {"ministry of health of vietnam", "ministry of health of viet nam", "bộ y tế việt nam"}
)
_VI_GUIDELINE = re.compile(r"^(?:the )?vietnamese (?:national )?guidelines?(?: (?:19|20)\d{2})?$")


def resolve_authority(phrase):
    # A spelled-out authority and a parenthetical acronym must bind to the same
    # registry entry. A parenthetical edition remains subject to the year check.
    parenthesis = re.fullmatch(r"(.+?)\s*\(([^()]+)\)\s*((?:19|20)\d{2})?\s*", phrase)
    if parenthesis and not YEAR_RE.fullmatch(parenthesis[2].strip()):
        expanded = resolve_authority(parenthesis[1].strip())
        acronym = resolve_authority(" ".join(filter(None, (parenthesis[2], parenthesis[3]))))
        if expanded.source_id and expanded.source_id == acronym.source_id:
            return AuthorityBinding(phrase, AuthorityBindingStatus.RESOLVED, expanded.source_id)
        status = (AuthorityBindingStatus.AMBIGUOUS if expanded.source_id and acronym.source_id
                  else AuthorityBindingStatus.UNRESOLVED)
        return AuthorityBinding(phrase, status)
    normalized = " ".join(words(phrase))
    years = set(YEAR_RE.findall(normalized))
    clean = _normalize_authority(phrase)
    matches = {source for source, variants in _ALIASES.items() if clean and clean in variants}
    if _VI_GUIDELINE.fullmatch(normalized):
        matches.add("byt_cxuongkhop_2014")
    if len(matches) == 1:
        source = matches.pop()
        if years <= CANONICAL_SOURCES[source]["years"]:
            return AuthorityBinding(phrase, AuthorityBindingStatus.RESOLVED, source)
    status = (AuthorityBindingStatus.AMBIGUOUS if len(matches) > 1
              or re.search(r"\b(?:and|và|versus|vs)\b", normalized)
              else AuthorityBindingStatus.UNRESOLVED)
    return AuthorityBinding(phrase, status)


_ATTRIBUTION = re.compile(
    r"\b(?:according\s+to|theo(?!\s+dõi\b))\s+(.+?)"
    r"(?=[,;:?]|\s+(?:what|which|how|when|does|do|should|can)\b|$)", re.I)
_SUBJECT = re.compile(
    r"\b(?:does|do)\s+(.{1,120}?)\s+(?:recommend|specify|list|say|advise|state|suggest)\b",
    re.I)

_NAMES = {
    " ".join(words(name))
    for source, spec in CANONICAL_SOURCES.items()
    for name in (source, *_KOA_AUTHORITY_ALIASES[source], *spec["markers"], *_ALIASES[source])
}
_NAMES.update(" ".join(words(name)) for name in EXTERNAL_AUTHORITY_MARKERS)
_NAMES.update({"vietnamese guideline", "vietnamese guidelines", "vietnamese national guideline"})
_NAME = re.compile(r"\b(?:" + "|".join(re.escape(name) for name in sorted(_NAMES, key=lambda n: (-len(n), n))) + r")\b")
_BEFORE_NAME = re.compile(r"\b(?:in|under|per|using|by|from|of|does|do|theo|của) (?:the )?$")
_AFTER_NAME = re.compile(r"^ (?:s )?(?:guidelines?|recommendations?|guidance|advises?|recommends?|suggests?|states?)\b")
_COMPARISON = re.compile(r"\b(?:compare|comparison|contrast|versus|vs|between|compared|so sánh|đối chiếu)\b")


def _infix_phrases(question):
    normalized = " ".join(words(question))
    mentions = list(_NAME.finditer(normalized))
    phrases = []
    for mention in mentions:
        before, after = normalized[:mention.start()], normalized[mention.end():]
        # Include an adjoining edition even when it is incompatible with the
        # registered source. Strip that edition only while detecting syntax.
        previous = re.search(r"\b((?:19|20)\d{2}) $", before)
        following = re.match(r"^ ((?:19|20)\d{2})\b", after)
        left = before[:previous.start()] if previous else before
        right = after[following.end():] if following else after
        if (_BEFORE_NAME.search(left) or _AFTER_NAME.match(right) or
                len(mentions) >= 2 and _COMPARISON.search(normalized)):
            phrase = ((previous[1] + " " if previous else "") + mention[0]
                      + (" " + following[1] if following else ""))
            # "Vietnamese guideline" embeds its own attribution cue.
            phrases.append(phrase)
    return phrases


@dataclass(frozen=True)
class PublicScope:
    allowed_sources: tuple[str, ...] | None
    status: str


def public_scope(question_text, allowed_sources=None, *, authority_phrase=None):
    """Resolve an explicit public request and intersect it with the task allowlist."""
    if not isinstance(question_text, str) or not question_text.strip():
        raise ValueError("empty question")
    task_scope = None if allowed_sources is None else frozenset(allowed_sources)
    if task_scope is not None and not task_scope <= CANONICAL_SOURCES.keys():
        raise ValueError("unknown task source ID")
    question = unicodedata.normalize("NFKC", question_text)
    phrases = [match.group(1).strip() for match in _ATTRIBUTION.finditer(question)]
    if not phrases:
        subject = _SUBJECT.search(question)
        if subject:
            raw = subject.group(1)
            normalized = " ".join(words(raw))
            if (resolve_authority(raw).status is AuthorityBindingStatus.RESOLVED
                    or re.search(r"\b(?:guidelines?|guidance)\b", normalized)
                    or re.fullmatch(r"(?:the )?[A-Z][A-Z0-9 /-]+", raw)):
                phrases.append(raw)
        phrases.extend(_infix_phrases(question))
        if not phrases:
            # A named but unsupported guideline near an explicit source cue
            # must not silently widen the corpus.
            unknown = re.search(
                r"\b(?:under|per|from|using|in)\s+(?:the\s+)?([^,;?]{1,70}?\b(?:guidelines?|guidance))(?=[\s,;?.]|$)",
                question, re.I)
            if unknown:
                phrases.append(unknown[1].strip())
    if authority_phrase is not None:
        if (not isinstance(authority_phrase, str) or not authority_phrase.strip()
                or " " + " ".join(words(authority_phrase)) + " " not in " " + " ".join(words(question)) + " "):
            raise ValueError("source phrase is not grounded in the public question")
        phrases.append(authority_phrase)
    bindings = [resolve_authority(phrase) for phrase in phrases]
    for binding in bindings:
        if binding.status is not AuthorityBindingStatus.RESOLVED:
            return PublicScope((), binding.status.value)
    bound = {binding.source_id for binding in bindings}
    if len(bound) > 1:
        return PublicScope((), "ambiguous")
    if bound:
        scope = bound if task_scope is None else bound & task_scope
        return PublicScope(tuple(sorted(scope)), "resolved" if scope else "disjoint")
    if task_scope is None:
        return PublicScope(None, "unrestricted")
    return PublicScope(tuple(sorted(task_scope)), "task_scope" if task_scope else "disjoint")


_STOPWORDS = frozenset(
    "a an the of for to and or in on with by is are be as at from that this which what "
    "when how should does do can it its into about there their people person guidance".split()
)


class BM25:
    def __init__(self, texts):
        self.counts = [Counter(words(text)) for text in texts]
        self.lengths = [sum(counts.values()) for counts in self.counts]
        n = len(self.counts)
        mean_length = sum(self.lengths) / n
        if mean_length == 0:
            raise ValueError("empty lexical corpus")
        df = Counter(term for counts in self.counts for term in counts)
        self.idf = {term: log1p((n - frequency + 0.5) / (frequency + 0.5)) for term, frequency in df.items()}
        self.length_factor = [1.2 * (0.25 + 0.75 * length / mean_length) for length in self.lengths]

    def score(self, position, query_terms):
        counts = self.counts[position]
        factor = self.length_factor[position]
        return sum(self.idf[term] * counts[term] * 2.2 / (counts[term] + factor)
                   for term in query_terms if term in counts)


class ScopedIndex:
    """All variants share this source boundary, tie rule and immutable evidence registry."""
    def __init__(self, index, units):
        self.index = index
        units = tuple(units)
        by_id = {unit["evidence_id"]: unit for unit in units}
        if len(by_id) != len(units) or set(by_id) != {r.evidence_unit_id for r in index.records}:
            raise ValueError("heading and dense index ID registries differ")
        plain, headed = [], []
        for record in index.records:
            unit = by_id[record.evidence_unit_id]
            if record.native_text != native_text(unit) or unit["source_id"] != record.source_id:
                raise ValueError("public evidence differs from index")
            path = unit.get("section_locator") or []
            if not path and unit.get("parent_id"):
                path = by_id[unit["parent_id"]].get("section_locator") or []
            plain.append(record.native_text)
            headed.append(" ".join((*path, record.native_text)))
        self.lexical = {"plain": BM25(plain), "heading": BM25(headed)}

    def ranked(self, variant, query, encoder, allowed):
        if variant not in VARIANTS:
            raise ValueError("unknown retrieval variant")
        candidates = self.index.eligible(allowed)
        if not candidates:
            return ()
        if variant != "bm25_heading":
            dense = self.index.ranked(encoder.encode([query], role="query"), allowed)
            if variant == "dense":
                return dense
        lexical = self.lexical["plain" if variant == "rrf_text" else "heading"]
        terms = [term for term in words(query) if term not in _STOPWORDS]
        sparse = [(self.index.records[i], lexical.score(i, terms)) for i in candidates]
        sparse.sort(key=lambda hit: (-hit[1], hit[0].retrieval_id))
        if variant == "bm25_heading":
            return [hit for hit in sparse if hit[1] > 0]
        scores = {record.retrieval_id: 1 / (60 + i) for i, (record, _) in enumerate(dense, 1)}
        for i, (record, score) in enumerate(sparse, 1):
            if score <= 0:
                break
            scores[record.retrieval_id] += 1 / (60 + i)
        fused = [(record, scores[record.retrieval_id]) for record, _ in dense]
        return sorted(fused, key=lambda hit: (-hit[1], hit[0].retrieval_id))
