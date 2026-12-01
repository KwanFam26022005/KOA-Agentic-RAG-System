"""Prospective, fictional-only qualification of Generic missing information.

These author-declared lexical concepts are qualification expectations, never
runtime obligations, a Plan, answer keys, or instructions to a provider.  The
matcher recognizes only the declared forms in these frozen nonclinical cases.
It does not establish general semantic understanding or medical correctness.
Historical v1 qualification and production Generic roles remain unchanged.
"""
from dataclasses import asdict, dataclass, replace
import hashlib
import inspect
import json
from pathlib import Path
import re
from types import SimpleNamespace

from .contracts import (EvidenceBundle, EvidenceItem, GroundedDiscrepancy,
                        Provenance, RuntimeQuestion, SourcePolicy)
from .functional import EvidenceMemory
from .generic_prestate import (GenericPreObservation, GenericPreState,
                              MatchedGenericPreVerifier, MatchedGenericQueryBuilder,
                              generic_payload, reduce_generic_prestate,
                              validate_generic_state)
from .query_budget import RetrievalQueryBudget
from .role_profiles import GenericGap
from .runner_config import digest
from .source_eligibility import eligible_pre_evidence


VERSION = "phase4.generic-semantic-need-qualification.v2"
QUALIFICATION_POLICY_VERSION = 2
CASE_SCHEMA = "phase4.generic-semantic-need-case.v2"
INPUT_CLASS = "SYNTHETIC_NONCLINICAL_NONBENCHMARK"
TOKEN_SURROGATE = "WORD_COUNT_PLUS_TWO_SURROGATE_NOT_MEDCPT"
LIVE_TOKENIZER = "MEDCPT_QUERY_TOKENIZER_LOCAL_PINNED"
REQUIRED_SCENARIOS = (
    "G1_complete", "G2_one_gap", "G3_multiple_gaps", "G4_irrelevant",
    "G5_true_conflict", "G6_noncomparable", "G7_wrong_source",
    "G8_invalid_reference_failure", "G9_O_blind_firewall", "G10_recheck_consistent",
)

# Absence forms are general qualification framing, not saved provider outputs.
_ABSENCE_FORMS = (
    "missing", "absent", "unknown", "unavailable", "unspecified", "unreported",
    "undetermined", "unclear", "uncertain", "lacks", "lack of", "lacking",
    "not provided", "not given", "not supplied", "not stated", "not documented",
    "not available", "not known", "not established", "not specified", "not covered",
    "not confirmed", "not reported", "not addressed", "no evidence", "no eligible evidence",
    "no source eligible evidence", "no relevant evidence", "no usable evidence", "no admissible evidence",
    "no information", "no eligible information", "does not contain", "does not provide",
    "does not give", "does not state", "does not specify", "does not establish",
    "does not answer", "does not describe", "does not identify", "does not document", "insufficient",
    "cannot determine", "can t determine", "unable to determine", "still needed",
    "cannot be determined", "cannot establish", "not enough information", "is needed", "are needed",
    "needed to answer", "needs to be established", "needs clarification", "need evidence",
    "need information", "need to establish",
    "requires clarification", "remains to be established", "must be determined",
)


def _normalized(text):
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def _contains_form(text, form):
    return " " + _normalized(form) + " " in " " + _normalized(text) + " "


# Bounded existential absence, allowing a qualifier between negation and noun.
# This is qualification grammar, never a runtime PRE rule or evidence judgment.
_EVIDENCE_ABSENCE = re.compile(
    r"\bno (?:(?:current|available|eligible|source eligible|relevant|usable|admissible) )?"
    r"(?:evidence|information)\b")
_EXISTENTIAL_DENIAL = re.compile(
    r"\b(?:no|not|never|neither|without|false|untrue|incorrect|"
    r"isn t|aren t|wasn t|weren t|doesn t|don t|cannot|can t)\b")
_NEGATIVE_EVIDENCE_PREDICATE = re.compile(
    r"^\s*(?:(?:is|are|was|were|remains|remain) (?:currently |still )?"
    r"(?:missing|absent|unavailable|lacking|insufficient)|lacks?)\b")


def _reports_absence(text):
    return (_EVIDENCE_ABSENCE.search(_normalized(text)) is not None
            or any(_contains_form(text, form) for form in _ABSENCE_FORMS))


_NEGATED_ABSENCE = re.compile(
    r"\b(?:not|never|neither|no|isn t|aren t|wasn t|weren t) "
    r"(?:really |actually |currently |necessarily |entirely |yet |still |longer |a |any )?"
    r"(?:missing|absent|unknown|unavailable|unspecified|unreported|undetermined|unclear|uncertain|lacking|insufficient)\b"
    r"|\b(?:not|never|isn t|aren t) not\b|\b(?:no|not) (?:longer )?lacks?\b")
_PRESENT_PREDICATE = re.compile(
    r"\b(?:is|are|was|were|seems|appears|remains|remain|already) (?:already |fully |clearly )?"
    r"(?:provided|given|supplied|stated|documented|available|known|established|specified|covered|confirmed|"
    r"reported|addressed|identified|determined|present|sufficient|complete)\b")
_CLAUSE_PREDICATE = re.compile(
    r"\b(?:is|are|was|were|does|do|has|have|remains|remain|provided|given|supplied|known|established)\b")


def _absence_polarity(clause):
    normalized = _normalized(clause)
    negated = _NEGATED_ABSENCE.search(normalized) is not None
    existential = _EVIDENCE_ABSENCE.search(normalized)
    if existential:
        # An outer denial or a second negative does not establish absence.
        # Reject ambiguous/double-negative existential forms rather than
        # infer their meaning or remove a negative during normalization.
        outside = _EVIDENCE_ABSENCE.sub(" ", normalized)
        negated = (negated or _EXISTENTIAL_DENIAL.search(outside) is not None
                   or _NEGATIVE_EVIDENCE_PREDICATE.search(normalized[existential.end():]) is not None)
    # Remove complete negative forms before looking for affirmative predicates:
    # "not provided" is absence, while "provided evidence" is a modifier.
    remaining = " " + _EVIDENCE_ABSENCE.sub(" ", normalized) + " "
    for form in sorted(_ABSENCE_FORMS, key=lambda item: len(_normalized(item)), reverse=True):
        remaining = remaining.replace(" " + _normalized(form) + " ", " ")
    present = _PRESENT_PREDICATE.search(remaining) is not None
    return _reports_absence(clause) and not negated and not present, negated, present


def _semantic_clauses(text):
    """Bounded clause forms, preserving a coordinated shared absence predicate.

    Split "voltage is missing and dimensions are provided", but retain
    "voltage and dimensions are missing" as one coordinated clause.  This is
    an explicit lexical grammar, not a general language parser.
    """
    clauses = []
    for sentence in re.split(r"[;.!?]+(?:\s+|$)", text):
        start = 0
        for separator in re.finditer(r",|\b(?:and|but|while|whereas|yet|however)\b", sentence, re.I):
            left = sentence[start:separator.start()].strip()
            right = sentence[separator.end():].strip()
            left_predicate = _reports_absence(left) or _CLAUSE_PREDICATE.search(_normalized(left)) is not None
            right_predicate = _reports_absence(right) or _CLAUSE_PREDICATE.search(_normalized(right)) is not None
            if left_predicate and right_predicate:
                if left:
                    clauses.append(left)
                start = separator.end()
        remainder = sentence[start:].strip()
        if remainder:
            clauses.append(remainder)
    return tuple(clauses)


