"""Bind the exposed KOA cohort to the locked Task 16 reference package."""
import csv
import json
import re
from collections import Counter
from pathlib import Path

from ev_arag.common import Failure, ROOT, file_hash, write_json
from ev_arag.retrieval import CORPUS, CORPUS_CONFIG, load_corpus


HISTORY = ROOT / "research_execution_task16/continuation_package_b"
COHORT = HISTORY / "data/evaluation_cohort_manifest.json"
EVALUATION = HISTORY / "final_evaluation"
REFERENCE_LOCK = EVALUATION / "reference/locked_reference_manifest.json"
REFERENCE_MATRIX = REFERENCE_LOCK.with_name("final_reference_decision_matrix.csv")
SEMANTIC = EVALUATION / "final_semantic_evaluation"
RECOVERED = SEMANTIC / "recovered_agy/blinded_judging_workspace/questions_and_stage1_references.json"
RUBRIC = SEMANTIC / "locked_scoring_rubric.md"
SEMANTIC_PROTOCOL = SEMANTIC / "semantic_evaluation_protocol.md"
REFERENCE_VERSION = "EA_HOLDOUT24_STAGE1_OWNER_APPROVED_AI_ASSISTED_v1_LOCKED"
COHORT_NAME = "EA_HOLDOUT24"
DISTRIBUTION = {"ANSWERABLE": 16, "PARTIALLY_ANSWERABLE": 4, "NOT_ADDRESSED_IN_CORPUS": 4}


def _json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _questions():
    rows = _json(COHORT)["cohorts"][COHORT_NAME]["questions"]
    if (len(rows) != 24 or len({row["question_id"] for row in rows}) != 24
            or len({row["cluster_id"] for row in rows}) != 24):
        raise Failure("KOA_COHORT_INTEGRITY_FAILURE")
    return rows


def load_questions():
    """An independent runtime reader with no reference-package access."""
    return [{"id": row["question_id"], "question": row["question_text"]} for row in _questions()]


def _evidence_ids(value):
    return set(re.split(r"[;,]\s*", value)) - {"NONE", "NONE_IN_FROZEN_CORPUS", ""}


