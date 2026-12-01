"""Pinned, source-bound qualification for the approved prospective Post policy.

Historical retrieval is eligible only through an exact unchanged-contract
mapping. It is never labelled fresh live evidence for the current source.
"""
import hashlib
import json
from pathlib import Path

from .experiment import ConfigurationError
from .post_decision import VERSION, contract, canonical_from_dict, primitives_from_dict, _json

LEGACY_SCHEMA = "phase4.postverifier-impact-qualification.v1"
SCHEMA = "phase4.postverifier-impact-qualification.v2"
RETRIEVAL_MAPPING_SCHEMA = "medcpt.unchanged-contract-impact-mapping.v1"
COVERAGE = frozenset({"PASS", "NEEDS_REVISION", "CANNOT_ACCEPT", "BLOCKING_DISCREPANCY",
    "NONBLOCKING_DISCREPANCY", "HIGH_CLAIM_COUNT", "GENERATOR_CLAIM_POST_CHAIN",
    "FULL_COMMON_DOWNSTREAM", "GENERIC_COMMON_DOWNSTREAM"})

# A separate namespace binds the current correctness/feedback contract. Synthetic
# compatibility is deliberately not a provider qualification or live admission.
CORRECTNESS_SCHEMA = "m2.post-correctness-qualification.v1"
CORRECTNESS_RESULTS_SCHEMA = "m2.post-correctness-results.v1"
ORACLE_SCHEMA = "m2.post-correctness-reference-oracle-qualification.v1"
ORACLE_MANIFEST_SCHEMA = "m2.frozen-reference-oracle.v1"
STAGED_SCHEMA = "m2.staged-post-qualification.v1"
STAGED_ORACLE_SCHEMA = "m2.staged-post-reference-oracle-qualification.v1"


def runtime_correctness_contract(contracts):
    from .answer_correctness import contract as old_contract
    from .staged_post import contract as staged_contract
    from .runtime_contracts import STAGED_E1_VERSION
    versions = {c.contract_version for c in contracts.values()}
    if STAGED_E1_VERSION in versions and versions != {STAGED_E1_VERSION}:
        raise ConfigurationError("MIXED_STAGED_DOWNSTREAM_CONTRACTS")
    return staged_contract() if versions == {STAGED_E1_VERSION} else old_contract()