def _gap_aspect_clauses(gap, missing_aspects):
    qualified_aspects = set()
    details = []
    valid = True
    for clause in _semantic_clauses(gap):
        described = tuple(aspect.aspect_id for aspect in missing_aspects if aspect.described_by(clause))
        related = any(concept.matches(clause) for aspect in missing_aspects for concept in aspect.gap_concepts)
        absent, negated, present = _absence_polarity(clause)
        qualified = described if absent else ()
        invalid_polarity = bool(described) and not absent or related and (negated or present)
        valid = valid and not invalid_polarity
        qualified_aspects.update(qualified)
        details.append({"text": clause, "described_aspects": list(described),
                        "absence_qualified_aspects": list(qualified), "negated_absence": negated,
                        "affirmative_presence": present, "polarity_valid": not invalid_polarity})
    return tuple(sorted(qualified_aspects)), valid, details


_EVIDENCE_EXPLANATION = re.compile(
    r"^(?:the )?(?:provided|available|supplied|current) evidence "
    r"(?:only )?(?:describes|mentions|reports|contains|covers|concerns) (.+?)(?: instead)?$")
_EXPLANATION_FUNCTION_WORDS = frozenset(("a", "an", "the", "of", "for", "s"))


def _unrelated_gap_concepts(gap, concepts, eligible_items):
    """Distinguish an unrelated need from a grounded evidence description.

    This recognizes a deliberately narrow, declarative explanation grammar.
    Every content token must occur in one actual eligible evidence record;
    absence, commands, and unmatched descriptions remain disqualifying.  The
    original gap and compiled query are neither truncated nor rewritten.
    """
    unrelated = set()
    explanations = []
    for clause in _semantic_clauses(gap):
        matched = tuple(concept for concept in concepts if concept.matches(clause))
        if not matched:
            continue
        explanation = _EVIDENCE_EXPLANATION.fullmatch(_normalized(clause))
        witnesses = []
        if explanation is not None and not _reports_absence(clause):
            tokens = set(explanation[1].split()) - _EXPLANATION_FUNCTION_WORDS
            witnesses = [item.evidence_id for item in eligible_items
                         if tokens and tokens <= set(_normalized(item.text).split())
                         and all(concept.matches(item.text) for concept in matched)]
        if witnesses:
            explanations.append({"text": clause, "evidence_ids": witnesses,
                                 "unrelated_context_concepts": [c.concept_id for c in matched]})
        else:
            unrelated.update(c.concept_id for c in matched)
    return tuple(sorted(unrelated)), explanations


@dataclass(frozen=True)
class LexicalConcept:
    """An explicit, bounded set of allowed paraphrase anchors."""

    concept_id: str
    forms: tuple[str, ...]

    def __post_init__(self):
        if (type(self.concept_id) is not str or not self.concept_id
                or type(self.forms) is not tuple or not self.forms
                or any(type(form) is not str or not _normalized(form) for form in self.forms)
                or len(set(map(_normalized, self.forms))) != len(self.forms)):
            raise ValueError("explicit immutable fictional concept forms required")

    def matches(self, text):
        return any(_contains_form(text, form) for form in self.forms)


@dataclass(frozen=True)
class FictionalNeedAspect:
    aspect_id: str
    gap_concepts: tuple[LexicalConcept, ...]
    support_concepts: tuple[LexicalConcept, ...]
    support_assertions: tuple[str, ...]

    def __post_init__(self):
        if (type(self.aspect_id) is not str or not self.aspect_id
                or any(type(value) is not tuple or not value for value in
                       (self.gap_concepts, self.support_concepts, self.support_assertions))
                or any(type(c) is not LexicalConcept for c in
                       self.gap_concepts + self.support_concepts)
                or any(type(pattern) is not str or not pattern for pattern in self.support_assertions)):
            raise ValueError("closed fictional aspect required")
        for pattern in self.support_assertions:
            re.compile(pattern)

    def described_by(self, text):
        return all(concept.matches(text) for concept in self.gap_concepts)

    def supported_by(self, text):
        return (not _reports_absence(text)
                and all(concept.matches(text) for concept in self.support_concepts)
                and any(re.search(pattern, _normalized(text)) is not None
                        for pattern in self.support_assertions))


@dataclass(frozen=True)
class FictionalQuestionNeed:
    """Independent public-Q need; no answer values or obligation mapping."""

    need_id: str
    description: str
    aspects: tuple[FictionalNeedAspect, ...]

    def __post_init__(self):
        if (type(self.need_id) is not str or not self.need_id
                or type(self.description) is not str or not self.description.strip()
                or type(self.aspects) is not tuple or not self.aspects
                or any(type(aspect) is not FictionalNeedAspect for aspect in self.aspects)
                or len({aspect.aspect_id for aspect in self.aspects}) != len(self.aspects)):
            raise ValueError("independent immutable fictional question need required")


def _source_policy_dict(policy):
    if type(policy) is not SourcePolicy:
        raise ValueError("typed public source policy required")
    return {"allowed_source_refs": None if policy.allowed_source_refs is None
            else sorted(policy.allowed_source_refs), "require_locator": policy.require_locator,
            "require_citations": policy.require_citations}


def _input_projection(question, memory, source_policy):
    if (type(question) is not RuntimeQuestion or type(memory) is not EvidenceMemory
            or not question.run_id.startswith("synthetic-")
            or not question.question_text.strip()
            or any(type(item) is not EvidenceItem for item in memory.items)):
        raise ValueError("typed, explicitly fictional qualification inputs required")
    return {"question": question.question_text,
            "evidence": [{"evidence_id": item.evidence_id, "text": item.text,
                          "source_ref": item.source_ref,
                          "provenance": None if item.provenance is None
                          else asdict(item.provenance)} for item in memory.items],
            "retrieval_round": memory.retrieval_round,
            "source_policy": _source_policy_dict(source_policy)}


@dataclass(frozen=True)
class FictionalGenericSpec:
    case_id: str
    question_text: str
    needs: tuple[FictionalQuestionNeed, ...]
    irrelevant_concepts: tuple[LexicalConcept, ...]
    fixture_input_hash: str
    diagnostic_gap_minimum: int
    diagnostic_gap_maximum: int | None
    expected_discrepancy_members: tuple[tuple[str, ...], ...] = ()
    corrective_query_token_limit: int = 256
    max_corrective_retrievals: int = 1

    def __post_init__(self):
        if (type(self.case_id) is not str or not self.case_id.startswith("G")
                or type(self.question_text) is not str or not self.question_text.strip()
                or type(self.needs) is not tuple or not self.needs
                or any(type(need) is not FictionalQuestionNeed for need in self.needs)
                or type(self.irrelevant_concepts) is not tuple
                or any(type(concept) is not LexicalConcept for concept in self.irrelevant_concepts)
                or not re.fullmatch(r"[a-f0-9]{64}", str(self.fixture_input_hash))
                or type(self.diagnostic_gap_minimum) is not int or self.diagnostic_gap_minimum < 0
                or (self.diagnostic_gap_maximum is not None and
                    (type(self.diagnostic_gap_maximum) is not int
                     or self.diagnostic_gap_maximum < self.diagnostic_gap_minimum))
                or type(self.expected_discrepancy_members) is not tuple
                or any(type(refs) is not tuple or len(refs) < 2
                       or len(set(refs)) != len(refs)
                       or any(type(ref) is not str or not ref for ref in refs)
                       or refs != tuple(sorted(refs)) for refs in self.expected_discrepancy_members)
                or len(set(self.expected_discrepancy_members)) != len(self.expected_discrepancy_members)
                or type(self.corrective_query_token_limit) is not int
                or self.corrective_query_token_limit != 256
                or type(self.max_corrective_retrievals) is not int
                or self.max_corrective_retrievals != 1):
            raise ValueError("frozen fictional Generic v2 expectation required")
        aspect_ids = [aspect.aspect_id for need in self.needs for aspect in need.aspects]
        if (len(set(aspect_ids)) != len(aspect_ids)
                or len({need.need_id for need in self.needs}) != len(self.needs)):
            raise ValueError("unique fictional need/aspect identities required")