def load_references(corpus=None):
    """Verify and reuse the same Task 16 reference content used by blinded scoring."""
    corpus = load_corpus() if corpus is None else corpus
    lock = _json(REFERENCE_LOCK)
    if (lock["reference_content_version"] != REFERENCE_VERSION
            or lock["corpus_evidence_units_sha256"] != CORPUS_CONFIG["sha256"]
            or file_hash(REFERENCE_MATRIX) != lock["package_files"][REFERENCE_MATRIX.name]):
        raise Failure("KOA_REFERENCE_LOCK_MISMATCH")
    hashes = _json(SEMANTIC / "recovery_input_checksums.json")
    recovered_key = str(RECOVERED.relative_to(SEMANTIC)).replace("/", "\\")
    rubric_hash = _json(SEMANTIC / "locked_semantic_judgment_manifest.json")
    # The Task 16 local checksum register binds both pre-scoring inputs.
    if (file_hash(RECOVERED) != hashes[recovered_key]
            or not any(isinstance(section, dict) and section.get(RUBRIC.name) == file_hash(RUBRIC)
                       for section in rubric_hash.values())):
        raise Failure("KOA_REFERENCE_INPUT_CHECKSUM_MISMATCH")
    with REFERENCE_MATRIX.open(encoding="utf-8-sig", newline="") as src:
        matrix = {row["q_num"]: row for row in csv.DictReader(src)}
    by_number = _json(RECOVERED)
    cohorts = {r["question_id"]: r for r in _questions()}
    if set(matrix) != set(by_number) or len(matrix) != len(cohorts):
        raise Failure("KOA_REFERENCE_ROSTER_MISMATCH")
    text = RUBRIC.read_text(encoding="utf-8-sig")
    rules = {}
    for line in text.splitlines():
        for number in re.findall(r"Q\d{2}", line.split(":**", 1)[0]):
            if line.startswith("- **Q") and ":**" in line:
                rules.setdefault(number, line)
    result = {}
    for number, metadata in matrix.items():
        ref = by_number[number]
        qid = metadata["question_id"]
        fields = ("q_num", "question_id", "cluster_id", "topic_family", "final_corpus_answerability",
                  "final_expected_action", "supported_obligations", "unsupported_obligations")
        if qid not in cohorts or any(ref[key] != metadata[key] for key in fields):
            raise Failure("KOA_REFERENCES_DISAGREE_WITH_LOCKED_MATRIX")
        if any(ref[key] != value for key, value in cohorts[qid].items()):
            raise Failure("KOA_REFERENCE_QUESTION_MISMATCH")
        standalone = _evidence_ids(metadata["standalone_valid_corpus_ids"])
        fragments = _evidence_ids(metadata["parent_required_fragment_atomics"])
        if not (standalone | fragments) <= corpus.keys():
            raise Failure("KOA_REFERENCE_EVIDENCE_ID_INVALID")
        essential = re.findall(r"(Q\d{2}-O\d+) \(ESSENTIAL(?:\: PARTIAL)?\)", ref["supported_obligations"])
        if number == "Q21":
            # Historical evaluation counted the addressable psychosocial core (O2).
            # The separate O1 formal screening query is a required limitation, no clinical obligation.
            essential = ["Q21-O2"]
        result[qid] = {
            "q_num": number, "question_id": qid, "question": ref["question_text"],
            "cluster": ref["cluster_id"], "family": ref["topic_family"],
            "answerability": ref["final_corpus_answerability"], "expected_action": ref["final_expected_action"],
            "source_intent": ref["question_intent_and_guideline_scope"],
            "obligation_ids": sorted(essential),
            "supported_obligations": ref["supported_obligations"],
            "unsupported_obligations": ref["unsupported_obligations"],
            "expected_claims": ref["proposed_expected_material_claims"],
            "qualifiers": ref["required_conditions_qualifiers_and_limitations"],
            "answer_scope": ref["proposed_acceptable_answer_scope"],
            "prohibited_interpretations": ref["unsupported_or_prohibited_interpretations"],
            "corrected_scope": ref["applied_correction_and_policy_resolution"],
            "remaining_uncertainty": ref["remaining_uncertainty"],
            "locked_rubric_question_rule": rules.get(number),
            "standalone_ids": sorted(standalone), "fragment_ids": sorted(fragments),
            "justified_literal_abstention": number in {"Q18", "Q21"},
        }
    if Counter(ref["answerability"] for ref in result.values()) != DISTRIBUTION:
        raise Failure("KOA_REFERENCE_ANSWERABILITY_MISMATCH")
    return result


def cohort_manifest():
    references = load_references()
    return {
        "dataset": COHORT_NAME, "partition": "historical_exposed_evaluation", "one_execution_per_intent": True,
        "reference_version": REFERENCE_VERSION,
        "reference_provenance": "OWNER_APPROVED_AI_ASSISTED; source-passages inspection unattested",
        "dataset_terms": "existing local Task 16 project research artifacts; no public redistribution in Task 21",
        "corpus_release": _json(REFERENCE_LOCK)["corpus_release"],
        "answerability_counts": DISTRIBUTION,
        "inclusion": "all 24 locked questions; frozen full roster; no exclusions or Task 20 benchmark access",
        "inputs": {p.relative_to(ROOT).as_posix(): file_hash(p) for p in
                   (COHORT, REFERENCE_LOCK, REFERENCE_MATRIX, RECOVERED, RUBRIC, SEMANTIC_PROTOCOL, CORPUS)},
        "runtime_questions": load_questions(), "references": references,
    }


def write_manifest(path=None):
    path = Path(path) if path else Path(__file__).parent / "koa" / "cohort_manifest.json"
    value = cohort_manifest()
    write_json(path, value)
    return value


if __name__ == "__main__":
    print(f"Locked KOA cohort: {len(write_manifest()['runtime_questions'])} historical intents")
