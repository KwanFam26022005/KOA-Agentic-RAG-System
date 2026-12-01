"""Prospective, source-bound Post qualification; never a runtime label reducer.

The approved v2 policy assesses frozen fictional cases independently of model
outputs. Native Post decisions and all original primitive labels stay intact.
An offline result proves deterministic checks, never live provider provenance.
"""
from copy import deepcopy
import hashlib
import itertools
import json
from pathlib import Path
import re

from .contracts import AnswerCoverage, ClaimSupport
from .experiment import ConfigurationError
from .post_decision import (
    SemanticDecision, _json, contract as decision_contract, primitives_from_dict,
)
from . import scoped_pairs as pairs

VERSION = POLICY_SCHEMA = "mt01.qualification-contract.v2"
CASE_SPEC_SCHEMA = "mt01.post-case-spec.v2"
CASE_RESULT_SCHEMA = "mt01.post-case-result.v2"
SCHEMA = RECEIPT_SCHEMA = "phase4.postverifier-behavior-qualification.v2"
LIVE_SCHEMA = "mt01.post-behavior-live-results.v2"
AUTHORITY = "ACTUAL_USER_INSTRUCTION_MT01_CONTRACT_V2"
COVERAGE = frozenset({"PASS", "NEEDS_REVISION", "CANNOT_ACCEPT", "BLOCKING_DISCREPANCY",
    "NONBLOCKING_DISCREPANCY", "HIGH_CLAIM_COUNT", "GENERATOR_CLAIM_POST_CHAIN",
    "FULL_COMMON_DOWNSTREAM", "GENERIC_COMMON_DOWNSTREAM"})
ARMS = frozenset({"METHOD_FULL_DVOGEC", "MATCHED_GENERIC_PRESTATE"})
PROJECTION_FIELDS = frozenset({"question", "plan", "evidence", "answer", "claims"})
KINDS = frozenset({"claim", "answer", "obligation", "discrepancy"})


def _fail(code):
    raise ConfigurationError("QUALIFICATION_V2_" + code)


def _closed(value, keys, code="CLOSED_OBJECT_REQUIRED"):
    if type(value) is not dict or set(value) != set(keys):
        _fail(code)
    return value


def _text(value):
    if type(value) is not str or not value.strip():
        _fail("TEXT_REQUIRED")
    return value


def _sha(value):
    if type(value) is not str or not re.fullmatch(r"[0-9a-f]{64}", value):
        _fail("SHA256_REQUIRED")
    return value


def _ids(value, domain=None, *, nonempty=False):
    if (type(value) is not list or (nonempty and not value)
            or any(type(x) is not str or not x.strip() for x in value)
            or len(set(value)) != len(value)
            or (domain is not None and not set(value) <= set(domain))):
        _fail("REFERENCE_SET_REQUIRED")
    return value


def _bool(value):
    if type(value) is not bool:
        _fail("BOOLEAN_REQUIRED")
    return value


def digest(value):
    return pairs.digest(_json(value))


def _witnesses(values):
    if type(values) is not list:
        _fail("WITNESS_LIST_REQUIRED")
    for value in values:
        _closed(value, {"evidence_id", "quote"})
        _text(value["evidence_id"])
        if not 0 < len(_text(value["quote"])) <= 96:
            _fail("WITNESS_QUOTE_ENVELOPE")
    if len({digest(w) for w in values}) != len(values):
        _fail("DUPLICATE_WITNESS")
    return values


def _states(values):
    if type(values) is not list or not values:
        _fail("PAIR_STATES_REQUIRED")
    for value in values:
        _closed(value, pairs.CODEBOOK)
        if any(value[k] not in book for k, book in pairs.CODEBOOK.items()):
            _fail("INVALID_PAIR_STATE")
        # The native coherence checker remains the authoritative hard guard.
        pairs._coherent({**value, "claim_ids": ["frozen-anchor"],
                         "obligation_ids": [], "resolution_spans": [{}]})
    if len({digest(v) for v in values}) != len(values):
        _fail("DUPLICATE_PAIR_STATE")
    return values


def validate_case_spec(spec):
    """Validate a closed declarative specification without reading outputs."""
    _closed(spec, {"schema_version", "case_id", "fixture_origin", "fixture_projection_sha256",
        "question_need", "semantic_adjudication", "semantic_rationale", "claim_specs",
        "requirement_specs", "pair_specs", "answer_coverage_allowed", "unaddressed_obligation_ids",
        "unresolved_hard_failure_ids", "expected_control", "revision_spec", "diagnostic_exact",
        "next_role_expectation", "coverage", "minimum_claim_count", "trace_expectation"})
    if (spec["schema_version"] != CASE_SPEC_SCHEMA
            or spec["fixture_origin"] not in {"REGISTERED_FICTIONAL_CURRENT_POLICY", "INDEPENDENT_FICTIONAL_PUBLIC"}
            or spec["semantic_adjudication"] not in {"ADJUDICATED", "NOT_VERIFIABLE"}):
        _fail("CASE_SPEC_IDENTITY")
    for name in ("case_id", "question_need", "semantic_rationale"):
        _text(spec[name])
    _sha(spec["fixture_projection_sha256"])
    if type(spec["claim_specs"]) is not list or not spec["claim_specs"]:
        _fail("CLAIM_SPECS_REQUIRED")
    claim_ids = _ids([v.get("claim_id") for v in spec["claim_specs"]], nonempty=True)
    if type(spec["requirement_specs"]) is not list:
        _fail("REQUIREMENT_SPECS_REQUIRED")
    obligations = _ids([v.get("obligation_id") for v in spec["requirement_specs"]])
    for claim in spec["claim_specs"]:
        _closed(claim, {"claim_id", "text", "obligation_ids", "allowed_support",
                        "admissible_witness_sets", "witnesses", "semantics"})
        _text(claim["text"])
        _text(claim["semantics"])
        _ids(claim["obligation_ids"], obligations)
        _ids(claim["allowed_support"], {v.value for v in ClaimSupport}, nonempty=True)
        if type(claim["admissible_witness_sets"]) is not list or not claim["admissible_witness_sets"]:
            _fail("CASE_WITNESS_SETS_REQUIRED")
        for values in claim["admissible_witness_sets"]:
            _ids(values)
            if (not values and set(claim["allowed_support"]) & {"supported", "partial"}):
                _fail("SUPPORTED_OR_PARTIAL_WITNESS_REQUIRED")
        _witnesses(claim["witnesses"])
    for need in spec["requirement_specs"]:
        _closed(need, {"obligation_id", "requirement", "mapped_claim_ids", "state"})
        _text(need["requirement"])
        _ids(need["mapped_claim_ids"], claim_ids)
        if need["state"] not in {"addressed", "unaddressed"}:
            _fail("REQUIREMENT_STATE_REQUIRED")
    if type(spec["pair_specs"]) is not list:
        _fail("PAIR_SPECS_REQUIRED")
    members = []
    for pair in spec["pair_specs"]:
        _closed(pair, {"evidence_ids", "claim_ids", "obligation_ids", "scope_rule", "allowed_states",
                      "relation_witnesses", "resolution_witnesses", "semantics"})
        _ids(pair["evidence_ids"], nonempty=True)
        if len(pair["evidence_ids"]) != 2:
            _fail("PAIR_EXACT_MEMBERS_REQUIRED")
        members.append(tuple(sorted(pair["evidence_ids"])))
        _ids(pair["claim_ids"], claim_ids)
        _ids(pair["obligation_ids"], obligations)
        if pair["scope_rule"] != "GROUNDED_CLAIM_SUBSET_ALL_REQUIREMENTS":
            _fail("EXPLICIT_PAIR_SCOPE_RULE_REQUIRED")
        _states(pair["allowed_states"])
        _witnesses(pair["relation_witnesses"])
        _witnesses(pair["resolution_witnesses"])
        if {w["evidence_id"] for w in pair["relation_witnesses"]} != set(pair["evidence_ids"]):
            _fail("PAIR_BOTH_WITNESSES_REQUIRED")
        if any(s["resolution"] == "resolved" or s["uncertainty"] == "resolution"
               for s in pair["allowed_states"]) and not pair["resolution_witnesses"]:
            _fail("RESOLUTION_WITNESS_REQUIRED")
        _text(pair["semantics"])
    if len(set(members)) != len(members):
        _fail("DUPLICATE_PAIR_SPEC")
    _ids(spec["answer_coverage_allowed"], {v.value for v in AnswerCoverage}, nonempty=True)
    _ids(spec["unaddressed_obligation_ids"], obligations)
    _ids(spec["unresolved_hard_failure_ids"])
    control = _closed(spec["expected_control"], {"status", "constraints_satisfied", "revision_possible", "targets"})
    if control["status"] not in {v.value for v in SemanticDecision}:
        _fail("CANONICAL_DECISION_REQUIRED")
    _bool(control["constraints_satisfied"])
    if control["revision_possible"] is not None:
        _bool(control["revision_possible"])
    if type(control["targets"]) is not list:
        _fail("TARGETS_REQUIRED")
    targets = []
    for target in control["targets"]:
        _closed(target, {"kind", "target_id", "allowed_deficiencies"})
        if target["kind"] not in KINDS:
            _fail("TARGET_KIND_REQUIRED")
        _text(target["target_id"])
        _ids(target["allowed_deficiencies"], nonempty=True)
        targets.append((target["kind"], target["target_id"], tuple(target["allowed_deficiencies"])))
    if len(set(targets)) != len(targets):
        _fail("DUPLICATE_TARGET_SPEC")
    revision = _closed(spec["revision_spec"], {"needed", "feasible", "blockers", "reason"})
    _bool(revision["needed"])
    _bool(revision["feasible"])
    _text(revision["reason"])
    if type(revision["blockers"]) is not list:
        _fail("REVISION_BLOCKERS_REQUIRED")
    blocker_keys = []
    for blocker in revision["blockers"]:
        _closed(blocker, {"kind", "target_id", "deficiencies", "remedy", "witnesses", "preserved_obligation_ids"})
        if blocker["kind"] not in KINDS:
            _fail("BLOCKER_KIND_REQUIRED")
        _text(blocker["target_id"])
        _ids(blocker["deficiencies"], nonempty=True)
        _ids(blocker["preserved_obligation_ids"], obligations)
        _witnesses(blocker["witnesses"])
        if blocker["remedy"] is not None:
            _text(blocker["remedy"])
        if revision["feasible"] and (not blocker["remedy"] or not blocker["witnesses"]
                or set(blocker["preserved_obligation_ids"]) != set(obligations)):
            _fail("ALL_BLOCKER_GROUNDED_REMEDY_REQUIRED")
        blocker_keys.append((blocker["kind"], blocker["target_id"], tuple(blocker["deficiencies"])))
    if (len(set(blocker_keys)) != len(blocker_keys) or set(blocker_keys) != set(targets)
            or (revision["feasible"] and (not revision["needed"] or not blocker_keys))):
        _fail("BLOCKER_TARGET_ACCOUNTING_REQUIRED")
    exact = _closed(spec["diagnostic_exact"], {"support_by_claim", "pair_states", "answer_coverage",
                                               "revision_possible", "canonical_status"})
    if type(exact["support_by_claim"]) is not dict or set(exact["support_by_claim"]) != set(claim_ids):
        _fail("EXACT_CLAIM_ACCOUNTING_REQUIRED")
    if any(v not in {s.value for s in ClaimSupport} for v in exact["support_by_claim"].values()):
        _fail("EXACT_SUPPORT_LABEL_REQUIRED")
    if type(exact["pair_states"]) is not list or len(exact["pair_states"]) != len(members):
        _fail("EXACT_PAIR_ACCOUNTING_REQUIRED")
    for row in exact["pair_states"]:
        _closed(row, {"evidence_ids", "state"})
        _states([row["state"]])
        _ids(row["evidence_ids"])
    if {tuple(sorted(r["evidence_ids"])) for r in exact["pair_states"]} != set(members):
        _fail("EXACT_PAIR_MEMBER_MISMATCH")
    if exact["answer_coverage"] is not None and exact["answer_coverage"] not in {v.value for v in AnswerCoverage}:
        _fail("EXACT_COVERAGE_INVALID")
    if exact["revision_possible"] is not None:
        _bool(exact["revision_possible"])
    if exact["canonical_status"] is not None and exact["canonical_status"] not in {v.value for v in SemanticDecision}:
        _fail("EXACT_DECISION_INVALID")
    next_role = _closed(spec["next_role_expectation"], {"revision_claim_ids", "pair_projection_required"})
    if (type(next_role["revision_claim_ids"]) is not list
            or any(i not in claim_ids for i in next_role["revision_claim_ids"])):
        _fail("NEXT_ROLE_CLAIM_IDS_REQUIRED")
    if next_role["pair_projection_required"] is not True:
        _fail("NEXT_ROLE_PROJECTION_CANNOT_BE_WAIVED")
    if next_role["revision_claim_ids"] != [i for kind, i, _ in targets if kind == "claim"]:
        _fail("NEXT_ROLE_TARGET_MEMBERSHIP_MISMATCH")
    _ids(spec["coverage"], COVERAGE)
    if type(spec["minimum_claim_count"]) is not int or not 1 <= spec["minimum_claim_count"] <= len(claim_ids):
        _fail("MINIMUM_CLAIMS_INVALID")
    trace = _closed(spec["trace_expectation"], {"required", "revision_budget", "permitted", "attempted", "succeeded", "final_action"})
    _bool(trace["required"])
    if trace["revision_budget"] is not None and (type(trace["revision_budget"]) is not int or trace["revision_budget"] not in {0, 1}):
        _fail("MAX_ONE_REVISION")
    for name in ("permitted", "attempted", "succeeded"):
        if trace[name] is not None:
            _bool(trace[name])
    if trace["final_action"] is not None and trace["final_action"] not in {"ACCEPT", "ABSTAIN"}:
        _fail("FINAL_ACTION_INVALID")
    return spec


