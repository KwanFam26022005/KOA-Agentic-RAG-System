"""Identical structural checks for all arms, with optional semantic closure."""
from dataclasses import asdict, dataclass
from hashlib import sha256
import re

from .common import Failure, digest

CITATION = re.compile(r"\[([A-Za-z0-9_:#./-]+)\]")
ANCHOR = re.compile(
    r"^(?:this|that|it|these|those|they|such|however|otherwise|also|in contrast|instead|"
    r"điều này|điều đó|các biện pháp này|những biện pháp này|tuy nhiên|ngược lại|trường hợp đó)\b",
    re.I,
)
LIMITATIONS = {
    "en": {"partial": "This covers only the parts I could verify and present with the available evidence.",
           "conflict": "The cited sources differ within the scope described above.",
           "abstain": "I could not establish an answer from the available guideline evidence."},
    "vi": {"partial": "Đây là phần tôi có thể kiểm chứng và trình bày dựa trên các đoạn hướng dẫn hiện có.",
           "conflict": "Các nguồn được trích dẫn có khuyến cáo khác nhau trong phạm vi đã nêu.",
           "abstain": "Tôi chưa xác lập được câu trả lời từ các đoạn hướng dẫn hiện có."},
}


@dataclass(frozen=True)
class Unit:
    unit_id: str
    start: int
    end: int
    span: str
    obligation_ids: tuple[str, ...]
    proposition: str
    qualifiers: tuple[str, ...]
    source_ids: tuple[str, ...]
    citation_ids: tuple[str, ...]
    support_sets: tuple[tuple[str, ...], ...]
    dependency_proposals: tuple[dict, ...]
    potential_conditions: tuple[dict, ...]
    kind: str


@dataclass(frozen=True)
class Observation:
    unit_id: str
    support: str
    support_ids: tuple[str, ...] = ()
    citations: str = "uncertain"
    qualifiers: str = "uncertain"
    scope: str = "uncertain"
    covered: tuple[str, ...] = ()
    dependency_status: str = "uncertain"
    mandatory: tuple[str, ...] = ()
    counter: str = "uncertain"
    counter_ids: tuple[str, ...] = ()
    structure: str = "uncertain"


@dataclass(frozen=True)
class SharedInput:
    question: str
    language: str
    scope_ids: tuple[str, ...]
    obligation_ids: tuple[str, ...]
    evidence: tuple[dict, ...]
    draft: str
    units: tuple[Unit, ...]
    observations: tuple[Observation, ...]
    trace: dict

    def wire(self):
        return asdict(self)

    @property
    def fingerprint(self):
        return digest(self.wire())


def cited_ids(span):
    ids = tuple(dict.fromkeys(CITATION.findall(span)))
    remainder = CITATION.sub("", span)
    if "[" in remainder or "]" in remainder:
        raise Failure("INVALID_CITATION_SYNTAX")
    return ids


def coverage_check(shared):
    """Whole nonempty paragraphs are the only legal verification spans."""
    if shared.draft != "\n".join(unit.span for unit in shared.units):
        raise Failure("DRAFT_CONTENT_NOT_COMPLETELY_COVERED")
    position = 0
    for unit in shared.units:
        if (unit.start != position or unit.end != position + len(unit.span)
                or not unit.span.strip() or "\n" in unit.span or "\r" in unit.span):
            raise Failure("INVALID_DRAFT_SPAN")
        position = unit.end + 1


def dependency_closure(eligible, requirements, unresolved=()):
    """Greatest closed subset over mandatory AND constraints (including cycles)."""
    selected = set(eligible) - set(unresolved)
    while True:
        invalid = {item for item in selected if not requirements.get(item, set()) <= selected}
        if not invalid:
            return selected
        selected -= invalid