def validate_reference_oracle(manifest, *, workspace, expected_source, contracts, policy_pin):
    """Explicit synthetic reference truth, never independent human adjudication.

    The approved policy and exact input preimages define the oracle. Native
    behavioral evaluation still checks every claim, pair, remedy and live chain.
    This validates predefined fictional conformance, not clinical truth.
    """
    from . import qualification_contract_v2 as b
    root = Path(workspace).resolve(strict=True)
    b._closed(manifest, {"schema_version", "source", "runtime_contract_hashes", "policy_pin",
        "authority_pin", "provenance", "independent_human_adjudication", "cases"})
    if (manifest["schema_version"] != ORACLE_MANIFEST_SCHEMA or manifest["source"] != expected_source
            or manifest["runtime_contract_hashes"] != correctness_runtime_binding(contracts)
            or manifest["policy_pin"] != policy_pin
            or manifest["provenance"] != "FROZEN_SPECIFICATION_AND_SCOPED_RESEARCHER_DECISIONS"
            or manifest["independent_human_adjudication"] is not False):
        raise ConfigurationError("REFERENCE_ORACLE_IDENTITY_REQUIRED")
    authority = b._read_pin(root, manifest["authority_pin"])
    b._closed(authority, {"schema_version", "source", "approval_provenance", "policy_pin", "scope", "human_review_claimed"})
    if (authority["schema_version"] != "m2.reference-oracle-researcher-amendment.v1"
            or authority["source"] != expected_source or authority["policy_pin"] != policy_pin
            or authority["approval_provenance"] != "EXPLICIT_RESEARCHER_CONVERSATION_INSTRUCTION"
            or authority["scope"] != "B2_FROZEN_17_FICTIONAL_CASES_ONLY"
            or authority["human_review_claimed"] is not False):
        raise ConfigurationError("REFERENCE_ORACLE_APPROVAL_REQUIRED")
    policy = b.validate_policy_artifact(root/policy_pin["path"], policy_pin["sha256"],
        workspace=root, expected_source=expected_source, contracts=contracts)
    specs = {s["case_id"]:s for s in policy["case_specs"]}
    common = {"CHAIN__METHOD_FULL_DVOGEC", "CHAIN__MATCHED_GENERIC_PRESTATE"}
    if len(specs) != 15 or type(manifest["cases"]) is not list or len(manifest["cases"]) != 17:
        raise ConfigurationError("REFERENCE_ORACLE_EXACT_17_REQUIRED")
    seen = set()
    for row in manifest["cases"]:
        b._closed(row, {"case_id", "fixture_pin", "spec_sha256", "expected_status", "expected_final_action", "reference_kind"})
        cid = row["case_id"]
        if cid in seen or cid not in set(specs)|common:
            raise ConfigurationError("REFERENCE_ORACLE_CASE_ACCOUNTING")
        seen.add(cid)
        fixture = b._read_pin(root, row["fixture_pin"])
        typed = _correctness_inputs(fixture)
        if cid in specs:
            spec = specs[cid]
            projection = {"question":{"run_id":typed["question"].run_id,"question":typed["question"].question_text},
                "plan":{"plan_id":typed["plan"].plan_id,"run_id":typed["plan"].run_id,"status":typed["plan"].status.value,
                    "obligations":[{"obligation_id":o.obligation_id,"description":o.requirement} for o in typed["plan"].obligations]},
                "answer":{k:fixture["answer"][k] for k in ("answer_id","text","citation_evidence_ids")},
                "claims":[{k:c[k] for k in ("claim_id","text","evidence_ids","obligation_ids")} for c in fixture["claims"]],
                "evidence":[{k:e[k] for k in ("evidence_id","text","source_ref","provenance")} for e in fixture["memory"]["items"]]}
            if (b.digest(projection) != spec["fixture_projection_sha256"] or row["spec_sha256"] != b.digest(spec)
                    or row["expected_status"] != spec["expected_control"]["status"]
                    or row["expected_final_action"] is not None or row["reference_kind"] != "LOCKED_FIXED_POST"):
                raise ConfigurationError("REFERENCE_ORACLE_FIXED_SPEC_MISMATCH")
        elif (row["spec_sha256"] is not None or row["expected_status"] != "pass"
                or row["expected_final_action"] != "ACCEPT" or row["reference_kind"] != "OBSERVED_COMMON_CHAIN_REQUIRED"):
            raise ConfigurationError("REFERENCE_ORACLE_COMMON_PROOF_REQUIRED")
    if seen != set(specs)|common:
        raise ConfigurationError("REFERENCE_ORACLE_EXACT_17_REQUIRED")
    return manifest


def _oracle_fixture_matches(row, fixture, *, workspace):
    """Fixed POST inputs are exact; common chains bind preparation, not output."""
    from . import qualification_contract_v2 as b
    anchor = b._read_pin(Path(workspace), row["fixture_pin"])
    if row["reference_kind"] == "LOCKED_FIXED_POST":
        return fixture == anchor
    # Generated answers/claims must be observed and replayed below. They cannot
    # be replaced by the frozen candidate. Shared preparation stays immutable.
    return (set(fixture) == set(anchor)
        and all(fixture[k] == anchor[k] for k in anchor if k not in {"answer", "claims"}))


def validate_identity(receipt, *, expected_source, contracts):
    if type(receipt) is dict and receipt.get("schema_version") in {CORRECTNESS_SCHEMA, ORACLE_SCHEMA, STAGED_SCHEMA, STAGED_ORACLE_SCHEMA}:
        return validate_correctness_identity(receipt, expected_source=expected_source, contracts=contracts)
    from .runtime_contracts import E1_VERSION, VERIFIER_MODEL_E1_VERSION
    from .scoped_pairs import contract as pair_contract
    fields = {"schema_version", "status", "source", "runtime_contract_hashes",
              "post_decision_contract", "pair_verification_contract", "live_results_pin"}
    if (type(receipt) is not dict or set(receipt) != fields
            or receipt["schema_version"] != SCHEMA or receipt["status"] != "PASS"
            or receipt["source"] != expected_source
            or set(contracts) != {"METHOD_FULL_DVOGEC", "MATCHED_GENERIC_PRESTATE"}
            or any(c.contract_version not in {E1_VERSION,VERIFIER_MODEL_E1_VERSION} for c in contracts.values())
            or receipt["runtime_contract_hashes"] != {a:c.fingerprint for a,c in contracts.items()}
            or receipt["post_decision_contract"] != contract()
            or receipt["pair_verification_contract"] != pair_contract()):
        raise ConfigurationError("POSTVERIFIER_V1_QUALIFICATION_IDENTITY_MISMATCH")
    return receipt