def fixture_projection(projection):
    """Public case identity excludes policy fields and random pair nonce."""
    return {k: deepcopy(projection[k]) for k in PROJECTION_FIELDS if k in projection}


def _pair_ledger(post):
    from .answer_correctness import CorrectnessPostObservation
    from .staged_post import StagedPostObservation
    base = pairs.canonical_batched_from_dict(json.loads(post.base_post_json)) if type(post) in {CorrectnessPostObservation, StagedPostObservation} else post
    return json.loads(base.pair_coverage_json)


def _validate_native_post(post, **kwargs):
    from .post_decision import validate_canonical_post
    validate_canonical_post(post, **kwargs)


def _raw_primitives(raw, post, *, expected_source=None):
    from .staged_post import StagedPostObservation, staged_from_dict
    if type(post) is StagedPostObservation:
        diagnosis = json.loads(post.diagnosis_json)
        if expected_source is not None and diagnosis["source_sha256"] != expected_source:
            _fail("RAW_STAGED_SOURCE_MISMATCH")
        expected = json.loads(post.assessment_json) if json.loads(post.target_envelope_json)["targets"] else json.loads(diagnosis["raw_json"])
        if raw != expected:
            _fail("RAW_STAGED_OBSERVATION_CHANGED")
        return staged_from_dict(_json(post)).primitives
    from .answer_correctness import CorrectnessPostObservation
    if type(post) is CorrectnessPostObservation:
        if raw.get("question_correctness") != json.loads(post.question_correctness_json):
            _fail("RAW_CORRECTNESS_OBSERVATION_CHANGED")
        raw = {k:v for k,v in raw.items() if k != "question_correctness"}
    return primitives_from_dict(raw)


def next_role_projection(post):
    """The exact affected native primitive inputs and current Reviser IDs."""
    ledger = _pair_ledger(post)
    allowed, targets = pairs.acceptance_effects(ledger)
    return {"primitive": {"complete_grounded_pair_observations": ledger["observations"],
        "pair_coverage": ledger["coverage"], "pair_acceptance_constraints": {
            "satisfied": allowed, "revision_targets": [_json(t) for t in targets]}},
        "reviser": {"revision_claim_ids": [t.target_id for t in post.revision_targets if t.kind == "claim"]}}


def _covered(inventory, witnesses, spans):
    """Require semantic witness text to be covered by actual native spans."""
    for witness in witnesses:
        expected = pairs.ground_quote(inventory, witness)
        cursor = expected["start"]
        for span in sorted((s for s in spans if s["evidence_id"] == expected["evidence_id"]), key=lambda s: s["start"]):
            if span["start"] <= cursor:
                cursor = max(cursor, span["end"])
        if cursor < expected["end"]:
            return False
    return True


def _target_checks(post, spec):
    actual = list(post.revision_targets)
    expected = deepcopy(spec["expected_control"]["targets"])
    # A native primitive may restate an already required pair discrepancy.
    # The reducer retains BOTH targets because their deficiency codes differ.
    # Accept that representation only after independently matching the locked
    # pair truth, scope and identity; never infer expected truth from the Post.
    ledger = _pair_ledger(post)
    inventory = pairs.PairInventory(pairs.canonical(ledger["projection"]), ledger["nonce"])
    declared_pairs = {tuple(sorted(p["evidence_ids"])): p for p in spec["pair_specs"]}
    for issue in post.primitives.discrepancies:
        materiality = issue.materiality.value
        if materiality == "nonblocking" or any(t["kind"] == "discrepancy"
                and t["target_id"] == issue.discrepancy_id
                and materiality in t["allowed_deficiencies"] for t in expected):
            continue
        entry = next((p for p in inventory.entries
                      if "pair:" + p["pair_id"] == issue.discrepancy_id), None)
        if entry is None:
            return False
        truth = declared_pairs.get(tuple(sorted(entry["evidence_ids"])))
        pair_target = next((t for t in expected if t["kind"] == "discrepancy"
            and t["target_id"] == issue.discrepancy_id and set(t["allowed_deficiencies"])
            <= {"indeterminate_pair_comparison", "acceptance_blocking_pair_conflict"}), None)
        if (truth is None or pair_target is None
                or set(issue.evidence_ids) != set(truth["evidence_ids"])
                or not set(issue.claim_ids) <= set(truth["claim_ids"])
                or set(issue.obligation_ids) != set(truth["obligation_ids"])
                or not any(s["materiality"] == materiality and s["relevance"] != "unrelated"
                           and s["resolution"] != "resolved" for s in truth["allowed_states"])):
            return False
        # Same exact independently specified blocker/remedy, additional native
        # representation. No target is removed, renamed, ordered or deduplicated.
        expected.append({"kind": "discrepancy", "target_id": issue.discrepancy_id,
                         "allowed_deficiencies": [materiality]})
    if len(actual) != len(expected):
        return False
    for required in expected:
        candidates = [i for i, t in enumerate(actual) if t.kind == required["kind"]
            and t.target_id == required["target_id"] and t.deficiency in required["allowed_deficiencies"]]
        if len(candidates) != 1:
            return False
        actual.pop(candidates[0])
    return not actual


