"""Bounded text-pair observations: code proves identity/coverage, not semantics.

No arm, outcome, benchmark key, numeric-conflict heuristic, retry or retrieval
is present here. Historical PostVerifier V1 objects remain separately typed.
"""
from dataclasses import dataclass, fields, replace
import hashlib
import itertools
import json

from .post_decision import (
    CanonicalPostVerificationObservation, PostAcceptanceContext, RevisionTarget,
    derive_post_decision, _json,
)

VERSION = "phase4.postverifier-scoped-decision.v5"
PAIR_VERSION = "phase4.postverifier-pair-batches.v5"
SEMANTIC_VERSION = "phase4.postverifier-pair-semantics.v4"
GROUNDING_VERSION = "phase4.postverifier-exact-quote-grounding.v1"
BATCH_PAIRS = 10
RETAINED_EVIDENCE = 16
LOGICAL_PASSES = 2
ERROR_CODES = frozenset({
    "pair_inventory_outside_frozen_retained_envelope", "invalid_logical_post_pass_bound",
    "logical_post_verification_passes_exhausted", "pair_closed_contract_required",
    "pair_invalid_or_duplicate_indices", "pair_invalid_projection_or_retained_envelope",
    "pair_invalid_evidence_projection", "pair_missing_provenance", "pair_duplicate_evidence_id",
    "pair_invalid_batch_assignment", "pair_request_binding_or_count_mismatch",
    "pair_missing_or_misaligned_column", "pair_coverage_missing_or_duplicate",
    "pair_span_pool_envelope", "pair_malformed_source_span", "pair_quote_grounding_failure",
    "GROUNDING_QUOTE_NOT_FOUND", "GROUNDING_QUOTE_AMBIGUOUS", "GROUNDING_EVIDENCE_NOT_IN_REQUEST",
    "pair_scope_or_rationale_envelope", "pair_invalid_semantic_code", "pair_out_of_range_pool_index",
    "pair_relation_requires_both_exact_members", "pair_unexamined_coverage",
    "pair_ungrounded_scope_exclusion", "pair_missing_comparability", "pair_missing_conflict_relation",
    "pair_incoherent_not_comparable", "pair_incoherent_insufficient_comparability",
    "pair_conflict_requires_comparability", "pair_incoherent_nonconflicting_state",
    "pair_missing_comparison_uncertainty",
    "pair_ungrounded_resolution", "pair_ungrounded_resolution_uncertainty",
    "pair_missing_conflict_materiality", "pair_missing_conflict_resolution", "pair_incoherent_unrelated_materiality",
    "pair_related_issue_missing_acceptance_anchor", "pair_missing_batch", "pair_complete_merge_required",
    "pair_ledger_tampered_or_incomplete", "pair_invalid_base_acceptance_context",
    "pair_base_context_projection_mismatch", "pair_reducer_bypass_or_wrong_contract",
    "pair_canonical_result_tampered", "pair_claim_context_mismatch", "pair_plan_context_mismatch",
    "pair_memory_context_mismatch", "pair_request_evidence_projection_mismatch",
    "pair_request_plan_projection_mismatch", "pair_request_claim_projection_mismatch", "pair_receipt_tampered",
})
CODEBOOK = {
    "assessment": ("evaluated", "scope_excluded", "deferred"),
    "relevance": ("related", "unrelated", "indeterminate"),
    "comparability": ("comparable", "not_comparable", "insufficient_information", "not_assessed"),
    "conflict": ("conflicting", "nonconflicting", "undetermined", "not_assessed"),
    "materiality": ("acceptance_blocking", "nonblocking", "indeterminate", "not_applicable"),
    "resolution": ("unresolved", "resolved", "not_applicable", "undetermined"),
    "uncertainty": ("none", "scope", "comparability", "conflict", "materiality", "resolution", "multiple"),
}
SEMANTIC_DEFINITIONS = {
    "factorization_order": "comparability -> conflict -> resolution -> materiality -> deterministic consequence",
    "conflict_independence": "Conflict concerns incompatible comparable evidence propositions, independently of their importance to Q. Agreement on requested propositions cannot erase a real conflict on another comparable proposition in the same pair.",
    "materiality_independence": "Assess acceptance impact only after conflict and resolution. Nonblocking does not mean nonconflicting, resolved or not_applicable resolution.",
    "comparable": "Eligible for contradiction adjudication under compatible proposition scope, not merely similar quantities, predicates or units.",
    "cross_entity": "Independent entities are not comparable unless Q or evidence explicitly grounds a shared relational constraint connecting their propositions.",
    "not_comparable": "An established subject or scope distinction prevents contradiction adjudication; conflict=not_assessed, materiality/resolution=not_applicable.",
    "nonconflicting": "Compatible proposition scope was established and no incompatibility found; materiality/resolution=not_applicable.",
    "conflicting": "Grounded incompatible propositions in a compatible direct or explicitly linked relational scope; materiality and resolution assessed independently.",
    "comparability_unknown": "insufficient_information, conflict=undetermined and explicit uncertainty; absence of scope information is not nonconflict.",
    "comparable_unresolved": "Known compatible scope but conflict=undetermined and explicit uncertainty; preserve D2 acceptance uncertainty.",
    "relevance": "Related to Q is independent of comparability; two independent requested entities can be related yet not comparable.",
    "partial": "PARTIAL claim support is independent of pair conflict and always prevents canonical PASS.",
    "known_unresolved": "An established contradiction without an identified ambiguous resolving mechanism has resolution=unresolved and uncertainty=none; lack of retrieved resolution is not epistemic uncertainty.",
    "resolution_uncertainty": "uncertainty=resolution means grounded uncertainty about whether a specific identified resolving mechanism applies or resolves an established conflict; quote that mechanism in resolution_spans. It is distinct from known unresolved conflict.",
    "resolved": "A grounded, applicable mechanism actually resolves an established conflict; resolution=resolved requires exact resolution_spans. Do not invent precedence or assume a conditional mechanism applies.",
}