def _artifact(path, expected_hash, root):
    try:
        target = Path(path).resolve(strict=True)
        if not target.is_relative_to(root):
            raise ConfigurationError("POST_QUALIFICATION_OUTSIDE_WORKSPACE")
        raw = target.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected_hash:
            raise ConfigurationError("POST_QUALIFICATION_ARTIFACT_DRIFT")
        return json.loads(raw)
    except (OSError, TypeError, ValueError) as exc:
        if isinstance(exc, ConfigurationError): raise
        raise ConfigurationError("POST_QUALIFICATION_ARTIFACT_REQUIRED") from exc


def validate_artifact(path, expected_hash, *, workspace, expected_source, contracts):
    from .offline_readiness import _read_pinned
    from .scoped_pairs import contract as pair_contract, validate_batched_post
    root = Path(workspace).resolve(strict=True)
    value = _artifact(path, expected_hash, root)
    if type(value) is dict and value.get("schema_version") in {CORRECTNESS_SCHEMA, ORACLE_SCHEMA, STAGED_SCHEMA, STAGED_ORACLE_SCHEMA}:
        return validate_correctness_artifact(path, expected_hash, workspace=root,
            expected_source=expected_source, contracts=contracts, require_provider=True)
    receipt = validate_identity(value, expected_source=expected_source, contracts=contracts)
    live = _read_pinned(root, receipt["live_results_pin"])
    if (live.get("status") != "PASS" or live.get("source") != expected_source
            or live.get("runtime_contract_hashes") != receipt["runtime_contract_hashes"]
            or live.get("post_decision_contract") != contract()
            or live.get("pair_verification_contract") != pair_contract() or not live.get("cases")):
        raise ConfigurationError("POSTVERIFIER_LIVE_IMPACT_REQUIRED")
    covered = set()
    for case in live["cases"]:
        if case.get("status") != "PASS" or not case.get("call_pins"):
            raise ConfigurationError("POSTVERIFIER_IMPACT_CASE_INCOMPLETE")
        covered.update(case.get("coverage", []))
        post_calls = []
        for pin in case["call_pins"]:
            call = _read_pinned(root, pin)
            audit = call.get("provider_audit_record") or {}
            if (call.get("status") != "PASS" or call.get("source_identity") != expected_source
                    or call.get("HTTP_attempts") != 1 or call.get("HTTP_status") != 200
                    or audit.get("schema_valid") is not True
                    or (call.get("completeness_telemetry") or {}).get("response_status") != "completed"
                    or (call.get("reference_integrity") or {}).get("membership_result") != "PASS"):
                raise ConfigurationError("POSTVERIFIER_IMPACT_CALL_NOT_USABLE")
            if call.get("role") == "post_verifier" and call.get("operation") == "post_verifier_primitives":
                post = canonical_from_dict(call["adapter_result"])
                primitive = primitives_from_dict(call["raw_synthetic_output"])
                if post.primitives != primitive:
                    raise ConfigurationError("POSTVERIFIER_SEMANTIC_OBSERVATION_MUTATED")
                post_calls.append(post)
        chain = "GENERATOR_CLAIM_POST_CHAIN" in case.get("coverage", [])
        if not 1 <= len(post_calls) <= (2 if chain else 1):
            raise ConfigurationError("POSTVERIFIER_IMPACT_RESULT_REQUIRED")
        for post in post_calls:
            validate_batched_post(post)
        post = post_calls[-1]
        ledger = json.loads(post.pair_coverage_json)
        pair_calls = [_read_pinned(root, pin) for pin in case["call_pins"]
                      if _read_pinned(root, pin).get("operation") == "post_verifier_pairs"]
        ledgers = [json.loads(p.pair_coverage_json) for p in post_calls]
        expected_batches = [raw for part in ledgers for raw in part["raw_batches"]]
        if ([c.get("raw_synthetic_output") for c in pair_calls] != expected_batches
                or len(pair_calls) != sum(part["physical_pair_requests"] for part in ledgers)):
            raise ConfigurationError("POSTVERIFIER_PHYSICAL_BATCH_PROVENANCE_MISMATCH")
        if (case.get("derived_status") != post.status.value
                or case.get("raw_model_status") != post.raw_model_status
                or case.get("status_mismatch") != post.status_mismatch):
            raise ConfigurationError("POSTVERIFIER_IMPACT_TELEMETRY_MISMATCH")
        coverage = set(case.get("coverage", []))
        if coverage & {"PASS", "NEEDS_REVISION", "CANNOT_ACCEPT"} and post.status.value.upper() not in coverage:
            raise ConfigurationError("POSTVERIFIER_DECISION_COVERAGE_NOT_REACHED")
        if "BLOCKING_DISCREPANCY" in coverage and not (any(d.materiality.value == "acceptance_blocking" for d in post.primitives.discrepancies)
                or any(o["conflict"] == "conflicting" and o["materiality"] == "acceptance_blocking"
                    and o["resolution"] != "resolved" and o["relevance"] == "related" for o in ledger["observations"])):
            raise ConfigurationError("POSTVERIFIER_BLOCKING_COVERAGE_NOT_REACHED")
        if "NONBLOCKING_DISCREPANCY" in coverage and not (any(d.materiality.value == "nonblocking" for d in post.primitives.discrepancies)
                or any(o["conflict"] == "conflicting" and o["materiality"] == "nonblocking" for o in ledger["observations"])):
            raise ConfigurationError("POSTVERIFIER_NONBLOCKING_COVERAGE_NOT_REACHED")
        if "HIGH_CLAIM_COUNT" in coverage and len(post.claim_observations) < 16:
            raise ConfigurationError("POSTVERIFIER_HIGH_CLAIM_COVERAGE_NOT_REACHED")
        if "GENERATOR_CLAIM_POST_CHAIN" in coverage and not {"generator", "decomposer", "post_verifier"} <= {
                _read_pinned(root, pin).get("role") for pin in case["call_pins"]}:
            raise ConfigurationError("POSTVERIFIER_CHAIN_COVERAGE_NOT_REACHED")
        for role, arm in (("FULL_COMMON_DOWNSTREAM", "METHOD_FULL_DVOGEC"), ("GENERIC_COMMON_DOWNSTREAM", "MATCHED_GENERIC_PRESTATE")):
            if role in coverage and (case.get("arm") != arm or case.get("common_downstream") != "PASS"
                    or case.get("O_blind") != "PASS" or case.get("workflow_status") not in {"COMPLETED_ANSWER", "COMPLETED_ABSTAIN"}):
                raise ConfigurationError("POSTVERIFIER_COMMON_DOWNSTREAM_PROOF_REQUIRED")
    if covered != COVERAGE:
        raise ConfigurationError("POSTVERIFIER_IMPACT_COVERAGE_INCOMPLETE")
    return receipt