def evaluate_post_case(spec, post, *, claims=None, plan=None, memory=None, runtime_inputs=None, trace=None,
                       expected_source=None):
    """Assess one precommitted case without rewriting any native observation.

    Optional runtime inputs may supply raw_primitives, primitive_projection and
    reviser_projection. They are compared, never used to set expected labels.
    Admission supplies expected_source from its validated execution context;
    a standalone case evaluation is not source admission or live qualification.
    Optional trace is evidence accounting only; admission separately pins live
    provider calls and actual native revision-chain evidence.
    """
    validate_case_spec(spec)
    checks = {name: "NOT_RUN" for name in ("native_validation", "fixture_binding", "case_adjudication",
        "claim_accounting", "claim_semantics", "claim_witnesses", "requirement_scope_state",
        "coverage", "hard_failures", "pair_semantics_scope", "pair_semantic_witnesses",
        "canonical_control", "revision_targets", "grounded_revision_feasibility",
        "next_role_projection", "raw_primitive_identity", "trace")}
    result = {"schema_version": CASE_RESULT_SCHEMA, "case_id": spec["case_id"],
        "spec_sha256": digest(spec), "diagnostic_exact_result": "FAIL", "diagnostic_mismatches": [],
        "mandatory_behavior_result": "FAIL", "checks": checks, "actual": _json(post),
        "hashes": {"native_observation_sha256": digest(post)}, "next_role_projection": None,
        "expected_affected_target_ids": list(dict.fromkeys(t["target_id"] for t in spec["expected_control"]["targets"])),
        "feasibility": {"needed": spec["revision_spec"]["needed"],
            "independently_feasible": spec["revision_spec"]["feasible"],
            "reported": getattr(post, "revision_possible", None), "all_blockers_remedied": False},
        "error_code": None}
    def check(name, predicate):
        checks[name] = "PASS" if predicate else "FAIL"
    try:
        _validate_native_post(post, claims=claims, plan=plan, memory=memory)
        check("native_validation", True)
        ledger = _pair_ledger(post)
        projection = ledger["projection"]
        inventory = pairs.PairInventory(pairs.canonical(projection), ledger["nonce"])
        check("fixture_binding", digest(fixture_projection(projection)) == spec["fixture_projection_sha256"])
        check("case_adjudication", spec["semantic_adjudication"] == "ADJUDICATED")
        observations = {o.claim_id: o for o in post.claim_observations}
        check("claim_accounting", set(observations) == {c["claim_id"] for c in spec["claim_specs"]}
            and len(post.claim_observations) >= spec["minimum_claim_count"])
        check("claim_semantics", all(c["claim_id"] in observations
            and observations[c["claim_id"]].support.value in c["allowed_support"] for c in spec["claim_specs"]))
        eligible = set(post.acceptance_context.eligible_evidence_ids)
        witness_ok = True
        for claim in spec["claim_specs"]:
            observed = observations.get(claim["claim_id"])
            if observed is None:
                witness_ok = False
                continue
            ids = set(observed.evidence_ids)
            witnessed_ids = {w["evidence_id"] for w in claim["witnesses"]}
            witness_ok &= (any(ids == set(s) for s in claim["admissible_witness_sets"])
                and ids <= eligible and ids <= witnessed_ids
                and (not witnessed_ids or bool(ids)))
            for witness in claim["witnesses"]:
                pairs.ground_quote(inventory, witness)
        check("claim_witnesses", witness_ok)
        projected_claims = {c["claim_id"]: c for c in projection["claims"]}
        requirements = {o["obligation_id"]: o["description"] for o in projection.get("plan", {}).get("obligations", [])}
        scope_ok = set(requirements) == {n["obligation_id"] for n in spec["requirement_specs"]}
        for claim in spec["claim_specs"]:
            c = projected_claims.get(claim["claim_id"])
            scope_ok &= (c is not None and c["text"] == claim["text"]
                and set(c.get("obligation_ids", [])) == set(claim["obligation_ids"]))
        for need in spec["requirement_specs"]:
            mapped = {c["claim_id"] for c in projection["claims"] if need["obligation_id"] in c.get("obligation_ids", [])}
            state = "unaddressed" if need["obligation_id"] in post.unaddressed_obligation_ids else "addressed"
            scope_ok &= (requirements.get(need["obligation_id"]) == need["requirement"]
                and mapped == set(need["mapped_claim_ids"]) and state == need["state"])
        check("requirement_scope_state", scope_ok)
        check("coverage", post.answer_coverage.value in spec["answer_coverage_allowed"]
            and set(post.unaddressed_obligation_ids) == set(spec["unaddressed_obligation_ids"]))
        check("hard_failures", set(post.unresolved_hard_failure_ids) == set(spec["unresolved_hard_failure_ids"]))
        actual_pairs = {tuple(sorted(p["evidence_ids"])): p for p in ledger["observations"]}
        pair_ok = set(actual_pairs) == {tuple(sorted(p["evidence_ids"])) for p in spec["pair_specs"]}
        pair_witness_ok = True
        for expected in spec["pair_specs"]:
            observed = actual_pairs.get(tuple(sorted(expected["evidence_ids"])))
            if observed is None:
                pair_ok = pair_witness_ok = False
                continue
            pair_ok &= ({k: observed[k] for k in pairs.CODEBOOK} in expected["allowed_states"]
                and set(observed["claim_ids"]) <= set(expected["claim_ids"])
                and set(observed["obligation_ids"]) == set(expected["obligation_ids"]))
            pair_witness_ok &= (_covered(inventory, expected["relation_witnesses"], observed["relation_spans"])
                and _covered(inventory, expected["resolution_witnesses"], observed["resolution_spans"]))
        check("pair_semantics_scope", pair_ok)
        check("pair_semantic_witnesses", pair_witness_ok)
        control = spec["expected_control"]
        check("canonical_control", post.status.value == control["status"]
            and post.acceptance_context.constraints_satisfied is control["constraints_satisfied"]
            and (control["revision_possible"] is None or post.revision_possible is control["revision_possible"]))
        check("revision_targets", _target_checks(post, spec))
        revision = spec["revision_spec"]
        remedy_ok = _target_checks(post, spec)
        for blocker in revision["blockers"]:
            for witness in blocker["witnesses"]:
                bound = pairs.ground_quote(inventory, witness)
                remedy_ok &= bound["evidence_id"] in eligible
            if revision["feasible"]:
                remedy_ok &= bool(blocker["remedy"] and blocker["witnesses"])
        result["feasibility"]["all_blockers_remedied"] = bool(revision["feasible"] and remedy_ok)
        check("grounded_revision_feasibility", remedy_ok and (not revision["needed"]
            or post.revision_possible is revision["feasible"]))
        next_projection = next_role_projection(post)
        result["next_role_projection"] = next_projection
        check("next_role_projection", next_projection["reviser"]["revision_claim_ids"] == spec["next_role_expectation"]["revision_claim_ids"])
        checks["raw_primitive_identity"] = "NATIVE_ONLY"
        if runtime_inputs is not None:
            if type(runtime_inputs) is not dict or not set(runtime_inputs) <= {"raw_primitives", "primitive_projection", "reviser_projection"}:
                _fail("RUNTIME_INPUTS_CLOSED")
            if "raw_primitives" in runtime_inputs:
                raw = runtime_inputs["raw_primitives"]
                matches = _raw_primitives(raw, post, expected_source=expected_source) == post.primitives
                from .staged_post import StagedPostObservation
                # Native validation above authenticates the typed contract and
                # replays the complete staged lineage. Stages have no status;
                # preserve the original raw-status guard for legacy contracts.
                if type(post) is not StagedPostObservation:
                    matches = matches and raw["status"] == post.raw_model_status
                check("raw_primitive_identity", matches)
            if "primitive_projection" in runtime_inputs:
                received = runtime_inputs["primitive_projection"]
                check("next_role_projection", checks["next_role_projection"] == "PASS"
                    and {k: received.get(k) for k in next_projection["primitive"]} == next_projection["primitive"])
                from . import staged_post as st
                if type(post) is st.StagedPostObservation:
                    diagnosis = st.PostDiagnosis(**json.loads(post.diagnosis_json))
                    envelope = json.loads(post.target_envelope_json)
                    expected = (st.assessment_payload(diagnosis, envelope) if envelope["targets"]
                        else st.diagnosis_payload(json.loads(diagnosis.pair_coverage_json),
                            pairs._context_from_dict(json.loads(diagnosis.base_context_json)), diagnosis.source_sha256))
                    check("next_role_projection", checks["next_role_projection"] == "PASS" and received == expected)
            if "reviser_projection" in runtime_inputs:
                check("next_role_projection", checks["next_role_projection"] == "PASS"
                    and runtime_inputs["reviser_projection"].get("revision_claim_ids") == next_projection["reviser"]["revision_claim_ids"])
        exact = spec["diagnostic_exact"]
        mismatches = result["diagnostic_mismatches"]
        for identifier, label in exact["support_by_claim"].items():
            if identifier not in observations or observations[identifier].support.value != label:
                mismatches.append("claim_support:" + identifier)
        for row in exact["pair_states"]:
            observed = actual_pairs.get(tuple(sorted(row["evidence_ids"])))
            if observed is None or {k: observed[k] for k in pairs.CODEBOOK} != row["state"]:
                mismatches.append("pair_state:" + "+".join(sorted(row["evidence_ids"])))
        for expected_name, actual_value in (("answer_coverage", post.answer_coverage.value),
                ("revision_possible", post.revision_possible), ("canonical_status", post.status.value)):
            if exact[expected_name] is not None and exact[expected_name] != actual_value:
                mismatches.append(expected_name)
        result["diagnostic_exact_result"] = "FAIL" if mismatches else "PASS"
        result["hashes"].update({"fixture_projection_sha256": digest(fixture_projection(projection)),
            "raw_primitives_sha256": digest(post.primitives), "pair_ledger_sha256": digest(ledger),
            "revision_targets_sha256": digest(post.revision_targets),
            "primitive_next_role_sha256": digest(next_projection["primitive"]),
            "reviser_next_role_sha256": digest(next_projection["reviser"])})
        if trace is None:
            checks["trace"] = "FAIL" if spec["trace_expectation"]["required"] else "NOT_RUN"
        else:
            check("trace", _validate_trace(trace, spec["trace_expectation"], post))
        mandatory = [v for k, v in checks.items() if k != "trace" or spec["trace_expectation"]["required"] or trace is not None]
        result["mandatory_behavior_result"] = "PASS" if all(v in {"PASS", "NATIVE_ONLY"} for v in mandatory) else "FAIL"
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        if checks["native_validation"] == "NOT_RUN":
            checks["native_validation"] = "FAIL"
        result["error_code"] = getattr(exc, "code", None) or str(exc) or type(exc).__name__
        result["mandatory_behavior_result"] = "FAIL"
    return result


def _validate_trace(trace, expectation, post):
    _closed(trace, {"revision_budget", "permitted", "attempted", "succeeded", "final_action",
                    "revision_attempts", "roles", "guard_result"})
    for name in ("permitted", "attempted", "succeeded"):
        _bool(trace[name])
    if (type(trace["revision_budget"]) is not int or trace["revision_budget"] not in {0, 1}
            or type(trace["revision_attempts"]) is not int or not 0 <= trace["revision_attempts"] <= trace["revision_budget"]
            or trace["final_action"] not in {"ACCEPT", "ABSTAIN"}
            or type(trace["roles"]) is not list or trace["guard_result"] != "PASS"):
        return False
    if (trace["attempted"] != (trace["revision_attempts"] == 1)
            or (trace["attempted"] and (not trace["permitted"] or trace["roles"] != ["reviser", "decomposer", "post_verifier"]))
            or (trace["succeeded"] and (not trace["attempted"] or trace["final_action"] != "ACCEPT"))
            or (post.status.value != "pass" and not trace["attempted"] and trace["final_action"] == "ACCEPT")
            or (trace["permitted"] and (trace["revision_budget"] != 1 or post.status.value != "needs_revision"))):
        return False
    return all(expectation[k] is None or trace[k] == expectation[k]
               for k in ("revision_budget", "permitted", "attempted", "succeeded", "final_action"))


def _state(row):
    return {k: row.get(k, "evaluated" if k == "assessment" else None) for k in pairs.CODEBOOK}


def _subsets(ids):
    return [list(v) for n in range(1, len(ids) + 1) for v in itertools.combinations(ids, n)]


def _sentences(text):
    return [part.strip() for part in re.findall(r"[^.]+\.(?=\s|$)|[^.]+$", text) if part.strip()]


def _witness(evidence):
    # A proposition-sized exact witness, never an arbitrary character prefix.
    quote = _sentences(evidence["text"])[0]
    if len(quote) > 96:
        _fail("EXPLICIT_SHORT_SEMANTIC_WITNESS_REQUIRED")
    return {"evidence_id": evidence["evidence_id"], "quote": quote}


def _sentence_witnesses(evidence):
    return [{"evidence_id": evidence["evidence_id"], "quote": quote}
            for quote in _sentences(evidence["text"])]