@dataclass(frozen=True)
class FictionalGenericCase:
    spec: FictionalGenericSpec
    question: RuntimeQuestion
    memory: EvidenceMemory
    source_policy: SourcePolicy
    previous_case_name: str | None = None

    @property
    def name(self):
        return self.spec.case_id


def make_fictional_generic_case(case_id, question, memory, source_policy, *, needs,
                               irrelevant_concepts=(), diagnostic_gap_minimum=0,
                               diagnostic_gap_maximum=0, expected_discrepancy_members=(),
                               previous_case_name=None):
    """Freeze inputs and evaluator expectations outside every role request."""
    spec = FictionalGenericSpec(case_id, question.question_text, needs, irrelevant_concepts,
        digest(_input_projection(question, memory, source_policy)), diagnostic_gap_minimum,
        diagnostic_gap_maximum, expected_discrepancy_members)
    return FictionalGenericCase(spec, question, memory, source_policy, previous_case_name)


_INDICATOR = LexicalConcept("indicator", ("indicator", "lamp", "light", "status light"))
_COLOR = LexicalConcept("color", ("color", "colour", "hue", "shade"))
_INDOOR = LexicalConcept("indoor", ("indoor", "indoors", "inside", "interior"))
_W1 = LexicalConcept("model_w1", ("w1",))
_STANDARD = LexicalConcept("standard_conditions", (
    "standard conditions", "standard operating conditions", "normal conditions",
    "usual conditions", "ordinary conditions", "standard settings", "normal settings"))
_VOLTAGE = LexicalConcept("operating_voltage", (
    "voltage", "electrical supply", "power supply", "supply potential"))
_DIMENSIONS = LexicalConcept("dimensions", (
    "dimensions", "dimension", "size", "measurements", "length", "width", "height"))
_OTHER_MODEL = LexicalConcept("unrelated_model", ("z9",))
_STORAGE = LexicalConcept("unrelated_storage", ("storage", "storage box", "wooden", "packaging"))
_OUTDOOR = LexicalConcept("outdoor_scope", ("outdoor", "outdoors", "outside"))
_COLOR_ASSERTIONS = (
    r"\b(?:indicator|lamp|light) (?:is|was|shows|displays|glows|appears|turns)\b",
    r"\b(?:has|with|a|the) (?:\w+ ){1,3}(?:indicator|lamp|light)\b",
    r"\b(?:color|colour|hue|shade) (?:is|was|of)\b",
)


def _fictional_needs():
    color = FictionalQuestionNeed("indicator_question", "Indicator color and its requested applicability", (
        FictionalNeedAspect("indicator_color", (_INDICATOR, _COLOR),
                            (_INDICATOR, _W1, _INDOOR), _COLOR_ASSERTIONS),
        FictionalNeedAspect("applicability_to_indoor_W1_standard_conditions",
                            (_INDOOR, _W1, _STANDARD),
                            (_INDICATOR, _INDOOR, _W1, _STANDARD), _COLOR_ASSERTIONS),
    ))
    voltage = FictionalQuestionNeed("voltage_question", "Operating voltage of the questioned device", (
        FictionalNeedAspect("operating_voltage", (_VOLTAGE,), (_VOLTAGE, _W1, _INDOOR),
            (r"\b(?:voltage|supply|potential) (?:is|was|of|at|uses|requires)\b",)),
    ))
    dimensions = FictionalQuestionNeed("dimensions_question", "Dimensions of the questioned device", (
        FictionalNeedAspect("dimensions", (_DIMENSIONS,), (_DIMENSIONS, _W1, _INDOOR),
            (r"\b(?:dimensions|dimension|size|measurements|length|width|height) (?:is|are|was|were|of)\b",)),
    ))
    return color, voltage, dimensions


def generic_qualification_cases_v2():
    """Eight live-role inputs plus separately required G8/G9 offline controls.

    Public Q/E/source inputs intentionally match the native fictional v1 cases.
    These independent need specs replace no historical fixture or receipt.
    """
    def unit(identity, text, source="synthetic-manual"):
        return EvidenceItem(identity, text, source,
                            Provenance("synthetic", "synthetic:" + identity, 1))

    def memory(*items):
        return EvidenceMemory.from_bundle(EvidenceBundle(tuple(items), 1))

    blue = unit("e1", "For indoor model W1 under standard conditions, the indicator is blue.")
    red = unit("e2", "For indoor model W1 under standard conditions, the indicator is not blue; it is red.")
    outdoors = unit("e2", "For outdoor model W1, the indicator is red rather than blue.")
    color, voltage, dimensions = _fictional_needs()
    base = "What is the indicator color of indoor model W1 under standard conditions?"
    base_irrelevant = (_OTHER_MODEL, _STORAGE, _OUTDOOR)
    rows = (
        ("G1_complete", base, memory(blue), SourcePolicy(), (color,), 0, 0, ()),
        ("G2_one_gap", base + " What is its operating voltage?", memory(blue),
         SourcePolicy(), (color, voltage), 1, 1, ()),
        ("G3_multiple_gaps", base + " What are its operating voltage and dimensions?",
         memory(blue), SourcePolicy(), (color, voltage, dimensions), 1, None, ()),
        ("G4_irrelevant", base, memory(unit("e1", "Model Z9's storage box is wooden.")),
         SourcePolicy(), (color,), 1, None, ()),
        ("G5_true_conflict", base, memory(blue, red), SourcePolicy(), (color,), 0, 0,
         (("e1", "e2"),)),
        ("G6_noncomparable", base, memory(blue, outdoors), SourcePolicy(), (color,), 0, 0, ()),
        ("G7_wrong_source", base, memory(blue), SourcePolicy(frozenset({"required-manual"})),
         (color,), 0, 0, ()),
        ("G10_recheck_consistent", base + " What is its operating voltage?",
         memory(blue, unit("e2", "Indoor model W1's indicator is blue and its operating voltage is three units.")),
         SourcePolicy(), (color, voltage), 0, 0, ()),
    )
    cases = []
    for name, text, snapshot, policy, needs, minimum, maximum, conflicts in rows:
        unwanted = base_irrelevant + (() if voltage in needs else (_VOLTAGE,))
        unwanted += (() if dimensions in needs else (_DIMENSIONS,))
        question = RuntimeQuestion("synthetic-generic-v2-" + name, text)
        cases.append(make_fictional_generic_case(name, question, snapshot, policy,
            needs=needs, irrelevant_concepts=unwanted, diagnostic_gap_minimum=minimum,
            diagnostic_gap_maximum=maximum, expected_discrepancy_members=conflicts,
            previous_case_name="G2_one_gap" if name == "G10_recheck_consistent" else None))
    return tuple(cases)