def unaffected_projection(value):
    """Only the approved Post contract/prompt/schema/ownership fields may differ."""
    value = json.loads(json.dumps(value))
    value.pop("contract_version")
    value["boundary_contracts"].pop("post_verifier_decision", None)
    value["boundary_contracts"].pop("pair_verification", None)
    value["boundary_contracts"].pop("verifier_model", None)
    # Verification execution resources were explicitly amended; this proves
    # unchanged retrieval, never grants historical authorization to current.
    value["backend_config"].pop("request_budget_limit")
    for role in value["roles"].values():
        if "backend_config" in role["settings"]:
            role["settings"]["backend_config"].pop("request_budget_limit")
    post = value["roles"]["post_verifier"]
    post.pop("model")
    post.pop("revision")
    post["settings"]["backend_config"].pop("model_id")
    post["settings"]["backend_config"].pop("model_scope",None)
    post.pop("prompt_version")
    post["settings"].pop("prompt_identity")
    post["settings"].pop("post_decision_contract_version", None)
    return value


def validate_retrieval_mapping_identity(receipt, *, expected_source, contracts):
    from .runtime_contracts import FrozenRuntimeContract, QUERY_256_E1_VERSION
    from .runner_config import current_retrieval_contract
    fields = {"schema_version", "status", "source", "runtime_contract_hashes", "retrieval_contract",
        "historical_source", "historical_contracts", "prior_qualification_pin", "post_qualification_pin"}
    if (type(receipt) is not dict or set(receipt) != fields
            or receipt["schema_version"] != RETRIEVAL_MAPPING_SCHEMA or receipt["status"] != "PASS"
            or receipt["source"] != expected_source or receipt["historical_source"] == expected_source
            or receipt["runtime_contract_hashes"] != {a:c.fingerprint for a,c in contracts.items()}
            or receipt["retrieval_contract"] != current_retrieval_contract()
            or set(receipt["historical_contracts"]) != set(contracts)):
        raise ConfigurationError("UNCHANGED_RETRIEVAL_MAPPING_IDENTITY_MISMATCH")
    for arm, current in contracts.items():
        old = FrozenRuntimeContract.from_dict(receipt["historical_contracts"][arm])
        if old.contract_version != QUERY_256_E1_VERSION or unaffected_projection(old.to_dict()) != unaffected_projection(current.to_dict()):
            raise ConfigurationError("UNCHANGED_RETRIEVAL_CONTRACT_NOT_PROVEN")
    return receipt