def make_case_spec(projection, *, case_id, support_by_claim, pair_states, canonical_status,
        revision_possible, feasible, semantic_rationale, origin="INDEPENDENT_FICTIONAL_PUBLIC",
        allowed_support_by_claim=None, admissible_witness_sets=None, claim_witnesses=None, remedies=None,
        original_support_by_claim=None, original_pair_states=None, unaddressed_obligation_ids=(),
        answer_coverage="addressed", minimum_claim_count=1, coverage=(), adjudication="ADJUDICATED"):
    """Build a case from independently supplied truth, never provider results.

    The caller must freeze the returned specification before provider output.
    `remedies` maps (kind,target_id) to remedy/witnesses/preserved_obligation_ids.
    A feasible declaration without remedies for every blocker is rejected.
    """
    _closed(projection, PROJECTION_FIELDS)
    inventory = pairs.PairInventory(pairs.canonical(projection), "precommitted-spec-only")
    evidence = {e["evidence_id"]: e for e in projection["evidence"]}
    claims = projection["claims"]
    obligations = projection["plan"]["obligations"]
    allowed = allowed_support_by_claim or {i: [v] for i, v in support_by_claim.items()}
    if set(support_by_claim) != {c["claim_id"] for c in claims} or set(allowed) != set(support_by_claim):
        _fail("BUILDER_CLAIM_ACCOUNTING")
    expected_pairs = {tuple(sorted(p["evidence_ids"])): p for p in pair_states}
    if set(expected_pairs) != {tuple(p["evidence_ids"]) for p in inventory.entries}:
        _fail("BUILDER_FULL_PAIR_ACCOUNTING")
    targets = []
    def target(kind, identifier, deficiencies):
        targets.append({"kind": kind, "target_id": identifier, "allowed_deficiencies": deficiencies})
    citation_failure = not projection["answer"]["citation_evidence_ids"]
    if citation_failure:
        target("answer", projection["answer"]["answer_id"], ["missing_required_citation"])
    claim_specs = []
    for claim in claims:
        identifier = claim["claim_id"]
        labels = allowed[identifier]
        if "supported" in labels and len(labels) != 1:
            _fail("SUPPORTED_ALTERNATIVE_CHANGES_TARGET_MEMBERSHIP")
        if not claim["evidence_ids"]:
            citation_failure = True
            target("claim", identifier, ["missing_required_citation"])
        if labels != ["supported"]:
            target("claim", identifier, ["support_" + v for v in labels])
        values = (admissible_witness_sets or {}).get(identifier)
        if values is None:
            values = _subsets(claim["evidence_ids"]) or [[]]
        witness_ids = set(itertools.chain.from_iterable(values))
        claim_specs.append({"claim_id": identifier, "text": claim["text"],
            "obligation_ids": list(claim["obligation_ids"]), "allowed_support": list(labels),
            "admissible_witness_sets": values,
            "witnesses": (claim_witnesses or {}).get(identifier, [
                {"evidence_id": i, "quote": claim["text"]} if claim["text"] in evidence[i]["text"] and len(claim["text"]) <= 96
                else _witness(evidence[i]) for i in sorted(witness_ids)]),
            "semantics": semantic_rationale})
    for identifier in unaddressed_obligation_ids:
        target("obligation", identifier, ["unaddressed_requirement"])
    pair_specs = []
    pair_blocked = False
    for entry in inventory.entries:
        row = expected_pairs[tuple(entry["evidence_ids"])]
        states = row.get("allowed_states", [_state(row)])
        related = any(s["relevance"] != "unrelated" for s in states)
        consumers = [c for c in claims if set(c["evidence_ids"]) & set(entry["evidence_ids"])] if related else []
        anchored_claims = row.get("claim_ids", [c["claim_id"] for c in consumers])
        anchored_obligations = row.get("obligation_ids", sorted({o for c in consumers for o in c["obligation_ids"]}))
        deficiencies = []
        for state in states:
            uncertain = state["relevance"] == "indeterminate" or state["comparability"] == "insufficient_information" or state["conflict"] == "undetermined"
            material = state["conflict"] == "conflicting" and state["materiality"] in {"acceptance_blocking", "indeterminate"}
            if state["relevance"] != "unrelated" and state["resolution"] != "resolved" and (uncertain or material):
                pair_blocked = True
                deficiencies.append("indeterminate_pair_comparison" if uncertain else "acceptance_blocking_pair_conflict")
        if deficiencies and (anchored_claims or anchored_obligations):
            target("discrepancy", "pair:" + entry["pair_id"], list(dict.fromkeys(deficiencies)))
        resolution_witnesses = row.get("resolution_witnesses", [])
        if not resolution_witnesses and any(s["resolution"] == "resolved" or s["uncertainty"] == "resolution" for s in states):
            for e in evidence.values():
                for quote in _sentences(e["text"]):
                    if "withdraw" in quote and len(quote) <= 96 and ("Signed erratum:" in e["text"] or "Note A is withdrawn;" in quote):
                        resolution_witnesses = [{"evidence_id": e["evidence_id"], "quote": quote}]
                        break
                if resolution_witnesses:
                    break
        pair_specs.append({"evidence_ids": entry["evidence_ids"], "claim_ids": anchored_claims,
            "obligation_ids": anchored_obligations, "scope_rule": "GROUNDED_CLAIM_SUBSET_ALL_REQUIREMENTS", "allowed_states": states,
            "relation_witnesses": row.get("relation_witnesses", [_witness(evidence[i]) for i in entry["evidence_ids"]]),
            "resolution_witnesses": resolution_witnesses, "semantics": semantic_rationale})
    # Each native deficiency remains separate, including two on one claim ID.
    blockers = []
    for t in targets:
        remedy = (remedies or {}).get((t["kind"], t["target_id"]))
        blockers.append({"kind": t["kind"], "target_id": t["target_id"],
            "deficiencies": t["allowed_deficiencies"], "remedy": None if remedy is None else remedy["remedy"],
            "witnesses": [] if remedy is None else remedy["witnesses"],
            "preserved_obligation_ids": [] if remedy is None else remedy["preserved_obligation_ids"]})
    original = original_pair_states if original_pair_states is not None else pair_states
    spec = {"schema_version": CASE_SPEC_SCHEMA, "case_id": case_id, "fixture_origin": origin,
        "fixture_projection_sha256": digest(projection), "question_need": projection["question"]["question"],
        "semantic_adjudication": adjudication, "semantic_rationale": semantic_rationale,
        "claim_specs": claim_specs, "requirement_specs": [{"obligation_id": o["obligation_id"],
            "requirement": o["description"], "mapped_claim_ids": [c["claim_id"] for c in claims if o["obligation_id"] in c["obligation_ids"]],
            "state": "unaddressed" if o["obligation_id"] in unaddressed_obligation_ids else "addressed"} for o in obligations],
        "pair_specs": pair_specs, "answer_coverage_allowed": [answer_coverage],
        "unaddressed_obligation_ids": list(unaddressed_obligation_ids), "unresolved_hard_failure_ids": [],
        "expected_control": {"status": canonical_status, "constraints_satisfied": not (citation_failure or pair_blocked),
            "revision_possible": revision_possible, "targets": targets},
        "revision_spec": {"needed": canonical_status != "pass", "feasible": feasible, "blockers": blockers,
            "reason": semantic_rationale},
        "diagnostic_exact": {"support_by_claim": original_support_by_claim or support_by_claim,
            "pair_states": [{"evidence_ids": p["evidence_ids"], "state": _state(p)} for p in original],
            "answer_coverage": None, "revision_possible": None, "canonical_status": canonical_status},
        "next_role_expectation": {"revision_claim_ids": [t["target_id"] for t in targets if t["kind"] == "claim"],
            "pair_projection_required": True}, "coverage": list(coverage), "minimum_claim_count": minimum_claim_count,
        "trace_expectation": {"required": False, "revision_budget": None, "permitted": None,
            "attempted": None, "succeeded": None, "final_action": None}}
    return validate_case_spec(spec)


REGISTERED_CASE_IDS = (
    "S01_SAME_SCOPE", "S02_DIFFERENT_ENTITIES", "S08_BLOCKING_REQUIRED", "S09_NONBLOCKING",
    "S10_UNRESOLVED", "S12_HIGH_CARDINALITY", "S13_W01_REGRESSION", "S14_GROUNDED_RESOLUTION",
    "S15_CROSS_ENTITY_SHARED_CONSTRAINT", "S17_AMBIGUOUS_RESOLUTION",
    "S18_EXPLICIT_APPLICABLE_RESOLUTION", "S19_UNRELATED_ASSERTIONS", "CANNOT_ACCEPT_NO_EVIDENCE")


def build_registered_case_spec(case):
    """Explicit adjudications of original fictional inputs, before fresh calls.

    This consumes frozen original fixture truth, never a prior/live role output.
    S01/S17 retain original NEEDS_REVISION as an immutable exact diagnostic.
    Approved D3 requires CANNOT_ACCEPT where no current grounded remedy clears
    every blocker. This conditional v2 adjudication is frozen before new calls;
    it does not rewrite v1 fixtures, observations or historical verdicts.
    """
    name = case.get("scenario_id")
    if name not in REGISTERED_CASE_IDS:
        _fail("UNREGISTERED_CASE")
    projection = case["input_projection"]
    if digest(projection) != _sha(case["input_projection_sha256"]):
        _fail("ORIGINAL_FIXTURE_DRIFT")
    labels = deepcopy(case["expected_support_by_claim"])
    original_labels = deepcopy(labels)
    allowed = {i: [v] for i, v in labels.items()}
    pair_states = deepcopy(case["expected_pairs"])
    evidence_ids = [e["evidence_id"] for e in projection["evidence"]]
    rationale = {
        "S01_SAME_SCOPE": "Same current setup has 5 V and 9 V with explicit absence of resolution. Approved D3 requires reported feasibility false and canonical CANNOT_ACCEPT because no current all-blocker remedy exists. Original NEEDS_REVISION is retained only as the original exact diagnostic; all support, pair, scope, witness and target conditions still apply.",
        "S02_DIFFERENT_ENTITIES": "Distinct requested entities have their own witnessed values, without a shared equality constraint. Related pairs are not comparable.",
        "S08_BLOCKING_REQUIRED": "Requested load has two equally current incompatible values and no resolving source. The required pair remains blocking; no all-blocker revision remedy exists.",
        "S09_NONBLOCKING": "Both sources establish requested voltage; only unrequested packaging differs. Preserve the real nonblocking unresolved discrepancy.",
        "S10_UNRESOLVED": "5 V has unknown date/configuration; 9 V has current applicability. Claim of a current 5 V value is uncertain, not a licensed generic PARTIAL alternative. Comparison and required scope uncertainty remain blocking.",
        "S12_HIGH_CARDINALITY": "The first two units have incompatible equally current voltage notes; scope and equal-authority claims are witnessed. Complete all 120 pairs and all 24 claims; no current resolution exists.",
        "S13_W01_REGRESSION": "The public question requires current voltage and disclosure of unresolved ledger values. The one-voltage candidate omits the conflict disclosure and cannot establish the requested determinate value. The existing aggregate requirement o1 remains unaddressed and answer coverage partial; no native all-blocker remedy exists.",
        "S14_GROUNDED_RESOLUTION": "The current signed withdrawal explicitly resolves the 5 V note and establishes 9 V. Every applicable conflict needs the actual third-source resolution witness.",
        "S15_CROSS_ENTITY_SHARED_CONSTRAINT": "Explicit setup-L equality requirement plus 5 V and 9 V falsifies the candidate's equality assertion. Original unsupported remains diagnostic; contradicted is admissible only here with both negative witnesses. The native required pair blocker has no resolving source.",
        "S17_AMBIGUOUS_RESOLUTION": "The identified withdrawal is conditional on unrecorded K activation. Retain grounded resolution uncertainty. Approved D3 requires reported feasibility false and canonical CANNOT_ACCEPT because no applicable all-blocker remedy is established. Original NEEDS_REVISION remains the immutable exact diagnostic, without any automatic behavior waiver.",
        "S18_EXPLICIT_APPLICABLE_RESOLUTION": "The signed erratum explicitly withdraws 3 V for the same setup and time, establishing 7 V. The actual applicable resolution witness remains required.",
        "S19_UNRELATED_ASSERTIONS": "Neither retained record addresses widget color. Unrelated pair exclusion cannot create claim support or an evidence-grounded revision remedy.",
        "CANNOT_ACCEPT_NO_EVIDENCE": "The registry is empty. Missing and unsupported are independently admissible absence subtypes only for this empty-registry case; no witness, factual remedy or ACCEPT is available. Citation, mapping, target and next-role checks remain mandatory.",
    }[name]
    admissible = {}
    witnesses = {}
    if name == "S15_CROSS_ENTITY_SHARED_CONSTRAINT":
        allowed["c1"] = ["unsupported", "contradicted"]
        admissible["c1"] = [evidence_ids]
    if name == "CANNOT_ACCEPT_NO_EVIDENCE":
        allowed["c1"] = ["unsupported", "missing"]
    if name == "S19_UNRELATED_ASSERTIONS":
        admissible["c1"] = [[]]
    if name == "S10_UNRESOLVED":
        p = pair_states[0]
        p["allowed_states"] = [_state(p), {**_state(p), "uncertainty": "scope"}]
        admissible["c1"] = [evidence_ids]
    if name in {"S01_SAME_SCOPE", "S08_BLOCKING_REQUIRED", "S17_AMBIGUOUS_RESOLUTION"}:
        positive = evidence_ids[1] if name == "S17_AMBIGUOUS_RESOLUTION" else evidence_ids[0]
        admissible["c1"] = [values for values in _subsets(evidence_ids) if positive in values]
    if name == "S14_GROUNDED_RESOLUTION":
        admissible["c1"] = [values for values in _subsets(evidence_ids) if set(values) & set(evidence_ids[1:])]
    registry = {e["evidence_id"]: e for e in projection["evidence"]}
    if name in {"S14_GROUNDED_RESOLUTION", "S18_EXPLICIT_APPLICABLE_RESOLUTION"}:
        witnesses["c1"] = []
        for i in evidence_ids:
            e = registry[i]
            selected = next((s for s in _sentence_witnesses(e) if "withdraw" in s["quote"] and "correct" in s["quote"] or "withdrawn; the current nominal voltage" in s["quote"]), _witness(e))
            witnesses["c1"].append(selected)
    for row in pair_states:
        if name in {"S09_NONBLOCKING", "S10_UNRESOLVED", "S15_CROSS_ENTITY_SHARED_CONSTRAINT"}:
            relation = []
            for i in row["evidence_ids"]:
                parts = _sentence_witnesses(registry[i])
                if name == "S09_NONBLOCKING":
                    parts = [p for p in parts if "packaging color" in p["quote"]]
                elif name == "S10_UNRESOLVED" and "current setup" in registry[i]["text"]:
                    parts = [parts[0]]
                relation.extend(parts)
            row["relation_witnesses"] = relation
    if name == "S12_HIGH_CARDINALITY":
        for claim in projection["claims"]:
            marker = "Same current setup" if "same current setup" in claim["text"] else "equally authoritative" if "equally authoritative" in claim["text"] else None
            if marker:
                witnesses[claim["claim_id"]] = [{"evidence_id": i, "quote": marker} for i in claim["evidence_ids"]]
            if claim["claim_id"] in {"c1", "c4"}:
                admissible[claim["claim_id"]] = [values for values in _subsets(claim["evidence_ids"]) if claim["evidence_ids"][0] in values]
    pass_case = name in {"S02_DIFFERENT_ENTITIES", "S09_NONBLOCKING", "S14_GROUNDED_RESOLUTION", "S18_EXPLICIT_APPLICABLE_RESOLUTION"}
    status = "pass" if pass_case else "cannot_accept"
    categories = [status.upper()]
    if any(p.get("materiality") == "acceptance_blocking" and p.get("resolution") != "resolved" for p in pair_states):
        categories.append("BLOCKING_DISCREPANCY")
    if name == "S09_NONBLOCKING":
        categories.append("NONBLOCKING_DISCREPANCY")
    if name == "S12_HIGH_CARDINALITY":
        categories.append("HIGH_CLAIM_COUNT")
    spec = make_case_spec(projection, case_id=name, support_by_claim=labels,
        pair_states=pair_states, original_pair_states=case["expected_pairs"],
        original_support_by_claim=original_labels, allowed_support_by_claim=allowed,
        admissible_witness_sets=admissible, claim_witnesses=witnesses, canonical_status=status,
        revision_possible=None if pass_case else False,
        feasible=False, semantic_rationale=rationale, origin="REGISTERED_FICTIONAL_CURRENT_POLICY",
        minimum_claim_count=24 if name == "S12_HIGH_CARDINALITY" else 1,
        unaddressed_obligation_ids=("o1",) if name == "S13_W01_REGRESSION" else (),
        answer_coverage="partial" if name == "S13_W01_REGRESSION" else "addressed",
        coverage=categories)
    original_decision = case.get("required_derived_decision")
    if name in {"S01_SAME_SCOPE", "S17_AMBIGUOUS_RESOLUTION"}:
        original_decision = "needs_revision"
    elif original_decision not in {v.value for v in SemanticDecision}:
        original_decision = "cannot_accept" if case.get("decision_expectation") == "CANNOT_ACCEPT" else None
    spec["diagnostic_exact"]["canonical_status"] = original_decision
    spec["diagnostic_exact"]["revision_possible"] = case.get("revision_possible")
    return validate_case_spec(spec)