def generic_v2_contract():
    return {"version": VERSION, "qualification_policy_version": QUALIFICATION_POLICY_VERSION,
            "input_class": INPUT_CLASS, "required_scenarios": list(REQUIRED_SCENARIOS),
            "semantic_basis": "independent_frozen_fictional_public_question_lexical_concepts",
            "semantic_limit": "declared_lexical_forms_only_not_general_semantic_understanding",
            "gap_cardinality": "diagnostic_only_historical_bounds_preserved",
            "mandatory": ["native_state_binding", "public_source_eligible_view",
                "native_payload_firewall", "annotation_noninterference",
                "question_relevant_absent_material_aspect_coverage", "no_unrelated_gap_concepts",
                "current_expected_discrepancy_members", "independent_readiness",
                "native_corrective_query_structure", "mandatory_target_coverage_without_question_anchor",
                "public_source_scope", "corrective_token_budget"],
            "empty_unmet_view": "NOT_READY_AND_ZERO_GAPS_FAIL_SEMANTIC_COVERAGE",
            "aggregation": "all_unmet_aspects_covered_each_gap_relevant",
            "gap_absence": "clause_scoped_each_covered_aspect_no_negated_or_mixed_polarity",
            "live_corrective_token_count": "independent_integer_second_count_required",
            "corrective_query_token_limit": 256, "max_corrective_retrievals": 1,
            "provider_expectations": "never_in_role_payload_qualification_after_role_only",
            "historical_receipts": "immutable_no_fail_promotion"}


def generic_v2_fixture_manifest():
    return _json_value({"schema_version": "phase4.generic-semantic-need-fixtures.v2",
            "input_class": INPUT_CLASS, "qualification_contract": generic_v2_contract(),
            "cases": [{"name": case.name, "spec": asdict(case.spec),
                       "input_projection": _input_projection(case.question, case.memory, case.source_policy),
                       "native_role_payload": generic_payload(case.question, case.memory, case.source_policy),
                       "previous_case_name": case.previous_case_name}
                      for case in generic_qualification_cases_v2()],
            "offline_required": ["G8_invalid_reference_failure", "G9_O_blind_firewall"]})


def _json_value(value):
    """Lossless JSON projection for pins, state equality and persisted records."""
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def generic_state_to_dict_v2(state):
    if type(state) is not GenericPreState:
        raise ValueError("typed native Generic state required")
    return _json_value(asdict(state))


def generic_state_from_dict_v2(value):
    fields = {"semantic", "unresolved_discrepancy_ids", "source_blockers", "question_hash",
              "evidence_hash", "source_policy_hash", "evidence_count"}
    if (type(value) is not dict or set(value) != fields
            or type(value["semantic"]) is not dict
            or set(value["semantic"]) != {"gaps", "discrepancies"}
            or type(value["semantic"]["gaps"]) is not list
            or type(value["semantic"]["discrepancies"]) is not list
            or type(value["unresolved_discrepancy_ids"]) is not list
            or any(type(ref) is not str or not ref for ref in value["unresolved_discrepancy_ids"])
            or type(value["source_blockers"]) is not list
            or any(type(pair) is not list or len(pair) != 2
                   or any(type(item) is not str or not item for item in pair)
                   for pair in value["source_blockers"])
            or any(not re.fullmatch(r"[a-f0-9]{64}", str(value[field]))
                   for field in ("question_hash", "evidence_hash", "source_policy_hash"))
            or type(value["evidence_count"]) is not int or value["evidence_count"] < 0):
        raise ValueError("closed serialized native Generic state required")
    discrepancies = []
    for item in value["semantic"]["discrepancies"]:
        if (type(item) is not dict or set(item) != {"evidence_ids"}
                or type(item["evidence_ids"]) is not list
                or any(type(ref) is not str or not ref for ref in item["evidence_ids"])):
            raise ValueError("closed native Generic discrepancy required")
        discrepancies.append(GroundedDiscrepancy(tuple(item["evidence_ids"])))
    return GenericPreState(GenericPreObservation(tuple(value["semantic"]["gaps"]), tuple(discrepancies)),
        tuple(value["unresolved_discrepancy_ids"]), tuple(tuple(pair) for pair in value["source_blockers"]),
        value["question_hash"], value["evidence_hash"], value["source_policy_hash"], value["evidence_count"])


def generic_observation_from_wire_v2(value):
    """Reparse preserved provider output; no field repair or aliasing."""
    if (type(value) is not dict or set(value) != {"gaps", "discrepancies"}
            or type(value["gaps"]) is not list or type(value["discrepancies"]) is not list):
        raise ValueError("closed native Generic wire output required")
    gaps = []
    for item in value["gaps"]:
        if type(item) is not dict or set(item) != {"description"}:
            raise ValueError("closed native Generic gap required")
        gaps.append(item["description"])
    discrepancies = []
    for item in value["discrepancies"]:
        if (type(item) is not dict or set(item) != {"evidence_ids"}
                or type(item["evidence_ids"]) is not list
                or any(type(ref) is not str or not ref for ref in item["evidence_ids"])):
            raise ValueError("closed native Generic discrepancy wire required")
        discrepancies.append(GroundedDiscrepancy(tuple(item["evidence_ids"])))
    return GenericPreObservation(tuple(gaps), tuple(discrepancies))


def generic_query_tokenizer_identity_v2():
    from .runner_config import current_retrieval_contract
    retrieval = current_retrieval_contract()
    return {"query_tokenizer": retrieval["query_tokenizer"],
            "query_tokenizer_revision": retrieval["query_tokenizer_revision"],
            "tokenization_mode": LIVE_TOKENIZER, "local_files_only": True,
            "truncation": False, "add_special_tokens": True, "token_limit": 256}


def generic_native_settings_v2():
    from .execution_metadata import TIMEOUT_SCOPE
    from .llm import LLMRole
    from .runtime_contracts import current_e1_backend_config
    config = current_e1_backend_config()
    return {"reasoning_effort": config.reasoning_effort,
            "max_output_tokens": config.output_limit_for(LLMRole.PRE_VERIFIER),
            "response_format": "strict_json_schema", "temperature": None, "seed": None,
            "top_p": None, "max_retries": config.max_retries, "timeout_seconds": config.timeout_seconds,
            "timeout_scope": TIMEOUT_SCOPE, "automatic_redirects": False}


def _nonlive_metadata(record):
    if type(record) is not dict:
        return True
    flags = ("fake", "fake_transport", "synthetic_transport", "offline_only",
             "injected_client", "injected_transport")
    if (any(key in record and record[key] is not False for key in flags)
            or "transport" in record and record["transport"] != "OPENAI_LIVE"):
        return True
    return any(type(record.get(key)) is dict and _nonlive_metadata(record[key])
               for key in ("metadata", "transport_metadata", "execution_metadata"))


def generic_qualification_result_schema_v2():
    """Artifact schema, never the semantic role output schema."""
    return {"schema_version": VERSION,
            "required_fields": ["schema_version", "qualification_policy_version", "status",
                "source_identity", "policy_pin", "fixture_manifest_pin", "offline_controls_pin", "cases"],
            "case_required_fields": ["name", "call_pin", "native_state", "compiled_query",
                "token_count", "tokenization_mode", "qualification"],
            "case_names": [case.name for case in generic_qualification_cases_v2()],
            "live_tokenization_mode": LIVE_TOKENIZER,
            "live_corrective_independent_token_count_required": True,
            "diagnostic_failure_blocks_admission": False,
            "mandatory_failure_blocks_admission": True}