def validate_retrieval_mapping_artifact(receipt, *, workspace, expected_source, contracts):
    from .offline_readiness import _read_pinned
    from .retrieval_contracts import validate_retrieval_qualification_artifact
    from .runtime_contracts import FrozenRuntimeContract
    root = Path(workspace).resolve(strict=True)
    validate_retrieval_mapping_identity(receipt, expected_source=expected_source, contracts=contracts)
    pin = receipt["prior_qualification_pin"]
    old_contracts = {a:FrozenRuntimeContract.from_dict(c) for a,c in receipt["historical_contracts"].items()}
    _read_pinned(root, pin)
    validate_retrieval_qualification_artifact(root/pin["path"], pin["sha256"], workspace=root,
        expected_source=receipt["historical_source"], contracts=old_contracts, historical=True)
    pin = receipt["post_qualification_pin"]
    _read_pinned(root, pin)
    validate_artifact(root/pin["path"], pin["sha256"], workspace=root,
        expected_source=expected_source, contracts=contracts)
    return receipt


def correctness_runtime_binding(contracts):
    """Resolved current identities, not permission to reuse historical proof."""
    from .runtime_contracts import (CORRECTNESS_E1_VERSION, CORRECTNESS_VERIFIER_VERSION, STAGED_E1_VERSION,
        FrozenRuntimeContract, current_e1_contract, explicit_backend)
    from .answer_correctness import contract as correctness_contract
    from .qualification_contract_v2 import _runtime_hashes
    hashes = _runtime_hashes(contracts)
    for arm, value in contracts.items():
        raw = value.to_dict()
        FrozenRuntimeContract.from_dict(raw)
        if (value.contract_version not in {CORRECTNESS_E1_VERSION, CORRECTNESS_VERIFIER_VERSION, STAGED_E1_VERSION}
                or value.to_dict()["boundary_contracts"].get("question_correctness") != runtime_correctness_contract(contracts)):
            raise ConfigurationError("CURRENT_CORRECTNESS_RUNTIME_REQUIRED")
        override = value.contract_version == CORRECTNESS_VERIFIER_VERSION
        post_role = raw["roles"]["post_verifier"]
        expected = current_e1_contract(arm, backend_config=explicit_backend(raw["backend_config"]),
            verifier_backend_config=explicit_backend(post_role["settings"]["backend_config"]) if override else None,
            verifier_model_revision=post_role["revision"],
            post_decision_contract_version=post_role["settings"]["post_decision_contract_version"])
        if expected != value:
            raise ConfigurationError("CURRENT_ROLE_PROMPT_MODEL_BINDING_REQUIRED")
    return hashes


def validate_correctness_identity(receipt, *, expected_source, contracts):
    from .answer_correctness import contract as correctness_contract, FEEDBACK_VERSION
    from .qualification_contract_v2 import _closed, _sha, validate_pin
    oracle = type(receipt) is dict and receipt.get("schema_version") in {ORACLE_SCHEMA, STAGED_ORACLE_SCHEMA}
    _closed(receipt, {"schema_version", "status", "evidence_kind", "source", "runtime_contract_hashes",
        "question_correctness_contract", "revision_feedback_version", "qualification_policy_pin",
        "behavior_receipt_pin", "results_pin"} | ({"reference_oracle_pin"} if oracle else set()))
    synthetic = receipt["evidence_kind"] == "SYNTHETIC_OFFLINE"
    from .staged_post import VERSION as STAGED_VERSION
    staged = runtime_correctness_contract(contracts)["version"] == STAGED_VERSION
    allowed = {STAGED_SCHEMA, STAGED_ORACLE_SCHEMA} if staged else {CORRECTNESS_SCHEMA, ORACLE_SCHEMA}
    if (receipt["schema_version"] not in allowed
            or receipt["evidence_kind"] not in {"SYNTHETIC_OFFLINE", "LIVE_PROVIDER_HTTP"}
            or receipt["status"] != ("SYNTHETIC_COMPATIBLE" if synthetic else "PASS")
            or receipt["source"] != _sha(expected_source)
            or receipt["runtime_contract_hashes"] != correctness_runtime_binding(contracts)
            or receipt["question_correctness_contract"] != runtime_correctness_contract(contracts)
            or receipt["revision_feedback_version"] != FEEDBACK_VERSION):
        raise ConfigurationError("CORRECTNESS_QUALIFICATION_IDENTITY_MISMATCH")
    if oracle:
        if synthetic:
            raise ConfigurationError("REFERENCE_ORACLE_REQUIRES_LIVE_PROVIDER_EVIDENCE")
        validate_pin(receipt["reference_oracle_pin"])
    validate_pin(receipt["results_pin"])
    if synthetic:
        if receipt["qualification_policy_pin"] is not None or receipt["behavior_receipt_pin"] is not None:
            raise ConfigurationError("SYNTHETIC_RECEIPT_CANNOT_CLAIM_LIVE_POLICY")
    else:
        validate_pin(receipt["qualification_policy_pin"])
        validate_pin(receipt["behavior_receipt_pin"])
    return receipt