class PairContractError(ValueError):
    """An execution failure; never a semantic abstention."""
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def grounding_contract():
    return {"version": GROUNDING_VERSION, "model_fields": ["evidence_id", "quote"],
        "offset_owner": "DETERMINISTIC_CODE_ONLY", "legacy_model_offsets": "REJECT",
        "matching": "EXACT_UNICODE_NO_NORMALIZATION_ALL_OCCURRENCES_IN_CURRENT_EVIDENCE",
        "unique": "DERIVE_START_AND_END", "missing": "GROUNDING_QUOTE_NOT_FOUND",
        "ambiguous": "GROUNDING_QUOTE_AMBIGUOUS", "reference_scope": "EXACT_REQUEST_BOUND_EVIDENCE_ID",
        "offsets": "ZERO_BASED_PYTHON_CODEPOINTS_END_EXCLUSIVE",
        "quote_max_codepoints": 96, "repair": "NONE", "semantic_entailment": "NOT_PROVED_BY_GROUNDING"}


def ground_quote(inventory, raw):
    """Bind an exact model-selected quote, deriving offsets without any repair."""
    _closed(raw, ("evidence_id", "quote"))
    by_id = {e["evidence_id"]: e for e in inventory.evidence}
    if type(raw["evidence_id"]) is not str or raw["evidence_id"] not in by_id:
        raise PairContractError("GROUNDING_EVIDENCE_NOT_IN_REQUEST")
    quote = raw["quote"]
    if type(quote) is not str or len(quote) > 96:
        raise PairContractError("pair_malformed_source_span")
    if not quote:
        raise PairContractError("GROUNDING_QUOTE_NOT_FOUND")
    evidence = by_id[raw["evidence_id"]]
    text = evidence["text"]
    matches = []
    cursor = 0
    while True:
        start = text.find(quote, cursor)
        if start < 0:
            break
        matches.append(start)
        cursor = start + 1  # Includes overlapping occurrences.
    if not matches:
        raise PairContractError("GROUNDING_QUOTE_NOT_FOUND")
    if len(matches) != 1:
        raise PairContractError("GROUNDING_QUOTE_AMBIGUOUS")
    start = matches[0]
    return {"evidence_id": evidence["evidence_id"],
        "evidence_text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "start": start, "end": start + len(quote), "text": quote}


def contract():
    return {"version": VERSION, "pair_version": PAIR_VERSION,
        "semantic_version": SEMANTIC_VERSION, "semantic_definitions": dict(SEMANTIC_DEFINITIONS),
        "grounding_contract": grounding_contract(),
        "scope": "ALL_RETAINED_UNORDERED_PAIRS_EXPLICIT_GROUNDED_EXCLUSIONS",
        "batch_max_pairs": BATCH_PAIRS, "retained_capacity": RETAINED_EVIDENCE,
        "logical_passes": LOGICAL_PASSES,
        "physical_requests_per_pass": "ceil(P/10)+1_COMPLETE_LEDGER_THEN_PRIMITIVES",
        "arm_bound": "6+2*(ceil(choose(retained_capacity,2)/10)+1)",
        "pair_order": "LEXICOGRAPHIC_CANONICAL_EVIDENCE_IDS",
        "codebook": {k: list(v) for k, v in CODEBOOK.items()},
        "pool_limits": {"spans": 64, "scopes": 32, "rationales": 32},
        "quote_max_codepoints": 96, "rationale_max_codepoints": 160,
        "span_offsets": "ZERO_BASED_PYTHON_CODEPOINTS_HALF_OPEN_EXACT",
        "target_cardinality": "ACTUAL_REQUEST_CLAIMS_AND_REQUIREMENTS",
        "related_uncertainty": "BLOCK_ACCEPTANCE_WITHOUT_FABRICATING_CONTRADICTION",
        "unanchored_uncertainty": "D2_SUPPLEMENTAL_ACCEPTANCE_FALSE_NO_FAKE_TARGET",
        "unrelated": "GROUNDED_EXCLUSION_NO_BLANKET_ABSTENTION",
        "primitive_support": "UNCHANGED_MODEL_OBSERVATIONS",
        "missing_or_deferred": "EXECUTION_FAILURE_NO_SEMANTIC_DECISION",
        "retries": 0, "concurrency": 1, "output_ceiling": 4096,
        "semantic_detection": "MODEL_JUDGMENT_NOT_PROVED_BY_GROUNDING"}


def batches(pair_count):
    if type(pair_count) is not int or not 0 <= pair_count <= 120:
        raise PairContractError("pair_inventory_outside_frozen_retained_envelope")
    return tuple(tuple(range(start, min(start + BATCH_PAIRS, pair_count)))
                 for start in range(0, pair_count, BATCH_PAIRS))


def physical_bound(pair_count, *, passes=LOGICAL_PASSES, other_roles=6):
    if type(passes) is not int or not 0 <= passes <= LOGICAL_PASSES:
        raise PairContractError("invalid_logical_post_pass_bound")
    return other_roles + passes * (len(batches(pair_count)) + 1)


def _closed(value, keys):
    if type(value) is not dict or set(value) != set(keys):
        raise PairContractError("pair_closed_contract_required")


def _indices(value, domain, *, maximum=None):
    if (type(value) is not list or any(type(x) is not int or x not in domain for x in value)
            or len(value) != len(set(value)) or (maximum is not None and len(value) > maximum)):
        raise PairContractError("pair_invalid_or_duplicate_indices")
    return value


def _t16_same_root_predicate():
    """TASK 16 C5R v2 (continuation): omit a pair only when it is (parent root, own child) and the child's
    normalized text is contained in the parent's: a passage cannot contradict a fragment of itself.
    Sibling fragments and children not verbatim in the parent stay in the inventory because they can
    differ in negation, conditions or scope (A6 analysis). Frozen behavior when the flag is off."""
    from .t16 import profile as _t16
    if not _t16.enabled("C5R"):
        return lambda a, b: False
    import re as _re
    from .t16.roots import load_root_map
    root_of = load_root_map()["root_of"]

    def _norm(s):
        s = s.replace("‑", "-").replace("­", "").replace("�", " ")
        return " ".join(_re.sub(r"[^a-z0-9%]+", " ", s.casefold()).split())

    def same(ea, eb):
        # Parent-child only: one member IS the guidance root and the other is its own child whose
        # normalized text is contained in the parent's. Sibling pairs are always retained (a negated
        # or conditional sibling can textually contain an unconditioned one).
        a, b = ea["evidence_id"], eb["evidence_id"]
        if a not in root_of or b not in root_of or root_of[a] != root_of[b]:
            return False
        if root_of[a] == a and b != a:
            parent, child = ea, eb
        elif root_of[b] == b and a != b:
            parent, child = eb, ea
        else:
            return False
        tp, tc = _norm(parent["text"]), _norm(child["text"])
        return bool(tc) and tc in tp
    return same


@dataclass(frozen=True)
class PairInventory:
    projection_json: str
    nonce: str

    def __post_init__(self):
        payload = json.loads(self.projection_json)
        evidence = payload.get("evidence")
        if (type(evidence) is not list or len(evidence) > RETAINED_EVIDENCE
                or type(self.nonce) is not str or not self.nonce):
            raise PairContractError("pair_invalid_projection_or_retained_envelope")
        ids = []
        for e in evidence:
            _closed(e, ("evidence_id", "text", "source_ref", "provenance"))
            if any(type(e[k]) is not str or not e[k] for k in ("evidence_id", "text", "source_ref")):
                raise PairContractError("pair_invalid_evidence_projection")
            _closed(e["provenance"], ("provider_id", "locator", "retrieval_round"))
            if (any(type(e["provenance"][k]) is not str or not e["provenance"][k].strip()
                    for k in ("provider_id", "locator"))
                    or type(e["provenance"]["retrieval_round"]) is not int
                    or e["provenance"]["retrieval_round"] < 0):
                raise PairContractError("pair_missing_provenance")
            ids.append(e["evidence_id"])
        if len(ids) != len(set(ids)):
            raise PairContractError("pair_duplicate_evidence_id")

    @property
    def projection(self):
        return json.loads(self.projection_json)

    @property
    def evidence(self):
        return tuple(sorted(self.projection["evidence"], key=lambda x: x["evidence_id"]))

    @property
    def entries(self):
        entries = []
        evidence = self.evidence
        same_root = _t16_same_root_predicate()
        for a, b in itertools.combinations(range(len(evidence)), 2):
            if same_root(evidence[a], evidence[b]):
                continue  # TASK 16 C5R v2: one unit's text is contained in the other's (same guidance root)
            index = len(entries)
            members = [{"evidence_id": evidence[i]["evidence_id"],
                        "evidence_text_sha256": hashlib.sha256(evidence[i]["text"].encode("utf-8")).hexdigest(),
                        "source_ref": evidence[i]["source_ref"], "provenance": evidence[i]["provenance"]}
                       for i in (a, b)]
            entries.append({"pair_index": index, "pair_id": digest({"version": PAIR_VERSION, "members": members}),
                            "evidence_indices": [a, b], "evidence_ids": [x["evidence_id"] for x in members]})
        return tuple(entries)

    def binding(self, indices):
        return digest({"contract": contract(), "projection": self.projection,
                       "nonce": self.nonce, "expected_indices": list(indices)})

    def payload(self, indices):
        entries = self.entries
        return {**self.projection, "evidence": list(self.evidence),
                "pair_execution": {"version": PAIR_VERSION, "binding": self.binding(indices),
                    "expected_pairs": [entries[i] for i in indices],
                    "codebook": {k: list(v) for k, v in CODEBOOK.items()},
                    "grounding_contract": grounding_contract(),
                    "binding_rules": {
                        "pair_indices": "GLOBAL_ASSIGNED_PAIR_INDICES",
                        "evidence_indices": "ZERO_BASED_REQUEST_EVIDENCE_POSITIONS",
                        "claim_indices": "UNIQUE_ZERO_BASED_REQUEST_CLAIMS_POSITIONS",
                        "obligation_indices": "UNIQUE_ZERO_BASED_REQUEST_PLAN_OBLIGATIONS_POSITIONS",
                        "scope_reference_sets": "EACH_SELECTED_ANCHOR_ONCE_INCLUDING_ANCHORS_SHARED_BY_PAIR_MEMBERS",
                        "relation_span_indices": "ZERO_BASED_RESPONSE_SOURCE_SPANS_POSITIONS",
                        "resolution_span_indices": "ZERO_BASED_RESPONSE_SOURCE_SPANS_POSITIONS",
                        "relation_members": "EXACT_ASSIGNED_PAIR_EVIDENCE_ID_SET_NO_RECORD_SUBSTITUTION",
                        "pool_grounding": "EVERY_SUBMITTED_SPAN_VALIDATED_IN_ITS_OWN_EVIDENCE_ID_EVEN_IF_UNUSED",
                        "resolution_registry": "ALL_CURRENT_REQUEST_EVIDENCE_INCLUDING_SOURCES_OUTSIDE_ASSIGNED_PAIR_OR_BATCH",
                        "scope_exclusion": {"assessment": "scope_excluded", "relevance": "unrelated",
                                            "comparability": "not_assessed", "conflict": "not_assessed"}}}}


def _object(properties):
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


def _array(items, maximum, minimum=0):
    return {"type": "array", "items": items, "minItems": minimum, "maxItems": maximum}


def wire_schema(inventory, indices):
    n = len(indices)
    if not 1 <= n <= BATCH_PAIRS or len(set(indices)) != n:
        raise PairContractError("pair_invalid_batch_assignment")
    p = inventory.projection
    c, o = len(p["claims"]), len(p.get("plan", {}).get("obligations", []))
    integer = lambda maximum: {"type": "integer", "minimum": 0, "maximum": max(0, maximum)}
    columns = {"pair_indices": {**_array({"type": "integer", "enum": list(indices)}, n, n),
        "description": "Global assigned pair indices. All other columns in row j describe this pair_indices[j]."}}
    for field, values in CODEBOOK.items():
        columns[field + "_codes"] = _array({"type": "integer", "enum": list(range(len(values)))}, n, n)
    columns.update({"scope_indices": _array(integer(31), n, n),
                    "rationale_indices": _array(integer(31), n, n),
                     "relation_span_indices": {**_array(_array(integer(63), 4), n, n),
                         "description": "Zero-based positions in the returned source_spans pool, not request evidence_indices. Selected span evidence IDs must equal both exact assigned pair members."},
                     "resolution_span_indices": {**_array(_array(integer(63), 2), n, n),
                         "description": "Zero-based positions in the returned source_spans pool grounding the resolving mechanism. Its source may be any evidence in the current request, including a third source outside the pair or assigned batch."}})
    return _object({"contract_version": {"type": "string", "enum": [PAIR_VERSION]},
        "request_binding_sha256": {"type": "string", "enum": [inventory.binding(indices)]},
        "pair_count": {"type": "integer", "enum": [n]},
        "source_spans": {**_array(_object({"evidence_id": {"type": "string",
             "enum": [e["evidence_id"] for e in inventory.evidence]},
             "quote": {"type": "string", "minLength": 1, "maxLength": 96}}), 64),
             "description": "Model-selected quote pool. Each quote must occur exactly once in its own evidence_id text. All entries are validated, including unused entries; similar text in another record does not satisfy this binding."},
        "scope_pool": _array(_object({
            "claim_indices": {**_array(integer(c - 1), c),
                "description": "Unique zero-based positions in the request claims array. This is a reference set: each selected claim occurs at most once, including a claim shared by both pair members."},
            "obligation_indices": {**_array(integer(o - 1), o),
                "description": "Unique zero-based positions in the request plan.obligations array. This is a reference set: each selected requirement occurs at most once, including an anchor shared by both pair members."}}), 32, 1),
        "rationale_pool": _array({"type": "string", "minLength": 1, "maxLength": 160}, 32, 1),
        "columns": _object(columns)})


def decode_batch(inventory, indices, raw):
    _closed(raw, ("contract_version", "request_binding_sha256", "pair_count", "source_spans",
                  "scope_pool", "rationale_pool", "columns"))
    if (raw["contract_version"] != PAIR_VERSION or raw["request_binding_sha256"] != inventory.binding(indices)
            or type(raw["pair_count"]) is not int or raw["pair_count"] != len(indices)):
        raise PairContractError("pair_request_binding_or_count_mismatch")
    columns = raw["columns"]
    names = ("pair_indices", "scope_indices", "rationale_indices", "relation_span_indices",
             "resolution_span_indices", *(x + "_codes" for x in CODEBOOK))
    _closed(columns, names)
    if any(type(columns[k]) is not list or len(columns[k]) != len(indices) for k in names):
        raise PairContractError("pair_missing_or_misaligned_column")
    _indices(columns["pair_indices"], set(indices))
    if set(columns["pair_indices"]) != set(indices):
        raise PairContractError("pair_coverage_missing_or_duplicate")
    evidence = inventory.evidence
    spans = raw["source_spans"]
    if type(spans) is not list or len(spans) > 64:
        raise PairContractError("pair_span_pool_envelope")
    grounded = tuple(ground_quote(inventory, span) for span in spans)
    p = inventory.projection
    claims = [x["claim_id"] for x in p["claims"]]
    requirements = [x["obligation_id"] for x in p.get("plan", {}).get("obligations", [])]
    scopes, rationales = raw["scope_pool"], raw["rationale_pool"]
    if (type(scopes) is not list or not 1 <= len(scopes) <= 32
            or type(rationales) is not list or not 1 <= len(rationales) <= 32
            or any(type(x) is not str or not x.strip() or len(x) > 160 for x in rationales)):
        raise PairContractError("pair_scope_or_rationale_envelope")
    for scope in scopes:
        _closed(scope, ("claim_indices", "obligation_indices"))
        _indices(scope["claim_indices"], range(len(claims)))
        _indices(scope["obligation_indices"], range(len(requirements)))
    observations = []
    entries = inventory.entries
    for row, pair_index in enumerate(columns["pair_indices"]):
        observation = dict(entries[pair_index])
        for field, codes in CODEBOOK.items():
            code = columns[field + "_codes"][row]
            if type(code) is not int or not 0 <= code < len(codes):
                raise PairContractError("pair_invalid_semantic_code")
            observation[field] = codes[code]
        for field, pool in (("scope_indices", scopes), ("rationale_indices", rationales)):
            code = columns[field][row]
            if type(code) is not int or not 0 <= code < len(pool):
                raise PairContractError("pair_out_of_range_pool_index")
        scope = scopes[columns["scope_indices"][row]]
        observation["claim_ids"] = [claims[x] for x in scope["claim_indices"]]
        observation["obligation_ids"] = [requirements[x] for x in scope["obligation_indices"]]
        observation["rationale"] = rationales[columns["rationale_indices"][row]]
        for kind, maximum in (("relation", 4), ("resolution", 2)):
            selected = _indices(columns[kind + "_span_indices"][row], range(len(spans)), maximum=maximum)
            observation[kind + "_spans"] = [dict(grounded[x]) for x in selected]
        members = {z["evidence_id"] for z in observation["relation_spans"]}
        if members != set(observation["evidence_ids"]):
            raise PairContractError("pair_relation_requires_both_exact_members")
        _coherent(observation)
        observations.append(observation)
    return tuple(observations)


def _coherent(o):
    if o["assessment"] == "deferred":
        raise PairContractError("pair_unexamined_coverage")
    if o["assessment"] == "scope_excluded" and (o["relevance"] != "unrelated"
            or o["comparability"] != "not_assessed" or o["conflict"] != "not_assessed"):
        raise PairContractError("pair_ungrounded_scope_exclusion")
    if o["assessment"] == "evaluated" and o["comparability"] == "not_assessed":
        raise PairContractError("pair_missing_comparability")
    if o["comparability"] == "comparable" and o["conflict"] == "not_assessed":
        raise PairContractError("pair_missing_conflict_relation")
    if o["comparability"] == "not_comparable" and (
            o["conflict"] != "not_assessed" or o["materiality"] != "not_applicable"
            or o["resolution"] != "not_applicable"):
        raise PairContractError("pair_incoherent_not_comparable")
    if o["comparability"] == "insufficient_information" and o["conflict"] != "undetermined":
        raise PairContractError("pair_incoherent_insufficient_comparability")
    if (o["comparability"] == "insufficient_information" or o["conflict"] == "undetermined") and o["uncertainty"] == "none":
        raise PairContractError("pair_missing_comparison_uncertainty")
    if o["conflict"] == "conflicting" and o["comparability"] != "comparable":
        raise PairContractError("pair_conflict_requires_comparability")
    if o["conflict"] == "nonconflicting" and (o["materiality"] != "not_applicable"
            or o["resolution"] != "not_applicable"):
        raise PairContractError("pair_incoherent_nonconflicting_state")
    if o["resolution"] == "resolved" and (o["conflict"] != "conflicting" or not o["resolution_spans"]):
        raise PairContractError("pair_ungrounded_resolution")
    if o["uncertainty"] == "resolution" and (o["conflict"] != "conflicting"
            or o["resolution"] not in {"unresolved", "undetermined"} or not o["resolution_spans"]):
        raise PairContractError("pair_ungrounded_resolution_uncertainty")
    if o["conflict"] == "conflicting" and o["materiality"] == "not_applicable":
        raise PairContractError("pair_missing_conflict_materiality")
    if o["conflict"] == "conflicting" and o["resolution"] == "not_applicable":
        raise PairContractError("pair_missing_conflict_resolution")
    if o["relevance"] == "unrelated" and o["materiality"] not in {"nonblocking", "not_applicable"}:
        raise PairContractError("pair_incoherent_unrelated_materiality")
    if (o["relevance"] == "related" and o["materiality"] in {"acceptance_blocking", "indeterminate"}
            and not o["claim_ids"] and not o["obligation_ids"]):
        raise PairContractError("pair_related_issue_missing_acceptance_anchor")


def coverage_ledger(inventory, raw_batches):
    entries = inventory.entries
    assignments = batches(len(entries))
    if type(raw_batches) is not tuple or len(raw_batches) != len(assignments):
        raise PairContractError("pair_missing_batch")
    observations = tuple(sorted((o for indices, raw in zip(assignments, raw_batches)
                         for o in decode_batch(inventory, indices, raw)), key=lambda o: o["pair_index"]))
    if (len(observations) != len(entries)
            or {o["pair_id"] for o in observations} != {p["pair_id"] for p in entries}):
        raise PairContractError("pair_complete_merge_required")
    return {"version": VERSION, "projection": inventory.projection, "nonce": inventory.nonce,
            "inventory": list(entries), "raw_batches": list(raw_batches),
            "observations": list(observations), "coverage": "COMPLETE",
            "physical_pair_requests": len(assignments)}


def validate_ledger(value):
    _closed(value, ("version", "projection", "nonce", "inventory", "raw_batches", "observations",
                    "coverage", "physical_pair_requests"))
    inventory = PairInventory(canonical(value["projection"]), value["nonce"])
    expected = coverage_ledger(inventory, tuple(value["raw_batches"]))
    if value != expected:
        raise PairContractError("pair_ledger_tampered_or_incomplete")
    return value


def _acceptance_blocking_deficiency(observation):
    if observation["relevance"] == "unrelated" or observation["resolution"] == "resolved":
        return None
    uncertain = (observation["relevance"] == "indeterminate"
        or observation["comparability"] == "insufficient_information"
        or observation["conflict"] == "undetermined")
    if uncertain:
        return "indeterminate_pair_comparison"
    if (observation["conflict"] == "conflicting"
            and observation["materiality"] in {"acceptance_blocking", "indeterminate"}):
        return "acceptance_blocking_pair_conflict"
    return None


def has_unanchored_acceptance_blocker(ledger):
    """An existing blocker without claim/obligation anchors has no scoped remedy."""
    validate_ledger(ledger)
    return any(_acceptance_blocking_deficiency(o)
        and not (o["claim_ids"] or o["obligation_ids"]) for o in ledger["observations"])


def acceptance_effects(ledger):
    validate_ledger(ledger)
    blocked = False
    targets = []
    for o in ledger["observations"]:
        deficiency = _acceptance_blocking_deficiency(o)
        if deficiency:
            blocked = True
            if o["claim_ids"] or o["obligation_ids"]:
                targets.append(RevisionTarget("discrepancy", "pair:" + o["pair_id"], deficiency))
    return not blocked, tuple(targets)


@dataclass(frozen=True)
class BatchedPostVerificationObservation(CanonicalPostVerificationObservation):
    pair_coverage_json: str = ""
    base_acceptance_context_json: str = ""
    contract_version: str = VERSION


def _context_from_dict(value):
    if type(value) is dict and 'issue_reference_contract_version' in value:
        from .post_decision import registered_context_from_dict
        return registered_context_from_dict(value)
    _closed(value, (f.name for f in fields(PostAcceptanceContext)))
    arrays = {"claim_ids", "obligation_ids", "mapped_obligation_ids", "memory_ids",
              "valid_provenance_ids", "eligible_evidence_ids"}
    if any(type(value[k]) is not list for k in arrays) or type(value["constraint_targets"]) is not list:
        raise PairContractError("pair_invalid_base_acceptance_context")
    return PostAcceptanceContext(**{**value, **{k: tuple(value[k]) for k in arrays},
        "constraint_targets": tuple(RevisionTarget(**x) for x in value["constraint_targets"])})


def derive_batched_post(primitives, context, ledger, *, raw_model_status):
    # Validate unmodified primitive observations with the original V1 contract.
    derive_post_decision(primitives, context, raw_model_status=raw_model_status)
    allowed, pair_targets = acceptance_effects(ledger)
    if (set(context.memory_ids) != {x["evidence_id"] for x in ledger["projection"]["evidence"]}
            or set(context.claim_ids) != {x["claim_id"] for x in ledger["projection"]["claims"]}
            or set(context.obligation_ids) != {x["obligation_id"] for x in ledger["projection"].get("plan", {}).get("obligations", [])}):
        raise PairContractError("pair_base_context_projection_mismatch")
    augmented = replace(context, constraints_satisfied=context.constraints_satisfied and allowed,
        constraint_targets=tuple(dict.fromkeys((*context.constraint_targets, *pair_targets))),
        input_binding=digest({"base": context.input_binding, "pair_ledger": ledger, "version": VERSION}))
    post = derive_post_decision(primitives, augmented, raw_model_status=raw_model_status)
    return BatchedPostVerificationObservation(
        **{f.name: getattr(post, f.name) for f in fields(post) if f.name != "contract_version"},
        pair_coverage_json=canonical(ledger), base_acceptance_context_json=canonical(_json(context)))


def validate_batched_post(post, *, plan=None, claims=None, memory=None):
    if type(post) is not BatchedPostVerificationObservation or post.contract_version != VERSION:
        raise PairContractError("pair_reducer_bypass_or_wrong_contract")
    expected = derive_batched_post(post.primitives, _context_from_dict(json.loads(post.base_acceptance_context_json)),
        json.loads(post.pair_coverage_json), raw_model_status=post.raw_model_status)
    if post != expected:
        raise PairContractError("pair_canonical_result_tampered")
    if claims is not None and set(post.acceptance_context.claim_ids) != {c.claim_id for c in claims}:
        raise PairContractError("pair_claim_context_mismatch")
    if plan is not None and set(post.acceptance_context.obligation_ids) != {o.obligation_id for o in plan.obligations}:
        raise PairContractError("pair_plan_context_mismatch")
    if memory is not None:
        ids = {e.evidence_id for e in memory.items} if hasattr(memory, "items") else set(memory.ids())
        if set(post.acceptance_context.memory_ids) != ids:
            raise PairContractError("pair_memory_context_mismatch")
        from .llm import _evidence_payload
        projected = json.loads(post.pair_coverage_json)["projection"]["evidence"]
        if sorted(projected, key=lambda e:e["evidence_id"]) != sorted(_evidence_payload(memory), key=lambda e:e["evidence_id"]):
            raise PairContractError("pair_request_evidence_projection_mismatch")
    if plan is not None:
        from .llm import _plan_payload
        if json.loads(post.pair_coverage_json)["projection"].get("plan") != _plan_payload(plan):
            raise PairContractError("pair_request_plan_projection_mismatch")
    if claims is not None:
        p = json.loads(post.pair_coverage_json)["projection"]
        expected = [{"claim_id": c.claim_id, "text": c.text, "evidence_ids": list(c.evidence_ids),
                     **({"obligation_ids": list(c.obligation_ids)} if "plan" in p else {})} for c in claims]
        if p["claims"] != expected:
            raise PairContractError("pair_request_claim_projection_mismatch")
    return post


def canonical_batched_from_dict(value):
    from .post_decision import primitives_from_dict
    _closed(value, (f.name for f in fields(BatchedPostVerificationObservation)))
    p = value["primitives"]
    raw = {"status": value["raw_model_status"] or "error", "claim_observations": p["claim_observations"],
           "answer_coverage": p["answer_coverage"], "revision_possible": p["revision_possible"],
           "unresolved_hard_failure_ids": p["unresolved_hard_failure_ids"],
           "unaddressed_obligation_ids": p["unaddressed_obligation_ids"],
           "discrepancy_observations": p["discrepancies"]}
    post = derive_batched_post(primitives_from_dict(raw),
        _context_from_dict(json.loads(value["base_acceptance_context_json"])),
        json.loads(value["pair_coverage_json"]), raw_model_status=value["raw_model_status"])
    if _json(post) != value:
        raise PairContractError("pair_receipt_tampered")
    return post


PAIR_INSTRUCTION = (
    "Compare every assigned evidence pair under the scoped text-pair contract. "
    "Apply m3.scope-witness-guidance.v1: ground the scope judgment as well as "
    "the compared values. If comparability depends on a date, configuration, "
    "population or applicability qualifier, include its exact evidence words in "
    "relation spans, including an explicit statement that the qualifier is "
    "unknown or unrecorded. A rationale mentioning that qualifier does not "
    "replace a selected witness. Quote sufficient surrounding text within the "
    "existing span limits; do not infer missing scope from different values. "
    "Return one compact column record per expected pair, using the exact supplied codebook. "
    "Keep index namespaces distinct: pair_indices are global assigned pair identifiers; "
    "expected_pairs.evidence_indices index the request evidence array; relation_span_indices "
    "and resolution_span_indices index your returned source_spans array, whose order you choose. "
    "scope_pool.claim_indices and scope_pool.obligation_indices are unique zero-based reference "
    "sets indexing the request claims and plan.obligations arrays respectively. Each selected "
    "anchor occurs at most once within its array. Combine scopes as a union of real relevant "
    "anchors; include a shared anchor only once even when both pair members refer to it. "
    "For row j, selected relation spans must have exactly the two evidence_ids of the assigned "
    "pair_indices[j]. Never substitute a similar record or copy evidence_indices as span indices "
    "unless the returned pool positions really match. Every quote must belong to its own "
    "evidence_id; avoid redundant pool entries because even unused entries are validated. "
    "Apply this conceptual order: establish proposition-scope comparability; assess the evidence "
    "truth relation/conflict; assess grounded resolution; then assess materiality to Q and requirements. "
    "Return only structured judgments and the existing brief grounded rationale, not reasoning steps. "
    "Conflict is a relation between retained evidence propositions and is independent of question "
    "importance. Examine comparable assertions in the pair, including secondary assertions not "
    "requested by Q. Agreement on a requested assertion cannot erase incompatible comparable "
    "assertions elsewhere in the same pair. An observed real conflict must not be relabeled or "
    "hidden by a relevance exclusion. Only materiality determines its acceptance impact. "
    "A real conflict may be nonblocking and unresolved, or nonblocking and explicitly resolved. "
    "Question irrelevance is neither a resolution mechanism nor grounds for not_applicable "
    "resolution when conflict exists. Select quotes grounding the actual relation being reported, "
    "not just mutually supported requested assertions. Code alone derives workflow consequences. "
    "Relevance is to Q and the common answer requirements, including uncited counterevidence. "
    "Comparable means eligible for contradiction adjudication under compatible proposition scope, "
    "not merely sharing a quantity, unit or predicate. Establish the same subject and compatible "
    "predicate, applicability and temporal scope, OR an explicit shared relational constraint "
    "in Q/evidence that links different entities. Independent subjects without such a constraint "
    "are not_comparable even when both are requested by Q. Different nonoverlapping time or "
    "applicability scopes are not_comparable; unknown scope is insufficient_information, not nonconflict. "
    "Examples: independent machines Alpha=2 A and Beta=4 A are not_comparable; "
    "same machine/current setup 2 A versus4 A is comparable/conflicting; "
    "same machine/current setup 2 A versus2000 mA is comparable/nonconflicting; "
    "an explicit rule requiring Alpha and Beta equal under the same setup makes2 A versus4 A "
    "comparable/conflicting across entities. Numeric difference alone is never conflict. "
    "not_comparable requires conflict=not_assessed and materiality/resolution=not_applicable. "
    "comparable/nonconflicting requires materiality/resolution=not_applicable, not nonblocking. "
    "Apply m3.pair-resolution-guidance.v1: an established scope difference is "
    "not_comparable; missing evidence needed to establish compatible scope is "
    "insufficient_information. For an evaluated comparison with insufficient_information "
    "and conflict=undetermined, resolution is undetermined, not not_applicable: "
    "the relation remains unknown, rather than established as irrelevant to resolution. "
    "Keep explicit scope/comparability uncertainty. For example, a dated pressure "
    "reading and an undated reading with unknown setup leave comparison and "
    "resolution undetermined; explicitly distinct setups can establish not_comparable. "
    "Neither unknown scope nor different values establish a contradiction. "
    "comparable/undetermined and insufficient_information/undetermined require explicit uncertainty; "
    "unresolved potentially material comparison must retain indeterminate materiality. "
    "conflicting requires a grounded materiality judgment: acceptance_blocking, nonblocking or "
    "indeterminate; nonblocking describes a genuine discrepancy without an acceptance effect. "
    "Relevance and comparability are independent. Judge materiality independently of claim PARTIAL support. "
    "A scope_excluded record requires relevance=unrelated, comparability=not_assessed and "
    "conflict=not_assessed. Do not combine scope_excluded with not_comparable. An evaluated "
    "not_comparable judgment is a different record and must retain its existing coherent fields. "
    "Conflict, resolution status and uncertainty are three distinct judgments. A known grounded "
    "contradiction with no identified ambiguous resolution mechanism is conflicting/unresolved "
    "with uncertainty=none. No resolving source retrieved does NOT imply uncertainty=resolution. "
    "Reserve uncertainty=resolution for grounded uncertainty whether a specific identified "
    "resolving mechanism applies or resolves the established conflict; quote that mechanism "
    "in resolution_spans. If its applicability or outcome is unknown, resolution=undetermined; "
    "never assume the mechanism applies. An explicit applicable resolution is resolved, with "
    "uncertainty=none if no other judgment is uncertain, and exact resolution_spans. "
    "Before judging any assigned pair unresolved, inspect the complete current evidence registry "
    "for an applicable resolving source, including third sources outside that pair or this batch. "
    "A grounded third-source withdrawal or correction can resolve the pair it explicitly addresses; "
    "quote that source in this pair's resolution_spans. Do not limit resolution to the two pair "
    "members, infer precedence, or transfer resolution to a pair the source does not resolve. "
    "Example: incompatible current readings with no erratum are conflicting/unresolved/none; "
    "a conditional erratum with unknown activation is conflicting/undetermined/resolution; "
    "an applicable signed withdrawal is conflicting/resolved/none. These epistemic labels "
    "must not change claim support or manufacture resolving evidence. Unrelated pairs may be scope_excluded with grounded "
    "rationale; uncertain relevant comparisons must be explicit, never deferred or silently "
    "nonblocking. Related material issues require their real claim/requirement anchors. "
    "Select exact quotes copied from the request-visible evidence. Each source_spans entry "
    "contains evidence_id and quote ONLY; do not return start/end or count characters. "
    "Code derives zero-based Python Unicode code-point [start,end) offsets only when the "
    "quote occurs exactly once in that evidence unit. Choose an unambiguous exact quote, "
    "with no normalization, punctuation repair or paraphrase. Ground both pair members, "
    "and ground resolution separately if resolved. Keep quotes<=96 characters and rationales<=160 characters; "
    "up to4 relation spans and2 resolution spans per pair. Pools and indices must be lossless. "
    "No omitted pairs, invented evidence, changed support judgments or workflow decisions."
)

PRIMITIVE_SUPPLEMENT = (
    " The supplied complete pair ledger is separately grounded and accounted. "
    "Preserve primitive claim-support/completeness judgments independently. "
    "Consider the complete ledger when judging revision_possible using existing evidence. "
    "The supplied pair_acceptance_constraints identify the code-derived pair deficiencies and "
    "concrete targets. Assess whether an answer revision using current evidence can remedy those "
    "deficiencies as well as claim/completeness failures. All-supported claims alone neither prove "
    "nor disprove revision feasibility when a pair constraint remains. Preserve your actual "
    "feasibility judgment and claim support; do not select a workflow action or invent a remedy. "
    "Code integrates independent pair constraints; do not manufacture legacy issue IDs "
    "merely to mirror the pair ledger. Model aggregate status remains diagnostic.")