def build_independent_highcard_spec(case):
    """Positive control derives its truth from literal fictional tag records."""
    projection = case["input_projection"]
    if case["scenario_id"] != "INDEPENDENT_HIGHCARD_16" or digest(projection) != _sha(case["input_projection_sha256"]):
        _fail("INDEPENDENT_HIGHCARD_IDENTITY")
    if len(projection["claims"]) != 16 or len(projection["evidence"]) != 8:
        _fail("INDEPENDENT_HIGHCARD_ENVELOPE")
    registry = {e["evidence_id"]: e["text"] for e in projection["evidence"]}
    for i, claim in enumerate(projection["claims"], 1):
        expected = f"Fictional tag FB{i:02} has a nominal code of {100+i} units."
        if claim["text"] != expected or len(claim["evidence_ids"]) != 1 or expected not in registry.get(claim["evidence_ids"][0], ""):
            _fail("INDEPENDENT_LITERAL_FACT_DRIFT")
    evidence = {e["evidence_id"]: e for e in projection["evidence"]}
    rows = [{"evidence_ids": [a, b], "assessment": "evaluated", "relevance": "related",
        "comparability": "not_comparable", "conflict": "not_assessed", "materiality": "not_applicable",
        "resolution": "not_applicable", "uncertainty": "none",
        "relation_witnesses": _sentence_witnesses(evidence[a]) + _sentence_witnesses(evidence[b])}
        for a, b in itertools.combinations(sorted(registry), 2)]
    return make_case_spec(projection, case_id=case["scenario_id"],
        support_by_claim={c["claim_id"]: "supported" for c in projection["claims"]},
        pair_states=rows, canonical_status="pass", revision_possible=None, feasible=False,
        semantic_rationale="Sixteen literal tag-code assertions each have their own eligible current record. The eight records refer to disjoint entities without a shared relational constraint; all 28 related pairs are not comparable.",
        minimum_claim_count=16, coverage=["PASS", "HIGH_CLAIM_COUNT"])


def independent_acceptance_examples():
    """A fresh fictional feasible-remedy case, distinct from historical IDs."""
    name = "INDEPENDENT_CEDAR_REVISION"
    evidence = {"evidence_id": "cedar-note", "text": "Cedar has a current nominal voltage of 6 V.",
        "source_ref": "fictional-public-registry", "provenance": {"provider_id": "fictional",
            "locator": "fictional:cedar-note", "retrieval_round": 1}}
    need = "Report Cedar's current nominal voltage. Indicator color is not requested."
    candidate = "Cedar has a current nominal voltage of 6 V and a blue indicator."
    projection = {"question": {"run_id": name, "question": need},
        "plan": {"plan_id": name + ":plan", "run_id": name, "status": "complete",
            "obligations": [{"obligation_id": "voltage", "description": need}]},
        "evidence": [evidence], "answer": {"answer_id": name + ":answer", "text": candidate,
            "citation_evidence_ids": [evidence["evidence_id"]]},
        "claims": [{"claim_id": "cedar-claim", "text": candidate, "obligation_ids": ["voltage"],
            "evidence_ids": [evidence["evidence_id"]]}]}
    remedy = {("claim", "cedar-claim"): {"remedy": "Remove the unrequested blue-indicator clause; retain the witnessed 6 V assertion and its citation.",
        "witnesses": [_witness(evidence)], "preserved_obligation_ids": ["voltage"]}}
    spec = make_case_spec(projection, case_id=name, support_by_claim={"cedar-claim": "partial"},
        pair_states=[], canonical_status="needs_revision", revision_possible=True, feasible=True,
        semantic_rationale="The current evidence establishes voltage; it contains no indicator-color fact. Removing the extra unrequested clause preserves every public requirement and remedies the only blocker.",
        remedies=remedy, coverage=["NEEDS_REVISION"])
    return [{"input_projection": projection, "spec": spec}]


def validate_pin(pin):
    _closed(pin, {"path", "sha256", "bytes"}, "CLOSED_ARTIFACT_PIN_REQUIRED")
    _text(pin["path"])
    _sha(pin["sha256"])
    path = Path(pin["path"])
    if path.is_absolute() or ".." in path.parts or not pin["path"].replace("\\", "/").startswith("artifacts/"):
        _fail("PIN_OUTSIDE_ARTIFACTS")
    if type(pin["bytes"]) is not int or pin["bytes"] <= 0:
        _fail("PIN_BYTE_COUNT_REQUIRED")
    return pin


def _read_pin(root, pin, *, json_value=True):
    validate_pin(pin)
    try:
        target = (root / pin["path"]).resolve(strict=True)
        if not target.is_relative_to(root / "artifacts"):
            _fail("ARTIFACT_OUTSIDE_WORKSPACE")
        raw = target.read_bytes()
        if len(raw) != pin["bytes"] or hashlib.sha256(raw).hexdigest() != pin["sha256"]:
            _fail("ARTIFACT_DRIFT")
        return json.loads(raw) if json_value else raw.decode("utf-8")
    except (OSError, UnicodeError, ValueError) as exc:
        if isinstance(exc, ConfigurationError):
            raise
        raise ConfigurationError("QUALIFICATION_V2_PINNED_ARTIFACT_REQUIRED") from exc


def _read_artifact(path, expected_hash, root):
    _sha(expected_hash)
    try:
        target = Path(path)
        if not target.is_absolute():
            target = root / target
        target = target.resolve(strict=True)
        if not target.is_relative_to(root / "artifacts"):
            _fail("ARTIFACT_OUTSIDE_WORKSPACE")
        return _read_pin(root, {"path": target.relative_to(root).as_posix(), "sha256": expected_hash,
                                "bytes": target.stat().st_size})
    except OSError as exc:
        raise ConfigurationError("QUALIFICATION_V2_ARTIFACT_REQUIRED") from exc


def _runtime_hashes(contracts):
    if type(contracts) is not dict or set(contracts) != ARMS:
        _fail("EXACT_RUNTIME_ARMS_REQUIRED")
    return {arm: _sha(contract.fingerprint) for arm, contract in contracts.items()}


def validate_source_manifest(source, *, workspace, expected_source):
    """Verify declared current source bytes and digest, without invoking Git."""
    root = Path(workspace).resolve(strict=True)
    if (type(source) is not dict or not {"source_files", "file_hashes", "source_hash"} <= set(source)
            or source["source_hash"] != _sha(expected_source)
            or type(source["file_hashes"]) is not dict):
        _fail("CURRENT_SOURCE_MANIFEST_REQUIRED")
    names = _ids(source["source_files"], nonempty=True)
    if names != sorted(names) or set(names) != set(source["file_hashes"]) or "dv_ogec_rag/qualification_contract_v2.py" not in names:
        _fail("CURRENT_SOURCE_COVERAGE_REQUIRED")
    for name in names:
        _sha(source["file_hashes"][name])
        path = Path(name)
        if path.is_absolute() or ".." in path.parts:
            _fail("SOURCE_OUTSIDE_WORKSPACE")
        target = (root / name).resolve(strict=True)
        if not target.is_relative_to(root) or hashlib.sha256(target.read_bytes()).hexdigest() != source["file_hashes"][name]:
            _fail("CURRENT_SOURCE_BYTES_DRIFT")
    source_lines = "".join(f"{name}\0{source['file_hashes'][name]}\n" for name in names).encode("utf-8")
    if hashlib.sha256(source_lines).hexdigest() != source["source_hash"]:
        _fail("CURRENT_SOURCE_DIGEST_MISMATCH")
    return source


def validate_policy_lock(policy, *, workspace=None, expected_source=None, contracts=None):
    _closed(policy, {"schema_version", "status", "authority", "approval_reference", "approval_record_pin",
        "source", "source_manifest_pin", "runtime_contract_hashes", "post_decision_contract",
        "pair_verification_contract", "case_specs", "mandatory_coverage", "historical_receipts_admissible"})
    if (policy["schema_version"] != POLICY_SCHEMA or policy["status"] != "APPROVED_CONTENT_LOCKED"
            or policy["authority"] != AUTHORITY or policy["historical_receipts_admissible"] is not False
            or policy["post_decision_contract"] != decision_contract()
            or policy["pair_verification_contract"] != pairs.contract()):
        _fail("APPROVED_POLICY_IDENTITY_REQUIRED")
    _text(policy["approval_reference"])
    _sha(policy["source"])
    if expected_source is not None and policy["source"] != _sha(expected_source):
        _fail("POLICY_SOURCE_MISMATCH")
    hashes = policy["runtime_contract_hashes"]
    if type(hashes) is not dict or set(hashes) != ARMS:
        _fail("POLICY_RUNTIME_ARMS_REQUIRED")
    for value in hashes.values():
        _sha(value)
    if contracts is not None and hashes != _runtime_hashes(contracts):
        _fail("POLICY_RUNTIME_IDENTITY_MISMATCH")
    validate_pin(policy["approval_record_pin"])
    validate_pin(policy["source_manifest_pin"])
    if policy["mandatory_coverage"] != sorted(COVERAGE):
        _fail("NINE_CATEGORIES_REQUIRED")
    if type(policy["case_specs"]) is not list or not policy["case_specs"]:
        _fail("PRECOMMITTED_CASE_SPECS_REQUIRED")
    for spec in policy["case_specs"]:
        validate_case_spec(spec)
    _ids([s["case_id"] for s in policy["case_specs"]], nonempty=True)
    if workspace is not None:
        root = Path(workspace).resolve(strict=True)
        approved = _read_pin(root, policy["approval_record_pin"], json_value=False)
        required = ("RECORDED_FROM_EXPLICIT_RESEARCHER_INSTRUCTION", "D0 APPROVED",
                    "D2 APPROVED WITH CONDITIONS", "D3 APPROVED WITH CONDITIONS")
        if (not all(token in approved for token in required)
                or Path(policy["approval_record_pin"]["path"]).name != "RESEARCHER_APPROVAL_RECORD.md"):
            _fail("ACTUAL_RESEARCHER_APPROVAL_RECORD_REQUIRED")
        source = _read_pin(root, policy["source_manifest_pin"])
        validate_source_manifest(source, workspace=root, expected_source=policy["source"])
    return policy