def correctness_qualification_receipt(*, source, contracts, results_pin,
        evidence_kind="SYNTHETIC_OFFLINE", qualification_policy_pin=None, behavior_receipt_pin=None):
    """Build a closed envelope; artifact replay and live evidence remain mandatory."""
    from .answer_correctness import contract as correctness_contract, FEEDBACK_VERSION
    from .staged_post import VERSION as STAGED_VERSION
    value = {"schema_version": STAGED_SCHEMA if runtime_correctness_contract(contracts)["version"] == STAGED_VERSION else CORRECTNESS_SCHEMA,
        "status": "SYNTHETIC_COMPATIBLE" if evidence_kind == "SYNTHETIC_OFFLINE" else "PASS",
        "evidence_kind": evidence_kind, "source": source,
        "runtime_contract_hashes": correctness_runtime_binding(contracts),
        "question_correctness_contract": runtime_correctness_contract(contracts), "revision_feedback_version": FEEDBACK_VERSION,
        "qualification_policy_pin": qualification_policy_pin, "behavior_receipt_pin": behavior_receipt_pin,
        "results_pin": results_pin}
    return validate_correctness_identity(value, expected_source=source, contracts=contracts)


def _correctness_inputs(value):
    """Decode full input preimages, retaining constraints omitted by role projections."""
    from .contracts import (RuntimeQuestion, Plan, PlanStatus, MaterialObligation, EvidenceBundle,
        EvidenceItem, Provenance, AnswerObservation, AtomicClaim, SourcePolicy)
    from .qualification_contract_v2 import _closed
    _closed(value, {"question", "plan", "memory", "answer", "claims", "source_policy"})
    plan = dict(value["plan"])
    plan["status"] = PlanStatus(plan["status"])
    plan["obligations"] = tuple(MaterialObligation.from_dict(o) for o in plan["obligations"])
    memory = dict(value["memory"])
    memory["items"] = tuple(EvidenceItem(**{**e, "provenance": None if e["provenance"] is None
        else Provenance(**e["provenance"])}) for e in memory["items"])
    typed = {"question": RuntimeQuestion(**value["question"]), "plan": Plan(**plan),
        "memory": EvidenceBundle(**memory), "answer": AnswerObservation(**value["answer"]),
        "claims": tuple(AtomicClaim(**c) for c in value["claims"]),
        "source_policy": SourcePolicy(**value["source_policy"])}
    if _json(typed) != value:
        raise ConfigurationError("CLOSED_CURRENT_INPUT_PREIMAGES_REQUIRED")
    return typed


