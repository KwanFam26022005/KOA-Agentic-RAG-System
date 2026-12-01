"""Final execution gates. Review records and spend approvals come from people."""
import json
from pathlib import Path

from .benchmark import DIRECTORY
from .common import CONFIG, TASK, ROOT, PARENT, Failure, file_hash, read_jsonl
from .retrieval import load_corpus
from .smoke import APPROVAL

FINAL_LOCK = TASK / "final.lock.json"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def code_identity():
    code = sorted(TASK.glob("*.py"))
    inherited = ["scoped_retrieval.py", "llm.py", "member_post.py", "staged_post.py", "scoped_pairs.py",
                 "runner.py", "runner_workflow.py", "functional.py", "authorization.py", "control.py",
                 "post_decision.py", "answer_correctness.py", "coherent_post.py", "referenced_post.py",
                 "t16/authority_resolution.py", "t16/citation_contract.py", "t16/profile.py"]
    paths = [*code, TASK / "protocol.json", TASK / "evaluation_rubric.json",
             *(PARENT / "dv_ogec_rag" / name for name in inherited)]
    return {p.relative_to(ROOT).as_posix(): file_hash(p) for p in paths}


def spending_approval(scope, path=None):
    path = Path(path) if path else APPROVAL
    approval = read_json(path)
    require_fields = ("authorization_id", "cap_usd", "scope", "provenance")
    if any(not approval.get(key) for key in require_fields) or scope not in approval["scope"]:
        raise Failure("NO_APPROVED_SPENDING_SCOPE")
    if scope in ("final", "final_evaluation", "extended", "extended_evaluation") and not approval.get("final_authorized"):
        raise Failure("FINAL_BUDGET_NOT_AUTHORIZED")
    if scope.startswith("extended") and not approval.get("extended_authorized"):
        raise Failure("EXTENDED_BUDGET_NOT_AUTHORIZED")
    return approval


def _validate_reviews(reviews, reference_ids):
    if (len(reviews) != 2 or len({r.get("reviewer_id") for r in reviews}) != 2
            or not all(r.get("reviewer_id") and r.get("independent") is True and r.get("reviewed_at")
                       for r in reviews)
            or not any(r.get("clinical_expertise") for r in reviews)):
        raise Failure("INDEPENDENT_CLINICAL_REVIEW_NOT_ATTESTED")
    for record in reviews:
        label_path = TASK / record["label_file"]
        digest_key = record["label_sha256"]
        if file_hash(label_path) != digest_key:
            raise Failure("REVIEW_RECORD_HASH_MISMATCH")
        independent = read_jsonl(label_path)
        if len(independent) != len(reference_ids) or {row["question_id"] for row in independent} != reference_ids:
            raise Failure("INCOMPLETE_INDEPENDENT_REVIEW")


def validate_final_lock():
    if not FINAL_LOCK.exists():
        raise Failure("FINAL_PROTOCOL_AND_INDEPENDENT_REFERENCES_NOT_LOCKED")
    value = read_json(FINAL_LOCK)
    if value.get("status") != "locked" or not value.get("adjudication_owner") or not value.get("locked_at"):
        raise Failure("FINAL_LOCK_NOT_APPROVED")
    if value["analysis"] != CONFIG["analysis"] or value["code_file_sha256"] != code_identity():
        raise Failure("FROZEN_PROTOCOL_CODE_CHANGED")
    if not value.get("dev_api_and_operating_point_reviewed") or not value.get("semantic_novelty_reviewed"):
        raise Failure("DEVELOPMENT_FEASIBILITY_OR_NOVELTY_UNREVIEWED")
    questions = DIRECTORY / "final_questions.jsonl"
    if file_hash(questions) != value["questions_sha256"]:
        raise Failure("FINAL_QUESTION_BYTES_CHANGED")
    references = TASK / value["adjudicated_reference_file"]
    if file_hash(references) != value["adjudicated_reference_sha256"]:
        raise Failure("FINAL_REFERENCE_BYTES_CHANGED")
    rows = read_jsonl(references)
    ids = {r["question_id"] for r in rows}
    if len(rows) != 120 or ids != {q["question_id"] for q in read_jsonl(questions)}:
        raise Failure("FINAL_REFERENCE_COVERAGE_MISMATCH")
    _validate_reviews(value["independent_reviews"], ids)
    corpus = load_corpus()
    addr = 0
    for r in rows:
        if not r.get("recommendation_family") or not r.get("acceptable_release_actions"):
            raise Failure("INCOMPLETE_ADJUDICATED_REFERENCE")
        obligations = r["obligations"]
        if not obligations or len({o["obligation_id"] for o in obligations}) != len(obligations):
            raise Failure("INCOMPLETE_ADJUDICATED_OBLIGATIONS")
        addr += any(o["addressable"] for o in obligations)
        for o in obligations:
            witness_sets = o["supporting_evidence_sets"]
            if (bool(witness_sets) != o["addressable"] or any(not group for group in witness_sets)
                    or any(eid not in corpus or corpus[eid]["source_id"] not in r["source_constraints"]
                           for group in witness_sets for eid in group)):
                raise Failure("INADMISSIBLE_ADJUDICATED_EVIDENCE")
    if addr != CONFIG["planned"]["final_addressable"]:
        raise Failure("FINAL_ADDRESSABILITY_REQUIRES_PROTOCOL_RELOCK")
    return value


def require_extended(final_lock, analysis_file, final_run_id):
    record = read_json(analysis_file)
    if (record.get("result_scope") != "adjudicated_final_matched_input"
            or record.get("final_lock_sha256") != file_hash(FINAL_LOCK)
            or record.get("run_identity", {}).get("run_id") != final_run_id
            or record.get("primary", {}).get("decision") != "positive"):
        raise Failure("PRIMARY_CONTRAST_DID_NOT_AUTHORIZE_EXTENDED")
    stress = TASK / final_lock["adjudicated_stress_file"]
    if file_hash(stress) != final_lock["adjudicated_stress_sha256"]:
        raise Failure("STRESS_LOCK_INVALID")
    return stress