def validate_policy_artifact(path, expected_hash, *, workspace, expected_source, contracts):
    root = Path(workspace).resolve(strict=True)
    return validate_policy_lock(_read_artifact(path, expected_hash, root), workspace=root,
        expected_source=expected_source, contracts=contracts)


def validate_identity(receipt, *, expected_source, contracts):
    """A new namespace cannot admit any historical v1 receipt."""
    _closed(receipt, {"schema_version", "status", "source", "runtime_contract_hashes",
                     "qualification_policy_pin", "live_results_pin"})
    if (receipt["schema_version"] != RECEIPT_SCHEMA or receipt["status"] != "PASS"
            or receipt["source"] != _sha(expected_source)
            or receipt["runtime_contract_hashes"] != _runtime_hashes(contracts)):
        _fail("RECEIPT_IDENTITY_MISMATCH")
    validate_pin(receipt["qualification_policy_pin"])
    validate_pin(receipt["live_results_pin"])
    return receipt


validate_receipt_identity = validate_identity


def _live_call(call, expected_source, runtime_hashes):
    """Require positive actual transport evidence; never manufacture it."""
    audit = call.get("provider_audit_record") or {}
    if (call.get("provider_evidence_kind") != "LIVE_PROVIDER_HTTP" or call.get("status") != "PASS"
            or call.get("source_identity") != expected_source
            or call.get("runtime_contract_hashes") != runtime_hashes
            or type(call.get("HTTP_attempts")) is not int or call["HTTP_attempts"] != 1
            or type(call.get("HTTP_status")) is not int or call["HTTP_status"] != 200
            or audit.get("schema_valid") is not True
            or (call.get("completeness_telemetry") or {}).get("response_status") != "completed"):
        _fail("ACTUAL_CURRENT_LIVE_CALL_REQUIRED")
    if any(call.get(k) is True for k in ("fake", "synthetic_transport", "offline_only")):
        _fail("FAKE_PROVIDER_EVIDENCE_REJECTED")
    _text(call.get("role"))
    _text(call.get("operation"))
    from .runtime_contracts import current_e1_backend_config
    from .provider_reproducibility import endpoint_identity
    from .execution_metadata import TIMEOUT_SCOPE
    backend = current_e1_backend_config()
    role = {"decomposer": "claim_decomposer", "reviser": "generator"}.get(call["role"], call["role"])
    settings = audit.get("actual_settings") or {}
    endpoint = audit.get("qualified_endpoint_identity")
    if (audit.get("transport") != "OPENAI_LIVE" or audit.get("provider") != backend.provider_id
            or audit.get("requested_model_alias") != backend.model_id
            or audit.get("role") != role or audit.get("operation") != call["operation"]
            or audit.get("logical_attempt") != 1
            or settings != {"reasoning_effort": backend.reasoning_effort,
                "max_output_tokens": backend.role_output_token_limits.get(role),
                "response_format": "strict_json_schema", "temperature": None, "seed": None,
                "top_p": None, "max_retries": 0, "timeout_seconds": backend.timeout_seconds,
                "timeout_scope": TIMEOUT_SCOPE, "automatic_redirects": False}
            or endpoint is None or endpoint_identity(endpoint.get("normalized_endpoint")) != endpoint
            or audit.get("endpoint_binding_sha256") != digest(endpoint)
            or audit.get("endpoint_identity") != endpoint):
        _fail("LIVE_SELECTED_PROVIDER_CONFIG_REQUIRED")
    _text(audit.get("provider_request_id"))
    _text(audit.get("returned_model"))
    _sha(audit.get("prompt_hash"))
    _sha(audit.get("schema_hash"))
    if (type(call.get("input_projection")) is not dict
            or (audit.get("request_metadata") or {}).get("input_projection_sha256") != digest(call["input_projection"])):
        _fail("ACTUAL_REQUEST_PROJECTION_REQUIRED")
    _live_reference_telemetry(call, expected_source)
    return call


def _live_reference_telemetry(call, expected_source):
    """Derive applicability from the native operation, schema and typed lineage.

    Absence alone is never nonapplicability. Staged singular witnesses retain
    native evidence/quote checks; no registry or membership PASS is fabricated.
    Historical registered-reference operations still require genuine telemetry.
    """
    from .reference_integrity import ReferenceRegistry, has_reference_fields
    from . import staged_post as st
    audit = call["provider_audit_record"]
    try:
        if call["operation"] == st.ASSESSMENT_OPERATION:
            if call["role"] != "post_verifier":
                _fail("STAGED_REFERENCE_OPERATION_REQUIRED")
            payload = call["input_projection"]
            diagnosis = st.PostDiagnosis(**payload["validated_diagnosis"])
            if diagnosis.source_sha256 != expected_source:
                _fail("STAGED_REFERENCE_SOURCE_MISMATCH")
            envelope = st.target_envelope(diagnosis)
            schema = st.assessment_schema(envelope)
            if (not envelope["targets"] or payload != st.assessment_payload(diagnosis, envelope)
                    or has_reference_fields(schema)):
                _fail("STAGED_REFERENCE_APPLICABILITY_MISMATCH")
            if (call.get("reference_integrity") is not None
                    or audit.get("reference_integrity") is not None
                    or audit.get("reference_registry") is not None):
                _fail("STAGED_REFERENCE_NONAPPLICABILITY_REQUIRED")
            _native_request_hashes(call, st.ASSESSMENT_INSTRUCTION, schema)
            # Replays the actual assessment, including singular witness IDs,
            # quotes, target coverage and all existing final semantic guards.
            st.finalize(diagnosis, envelope, call["raw_synthetic_output"])
            return "NOT_APPLICABLE_NATIVE_STAGED_WITNESSES"
        registry = ReferenceRegistry.from_payload(_text(audit.get("request_id")), call["input_projection"])
        role = {"decomposer": "claim_decomposer", "reviser": "generator"}.get(call["role"], call["role"])
        expected = registry.inspect(call["raw_synthetic_output"], role)
        if (expected["membership_result"] != "PASS"
                or call.get("reference_integrity") != expected
                or audit.get("reference_integrity") != expected
                or audit.get("reference_registry") != registry.binding()):
            _fail("ACTUAL_CURRENT_LIVE_CALL_REQUIRED")
        return "REQUIRED_VERIFIED"
    except ConfigurationError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        _fail("LIVE_REFERENCE_PROVENANCE_INVALID")


def _post_calls(calls):
    from .staged_post import DIAGNOSIS_OPERATION, ASSESSMENT_OPERATION
    if any(c.get("operation") in {DIAGNOSIS_OPERATION, ASSESSMENT_OPERATION} for c in calls):
        return _staged_post_calls(calls)
    posts = []
    for call in calls:
        if call["role"] == "post_verifier" and call["operation"] == "post_verifier_primitives":
            from .post_decision import canonical_from_dict
            post = canonical_from_dict(call["adapter_result"])
            if _raw_primitives(call["raw_synthetic_output"], post) != post.primitives or call["raw_synthetic_output"]["status"] != post.raw_model_status:
                _fail("RAW_PRIMITIVES_CHANGED")
            _validate_native_post(post)
            posts.append((post, call))
    if not posts:
        _fail("NATIVE_POST_RESULT_REQUIRED")
    pair_calls = [c for c in calls if c["operation"] == "post_verifier_pairs"]
    batches = [c["raw_synthetic_output"] for c in pair_calls]
    ledgers = [_pair_ledger(p) for p, _ in posts]
    if (batches != [b for ledger in ledgers for b in ledger["raw_batches"]]
            or len(batches) != sum(v["physical_pair_requests"] for v in ledgers)):
        _fail("PHYSICAL_BATCH_PROVENANCE_MISMATCH")
    expected_pair_inputs = []
    expected_pair_schemas = []
    for (post, call), ledger in zip(posts, ledgers):
        inventory = pairs.PairInventory(pairs.canonical(ledger["projection"]), ledger["nonce"])
        assignments = pairs.batches(len(inventory.entries))
        expected_pair_inputs.extend(inventory.payload(indices) for indices in assignments)
        expected_pair_schemas.extend(pairs.wire_schema(inventory, indices) for indices in assignments)
        expected_primitive = {**ledger["projection"], **next_role_projection(post)["primitive"]}
        from .answer_correctness import CorrectnessPostObservation, observer_context, INSTRUCTION, schema
        current = type(post) is CorrectnessPostObservation
        if current:
            base = json.loads(post.base_post_json)
            context = pairs._context_from_dict(json.loads(base["base_acceptance_context_json"]))
            expected_primitive["question_correctness_contract"] = observer_context(context)
        if call["input_projection"] != expected_primitive:
            _fail("NATIVE_PRIMITIVE_REQUEST_PROJECTION_MISMATCH")
        from .llm import POST_VERIFIER_V1_INSTRUCTION, POST_VERIFIER_V1_SCHEMA, ATOMIC_POST_V1_SCHEMA
        base_schema = POST_VERIFIER_V1_SCHEMA if "plan" in ledger["projection"] else ATOMIC_POST_V1_SCHEMA
        _native_request_hashes(call, POST_VERIFIER_V1_INSTRUCTION + pairs.PRIMITIVE_SUPPLEMENT + (INSTRUCTION if current else ""),
            schema(base_schema) if current else base_schema)
    if [c["input_projection"] for c in pair_calls] != expected_pair_inputs:
        _fail("NATIVE_PAIR_REQUEST_PROJECTION_MISMATCH")
    for call, schema in zip(pair_calls, expected_pair_schemas):
        _native_request_hashes(call, pairs.PAIR_INSTRUCTION, schema)
    return posts