def _selection_inputs(shared):
    coverage_check(shared)
    evidence = {e["evidence_id"]: e for e in shared.evidence}
    units = {u.unit_id: u for u in shared.units}
    observed = {o.unit_id: o for o in shared.observations}
    if len(evidence) != len(shared.evidence) or len(units) != len(shared.units):
        raise Failure("DUPLICATE_SHARED_ID")
    if (len(observed) != len(shared.observations) or observed.keys() != units.keys()
            or any(e["source_id"] not in shared.scope_ids or not e["spans"] for e in evidence.values())):
        raise Failure("INCOMPLETE_OR_UNSCOPED_SHARED_INPUT")
    for e in evidence.values():
        spans = e["spans"]
        if (e["text"] != "\n".join(p["text"] for p in spans)
                or any(not p["selector"] or p["start"] != 0 or p["end"] != len(p["text"])
                       or sha256(p["text"].encode("utf-8")).hexdigest() != p["sha256"] for p in spans)):
            raise Failure("CITATION_SOURCE_SPAN_MISMATCH")

    eligible, structural, dependencies, unresolved = set(), {}, {}, set()
    preceding = None
    for unit in shared.units:
        uid = unit.unit_id
        ob = observed[uid]
        ids = cited_ids(unit.span)
        if ids != tuple(unit.citation_ids) or not set(ids) <= evidence.keys():
            raise Failure("DRAFT_CITATION_IDS_MISMATCH")
        if not (set(ob.support_ids) | set(ob.counter_ids)) <= evidence.keys():
            raise Failure("VERIFIER_EVIDENCE_IDS_MISMATCH")
        sources = {evidence[key]["source_id"] for key in ids}
        if sources != set(unit.source_ids) or not set(ob.covered) <= set(unit.obligation_ids):
            raise Failure("INVALID_VERIFICATION_UNIT_BINDING")

        # An explicitly presented disagreement must carry both positions in one
        # intact span. An unresolved conflict globally disqualifies that unit.
        counter_ok = ob.counter == "clear" or (
            ob.counter == "represented" and unit.kind == "comparison" and len(sources) > 1
            and sources == {evidence[eid]["source_id"] for eid in ob.counter_ids if eid in ids}
        )
        if (ids and ob.support == "supported" and ob.support_ids and set(ob.support_ids) <= set(ids)
                and ob.citations == "entails" and ob.qualifiers in {"intact", "contextual"}
                and ob.scope == "valid" and counter_ok and ob.structure in {"stable", "anchored"}):
            eligible.add(uid)
        structural[uid] = set()
        if ob.structure == "anchored" or ANCHOR.match(unit.span):
            structural[uid].add(preceding)
        dependencies[uid] = set(ob.mandatory)
        if (ob.dependency_status != "resolved" or uid in dependencies[uid]
                or dependencies[uid] - units.keys()
                or any(not set(units[target].source_ids) <= sources for target in dependencies[uid] & units.keys())):
            unresolved.add(uid)
        if ob.qualifiers == "contextual" and not dependencies[uid]:
            unresolved.add(uid)
        preceding = uid
    return units, observed, eligible, structural, dependencies, unresolved


def release(shared, policy):
    units, observations, eligible, structural, dependencies, unresolved = _selection_inputs(shared)
    requested = set(shared.obligation_ids)
    common = dependency_closure(eligible, structural)
    if policy == "dependency":
        requirements = {uid: structural[uid] | dependencies[uid] for uid in units}
        selected = dependency_closure(common, requirements, unresolved)
    elif policy in ("flat", "binary"):
        selected = set(common)
    else:
        raise Failure("UNKNOWN_RELEASE_POLICY")

    covered = set().union(*(set(observations[uid].covered) for uid in selected))
    comparison = any(observations[uid].counter == "represented" for uid in selected)
    if policy == "binary" and (selected != units.keys() or not requested or covered != requested):
        selected = set()
        covered = set()
        comparison = False
    if not selected:
        disposition, template = "ABSTAIN", "abstain"
    elif comparison:
        disposition, template = "CONFLICT", "conflict"
    elif requested and covered == requested:
        disposition, template = "FULL", None
    else:
        disposition, template = "PARTIAL", "partial"

    ids = [u.unit_id for u in shared.units if u.unit_id in selected]
    paragraphs = [shared.draft[units[uid].start:units[uid].end] for uid in ids]
    if any(text != units[uid].span for uid, text in zip(ids, paragraphs)):
        raise Failure("FINAL_SPAN_CHANGED")
    body = "\n".join(paragraphs)
    output = body + ("\n\n" if body and template else "") + (LIMITATIONS[shared.language][template] if template else "")
    used = set().union(*(set(units[uid].citation_ids) for uid in ids))
    citations = [e for e in shared.evidence if e["evidence_id"] in used]
    return {
        "policy": policy, "disposition": disposition, "text": output, "unit_ids": ids,
        "achieved_runtime_obligation_ids": sorted(covered),
        "eligible_unit_ids": sorted(common), "citation_ids": sorted(used),
        "citations": citations, "shared_sha256": shared.fingerprint,
    }


def technical(code):
    return {"disposition": "TECHNICAL_FAILURE", "failure": code, "text": "",
            "unit_ids": [], "citation_ids": [], "citations": []}


def from_wire(data):
    values = dict(data)
    values["units"] = tuple(Unit(**r) for r in values["units"])
    values["observations"] = tuple(Observation(**r) for r in values["observations"])
    return SharedInput(**values)