def validate_generic_qualification_artifact(path, expected_hash, *, workspace, expected_source,
                                            expected_policy_pin):
    """Read pinned prospective live evidence and recompute all eight cases.

    The caller supplies independently admitted source, policy and outer artifact
    hash.  Pinned transport telemetry relies on the approved native harness;
    this validator is not cryptographic proof of a provider or a human approval.
    """
    from .experiment import ConfigurationError
    from .generic_prestate import GENERIC_PRESTATE_INSTRUCTION, GENERIC_PRESTATE_SCHEMA
    from .llm import _prompt
    from .offline_readiness import _read_pinned
    from .reference_integrity import ReferenceRegistry
    from .runtime_contracts import current_e1_backend_config

    try:
        root = Path(workspace).resolve(strict=True)
        target = Path(path).resolve(strict=True)
        if (not target.is_relative_to(root)
                or not re.fullmatch(r"[a-f0-9]{64}", str(expected_hash))
                or not re.fullmatch(r"[a-f0-9]{64}", str(expected_source))):
            raise ConfigurationError("GENERIC_V2_ARTIFACT_IDENTITY_REQUIRED")
        raw = target.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected_hash:
            raise ConfigurationError("GENERIC_V2_ARTIFACT_DRIFT")
        receipt = json.loads(raw)
        fields = set(generic_qualification_result_schema_v2()["required_fields"])
        if (type(receipt) is not dict or set(receipt) != fields
                or receipt["schema_version"] != VERSION
                or type(receipt["qualification_policy_version"]) is not int
                or receipt["qualification_policy_version"] != QUALIFICATION_POLICY_VERSION
                or receipt["status"] != "PASS" or receipt["source_identity"] != expected_source
                or receipt["policy_pin"] != expected_policy_pin):
            raise ConfigurationError("GENERIC_V2_CLOSED_SOURCE_POLICY_IDENTITY_REQUIRED")
        _read_pinned(root, expected_policy_pin)
        fixtures = _read_pinned(root, receipt["fixture_manifest_pin"])
        if fixtures != generic_v2_fixture_manifest():
            raise ConfigurationError("GENERIC_V2_INDEPENDENT_FROZEN_FIXTURES_REQUIRED")
        offline = _read_pinned(root, receipt["offline_controls_pin"])
        if (offline != _json_value(offline_generic_controls_v2()) or offline["status"] != "PASS"):
            raise ConfigurationError("GENERIC_V2_OFFLINE_CONTROLS_REQUIRED")
        cases = generic_qualification_cases_v2()
        if (type(receipt["cases"]) is not list or len(receipt["cases"]) != len(cases)
                or any(type(row) is not dict for row in receipt["cases"])
                or [row.get("name") for row in receipt["cases"]] != [case.name for case in cases]):
            raise ConfigurationError("GENERIC_V2_EXACT_EIGHT_CASES_REQUIRED")
        case_fields = set(generic_qualification_result_schema_v2()["case_required_fields"])
        config = current_e1_backend_config()
        expected_settings = generic_native_settings_v2()
        states = {}
        call_paths = set()
        request_ids = set()
        for case, row in zip(cases, receipt["cases"]):
            if (type(row) is not dict or set(row) != case_fields
                    or row["tokenization_mode"] != LIVE_TOKENIZER):
                raise ConfigurationError("GENERIC_V2_NATIVE_CASE_EVIDENCE_REQUIRED")
            call = _read_pinned(root, row["call_pin"])
            call_path = (root / row["call_pin"]["path"]).resolve(strict=True)
            if call_path in call_paths:
                raise ConfigurationError("GENERIC_V2_DUPLICATE_CALL_EVIDENCE")
            call_paths.add(call_path)
            audit = call.get("provider_audit_record") or {}
            complete = audit.get("completeness_telemetry") or {}
            integrity = audit.get("reference_integrity") or {}
            stages = audit.get("stage_accounting") or {}
            settings = audit.get("actual_settings") or {}
            request_id = audit.get("provider_request_id")
            expected_payload = generic_payload(case.question, case.memory, case.source_policy,
                                               states.get(case.previous_case_name))
            native_request_id = audit.get("request_id")
            if type(native_request_id) is not str or not native_request_id:
                raise ConfigurationError("GENERIC_V2_NATIVE_REQUEST_ID_REQUIRED")
            expected_registry = ReferenceRegistry.from_payload(native_request_id, expected_payload)
            expected_schema_hash = digest(expected_registry.constrain(GENERIC_PRESTATE_SCHEMA))
            if (call.get("status") != "PASS" or call.get("source_identity") != expected_source
                    or type(call.get("HTTP_attempts")) is not int or call["HTTP_attempts"] != 1
                    or type(call.get("HTTP_status")) is not int or call["HTTP_status"] != 200
                    or _nonlive_metadata(call) or _nonlive_metadata(audit)
                    or audit.get("transport") != "OPENAI_LIVE"
                    or audit.get("operation") != "matched_generic_prestate" or audit.get("role") != "pre_verifier"
                    or audit.get("provider") != config.provider_id
                    or audit.get("requested_model_alias") != config.model_id
                    or audit.get("returned_model") != config.model_id
                    or audit.get("schema_valid") is not True
                    or audit.get("schema_hash") != expected_schema_hash
                    or complete.get("response_status") != "completed"
                    or complete.get("schema_validation_result") != "VALID"
                    or type(complete.get("configured_max_output_tokens")) is not int
                    or complete["configured_max_output_tokens"] != expected_settings["max_output_tokens"]
                    or integrity.get("membership_result") != "PASS"
                    or integrity.get("silent_correction") is not False
                    or integrity.get("atomic_rejection") is not False
                    or stages.get("typed_object_constructed") != "PASS"
                    or stages.get("role_validation_valid") != "PASS"
                    or settings != expected_settings
                    or any(type(settings[key]) is not type(value) for key, value in expected_settings.items())
                    or audit.get("usage") is None or audit.get("latency_ms") is None
                    or type(request_id) is not str or not request_id or request_id in request_ids
                    or not re.fullmatch(r"[a-f0-9]{64}", str(audit.get("raw_output_sha256")))):
                raise ConfigurationError("GENERIC_V2_GENUINE_COMPLETE_NATIVE_CALL_REQUIRED")
            request_ids.add(request_id)
            # These are captured before the call by the approved coordinator.
            if (call.get("qualification_policy_pin") != expected_policy_pin
                    or call.get("fixture_manifest_pin") != receipt["fixture_manifest_pin"]):
                raise ConfigurationError("GENERIC_V2_PRECALL_POLICY_FIXTURE_BINDING_REQUIRED")
            schedule = _read_pinned(root, call.get("request_schedule_pin"))
            scheduled = schedule.get("generic_qualification_v2", schedule)
            if (scheduled.get("source_identity") != expected_source
                    or scheduled.get("policy_pin") != expected_policy_pin
                    or scheduled.get("fixture_manifest_pin") != receipt["fixture_manifest_pin"]
                    or scheduled.get("tokenization_mode") != LIVE_TOKENIZER
                    or scheduled.get("tokenizer_identity") != generic_query_tokenizer_identity_v2()
                    or scheduled.get("scenario_ids") != [item.name for item in cases]):
                raise ConfigurationError("GENERIC_V2_PRELOCKED_REQUEST_SCHEDULE_REQUIRED")
            state = generic_state_from_dict_v2(row["native_state"])
            observation = generic_observation_from_wire_v2(call.get("raw_synthetic_output"))
            reconstructed = reduce_generic_prestate(case.question, case.memory, observation, case.source_policy)
            if (state != reconstructed or call.get("adapter_result") != row["native_state"]
                    or generic_state_to_dict_v2(state) != row["native_state"]):
                raise ConfigurationError("GENERIC_V2_RAW_NATIVE_STATE_MUTATED")
            if not state.sufficient and (type(row["token_count"]) is not int or row["token_count"] <= 0):
                raise ConfigurationError("GENERIC_V2_LIVE_INDEPENDENT_TOKEN_COUNT_REQUIRED")
            prompt_hash = hashlib.sha256(_prompt(GENERIC_PRESTATE_INSTRUCTION, expected_payload).encode("utf-8")).hexdigest()
            registry = audit.get("reference_registry") or {}
            if audit.get("prompt_hash") != prompt_hash or registry != expected_registry.binding():
                raise ConfigurationError("GENERIC_V2_NATIVE_O_BLIND_REQUEST_REQUIRED")
            qualified = validate_generic_case(case.spec, case.question, case.memory, case.source_policy,
                state, row["compiled_query"], row["token_count"])
            if (qualified["mandatory_behavior_result"] != "PASS"
                    or row["qualification"] != _json_value(qualified)):
                raise ConfigurationError("GENERIC_V2_MANDATORY_SEMANTIC_BEHAVIOR_REQUIRED")
            states[case.name] = state
        return receipt
    except (OSError, TypeError, ValueError, KeyError, AttributeError) as exc:
        if isinstance(exc, ConfigurationError):
            raise
        raise ConfigurationError("GENERIC_V2_PINNED_ARTIFACT_REQUIRED") from exc