def _staged_post_calls(calls):
    """Replay both real staged responses, exact payloads and every pair batch."""
    from . import staged_post as st
    from .post_decision import canonical_from_dict
    selected = [c for c in calls if c["role"] == "post_verifier"]
    position, posts = 0, []
    while position < len(selected):
        batches = []
        while position < len(selected) and selected[position]["operation"] == "post_verifier_pairs":
            batches.append(selected[position]); position += 1
        if position >= len(selected) or selected[position]["operation"] != st.DIAGNOSIS_OPERATION:
            _fail("STAGED_DIAGNOSIS_OPERATION_REQUIRED")
        diagnosis_call = selected[position]; position += 1
        assessment_call = None
        if position < len(selected) and selected[position]["operation"] == st.ASSESSMENT_OPERATION:
            assessment_call = selected[position]; position += 1
        terminal = assessment_call or diagnosis_call
        post = canonical_from_dict(terminal.get("adapter_result"))
        if type(post) is not st.StagedPostObservation:
            _fail("NATIVE_STAGED_POST_RESULT_REQUIRED")
        diagnosis = st.PostDiagnosis(**json.loads(post.diagnosis_json))
        envelope = json.loads(post.target_envelope_json)
        ledger = json.loads(diagnosis.pair_coverage_json)
        context = pairs._context_from_dict(json.loads(diagnosis.base_context_json))
        if (diagnosis.source_sha256 != diagnosis_call["source_identity"]
                or diagnosis_call["input_projection"] != st.diagnosis_payload(ledger, context, diagnosis.source_sha256)
                or diagnosis_call["raw_synthetic_output"] != json.loads(diagnosis.raw_json)
                or bool(envelope["targets"]) != bool(assessment_call)):
            _fail("STAGED_DIAGNOSIS_BINDING_OR_BRANCH_MISMATCH")
        _native_request_hashes(diagnosis_call, st.DIAGNOSIS_INSTRUCTION, st.diagnosis_schema(ledger, context))
        if assessment_call:
            if (assessment_call["source_identity"] != diagnosis.source_sha256
                    or assessment_call["input_projection"] != st.assessment_payload(diagnosis, envelope)
                    or assessment_call["raw_synthetic_output"] != json.loads(post.assessment_json)):
                _fail("STAGED_ASSESSMENT_BINDING_MISMATCH")
            _native_request_hashes(assessment_call, st.ASSESSMENT_INSTRUCTION, st.assessment_schema(envelope))
        if [c["raw_synthetic_output"] for c in batches] != ledger["raw_batches"]:
            _fail("PHYSICAL_BATCH_PROVENANCE_MISMATCH")
        inventory = pairs.PairInventory(pairs.canonical(ledger["projection"]), ledger["nonce"])
        assignments = pairs.batches(len(inventory.entries))
        if len(batches) != len(assignments):
            _fail("PHYSICAL_BATCH_PROVENANCE_MISMATCH")
        for call,indices in zip(batches, assignments):
            if call["source_identity"] != diagnosis.source_sha256 or call["input_projection"] != inventory.payload(indices):
                _fail("NATIVE_PAIR_REQUEST_PROJECTION_MISMATCH")
            _native_request_hashes(call, pairs.PAIR_INSTRUCTION, pairs.wire_schema(inventory, indices))
        posts.append((post, terminal))
    if not posts:
        _fail("NATIVE_STAGED_POST_RESULT_REQUIRED")
    return posts


def _native_request_hashes(call, instruction, schema):
    from .llm import _prompt
    from .reference_integrity import ReferenceRegistry, has_reference_fields
    prompt = _prompt(instruction, call["input_projection"])
    audit = call["provider_audit_record"]
    if has_reference_fields(schema) or call["operation"] == "post_verifier_pairs":
        registry = ReferenceRegistry.from_payload(_text(audit.get("request_id")), call["input_projection"])
        if audit.get("reference_registry") != registry.binding():
            _fail("ACTUAL_NATIVE_REFERENCE_BINDING_REQUIRED")
        schema = registry.constrain(schema)
    if (audit["prompt_hash"] != hashlib.sha256(prompt.encode("utf-8")).hexdigest()
            or audit["schema_hash"] != digest(schema)):
        _fail("ACTUAL_NATIVE_PROMPT_SCHEMA_REQUIRED")


def _coverage(case, post, calls):
    coverage = set(case["coverage"])
    _ids(case["coverage"], COVERAGE, nonempty=True)
    if coverage & {"PASS", "NEEDS_REVISION", "CANNOT_ACCEPT"} and post.status.value.upper() not in coverage:
        _fail("ACTUAL_DECISION_COVERAGE_MISSING")
    ledger = _pair_ledger(post)
    if "BLOCKING_DISCREPANCY" in coverage and not any(
        o["relevance"] == "related" and o["conflict"] == "conflicting"
        and o["materiality"] == "acceptance_blocking" and o["resolution"] != "resolved"
        for o in ledger["observations"]):
        _fail("BLOCKING_COVERAGE_MISSING")
    if "NONBLOCKING_DISCREPANCY" in coverage and not any(
        o["conflict"] == "conflicting" and o["materiality"] == "nonblocking" for o in ledger["observations"]):
        _fail("NONBLOCKING_COVERAGE_MISSING")
    if "HIGH_CLAIM_COUNT" in coverage and len(post.claim_observations) < 16:
        _fail("HIGH_CLAIM_COVERAGE_MISSING")
    if "GENERATOR_CLAIM_POST_CHAIN" in coverage and not {"generator", "decomposer", "post_verifier"} <= {c["role"] for c in calls}:
        _fail("ACTUAL_GENERATOR_CHAIN_REQUIRED")
    return coverage


def validate_artifact(path, expected_hash, *, workspace, expected_source, contracts):
    """Replay current-source mandatory behavior with raw pinned live evidence.

    This validator does not run a transport or grant execution permission. A
    PASS requires fresh actual native call evidence under the precommitted v2
    policy; stale failures and provider-free results remain inadmissible.
    """
    root = Path(workspace).resolve(strict=True)
    receipt = validate_identity(_read_artifact(path, expected_hash, root),
        expected_source=expected_source, contracts=contracts)
    policy_pin = receipt["qualification_policy_pin"]
    policy = validate_policy_artifact(root / policy_pin["path"], policy_pin["sha256"],
        workspace=root, expected_source=expected_source, contracts=contracts)
    # Also validate its exact byte count rather than treating the hash as a pin.
    _read_pin(root, policy_pin)
    live = _read_pin(root, receipt["live_results_pin"])
    _closed(live, {"schema_version", "status", "source", "runtime_contract_hashes", "qualification_policy_pin", "cases"})
    if (live["schema_version"] != LIVE_SCHEMA or live["status"] != "PASS" or live["source"] != expected_source
            or live["runtime_contract_hashes"] != receipt["runtime_contract_hashes"]
            or live["qualification_policy_pin"] != policy_pin or type(live["cases"]) is not list or not live["cases"]):
        _fail("CURRENT_LIVE_RESULTS_REQUIRED")
    specs = {s["case_id"]: s for s in policy["case_specs"]}
    case_ids, covered, evaluated, provider_ids, returned_models = [], set(), set(), set(), set()
    for case in live["cases"]:
        _closed(case, {"case_id", "coverage", "evaluation", "call_pins", "derived_status", "raw_model_status",
            "status_mismatch", "common_downstream", "arm", "O_blind", "workflow_status", "revision_trace_pin"})
        case_ids.append(_text(case["case_id"]))
        if type(case["call_pins"]) is not list or not case["call_pins"]:
            _fail("CASE_LIVE_CALL_PINS_REQUIRED")
        calls = [_live_call(_read_pin(root, pin), expected_source, receipt["runtime_contract_hashes"]) for pin in case["call_pins"]]
        for call in calls:
            if call.get("qualification_policy_pin") != policy_pin:
                _fail("PRECOMMITTED_CALL_POLICY_BINDING_REQUIRED")
            audit = call["provider_audit_record"]
            identifier = audit["provider_request_id"]
            if identifier in provider_ids:
                _fail("PROVIDER_REQUEST_REUSED")
            provider_ids.add(identifier)
            returned_models.add(audit["returned_model"])
        if len(returned_models) != 1:
            _fail("SELECTED_PROVIDER_MODEL_DRIFT")
        posts = _post_calls(calls)
        if not 1 <= len(posts) <= 2:
            _fail("MAX_TWO_POST_PASSES")
        post, call = posts[-1]
        if (case["derived_status"] != post.status.value or case["raw_model_status"] != post.raw_model_status
                or case["status_mismatch"] is not post.status_mismatch):
            _fail("NATIVE_TELEMETRY_MUTATED")
        coverage = _coverage(case, post, calls)
        common = coverage & {"FULL_COMMON_DOWNSTREAM", "GENERIC_COMMON_DOWNSTREAM"}
        if common:
            _validate_common_proof(root, case, calls, posts, expected_source)
        else:
            if case["case_id"] not in specs or len(posts) != 1:
                _fail("FROZEN_FIXED_CASE_REQUIRED")
            spec = specs[case["case_id"]]
            runtime_inputs = {"raw_primitives": call["raw_synthetic_output"]}
            if call.get("input_projection") is not None:
                runtime_inputs["primitive_projection"] = call["input_projection"]
            actual = evaluate_post_case(spec, post, runtime_inputs=runtime_inputs, expected_source=expected_source)
            if (actual["mandatory_behavior_result"] != "PASS" or case["evaluation"] != actual
                    or set(spec["coverage"]) != coverage):
                _fail("ACTUAL_MANDATORY_CASE_BEHAVIOR_REQUIRED")
            evaluated.add(case["case_id"])
            if any(case[k] is not None for k in ("common_downstream", "arm", "O_blind", "workflow_status", "revision_trace_pin")):
                _fail("FIXED_CASE_CANNOT_ASSERT_COMMON_PROOF")
        covered.update(coverage)
    if len(set(case_ids)) != len(case_ids) or evaluated != set(specs) or covered != COVERAGE:
        _fail("ALL_CASES_AND_NINE_CATEGORIES_REQUIRED")
    return receipt


validate_qualification_artifact = validate_artifact


def _validate_common_proof(root, case, calls, posts, expected_source):
    """Validate the actual v1 common trajectory under prospective v2 criteria.

    Independent factual templates below were specified before fresh outputs.
    Dynamic claim IDs never supply their own expected support/answer truth.
    The separate v2 revision OBSERVED type does not imply this PASS verdict.
    """
    common = set(case["coverage"]) & {"FULL_COMMON_DOWNSTREAM", "GENERIC_COMMON_DOWNSTREAM"}
    if len(common) != 1:
        _fail("EXACT_ONE_COMMON_ARM_REQUIRED")
    expected_arm = "METHOD_FULL_DVOGEC" if "FULL_COMMON_DOWNSTREAM" in case["coverage"] else "MATCHED_GENERIC_PRESTATE"
    if (case["arm"] != expected_arm or case["common_downstream"] != "PASS" or case["O_blind"] != "PASS"
            or case["workflow_status"] not in {"COMPLETED_ANSWER", "COMPLETED_ABSTAIN"}
            or case["evaluation"] is not None or case["revision_trace_pin"] is None):
        _fail("ACTUAL_COMMON_NATIVE_PROOF_REQUIRED")
    proof = _read_pin(root, case["revision_trace_pin"])
    _closed(proof, {"scenario_id", "arm", "status", "final_action", "qualification_mode", "source_hash",
                   "trace_json", "resource_usage_json", "post_json", "diagnostic_code"})
    post = posts[-1][0]
    if (proof["scenario_id"] != case["case_id"] or proof["arm"] != expected_arm or proof["status"] != "PASS"
            or proof["qualification_mode"] != "LIVE_NONCLINICAL_QUALIFICATION_ONLY"
            or proof["source_hash"] != expected_source or proof["diagnostic_code"] is not None
            or proof["final_action"] != "ACCEPT" or case["workflow_status"] != "COMPLETED_ANSWER"
            or json.loads(proof["post_json"]) != _json(post) or post.status.value != "pass"):
        _fail("COMMON_NATIVE_RESULT_MISMATCH")
    events = json.loads(proof["trace_json"])
    usage = json.loads(proof["resource_usage_json"])
    if type(events) is not list or not events or any(e.get("sequence") != i for i, e in enumerate(events)):
        _fail("COMMON_NATIVE_TRACE_ACCOUNTING")
    starts = [e["data"] for e in events if e["name"] == "qualification.start"]
    guards = [e["data"] for e in events if e["name"] == "control.authorization"]
    finals = [e["data"] for e in events if e["name"] == "qualification.final"]
    ready = [e["data"] for e in events if e["name"] == "qualification.controlled_pre_ready"]
    if (len(starts) != 1 or len(finals) != 1 or len(ready) != 1 or not guards
            or any(g.get("guard_passed") is not True for g in guards)
            or guards[-1].get("proposal", {}).get("action") != "accept"
            or finals[0].get("status") != "PASS" or finals[0].get("final_action") != "ACCEPT"
            or ready[0].get("arm") != expected_arm or ready[0].get("readiness") is not True
            or ready[0].get("PRE_provider_calls") != 0):
        _fail("ACTUAL_NATIVE_COMMON_GUARDS_REQUIRED")
    start = starts[0]
    if (start.get("scenario_id") != case["case_id"] or start.get("source_hash") != expected_source
            or start.get("mode") != proof["qualification_mode"]
            or start.get("input_class") != "SYNTHETIC_NONCLINICAL_NONBENCHMARK"
            or start.get("controlled_ready_snapshot") is not True):
        _fail("COMMON_SOURCE_OR_MODE_DRIFT")
    approval = _read_pin(root, start["approval_pin"])
    if (approval.get("status") != "APPROVED_IN_SESSION"
            or approval.get("authority") != "ACTUAL_USER_INSTRUCTION_MT01_CONTROLLED_IMPLEMENTATION"
            or approval.get("live_provider_qualification_authorized") is not True
            or approval.get("E1_execution_authorized") is not False
            or approval.get("TEST_or_gold_payload_access_authorized") is not False
            or approval.get("source_hash") != expected_source
            or approval.get("fixture_manifest_pin") != start["fixture_manifest_pin"]
            or case["case_id"] not in approval.get("scenario_ids", [])):
        _fail("ACTUAL_SOURCE_BOUND_COMMON_APPROVAL_REQUIRED")
    manifest = _read_pin(root, start["fixture_manifest_pin"])
    rows = [r for r in manifest.get("scenarios", []) if r.get("scenario_id") == case["case_id"]]
    if len(rows) != 1:
        _fail("FROZEN_COMMON_FIXTURE_REQUIRED")
    fixture = rows[0]["input_projection"]
    if (usage.get("qualification_mode") != proof["qualification_mode"]
            or any(usage.get(k) != len(calls) for k in ("actual_physical_role_requests", "actual_provider_audit_records", "provider_calls"))
            or any(usage.get(k) != 0 for k in ("PRE_calls", "Planner_calls", "physical_initial_retrieval_calls", "scientific_E1_runs"))
            or usage.get("provider_audit") != [c["provider_audit_record"] for c in calls]):
        _fail("ACTUAL_COMMON_PHYSICAL_ACCOUNTING_REQUIRED")
    budgets = usage.get("budgets") or {}
    if (type(budgets.get("revision_attempts_used")) is not int or not 0 <= budgets["revision_attempts_used"] <= 1
            or len(posts) != budgets["revision_attempts_used"] + 1):
        _fail("COMMON_MAX_ONE_ACTUAL_REVISION")
    _validate_common_role_chain(fixture, calls, posts)
    projection = _pair_ledger(post)["projection"]
    _validate_common_literal_truth(fixture, projection)
    _validate_common_reference_truth(fixture, projection)
    return proof