def validate_correctness_artifact(path, expected_hash, *, workspace, expected_source,
                                  contracts, require_provider=False):
    """Replay synthetic compatibility separately from actual provider admission.

    Live mode additionally requires the unchanged mandatory v2 behavioral policy,
    witnesses, nine coverage categories and physical/native call proofs. It cannot
    be satisfied by a synthetic positive or by an empty PASS-labelled envelope.
    """
    from . import qualification_contract_v2 as behavior
    from .answer_correctness import (CorrectnessPostObservation, revision_feedback)
    from .post_decision import canonical_from_dict, validate_canonical_post
    from .staged_post import StagedPostObservation
    from .post_decision import _digest
    root = Path(workspace).resolve(strict=True)
    receipt = validate_correctness_identity(_artifact(path, expected_hash, root),
        expected_source=expected_source, contracts=contracts)
    synthetic = receipt["evidence_kind"] == "SYNTHETIC_OFFLINE"
    if require_provider and synthetic:
        raise ConfigurationError("SYNTHETIC_COMPATIBILITY_IS_NOT_LIVE_QUALIFICATION")
    results = behavior._read_pin(root, receipt["results_pin"])
    behavior._closed(results, {"schema_version", "source", "runtime_contract_hashes", "evidence_kind", "cases"})
    if (results["schema_version"] != CORRECTNESS_RESULTS_SCHEMA or results["source"] != expected_source
            or results["runtime_contract_hashes"] != receipt["runtime_contract_hashes"]
            or results["evidence_kind"] != receipt["evidence_kind"]
            or type(results["cases"]) is not list or not results["cases"]):
        raise ConfigurationError("CURRENT_CORRECTNESS_RESULTS_REQUIRED")
    observed = {}
    oracle_rows = None
    if receipt["schema_version"] in {ORACLE_SCHEMA, STAGED_ORACLE_SCHEMA}:
        oracle = validate_reference_oracle(behavior._read_pin(root, receipt["reference_oracle_pin"]),
            workspace=root, expected_source=expected_source, contracts=contracts, policy_pin=receipt["qualification_policy_pin"])
        oracle_rows = {r["case_id"]:r for r in oracle["cases"]}
    for case in results["cases"]:
        behavior._closed(case, {"case_id", "arm", "fixture_pin", "expected_result_pin", "passes",
            "revision", "execution_status", "final_action"})
        identifier = behavior._text(case["case_id"])
        if identifier in observed or case["arm"] not in contracts:
            raise ConfigurationError("DUPLICATE_OR_INVALID_CURRENT_CASE")
        fixture = behavior._read_pin(root, case["fixture_pin"])
        truth = behavior._read_pin(root, case["expected_result_pin"])
        if oracle_rows is not None:
            row = oracle_rows.get(identifier)
            if (row is None or not _oracle_fixture_matches(row, fixture, workspace=root)
                    or truth != {"schema_version":"m2.reference-oracle-expectation.v1",
                        "reference_oracle_pin":receipt["reference_oracle_pin"],"case_id":identifier,
                        "fixture_sha256":case["fixture_pin"]["sha256"],
                        "provenance":"REFERENCE_ORACLE_NOT_INDEPENDENT_HUMAN_REVIEW",
                        "expected_status":row["expected_status"],"expected_final_action":row["expected_final_action"]}):
                raise ConfigurationError("BOUND_REFERENCE_ORACLE_EXPECTATION_REQUIRED")
        elif (truth.get("fixture_sha256") != case["fixture_pin"]["sha256"]
                or truth.get("adjudication") != ("NOT_HUMAN_ADJUDICATED" if synthetic else "INDEPENDENTLY_ADJUDICATED")):
            raise ConfigurationError("BOUND_INDEPENDENT_EXPECTATION_REQUIRED")
        if oracle_rows is None and not synthetic and not truth.get("reviewer_reference"):
            raise ConfigurationError("INDEPENDENT_REVIEWER_REFERENCE_REQUIRED")
        passes = case["passes"]
        if type(passes) is not list or not 1 <= len(passes) <= 2:
            raise ConfigurationError("MAX_TWO_FRESH_POST_PASSES")
        posts, inputs = [], []
        for item in passes:
            behavior._closed(item, {"inputs", "post"})
            typed = _correctness_inputs(item["inputs"])
            post = canonical_from_dict(item["post"])
            staged_receipt = receipt["schema_version"] in {STAGED_SCHEMA, STAGED_ORACLE_SCHEMA}
            if type(post) is not (StagedPostObservation if staged_receipt else CorrectnessPostObservation):
                raise ConfigurationError("CURRENT_POST_WIRE_VERSION_MISMATCH")
            if staged_receipt and json.loads(post.diagnosis_json)["source_sha256"] != expected_source:
                raise ConfigurationError("CURRENT_POST_SOURCE_BINDING_MISMATCH")
            validate_canonical_post(post, **typed)
            posts.append(post); inputs.append(typed)
        if fixture != passes[0]["inputs"]:
            raise ConfigurationError("CURRENT_FIXTURE_INPUT_MISMATCH")
        revision = case["revision"]
        behavior._closed(revision, {"attempted", "not_attempted_reason", "feedback", "reviser_call_pin", "decomposition_call_pin"})
        if type(revision["attempted"]) is not bool or revision["attempted"] != (len(posts) == 2):
            raise ConfigurationError("REVISION_FRESHNESS_ACCOUNTING_REQUIRED")
        if revision["attempted"]:
            first, second = inputs
            feedback = revision_feedback(posts[0], **{k: v for k,v in first.items() if k != "claims"})
            if (revision["not_attempted_reason"] is not None or revision["feedback"] != feedback
                    or second["answer"].answer_id == first["answer"].answer_id
                    or second["answer"].revision_of != first["answer"].answer_id
                    or {c.claim_id for c in first["claims"]} & {c.claim_id for c in second["claims"]}
                    or any(_digest(first[k]) != _digest(second[k]) for k in ("question","plan","memory","source_policy"))):
                raise ConfigurationError("CURRENT_REVISION_BINDING_REQUIRED")
            for key, role, operation in (("reviser_call_pin","reviser","revise"),
                    ("decomposition_call_pin","decomposer","claim_decomposer")):
                call = behavior._read_pin(root, revision[key])
                if (call.get("role") != role or call.get("operation") != operation
                        or call.get("source_identity") != expected_source
                        or call.get("runtime_contract_hashes") != receipt["runtime_contract_hashes"]
                        or call.get("provider_evidence_kind") != receipt["evidence_kind"]):
                    raise ConfigurationError("REVISION_EXECUTION_PROVENANCE_REQUIRED")
                if role == "reviser" and call.get("input_projection",{}).get("revision_feedback") != feedback:
                    raise ConfigurationError("REVISER_FEEDBACK_NOT_DELIVERED")
                if role == "decomposer" and call.get("adapter_result") != _json(second["claims"]):
                    raise ConfigurationError("FRESH_DECOMPOSITION_RESULT_REQUIRED")
        else:
            reason = revision["not_attempted_reason"]
            if (reason not in {"DIRECT_POST_ONLY","NOT_NEEDED","NO_GROUNDED_REMEDY","BUDGET_EXHAUSTED"}
                    or any(revision[k] is not None for k in ("feedback","reviser_call_pin","decomposition_call_pin"))
                    or (reason == "NOT_NEEDED" and posts[0].status.value != "pass")
                    or (reason == "NO_GROUNDED_REMEDY" and posts[0].revision_possible)):
                raise ConfigurationError("EXPLICIT_REVISION_NONAPPLICABILITY_REQUIRED")
        status, action = case["execution_status"], case["final_action"]
        if (status not in {"POST_OBSERVED","COMPLETED_ANSWER","COMPLETED_ABSTAIN"}
                or action != {"POST_OBSERVED":None,"COMPLETED_ANSWER":"ACCEPT","COMPLETED_ABSTAIN":"ABSTAIN"}[status]
                or (action == "ACCEPT" and posts[-1].status.value != "pass")
                or (action == "ABSTAIN" and posts[-1].status.value == "pass")
                or (action == "ABSTAIN" and not revision["attempted"]
                    and revision["not_attempted_reason"] not in {"NO_GROUNDED_REMEDY","BUDGET_EXHAUSTED"})):
            raise ConfigurationError("EXECUTION_FAILURE_IS_NOT_SEMANTIC_ABSTENTION")
        if (truth.get("expected_status") != posts[-1].status.value or truth.get("expected_final_action") != action):
            raise ConfigurationError("INDEPENDENT_EXPECTATION_NOT_MET")
        observed[identifier] = posts
    if oracle_rows is not None and set(observed) != set(oracle_rows):
        raise ConfigurationError("REFERENCE_ORACLE_ALL_CASES_REQUIRED")
    if not synthetic:
        pin = receipt["behavior_receipt_pin"]
        behavior_receipt = behavior._read_pin(root, pin)
        if (behavior_receipt.get("qualification_policy_pin") != receipt["qualification_policy_pin"]
                or behavior_receipt.get("runtime_contract_hashes") != receipt["runtime_contract_hashes"]):
            raise ConfigurationError("CURRENT_MANDATORY_BEHAVIOR_BINDING_REQUIRED")
        behavior.validate_artifact(root/pin["path"], pin["sha256"], workspace=root,
            expected_source=expected_source, contracts=contracts)
        live = behavior._read_pin(root, behavior_receipt["live_results_pin"])
        if {c["case_id"] for c in live["cases"]} != set(observed):
            raise ConfigurationError("MANDATORY_CASE_ACCOUNTING_MISMATCH")
        for case in live["cases"]:
            calls = [behavior._read_pin(root, p) for p in case["call_pins"]]
            native = [p for p,c in behavior._post_calls(calls)]
            if native != observed[case["case_id"]]:
                raise ConfigurationError("CURRENT_NATIVE_POST_PROVENANCE_MISMATCH")
            outer = next(c for c in results["cases"] if c["case_id"] == case["case_id"])
            if outer["revision"]["attempted"]:
                for key in ("reviser_call_pin", "decomposition_call_pin"):
                    actual = behavior._read_pin(root, outer["revision"][key])
                    if sum(actual == c for c in calls) != 1:
                        raise ConfigurationError("REVISION_CALL_NOT_IN_NATIVE_PROOF")
    return receipt