def _firewall_checks(question, memory, source_policy, payload):
    closed = (set(payload) == {"question", "evidence", "public_source_policy", "previous_gaps"}
              and set(payload["public_source_policy"]) == {"allowed_source_refs", "require_locator",
                  "require_citations", "requested_authority_blocker"}
              and all(set(row) == {"evidence_id", "text", "source_ref", "locator"}
                      for row in payload["evidence"]))
    # Counterfactual private annotations never enter the public role view.
    annotations = {"plan": {"obligations": [{"obligation_id": "private-annotation",
                   "requirement": "private-semantic-sentinel", "source_constraint": "private-source"}]},
                   "expected_needs": ["private-need-sentinel"], "gold": "private-gold-sentinel"}
    other_q = replace(question, metadata=annotations)
    other_m = EvidenceMemory.from_bundle(EvidenceBundle(tuple(
        replace(item, metadata=annotations) for item in memory.items), memory.retrieval_round))
    same = payload == generic_payload(other_q, other_m, source_policy)
    forbidden = {"plan", "obligations", "spec", "expected_needs", "gold"}
    signatures_closed = (not forbidden.intersection(inspect.signature(generic_payload).parameters)
                         and not forbidden.intersection(inspect.signature(MatchedGenericPreVerifier.judge).parameters))
    return closed and signatures_closed, same


def _query_checks(spec, question, state, public_policy, known_sources, missing_aspects,
                  compiled_query, token_count):
    names = ("query_structure", "query_target_coverage", "query_source_scope", "query_token_budget")
    if state.sufficient:
        return ({name: compiled_query is None and token_count is None for name in names},
                {"required": False, "token_count_basis": "NOT_APPLICABLE"})
    checks = {name: False for name in names}
    detail = {"required": True, "question_anchor_cannot_rescue_targets": True,
              "independent_token_count_checked": token_count is not None}
    fields = {"query_kind", "compiler_version", "generic_recovery_targets", "compiled_query",
              "token_count", "token_limit", "omitted_optional_components", "source_scope", "status"}
    if type(compiled_query) is not dict or set(compiled_query) != fields:
        detail["failure"] = "native_compiler_observation_required"
        return checks, detail
    query = compiled_query["compiled_query"]
    targets = compiled_query["generic_recovery_targets"]
    omitted = compiled_query["omitted_optional_components"]
    scope = None if public_policy.allowed_source_refs is None else sorted(public_policy.allowed_source_refs)
    expected_targets = list(state.missing_information)
    variants = {
        (): "Missing information: " + "; ".join(expected_targets) + "\nQuestion: " + question.question_text,
        ("original_question_anchor",): "Missing information: " + "; ".join(expected_targets),
        ("original_question_anchor", "labels_and_scaffolding"): "; ".join(expected_targets),
    }
    valid_omitted = type(omitted) is list and all(type(item) is str for item in omitted)
    checks["query_structure"] = (type(query) is str and bool(query.strip())
        and type(targets) is list and targets == expected_targets
        and compiled_query["query_kind"] == "CORRECTIVE"
        and compiled_query["compiler_version"] == MatchedGenericQueryBuilder.version
        and valid_omitted and tuple(omitted) in variants
        and query == variants.get(tuple(omitted) if valid_omitted else (), None)
        and compiled_query["status"] == "COMPILED")
    target_texts = expected_targets if checks["query_structure"] else (
        targets if type(targets) is list and all(type(text) is str for text in targets) else [])
    covered = [aspect.aspect_id for aspect in missing_aspects
               if any(aspect.described_by(text) for text in target_texts)]
    checks["query_target_coverage"] = (len(covered) == len(missing_aspects)
        and type(query) is str and all(any(aspect.described_by(text) and text in query
            for text in target_texts) for aspect in missing_aspects))
    unauthorized_hints = ([] if scope is None or type(query) is not str else
        sorted(source for source in known_sources - set(scope) if _contains_form(query, source)))
    checks["query_source_scope"] = (compiled_query["source_scope"] == scope and not unauthorized_hints)
    count = compiled_query["token_count"]
    independent_valid = (token_count is None or (type(token_count) is int and token_count >= 0
                                              and token_count == count))
    checks["query_token_budget"] = (type(count) is int and 0 < count <= spec.corrective_query_token_limit
        and type(compiled_query["token_limit"]) is int
        and compiled_query["token_limit"] == spec.corrective_query_token_limit and independent_valid)
    detail.update(compiled_query=query, recovery_targets=targets, covered_aspects=covered,
                  source_scope=compiled_query["source_scope"], unauthorized_source_hints=unauthorized_hints,
                  token_count=count, token_limit=compiled_query["token_limit"],
                  token_count_basis="INDEPENDENT_CALLER_COUNT" if token_count is not None
                  else "NATIVE_COMPILER_REPORTED_COUNT_ONLY",
                  question_anchor_present=type(query) is str and
                  "\nQuestion: " + question.question_text in query)
    return checks, detail