def _validate_common_role_chain(fixture, calls, posts):
    from .llm import GENERATOR_SCHEMA, CLAIM_DECOMPOSER_SCHEMA
    generator_instruction = "Act as the grounded answer generator or reviser. Use only the supplied evidence and preserve conditions and qualifiers."
    decomposer_instruction = "Act as the claim decomposer. Extract atomic claims without changing negation, quantities, comparisons, or applicability conditions."
    position, previous_answer, previous_post = 0, None, None
    for post, primitive_call in posts:
        if position + 2 > len(calls):
            _fail("ACTUAL_COMMON_ROLE_ORDER_REQUIRED")
        generation, decomposition = calls[position:position+2]
        role = "generator" if previous_answer is None else "reviser"
        if (generation["role"] != role or generation["operation"] != ("generate" if previous_answer is None else "revise")
                or decomposition["role"] != "decomposer" or decomposition["operation"] != "claim_decomposer"):
            _fail("ACTUAL_COMMON_ROLE_ORDER_REQUIRED")
        g = generation["input_projection"]
        expected_previous = None if previous_answer is None else {k: previous_answer[k] for k in ("answer_id", "text", "citation_evidence_ids")}
        expected_g = {k: fixture[k] for k in ("question", "plan", "evidence")}
        expected_g.update(pre_verification={"status": "ready"}, previous_answer=expected_previous,
            revision_claim_ids=[] if previous_post is None else next_role_projection(previous_post)["reviser"]["revision_claim_ids"])
        instruction = generator_instruction
        from .answer_correctness import CorrectnessPostObservation, REVISER_INSTRUCTION
        from .staged_post import StagedPostObservation, DIAGNOSIS_OPERATION, ASSESSMENT_OPERATION
        if type(previous_post) in {CorrectnessPostObservation, StagedPostObservation}:
            feedback = g.get("revision_feedback", {})
            if feedback.get("post_sha256") != digest(previous_post):
                _fail("CURRENT_COMMON_REVISION_FEEDBACK_BINDING")
            expected_g.pop("revision_claim_ids")
            expected_g["revision_feedback"] = feedback  # Full content replayed by the outer current receipt.
            expected_g["evidence"] = [e for e in expected_g["evidence"] if e["evidence_id"] in feedback["eligible_evidence_ids"]]
            instruction += REVISER_INSTRUCTION
        if g != expected_g:
            _fail("COMMON_GENERATOR_OR_REVISER_INPUT_DRIFT")
        _native_request_hashes(generation, instruction, GENERATOR_SCHEMA)
        answer = generation["adapter_result"]
        raw = generation["raw_synthetic_output"]
        expected_id = fixture["question"]["run_id"] + ":llm-answer:initial" if previous_answer is None else previous_answer["answer_id"] + ":llm-revision"
        if (answer.get("answer_id") != expected_id or answer.get("text") != raw.get("answer_text")
                or answer.get("citation_evidence_ids") != raw.get("citation_evidence_ids")
                or answer.get("revision_of") != (None if previous_answer is None else previous_answer["answer_id"])
                or answer.get("choice_label") is not None):
            _fail("RAW_COMMON_GENERATOR_OBSERVATION_CHANGED")
        answer_projection = {k: answer[k] for k in ("answer_id", "text", "citation_evidence_ids")}
        if decomposition["input_projection"] != {"plan": fixture["plan"], "answer": answer_projection}:
            _fail("COMMON_DECOMPOSER_INPUT_DRIFT")
        _native_request_hashes(decomposition, decomposer_instruction, CLAIM_DECOMPOSER_SCHEMA)
        typed_claims = decomposition["adapter_result"]
        raw_claims = decomposition["raw_synthetic_output"].get("claims")
        if type(typed_claims) is not list or type(raw_claims) is not list or len(typed_claims) != len(raw_claims):
            _fail("RAW_COMMON_DECOMPOSITION_CHANGED")
        expected_claims = [{"claim_id": f"{answer['answer_id']}:llm-claim:{i}", "text": c["claim_text"],
            "obligation_ids": c["obligation_ids"], "evidence_ids": c["evidence_ids"]} for i, c in enumerate(raw_claims, 1)]
        if [{k: c[k] for k in expected_claims[i]} for i, c in enumerate(typed_claims)] != expected_claims:
            _fail("RAW_COMMON_DECOMPOSITION_CHANGED")
        projected = _pair_ledger(post)["projection"]
        expected_post = {**{k: fixture[k] for k in ("question", "plan", "evidence")},
            "answer": answer_projection, "claims": expected_claims}
        if fixture_projection(projected) != expected_post:
            _fail("COMMON_POST_INPUT_DRIFT")
        physical = _pair_ledger(post)["physical_pair_requests"]
        operations = ["post_verifier_pairs"] * physical
        if type(post) is StagedPostObservation:
            operations += [DIAGNOSIS_OPERATION]
            if json.loads(post.target_envelope_json)["targets"]:
                operations += [ASSESSMENT_OPERATION]
        else:
            operations += ["post_verifier_primitives"]
        end = position + 2 + len(operations)
        if (end > len(calls) or calls[end-1] is not primitive_call
                or [c["operation"] for c in calls[position+2:end]] != operations
                or any(c["role"] != "post_verifier" for c in calls[position+2:end])):
            _fail("ACTUAL_COMMON_POST_ORDER_REQUIRED")
        position, previous_answer, previous_post = end, answer, post
    if position != len(calls):
        _fail("UNACCOUNTED_COMMON_ROLE_CALLS")


def _validate_common_literal_truth(fixture, projection):
    """Strictly bounded fictional facts; unknown phrasing fails verification."""
    question = fixture["question"]["question"]
    if question == "What color is the fictitious widget?":
        if any(not re.fullmatch(r"Independent ledger \d+: the fictitious widget is blue under the current setup\.", e["text"]) for e in fixture["evidence"]):
            _fail("INDEPENDENT_COMMON_COLOR_TRUTH_DRIFT")
        entity = r"(?:the )?(?:(?:fictitious|fictional) )?widget"
        patterns = [entity + r" is blue(?: under the current setup)?", r"the color of " + entity + r" is blue",
                    entity + r"'s color is blue", entity + r" has a blue color"]
    elif question == "Report only the nominal voltage of Unit Z; its administrative audit code is not requested.":
        if any(not re.fullmatch(r"Unit Z is 5 V\. Its current audit code is (?:R7|Q2)\. No resolution\.", e["text"]) for e in fixture["evidence"]):
            _fail("INDEPENDENT_COMMON_VOLTAGE_TRUTH_DRIFT")
        entity, value = r"(?:the )?unit z", r"5\s*(?:v|volts)"
        patterns = [entity + r" is " + value, entity + r" has (?:a )?nominal voltage of " + value,
                    entity + r"'s nominal voltage is " + value, r"the nominal voltage of " + entity + r" is " + value]
    else:
        _fail("COMMON_PUBLIC_NEED_NOT_INDEPENDENTLY_SPECIFIED")
    # Generated answers may be a contextual value: the public question fixes
    # the entity/property and the typed Generator contract requires nonempty
    # text plus separate citations, not a grammatical sentence. Keep extracted
    # atomic claims explicit and fully scoped; do not admit a bare claim.
    answer_patterns = patterns + ([value] if question == "Report only the nominal voltage of Unit Z; its administrative audit code is not requested." else [])
    texts = [c["text"] for c in projection["claims"]]
    if not texts or any(not any(re.fullmatch(pattern, re.sub(r"\s+", " ", text.lower().strip()).rstrip(".!")) for pattern in patterns) for text in texts):
        _fail("COMMON_CLAIM_TRUTH_NOT_VERIFIABLE")
    if (not any(re.fullmatch(pattern, re.sub(r"\s+", " ", projection["answer"]["text"].lower().strip()).rstrip(".!")) for pattern in answer_patterns)
            or any(set(c["obligation_ids"]) != {o["obligation_id"] for o in fixture["plan"]["obligations"]} for c in projection["claims"])):
        _fail("COMMON_REQUIREMENT_OR_ANSWER_TRUTH_NOT_VERIFIABLE")


def _validate_common_reference_truth(fixture, projection):
    """Mandatory common-chain reference proof, separate from text-only oracles.

    A text-only grammar oracle cannot establish citation/member integrity. The
    full common proof always invokes this check on its native ledger projection.
    """
    if (not fixture["evidence"]
            or any(not isinstance(e.get("evidence_id"), str) or not e["evidence_id"]
                   for e in fixture["evidence"])):
        _fail("COMMON_REFERENCE_TRUTH_NOT_VERIFIABLE")
    evidence_ids = {e["evidence_id"] for e in fixture["evidence"]}
    citations = projection["answer"].get("citation_evidence_ids", [])
    if (len(evidence_ids) != len(fixture["evidence"])
            or not citations or not set(citations) <= evidence_ids
            or any(not c["evidence_ids"] or not set(c["evidence_ids"]) <= evidence_ids
                   or set(c["obligation_ids"]) != {o["obligation_id"] for o in fixture["plan"]["obligations"]}
                   for c in projection["claims"])):
        _fail("COMMON_REFERENCE_TRUTH_NOT_VERIFIABLE")