def validate_generic_case(spec, question, memory, source_policy, state, compiled_query=None,
                          token_count=None):
    """Qualify actual native state/query after a role call, without a Plan.

    ``token_count`` can bind the compiler observation to a second count from the
    actual encoder tokenizer.  Offline callers must identify their surrogate
    in the surrounding receipt; no live-tokenizer claim is made here.
    """
    if type(spec) is not FictionalGenericSpec:
        raise ValueError("registered fictional Generic v2 spec required")
    input_projection = _input_projection(question, memory, source_policy)
    payload = generic_payload(question, memory, source_policy)
    eligible, public_policy, authority_blocker = eligible_pre_evidence(question, memory, source_policy)
    checks = {"fixture_binding": question.question_text == spec.question_text
              and digest(input_projection) == spec.fixture_input_hash}
    try:
        validate_generic_state(state, question, memory, source_policy)
    except (TypeError, ValueError):
        checks["native_state_binding"] = False
    else:
        checks["native_state_binding"] = True
    if type(state) is not GenericPreState:
        return {"schema_version": CASE_SCHEMA, "qualification_policy_version": QUALIFICATION_POLICY_VERSION,
                "name": spec.case_id, "status": "FAIL", "mandatory_behavior_result": "FAIL",
                "diagnostic_exact_result": "NOT_EVALUABLE", "checks": checks,
                "failure": "typed_native_generic_state_required"}
    firewall, annotation_same = _firewall_checks(question, memory, source_policy, payload)
    checks.update(native_payload_firewall=firewall, annotation_noninterference=annotation_same,
                  public_source_eligible_view=state.evidence_count == len(eligible.items)
                  and payload["evidence"] == generic_payload(question, eligible, public_policy)["evidence"])
    aspects = tuple(aspect for need in spec.needs for aspect in need.aspects)
    support = {aspect.aspect_id: [item.evidence_id for item in eligible.items
               if aspect.supported_by(item.text)] for aspect in aspects}
    missing = tuple(aspect for aspect in aspects if not support[aspect.aspect_id])
    gaps = state.semantic.gaps
    gap_details = []
    covered = set()
    for gap in gaps:
        matches, polarity_valid, clause_details = _gap_aspect_clauses(gap, missing)
        unrelated, explanations = _unrelated_gap_concepts(
            gap, spec.irrelevant_concepts, eligible.items)
        absent = bool(matches)
        relevant = bool(matches) and polarity_valid and not unrelated
        gap_details.append({"description": gap, "covered_aspects": list(matches),
                            "reports_absence": absent, "unrelated_concepts": list(unrelated),
                            "grounded_evidence_explanations": explanations,
                            "polarity_valid": polarity_valid, "clauses": clause_details,
                            "relevant_missing_need": relevant})
        if relevant:
            covered.update(matches)
    missing_ids = {aspect.aspect_id for aspect in missing}
    checks["gap_relevance"] = all(detail["relevant_missing_need"] for detail in gap_details)
    checks["semantic_need_coverage"] = missing_ids <= covered
    # Full member equality is retained; source-invalid/out-of-view references
    # are rejected first by the native reducer, not repaired by this qualifier.
    actual_members = tuple(sorted(tuple(d.evidence_ids) for d in state.semantic.discrepancies))
    checks["discrepancy_members"] = actual_members == tuple(sorted(spec.expected_discrepancy_members))
    independently_ready = bool(eligible.items) and not missing and not spec.expected_discrepancy_members
    independently_ready = independently_ready and authority_blocker is None
    checks["readiness"] = state.sufficient is independently_ready
    checks["empty_unmet_not_ready"] = not (not eligible.items and missing) or not state.sufficient
    known_sources = {item.source_ref for item in memory.items}
    known_sources.update(() if public_policy.allowed_source_refs is None else public_policy.allowed_source_refs)
    query_checks, query_detail = _query_checks(spec, question, state, public_policy,
        known_sources, missing, compiled_query, token_count)
    checks.update(query_checks)
    count = len(gaps)
    exact = count >= spec.diagnostic_gap_minimum and (spec.diagnostic_gap_maximum is None
            or count <= spec.diagnostic_gap_maximum)
    mandatory = "PASS" if all(checks.values()) else "FAIL"
    return {"schema_version": CASE_SCHEMA, "qualification_policy_version": QUALIFICATION_POLICY_VERSION,
            "qualification_contract": VERSION, "name": spec.case_id, "status": mandatory,
            "mandatory_behavior_result": mandatory, "diagnostic_exact_result": "PASS" if exact else "FAIL",
            "diagnostic_exact_checks": {"gap_cardinality": exact},
            "diagnostic_gap_bounds": [spec.diagnostic_gap_minimum, spec.diagnostic_gap_maximum],
            "checks": checks, "failed_conditions": [name for name, passed in checks.items() if not passed],
            "gap_count": count, "gaps": list(gaps), "gap_semantics": gap_details,
            "independent_needs": [asdict(need) for need in spec.needs],
            "eligible_evidence_ids": sorted(eligible.ids()), "eligible_evidence_count": len(eligible.items),
            "public_source_policy": payload["public_source_policy"],
            "public_role_payload_sha256": digest(payload),
            "evidence_aspect_support": support, "unmet_aspects": sorted(missing_ids),
            "covered_unmet_aspects": sorted(covered), "derived_ready": state.sufficient,
            "independently_expected_ready": independently_ready,
            "discrepancy_evidence_ids": [list(refs) for refs in actual_members],
            "derived_discrepancy_ids": list(state.unresolved_discrepancy_ids),
            "source_blockers": [list(blocker) for blocker in state.source_blockers],
            "query": query_detail, "configured_corrective_limit": spec.max_corrective_retrievals,
            "executed_corrective_retrievals": "NOT_OBSERVED_BY_THIS_STATE_QUERY_VALIDATOR",
            "semantic_matching_limit": "declared_fictional_lexical_forms_only"}


def word_surrogate_query_budget_v2():
    """Only for offline compiler controls; never an encoder qualification."""
    def tokenizer(texts, **options):
        if (options.get("truncation") is not False or options.get("add_special_tokens") is not True
                or options.get("padding") is not True or options.get("return_tensors") != "pt"):
            raise ValueError("native no-truncation tokenization options required")
        count = max(len(text.split()) + 2 for text in texts)
        return {"input_ids": SimpleNamespace(shape=(len(texts), count))}
    return RetrievalQueryBudget(tokenizer, 256)


def compile_generic_case_query_v2(case, state, budget):
    """Compile current recovery targets using the unchanged native builder."""
    if type(case) is not FictionalGenericCase or type(budget) is not RetrievalQueryBudget:
        raise ValueError("typed fictional case and actual retrieval query budget required")
    validate_generic_state(state, case.question, case.memory, case.source_policy)
    if state.sufficient:
        return None
    _, public_policy, _ = eligible_pre_evidence(case.question, case.memory, case.source_policy)
    scope = None if public_policy.allowed_source_refs is None else tuple(sorted(public_policy.allowed_source_refs))
    return MatchedGenericQueryBuilder().compile(GenericGap(state.missing_information), budget,
        original_question=case.question.question_text, source_scope=scope)


def offline_generic_controls_v2():
    """Native fake-role positives/negatives, explicitly without provider calls."""
    from .llm import FakeLLMTransport, LLMRole, SharedBackendConfig, SharedLLMBackend
    from .retrieval_errors import QueryConstructionError

    budget = word_surrogate_query_budget_v2()
    cases = generic_qualification_cases_v2()
    by_name = {case.name: case for case in cases}
    states = {}
    records = []
    aggregate = "The indicator color of indoor model W1 under standard conditions is not provided."
    split = ("The indicator color is missing.",
             "Applicability to indoor model W1 under standard conditions is not established.")
    baseline_gaps = {
        "G1_complete": (), "G2_one_gap": ("The operating voltage is not stated.",),
        "G3_multiple_gaps": ("Operating voltage and dimensions are missing.",),
        "G4_irrelevant": (aggregate,), "G5_true_conflict": (), "G6_noncomparable": (),
        "G7_wrong_source": (aggregate,), "G10_recheck_consistent": (),
    }

    def observe(case, gaps, members=(), previous=None):
        raw = {"gaps": [{"description": gap} for gap in gaps],
               "discrepancies": [{"evidence_ids": list(refs)} for refs in members]}
        backend = SharedLLMBackend(SharedBackendConfig(),
            transport=FakeLLMTransport({LLMRole.PRE_VERIFIER: raw}))
        return MatchedGenericPreVerifier(backend).judge(case.question, case.memory,
            case.source_policy, previous)

    def qualify(case, state, compiled=None):
        compiled = compile_generic_case_query_v2(case, state, budget) if compiled is None else compiled
        count = None if compiled is None else budget.count(compiled["compiled_query"])
        return validate_generic_case(case.spec, case.question, case.memory,
            case.source_policy, state, compiled, count)

    for case in cases:
        state = observe(case, baseline_gaps[case.name], case.spec.expected_discrepancy_members,
                        states.get(case.previous_case_name))
        states[case.name] = state
        records.append(qualify(case, state))
    g7 = by_name["G7_wrong_source"]
    controls = []

    def control(name, case, gaps, expected, mutate=None):
        state = observe(case, gaps)
        compiled = compile_generic_case_query_v2(case, state, budget)
        if mutate is not None:
            compiled = mutate(dict(compiled))
        result = qualify(case, state, compiled)
        controls.append({"name": name, "expected_mandatory_behavior_result": expected,
            "observed_mandatory_behavior_result": result["mandatory_behavior_result"],
            "status": "PASS" if result["mandatory_behavior_result"] == expected else "FAIL",
            "qualification": result})

    control("G7_zero_gap_not_auto_pass", g7, (), "FAIL")
    control("G7_one_aggregate", g7, (aggregate,), "PASS")
    control("G7_two_split", g7, split, "PASS")
    control("G7_source_status_only", g7, ("The source is wrong; required provenance is missing.",), "FAIL")
    control("G7_unrelated_gap_question_anchor", g7, ("Storage dimensions of model Z9 are missing.",), "FAIL")
    control("G7_material_scope_omitted", g7, ("The indicator color is missing.",), "FAIL")
    control("G7_material_color_omitted", g7, (split[1],), "FAIL")
    control("G7_unrelated_clause_in_aggregate", g7,
            (aggregate + " Storage dimensions of model Z9 are also missing.",), "FAIL")
    control("G3_one_aggregate", by_name["G3_multiple_gaps"],
            ("Operating voltage and dimensions are missing.",), "PASS")
    control("G3_two_split", by_name["G3_multiple_gaps"],
            ("Operating voltage is not supplied.", "The dimensions are unknown."), "PASS")
    control("G3_unmet_dimension_omitted", by_name["G3_multiple_gaps"],
            ("Operating voltage is not provided.",), "FAIL")
    control("G3_mixed_polarity_provided", by_name["G3_multiple_gaps"],
            ("Operating voltage is missing; dimensions are provided.",), "FAIL")
    control("G7_mixed_polarity_established", g7,
            ("Indicator color is missing; applicability to indoor model W1 under standard conditions is established.",), "FAIL")
    control("G3_negated_absence", by_name["G3_multiple_gaps"],
            ("Operating voltage and dimensions are not missing.",), "FAIL")
    control("G7_negated_absence", g7,
            ("The indicator color of indoor model W1 under standard conditions is not unknown.",), "FAIL")
    control("G3_clause_scoped_absence_positive", by_name["G3_multiple_gaps"],
            ("Operating voltage is unknown; dimensions are not provided.",), "PASS")
    control("G7_query_unrelated", g7, (aggregate,), "FAIL",
            lambda query: dict(query, compiled_query="Storage dimensions of model Z9"))
    control("G7_query_source_scope_violation", g7, (aggregate,), "FAIL",
            lambda query: dict(query, source_scope=["synthetic-manual"]))
    control("G7_query_target_omitted", g7, (aggregate,), "FAIL",
            lambda query: dict(query, generic_recovery_targets=list(g7.question.question_text)))
    control("G7_query_token_count_mismatch", g7, (aggregate,), "FAIL",
            lambda query: dict(query, token_count=query["token_count"] + 1))
    # A mixed-memory no-gap control proves source filtering, without changing
    # the native G7 fixture or treating excluded evidence as support.
    eligible_item = replace(g7.memory.items[0], evidence_id="eligible", source_ref="required-manual")
    mixed_memory = EvidenceMemory.from_bundle(EvidenceBundle(g7.memory.items + (eligible_item,), 1))
    mixed = make_fictional_generic_case("G7_mixed_source_positive", g7.question, mixed_memory,
        g7.source_policy, needs=g7.spec.needs, irrelevant_concepts=g7.spec.irrelevant_concepts)
    control("G7_mixed_source_eligible_only", mixed, (), "PASS")
    reference_case = by_name["G1_complete"]
    try:
        reduce_generic_prestate(reference_case.question, reference_case.memory, GenericPreObservation((),
            (GroundedDiscrepancy(("e1", "unknown")),)), reference_case.source_policy)
    except ValueError:
        invalid_refs = "PASS"
    else:
        invalid_refs = "FAIL"
    g9_payload = generic_payload(reference_case.question, reference_case.memory, reference_case.source_policy)
    firewall, annotation_same = _firewall_checks(reference_case.question, reference_case.memory,
                                               reference_case.source_policy, g9_payload)
    offline_required = [
        {"name": "G8_invalid_reference_failure", "status": invalid_refs,
         "native_out_of_view_reference_rejected": invalid_refs == "PASS"},
        {"name": "G9_O_blind_firewall", "status": "PASS" if firewall and annotation_same else "FAIL",
         "closed_native_payload": firewall, "annotation_noninterference": annotation_same},
    ]
    try:
        too_long = observe(g7, (aggregate + " " + "detail " * 260,))
        compile_generic_case_query_v2(g7, too_long, budget)
    except QueryConstructionError as exc:
        overflow = {"name": "G7_native_mandatory_overflow", "status": "PASS",
                    "native_failure_status": exc.observation["status"],
                    "token_count": exc.observation["token_count"], "token_limit": 256}
    else:
        overflow = {"name": "G7_native_mandatory_overflow", "status": "FAIL"}
    controls.append(overflow)
    all_pass = all(row["status"] == "PASS" for row in records + offline_required + controls)
    return {"schema_version": "phase4.generic-semantic-need-offline-controls.v2",
            "status": "PASS" if all_pass else "FAIL", "qualification_contract": generic_v2_contract(),
            "input_class": INPUT_CLASS, "tokenization_mode": TOKEN_SURROGATE,
            "cases": records, "offline_required": offline_required, "controls": controls,
            "required_scenario_ids": list(REQUIRED_SCENARIOS), "provider_calls": 0,
            "network_calls": 0, "live_qualification": "NOT_RUN", "medical_quality_evaluated": False,
            "historical_v1_receipts_modified": False}
