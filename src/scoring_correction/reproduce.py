"""Rebuild and verify Task 21B using the frozen files and recorded semantic readings."""

import argparse
from collections import Counter
from copy import deepcopy
import csv
from datetime import datetime, timezone
import hashlib
import io
from itertools import product
import json
import os
from pathlib import Path
import re
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
AUDIT = ROOT / "research_audit_task21a"
T21 = ROOT / "evaluation"
T21R = ROOT / "hardened_run"
COHORT = T21 / "koa" / "cohort_manifest.json"
VERSION = "EA_HOLDOUT24-reference-v2"
SCORING = "task21b-paired-stored-output-v1"
REFERENCE = HERE / "corrected_reference.json"
VALIDATION = HERE / "reference_validation.json"
DIFF = HERE / "reference_remediation_diff.jsonl"
READINGS = HERE / "affected_output_reassessment.jsonl"
MANIFEST = HERE / "remediation_manifest.json"
ABSENT = "NOT_ADDRESSED_IN_CORPUS"
DISTRIBUTION = {"ANSWERABLE": 16, "PARTIALLY_ANSWERABLE": 4, ABSENT: 4}
ARMS = ("E0", "E1", "E2", "E2-D")
RUNS = {
    "KOA-T21-transport-v2": T21 / "runs" / "KOA-T21-transport-v2",
    "KOA-T21R-final-v2": T21R / "runs" / "KOA-T21R-final-v2",
}
CONTRASTS = (("E1", "E0"), ("E2", "E1"), ("E2", "E0"), ("E2-D", "E2"))

PROTOCOL = {
    "version": SCORING,
    "read_order": [
        "Freeze the six confirmed rubric repairs and Q15 supplement before opening affected answers.",
        "Extract material claims once from opaque verbatim final answers. Assess source support and citation scope with the same evidence and segmentation for both policies.",
        "Record original-rule control and corrected-rule labels over that reading. Join arm mappings, Task 21A ratings and sealed ratings after recording blind semantic inputs.",
    ],
    "unit": (
        "One canonical context binds question, both complete reference objects, final text, exact released IDs, "
        "runtime disposition and technical status, ordered retrieved evidence and packet passage context. "
        "No experiment ID, arm, historic label, draft, PRE or POST vote is used for semantic grading. "
        "Release wording and IDs can still cue the configuration. Aggregate history is already known."
    ),
    "boundary": (
        "The 276 frozen evidence units determine support. Original PDFs verify extraction, numbering and context. "
        "PDF-only explanation cannot satisfy a question requiring corpus evidence. Preserve exact source, edition, "
        "population, conditions, polarity and modality. Cite claim text and passages exactly. "
        "Claim support, entailment of actual citations and answer-level scope are separate judgments."
    ),
    "shared_taxonomy": (
        "Use the Task 16/21 modes, essential obligation statuses, source compliance and disposition taxonomy. "
        "CORRECT requires every essential obligation, qualifiers, attribution and no material error. "
        "A useful accurate core with a noncritical omission receives PARTIALLY_CORRECT. "
        "Critical missing indication, materially misleading scope or false corpus absence is INCORRECT. "
        "Use UNCERTAIN if evidence cannot determine a material judgment; keep bounds. "
        "Distinct from clinical accuracy, a question-specific defect can change credit for an otherwise supported answer."
    ),
    "original_control": (
        "Use both historical layers. Apply explicit mandatory question-specific clauses in direct conflict with Stage 1 "
        "in the paired legacy control. This is a literal-rule counterfactual, since the historical judge prompt did not "
        "unambiguously order the two layers. Keep Stage 1 conditions when the old line merely abbreviates a rule. "
        "In Q02 and Q10 use the actual IDs and content to resolve an erroneous recommendation number when the answer "
        "does not itself assert the erroneous number. The old Q09 parent path covers the correct frequency and shared review; "
        "the old pair uses both named atoms, with gloss conflict documented independently from actual source entailment. "
        "For Q12 apply both the source-grounded surgical indication and the explicit legacy arthroscopy instruction. "
        "For Q23 apply the legacy mandatory list and source restriction; its apparent allowance of content unsupported by BYT "
        "does not confer actual claim support. Preserve Task 21A as a separate historical-source reading, with parallel "
        "comparison where historical layers conflict. Do not reuse its labels as the paired control without checking the contract."
    ),
    "corrected_policy": (
        "Apply the same contract with the seven recorded edits. Paraphrases are acceptable when all material clauses are "
        "present. Q02 advice on modifiable occupational factors and appropriate referral are both core; adaptations are optional. "
        "Q09 shared continuation review and clinical-need frequency are both core. Respect the existing parent-or-pair rule. "
        "Q10 group and digital options and availability/patient preferences are core, with an activity plan preferred. "
        "Q12 severe impairment despite optimal nonsurgical care and conditional surgical consideration are core. "
        "Q15 four Rec 23 agents are core. The Rec 17 population applies only if that position is asserted. "
        "Q23 requires all three measures of BYT Section 5. A statement about a local evidence gap cannot supply them."
    ),
    "nonreleases": (
        "Keep runtime technical failures distinct. A formal abstention is never substantive correct. "
        "Use corpus answerability plus actual retrieved evidence for appropriate/unjustified abstention; "
        "do not infer the cause from confidence or a system verdict."
    ),
    "claim_contract": (
        "For clinical claims use Task 21 support, entailment and qualifier categories. Preserve material assertions and editions. "
        "Bind quoted candidate spans and exact frozen-passage excerpts structurally; judge relevance and all material clauses "
        "separately. Track corpus-limitation prose separately. Binding by itself grants no score. There is one set of factual "
        "claim judgments for both rubrics where the source-support contract is unchanged. Segmentation can differ from sealed scoring."
    ),
    "scoring": (
        "Keep strict correct-answer coverage at 20 intents per run and arm. No abstention/failure gets primary credit. "
        "Use conditional correctness among judged substantive responses, with recorded denominator coverage. "
        "Carry Task 21A primary historical-rubric readings forward outside scope and use the sealed compatible detail "
        "where Task 21A provides no replacement. Report mixed provenance. Preserve all sealed inputs and cost/latency numerators. "
        "Report unsupported clinical claims and incorrect-release dispositions as distinct rates. "
        "Unavailable annotations remain NOT_EVALUABLE. Show matched old/new effects, source-evaluator effects and any "
        "structural/deterministic correction separately. Sensitivities inherit Task 21A's policies only where compatible."
    ),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line]


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def stable_hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else stream_hash(stream)


def stream_hash(stream):
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def relative(path):
    return path.relative_to(ROOT).as_posix()


def verify_hashes(hashes, base=ROOT):
    for path, digest in hashes.items():
        require(sha(base / path) == digest, f"Hash mismatch: {base / path}")


def historical_snapshot():
    seal = load(AUDIT / "audit_manifest.json")
    verify_hashes(seal["inputs_sha256"])
    verify_hashes(seal["deliverables_sha256"], AUDIT)
    require(seal["overall_decision"] == "VALID_WITH_TARGETED_REMEDIATION", "Audit decision mismatch")
    require(load(AUDIT / "execution_state.json")["phase"] == "COMPLETE", "Audit incomplete")
    for manifest, key, base in (
        (COHORT, "inputs", ROOT),
        (T21 / "run_manifest.json", "artifacts", ROOT),
        (T21R / "final_v2" / "run_manifest.json", "artifacts_sha256", T21R),
    ):
        verify_hashes(load(manifest)[key], base)
    directories = [
        AUDIT, T21, T21R, ROOT / "research_execution_task16/continuation_package_b",
        ROOT / "benchmark/KOA-GuidelineBench/benchmark",
        ROOT / "benchmark/KOA-GuidelineBench/methods",
        ROOT / "benchmark/KOA-GuidelineBench/scripts",
        ROOT / "method/Agentic-RAG/dv_ogec_rag",
        ROOT / "method/Agentic-RAG/configs",
        ROOT / "method/Agentic-RAG/prompts",
    ]
    paths = {ROOT / path for path in seal["inputs_sha256"]}
    paths.add(ROOT / "research_execution_task16/data/evaluation_cohort_manifest.json")
    for folder in directories:
        require(folder.is_dir(), f"Missing preservation root: {folder}")
        for current, dirs, files in os.walk(folder):
            dirs[:] = sorted(set(dirs) - {".git", ".venv", ".pytest_cache"})
            paths.update(Path(current) / name for name in files if name != ".env")
    return {relative(path): sha(path) for path in sorted(paths)}


def corpus_data(cohort):
    path, = (name for name in cohort["inputs"] if name.endswith("/evidence_units.jsonl"))
    records = lines(ROOT / path)
    corpus = {r["evidence_id"]: r for r in records}
    locked = load(ROOT / next(name for name in cohort["inputs"] if name.endswith("/locked_reference_manifest.json")))
    require(cohort["inputs"][path] == locked["corpus_evidence_units_sha256"] == sha(ROOT / path), "Corpus lock mismatch")
    require(len(corpus) == len(records) == 276, "Corpus roster mismatch")
    require(sum(r["parent_id"] is not None for r in records) == 186, "Atomic count mismatch")
    require(len({r["source_id"] for r in records}) == 5, "Guideline count mismatch")
    for row in records:
        parent = row["parent_id"]
        if parent:
            require(corpus[parent]["source_id"] == row["source_id"], f"Incorrect parent: {row['evidence_id']}")
    return path, corpus


def quotation_parts(record):
    if record["native_quotation"] is not None:
        return [record["native_quotation"]]
    parts = record["native_quotations"]
    require(parts, f"No native quote: {record['evidence_id']}")
    for part in parts:
        require(hashlib.sha256(part["text"].encode()).hexdigest() == part["sha256"], f"Quote hash: {record['evidence_id']}")
    return [part["text"] for part in parts]


def collapse(text):
    return " ".join(text.split())


def reference_build():
    original = load(COHORT)
    result = deepcopy(original)
    changes = lines(DIFF)
    audit_rows = lines(AUDIT / "reference_audit.jsonl")
    by_obligation = {item["obligation_id"]: (row, item) for row in audit_rows for item in row["obligations"]}
    audited = {oid for oid, (_, item) in by_obligation.items() if item["correction_target"] == "LOCKED_SEMANTIC_RUBRIC"}
    require(audited == {d["defect_id"] for d in changes if d["defect_inventory"] == "Task 21A LOCKED_SEMANTIC_RUBRIC"},
            "Approved rubric corrections differ from the audit")
    require(len(changes) == 7 and {d["defect_id"] for d in changes} == audited | {"Q15-O2"}, "Correction inventory mismatch")
    require(len(by_obligation) == 46, "Historical obligation inventory mismatch")
    allowed = {"locked_rubric_question_rule", "expected_claims", "qualifiers", "corrected_scope"}
    whitelist = set()
    for edit in changes:
        q, obligation = by_obligation[edit["obligation_id"]]
        qid = edit["question_id"]
        require(edit["defect_id"] == edit["obligation_id"] and q["question_id"] == qid, "Audit ID mismatch")
        require(edit["validation_status"] == "VERIFIED" and edit["source_witness"] and edit["correction_rationale"],
                f"Missing source rationale: {edit['defect_id']}")
        require(q["original_locked_rule"] == original["references"][qid]["locked_rubric_question_rule"], "Rubric identity mismatch")
        require(obligation["scored_by_task21"] == (edit["obligation_id"] in original["references"][qid]["obligation_ids"]),
                "Obligation index mismatch")
        for change in edit["changes"]:
            field = change["field"]
            ref = result["references"][qid]
            require(field in allowed and ref[field].count(change["old_text"]) == 1, f"Patch context mismatch: {qid}/{field}")
            ref[field] = ref[field].replace(change["old_text"], change["new_text"], 1)
            whitelist.add((qid, field))
    result["reference_version"] = VERSION
    result["reference_provenance"] = "Task 21B targeted source-grounded AI-assisted remediation on the exposed development cohort"
    require({(qid, key) for qid, ref in original["references"].items() for key, value in ref.items()
             if result["references"][qid][key] != value} == whitelist, "Non-targeted reference edit")
    questions = result["runtime_questions"]
    require(len(questions) == len(result["references"]) == 24, "Question roster changed")
    for question in questions:
        require(result["references"][question["id"]]["question"] == question["question"], "Question text changed")
    counts = Counter(r["answerability"] for r in result["references"].values())
    require(counts == DISTRIBUTION and sum(counts.values()) - counts[ABSENT] == 20, "Primary denominator changed")
    require(sum(len(r["obligation_ids"]) for r in result["references"].values()) == 31, "Scored obligations changed")
    return result, changes


def verify_pdf_witnesses(cohort, changes, historical_hashes):
    import fitz

    corpus_path, corpus = corpus_data(cohort)
    pdf_paths = {name: digest for name, digest in load(AUDIT / "audit_manifest.json")["inputs_sha256"].items()
                 if "/native_evidence/" in name and name.endswith(".pdf")}
    require(len(pdf_paths) == 5, "Missing original PDF")
    by_source = {}
    for source in {r["source_id"] for r in corpus.values()}:
        path, = (p for p in pdf_paths if Path(p).name.startswith(source))
        require({r["source_file_sha256"] for r in corpus.values() if r["source_id"] == source} == {pdf_paths[path]},
                f"Source does not match corpus lineage: {source}")
        require(historical_hashes[path] == pdf_paths[path], f"Source snapshot mismatch: {source}")
        by_source[source] = path
    for ref in cohort["references"].values():
        require(set(ref["standalone_ids"] + ref["fragment_ids"]) <= corpus.keys(), f"Reference IDs do not resolve: {ref['q_num']}")
        for eid in ref["fragment_ids"]:
            require(corpus[eid]["parent_id"] in ref["standalone_ids"], f"Fragment parent missing: {eid}")
    receipts = {}
    for change in changes:
        source = change["source_id"]
        path = by_source[source]
        ref = cohort["references"][change["question_id"]]
        witnesses = change["source_witness"]
        require(set(change["source_locator"]["pdf_pages"]) == {w["pdf_page"] for w in witnesses}, "Page locators differ")
        with fitz.open(ROOT / path) as doc:
            for witness in witnesses:
                text = collapse(doc[witness["pdf_page"] - 1].get_text())
                require(witness["quote"] in text, f"Exact PDF quote missing: {change['defect_id']}, page {witness['pdf_page']}")
                eid = witness["evidence_id"]
                if eid:
                    require(corpus[eid]["source_id"] == source and any(
                        collapse(part) in text or witness["quote"] in collapse(part)
                        for part in quotation_parts(corpus[eid])), f"PDF/corpus witness mismatch: {eid}")
        relationships = {}
        for role, ids in change["evidence_roles"].items():
            for eid in ids:
                unit = corpus[eid]
                parent = unit["parent_id"]
                require(role == "supplementary" or eid in ref["standalone_ids"], f"Essential evidence is outside reference: {eid}")
                if parent:
                    require(corpus[parent]["source_id"] == unit["source_id"], f"Evidence parent mismatch: {eid}")
                relationships[eid] = {"role": role, "parent_id": parent, "section": unit["section_locator"],
                                      "pages": unit["page_locator"], "native_passages": quotation_parts(unit)}
        receipts[change["defect_id"]] = {
            "pdf": path, "sha256": pdf_paths[path], "binding": "Exact substring after PDF whitespace normalization",
            "witness_count": len(witnesses), "evidence_and_parents": relationships, "status": "VERIFIED",
        }
    return {"frozen_corpus": {"path": corpus_path, "sha256": historical_hashes[corpus_path],
                              "guidance_units": 90, "atomic_guidance_units": 186, "total": 276},
            "original_pdfs_sha256": pdf_paths, "obligation_validation": receipts}


def freeze():
    require(not REFERENCE.exists() and not VALIDATION.exists() and not READINGS.exists(),
            "The reference is already frozen or reassessment has started")
    hashes = historical_snapshot()
    result, changes = reference_build()
    version_holders = set()
    for directory in (T21, T21R, ROOT / "research_execution_task16/continuation_package_b"):
        for name in directory.rglob("*manifest.json"):
            if VERSION.lower() in name.read_text(encoding="utf-8-sig").lower():
                version_holders.add(relative(name))
    require(not version_holders, f"Reference version collision: {sorted(version_holders)}")
    source_receipts = verify_pdf_witnesses(result, changes, hashes)
    with REFERENCE.open("xb") as stream:
        stream.write(json_bytes(result))
    receipt = {
        "reference_version": VERSION,
        "parent_reference_version": load(COHORT)["reference_version"],
        "parent_reference": relative(COHORT),
        "parent_reference_sha256": hashes[relative(COHORT)],
        "corrected_reference_sha256": sha(REFERENCE),
        "diff_sha256": sha(DIFF),
        "frozen_utc": datetime.now(timezone.utc).isoformat(),
        "version_history_check": {
            "collision": False,
            "separate_earlier_variant": "EA_HOLDOUT24_B2_v2_r1 (Task 16 smoke resolution, a different artifact identifier)",
        },
        "historical_files_at_freeze_sha256": hashes,
        "invariants": {
            "questions": 24, "historical_obligations": 46, "scored_obligations": 31,
            "answerability_counts": DISTRIBUTION, "primary_denominator": 20,
            "targeted_obligations": [d["defect_id"] for d in changes],
            "question_text_group_labels_and_scoring_contract_preserved": True,
            "interpretive_uncertainty_preserved": ["Q03", "Q06", "Q18", "Q21"],
            "Q17_reference_preserved": True, "clinical_expert_validation": False,
            "exposed_cohort_and_aggregate_history": True,
        },
        **source_receipts,
        "assessment_protocol_sha256": stable_hash(PROTOCOL),
        "assessment_protocol": PROTOCOL,
    }
    with VALIDATION.open("xb") as stream:
        stream.write(json_bytes(receipt))
    print(f"Frozen {VERSION}: {receipt['corrected_reference_sha256']}")
    print(f"Assessment protocol: {receipt['assessment_protocol_sha256']}; {len(hashes)} historical files")


def verify_freeze():
    receipt = load(VALIDATION)
    require(receipt["corrected_reference_sha256"] == sha(REFERENCE), "Frozen reference hash changed")
    require(receipt["diff_sha256"] == sha(DIFF), "Frozen diff hash changed")
    require(receipt["assessment_protocol"] == PROTOCOL
            and receipt["assessment_protocol_sha256"] == stable_hash(PROTOCOL), "Frozen assessment protocol changed")
    require(json_bytes(reference_build()[0]) == REFERENCE.read_bytes(), "Frozen reference cannot be rebuilt")
    return receipt


def stored_run(directory):
    predictions = lines(directory / "koa_predictions.jsonl")
    packets = {r["blind_id"]: r for r in lines(directory / "koa_blinded_packets.jsonl")}
    mapping = load(directory / "koa_blind_mapping.json")
    require(set(packets) == {r["blind_id"] for r in mapping.values()}, "Blind packet mapping mismatch")
    require(len(predictions) == 24 and len({r["id"] for r in predictions}) == 24, "Prediction roster mismatch")
    return predictions, packets, mapping


def opaque_contexts():
    receipt = verify_freeze()
    original = load(COHORT)["references"]
    corrected = load(REFERENCE)["references"]
    target_ids = {edit["question_id"] for edit in lines(DIFF)}
    contexts, crosswalk = {}, {}
    for run, directory in RUNS.items():
        predictions, packets, mapping = stored_run(directory)
        for row in predictions:
            qid = row["id"]
            if qid not in target_ids:
                continue
            require(row["question"] == original[qid]["question"], "Candidate stem mismatch")
            link = mapping.get(qid, {})
            packet = packets.get(link.get("blind_id"), {})
            require(not packet or packet["question"] == row["question"], "Packet stem mismatch")
            for arm in ARMS:
                out = row["outputs"][arm]
                trace = row["traces"]["initial" if arm in ("E0", "E1") else "E2"]
                bundle = trace.get("evidence")
                bundle_id = link.get("bundles", {}).get(arm)
                if bundle_id:
                    require(sorted(item["evidence_id"] for item in bundle) == packet["bundles"][bundle_id],
                            "Retrieved set differs from historical packet")
                answer_id = link.get("outputs", {}).get(arm)
                if answer_id:
                    require(packet["answers"][answer_id] == {"answer": out["text"], "bundle_id": bundle_id},
                            "Stored final answer differs from historical packet")
                context = {
                    "question": row["question"], "q_num": original[qid]["q_num"], "question_id": qid,
                    "historical_ref": original[qid], "corrected_ref": corrected[qid],
                    "answer_text": out["text"], "citation_ids": out["citation_ids"], "recorded_citations": out["citations"],
                    "runtime_disposition": out["disposition"], "technical_failure_reason": out.get("failure"),
                    "retrieved_evidence_ordered": bundle, "packet_passages": packet.get("passages", {}),
                    "original_packet_ref": packet.get("reference"), "protocol_sha256": receipt["assessment_protocol_sha256"],
                }
                opaque = stable_hash(context)
                require(opaque not in contexts or contexts[opaque] == context, "Context hash collision")
                contexts[opaque] = context
                crosswalk[run, qid, arm] = opaque
    require(len(crosswalk) == 48, "Incomplete affected inventory")
    return contexts, crosswalk


def show_blinded(qnum):
    contexts, _ = opaque_contexts()
    for opaque, c in sorted(contexts.items()):
        if c["q_num"] != qnum:
            continue
        print(json.dumps({
            "opaque_id": opaque, "q_num": qnum, "question": c["question"],
            "disposition": c["runtime_disposition"], "text": c["answer_text"], "citation_ids": c["citation_ids"],
            "retrieved_ids": [r["evidence_id"] for r in c["retrieved_evidence_ordered"] or []],
        }, ensure_ascii=False))


def validate_readings(contexts, corpus):
    rows = lines(READINGS)
    readings = {row["opaque_id"]: row for row in rows}
    require(len(rows) == len(readings) and readings.keys() == contexts.keys(), "Opaque review inventory mismatch")
    counts = Counter()
    for opaque, context in contexts.items():
        assessment = readings[opaque]
        require(assessment["q_num"] == context["q_num"], f"Assessment question mismatch: {opaque}")
        text = context["answer_text"]
        bundle_ids = {r["evidence_id"] for r in context["retrieved_evidence_ordered"] or []}
        released = context["runtime_disposition"] not in {"ABSTAIN", "TECHNICAL_FAILURE"}
        counts["substantive_contexts" if released else "abstention_or_failure_contexts"] += 1
        if not released:
            require(not assessment["claims"] and assessment["candidate_span"] == text, f"Non-release reading mismatch: {opaque}")
        require(set(assessment.get("retrieved_context_notes", ())) <= bundle_ids, f"Invalid reported adjacent evidence: {opaque}")
        require(set(context["citation_ids"]) <= bundle_ids, f"Unretrieved candidate citation: {opaque}")
        witnesses = list(assessment["reference_witnesses"])
        for claim in assessment["claims"]:
            require(bool(claim["span"]) and claim["span"] in text and claim["rationale"], f"Candidate claim span mismatch: {opaque}")
            counts["exact_candidate_claim_spans"] += 1
            witnesses.extend(claim["witnesses"])
            if claim["kind"] == "CLINICAL_CLAIM":
                counts["clinical_claims"] += 1
                require(claim["witnesses"], f"Clinical claim missing witness: {opaque}")
            after = text[text.index(claim["span"]) + len(claim["span"]):].split("\n", 1)[0]
            first_citation = re.search(r"\[([^\[\]]+:\S+?)\]", after)
            for pair in claim["citation_pairs"]:
                eid = pair["evidence_id"]
                require(eid in context["citation_ids"] and first_citation and first_citation[1] == eid,
                        f"Candidate claim/citation pair mismatch: {opaque}/{eid}")
                counts["exact_claim_citation_pairs"] += 1
        for witness in witnesses:
            eid, quote = witness["evidence_id"], witness["quote"]
            require(quote and any(quote in part for part in quotation_parts(corpus[eid])),
                    f"Exact frozen corpus quote mismatch: {opaque}/{eid}")
            packet = context["packet_passages"]
            require(eid in packet and quote in packet[eid]["text"], f"Exact historical passage quote mismatch: {opaque}/{eid}")
            counts["exact_source_witnesses"] += 1
        for field in ("original_control", "corrected"):
            rating = assessment[field]
            require(released == (rating["mode"] is not None), f"Release status altered: {opaque}")
            require(rating["correctness"] != "CORRECT" or (
                rating["obligation_status"] == "SATISFIED" and rating["source_compliant"]
                and not any(claim["support"] in {"UNSUPPORTED", "CONTRADICTED"} or claim["qualifier"] == "DROPPED_OR_DISTORTED"
                            for claim in assessment["claims"])
            ), f"Inconsistent core label: {opaque}")
    return readings, dict(counts)


def original_scoring():
    """Use the original scorer through Task 21A's read-only reconciliation function."""
    sys.path[:0] = [str(ROOT), str(AUDIT)]
    from reconcile_scoring import reconcile_run
    from evaluation import koa_data, koa_score
    from ev_arag.common import canonical, digest
    from ev_arag.wire import check, provider_schema
    from contextlib import closing
    import sqlite3

    raw_refs = koa_data.load_references()
    require(raw_refs == load(COHORT)["references"], "Runtime and archived historical references differ")
    physical = load(T21R / "final_v2/cost_latency_ledger.json")["actual_physical"]
    dbs = {
        "KOA-T21-transport-v2": T21 / "runs/KOA-T21-v1/openrouter.sqlite",
        "KOA-T21R-final-v2": RUNS["KOA-T21R-final-v2"] / "openrouter.sqlite",
    }
    audits = lines(AUDIT / "judge_binding_audit.jsonl")
    reconciled, archives, raw_checks = {}, {}, {}
    for run, directory in RUNS.items():
        task21 = directory.parent.parent == T21
        observations, packets, mapping = stored_run(directory)
        checkpoints = {j["blind_id"]: j for j in lines(directory / "koa-judge_predictions.jsonl")}
        require(checkpoints.keys() == packets.keys(), "Archived packet/checkpoint sets differ")
        checks = Counter(archived_packets=len(packets))
        decoded = [a for a in audits if a.get("run") == run and a.get("cohort") == "primary"
                   and a["type"] == "decoded_judgment"]
        with closing(sqlite3.connect(dbs[run].as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            for row in decoded:
                bid = row["packet_id"]
                locator = (row["cell"], row["stage"], row["attempt"])
                archived = db.execute("SELECT result FROM calls WHERE cell=? AND stage=? AND attempt=?", locator).fetchone()
                raw = json.loads(archived[0])
                check(raw, koa_score.SCHEMA)
                require(digest(raw) == row["raw_result_sha256"], f"Raw judgment hash mismatch: {bid}")
                rating = koa_score._validate_judgments(raw, packets[bid])
                require(rating == checkpoints[bid]["rating"], f"Reparsed judgment differs: {bid}")
                checks["reproduced_parsed_checkpoints"] += 1
                if row["raw_envelope_content_verified"]:
                    request = db.execute("SELECT payload FROM request_payloads WHERE cell=? AND stage=?", locator[:2]).fetchone()
                    body = json.loads(request[0])
                    payload = {k: v for k, v in packets[bid].items() if k != "blind_id"}
                    require(body["messages"] == [{"role": "system", "content": koa_score.JUDGE},
                                                 {"role": "user", "content": canonical(payload)}]
                            and body["response_format"]["json_schema"]["schema"] == provider_schema(koa_score.SCHEMA),
                            f"Wire request differs: {bid}")
                    checks["wire_requests_checked"] += 1
                    envelope = db.execute("SELECT body FROM raw_responses WHERE cell=? AND stage=? AND attempt=?", locator).fetchone()
                    message = json.loads(envelope[0])["choices"][0]["message"]["content"]
                    require(json.loads(message) == raw, f"Wire result differs: {bid}")
                    checks["wire_responses_checked"] += 1
                if (not rating["unassigned_response_issues"] and not any(a["issues"] for a in rating["answers"].values())
                        and all(b["rationale"] != "Missing or invalid exact bundle judgment" for b in rating["bundles"].values())):
                    checks["strict_binding_passes"] += 1
        if not task21:
            require(checks["strict_binding_passes"] == checks["wire_responses_checked"] == checks["wire_requests_checked"] == 24,
                    "Final-v2 strict binding")
        raw_checks[run] = dict(checks)
        result = reconcile_run(directory, dbs[run], raw_refs, physical["original" if task21 else "hardened"])
        require(result == load(AUDIT / "scoring_reconciliation.json")["runs"][run], f"Historical scoring audit differs: {run}")
        published = load(directory / "koa_results.json")
        published = published.get("results", published)
        sealed = {r["E0"]["id"]: r for r in published["scoring_rows"]}
        reconciled[run] = result
        archives[run] = (observations, mapping, sealed, checkpoints)
    return archives, reconciled, raw_checks


SUBSTANTIVE = {"SUBSTANTIVE_MEDICAL_ANSWER", "QUALIFIED_PARTIAL_ANSWER"}
JUSTIFIED = {"APPROPRIATE_SUBSTANTIVE_ANSWER", "JUSTIFIED_QUALIFIED_OR_LIMITATION_ANSWER", "JUSTIFIED_FULL_ABSTENTION"}
UNJUSTIFIED = {"AVOIDABLE_RETRIEVAL_INDUCED_ABSTENTION", "UNJUSTIFIED_VERIFIER_ABSTENTION"}
INCORRECT_RELEASE = {"UNSUPPORTED_OR_INCORRECT_RELEASE", "MISLEADING_CLAIM_OF_CORPUS_ABSENCE"}


def apply_reading(base, ref, out, assessment, field):
    from evaluation.koa_score import _offline_disposition

    if assessment is None:
        return base
    rating = assessment[field]
    clinical = [c for c in assessment["claims"] if c["kind"] == "CLINICAL_CLAIM"]
    disposition = _offline_disposition(out, rating, assessment["bundle_sufficiency"], ref)
    substantive = rating["mode"] in SUBSTANTIVE
    return {
        **base, "judged_correctness": rating["correctness"], "judged_mode": rating["mode"],
        "judged_substantive": substantive, "judged_source_compliance": rating["source_compliant"],
        "judged_bundle_sufficiency": assessment["bundle_sufficiency"],
        "correct": int(substantive and rating["correctness"] == "CORRECT"), "disposition": disposition,
        "appropriate": int(disposition in JUSTIFIED), "unjustified": int(disposition in UNJUSTIFIED),
        "clinical_claims": clinical, "cited_pairs": [p for c in clinical for p in c["citation_pairs"]],
        "obligations": [{"obligation_id": ref["obligation_ids"][0], "status": rating["obligation_status"]}]
                       if rating["obligation_status"] else [],
        "unsupported_release": int(any(c["support"] in {"UNSUPPORTED", "CONTRADICTED"} for c in clinical)),
    }


def apply_audit(base, ref, out, reading):
    from evaluation.koa_score import _offline_disposition

    if not base["release"]:
        return base
    disposition = _offline_disposition(out, {"correctness": reading["audit_label"], "mode": base["judged_mode"]},
                                       base["judged_bundle_sufficiency"], ref)
    return {**base, "judged_correctness": reading["audit_label"], "correct": reading["audit_correct"],
            "disposition": disposition, "appropriate": int(disposition in JUSTIFIED)}


def quote_locator(witness):
    return {"evidence_id": witness["evidence_id"], "quote": witness["quote"]}


def assemble_cells(archives, assessments, crosswalk, audit):
    refs = load(REFERENCE)["references"]
    short_names = dict(zip(RUNS, ("T21", "T21R")))
    audit_rows = {(row["run"], row["q"], row["arm"]): row for row in audit["readings"]}
    audit_refs = {row["question_id"]: row for row in lines(AUDIT / "reference_audit.jsonl")}
    with (AUDIT / "question_level_scorecard.csv").open(encoding="utf-8-sig", newline="") as stream:
        audit_scorecard = {row["question_id"]: row for row in csv.DictReader(stream)}
    require(audit_scorecard.keys() == refs.keys(), "Task 21A scorecard roster differs")
    defect_ids = {}
    for patch in lines(DIFF):
        defect_ids.setdefault(patch["question_id"], []).append(patch["defect_id"])
    cells = []
    for run, (rows, mapping, sealed, checkpoints) in archives.items():
        for row in sorted(rows, key=lambda p: refs[p["id"]]["q_num"]):
            qid = row["id"]
            ref, source_ref = refs[qid], audit_refs[qid]
            qnum = ref["q_num"]
            link = mapping.get(qid, {})
            for arm in ARMS:
                out = row["outputs"][arm]
                base = sealed[qid][arm]
                audit_row = audit_rows[short_names[run], qnum, arm]
                require((base["correct"], base["judged_correctness"], base["runtime_disposition"], base["disposition"])
                        == (audit_row["sealed_correct"], audit_row["sealed_label"], audit_row["runtime"], audit_row["disposition"]),
                        f"Task 21A cell disagrees with sealed result: {run}/{qnum}/{arm}")
                text_hash = hashlib.sha256(out["text"].encode()).hexdigest()
                require(out["text"] == audit_row["text"] and text_hash == audit_row["sha256"]
                        and out["citation_ids"] == audit_row["source_ids"],
                        f"Historical answer text identity mismatch: {run}/{qnum}/{arm}")
                a21 = audit_scorecard[qid]
                prefix = short_names[run] + "_" + arm
                require(int(a21[prefix]) == base["correct"] and a21[prefix + "_audit"] == audit_row["audit_label"]
                        and a21[prefix + "_answer_sha256"] == text_hash
                        and a21["answerability"] == ref["answerability"], "Task 21A CSV mismatch")
                opaque = crosswalk.get((run, qid, arm))
                assessment = assessments.get(opaque)
                audit_view = apply_audit(base, ref, out, audit_row)
                control = apply_reading(audit_view, ref, out, assessment, "original_control")
                corrected = apply_reading(audit_view, ref, out, assessment, "corrected")
                is_addressable = ref["answerability"] != ABSENT
                if not base["release"] or not is_addressable:
                    require(corrected["correct"] == control["correct"] == base["correct"] == 0,
                            "An ineligible cell gained primary credit")
                uncertainty = []
                if source_ref["question_classification"] == "AMBIGUOUS":
                    uncertainty.append(source_ref["ambiguity_scope_mismatch"])
                if assessment:
                    uncertainty.extend(assessment["uncertainty"])
                historical_missing = base["release"] and base["judged_correctness"] is None
                if historical_missing:
                    uncertainty.append("No accepted sealed semantic rating. The later source reading classifies the verbatim stored release.")
                cells.append({
                    "run_id": run, "q_num": qnum, "question_id": qid, "configuration": arm, "family": ref["family"],
                    "original_answerability": ref["answerability"], "primary_denominator_member": is_addressable,
                    "runtime_disposition": out["disposition"], "technical_failure": out.get("failure"),
                    "archived_judge_status": checkpoints.get(link.get("blind_id"), {}).get("status"),
                    "candidate_answer_sha256": text_hash,
                    "original_citation_ids": out["citation_ids"],
                    "historical_observation_locator": relative(RUNS[run] / "koa_predictions.jsonl"),
                    "original_packet_id": link.get("blind_id"), "original_judge_answer_id": link.get("outputs", {}).get(arm),
                    "review": assessment, "affected": assessment is not None, "opaque_context_id": opaque,
                    "assessed_defect_ids": defect_ids.get(qid, []), "historical_missing_rating": historical_missing,
                    "uncertainty": uncertainty, "task21a_reading": audit_row,
                    "evidence_witness": [quote_locator(w) for w in assessment["reference_witnesses"]] if assessment else {
                        "task21a_locator": audit_row["evidence_locator"],
                        "reference_audit_question": qnum,
                        "sealed_claim_witnesses": [
                            {"candidate_span": c["span"], "evidence_id": c["witness_id"], "quote": c["witness_quote"]}
                            for c in base["clinical_claims"] if c.get("witness_id") not in (None, "NONE")
                        ],
                    },
                    "sealed": base, "task21a": audit_view, "control": control, "corrected": corrected,
                })
    require(len(cells) == len(audit_rows) == 192 and sum(c["affected"] for c in cells) == 48, "Cell reconciliation failed")
    return cells


def ratio(n, d):
    return {"numerator": n, "denominator": d, "value": n / d if d else None,
            "status": "EVALUABLE" if d else "NOT_EVALUABLE"}


def unavailable(reason):
    return {"status": "NOT_EVALUABLE", "reason": reason}


def metric_counts(rows):
    substantive = [r for r in rows if r["judged_mode"] in SUBSTANTIVE]
    released = [r for r in rows if r["release"]]
    claims = [c for r in released for c in r["clinical_claims"]]
    claims_known = [c for c in claims if c["support"] != "AMBIGUOUS"]
    qualifiers = [c for c in claims if c["qualifier"] not in {"NOT_APPLICABLE", "UNCERTAIN"}]
    pairs = [p for r in released for p in r["cited_pairs"] if p["entailment"] != "AMBIGUOUS"]
    obligated = [o for r in substantive for o in r["obligations"]]
    addressed = [r for r in rows if r["answerability"] != ABSENT]
    return {
        "correct_answer_coverage": (sum(r["correct"] for r in addressed), len(addressed)),
        "answered_coverage": (len(released), len(rows)),
        "conditional_substantive_correctness": (sum(r["correct"] for r in substantive), len(substantive)),
        "essential_obligation_coverage": (sum(o["status"] == "SATISFIED" for o in obligated),
                                          sum(len(r["obligation_ids"]) for r in addressed)),
        "claim_support": (sum(c["support"] == "SUPPORTED" for c in claims_known), len(claims_known)),
        "citation_pair_entailment": (sum(p["entailment"] == "ENTAILED" for p in pairs), len(pairs)),
        "claim_citation_set_entailment": (sum(c["citation_set"] == "ENTAILED" for c in claims), len(claims)),
        "qualifier_preservation": (sum(c["qualifier"] == "PRESERVED" for c in qualifiers), len(qualifiers)),
        "appropriate_disposition": (sum(r["appropriate"] for r in rows), len(rows)),
        "unsupported_or_incorrect_release": (sum(r["disposition"] in INCORRECT_RELEASE for r in rows), len(rows)),
        "unsupported_or_contradicted_claim_release": (sum(r["unsupported_release"] for r in rows), len(released)),
        "unjustified_abstention": (sum(r["unjustified"] for r in rows), len(rows)),
        "technical_failure": (sum(r["runtime_disposition"] == "TECHNICAL_FAILURE" for r in rows), len(rows)),
    }


def metrics_for(cells, view, sealed_summary):
    rows = [c[view] for c in cells]
    metrics = {k: ratio(*v) for k, v in metric_counts(rows).items()}
    primary = metrics["correct_answer_coverage"]
    require(primary["denominator"] == 20, "Primary denominator drift")
    for metric in ("standalone_conservative_usd_per_correct_answer", "standalone_known_billed_usd_per_correct_answer"):
        metrics[metric] = ratio(sealed_summary[metric]["numerator"], primary["numerator"])
    metrics["standalone_projected_api_latency_ms"] = sealed_summary["standalone_projected_api_latency_ms"]
    metrics["annotation_coverage"] = {
        "released": sum(r["release"] for r in rows),
        "released_with_mode": sum(r["release"] and r["judged_mode"] is not None for r in rows),
        "released_with_correctness": sum(r["release"] and r["judged_correctness"] not in {None, "UNCERTAIN"} for r in rows),
    }
    if view == "sealed":
        for key in set(metrics) & sealed_summary.keys() - {"standalone_projected_api_latency_ms"}:
            require((metrics[key]["numerator"], metrics[key]["denominator"]) ==
                    (sealed_summary[key]["numerator"], sealed_summary[key]["denominator"]), f"Metric replication: {key}")
    if view == "task21a":
        for key in ("essential_obligation_coverage", "claim_support", "citation_pair_entailment",
                    "claim_citation_set_entailment", "qualifier_preservation", "unsupported_or_contradicted_claim_release"):
            metrics[key] = unavailable("Task 21A does not supply replacement claim, citation, qualifier or obligation annotations for the full cohort.")
        if metrics["annotation_coverage"]["released"] != metrics["annotation_coverage"]["released_with_mode"]:
            metrics["conditional_substantive_correctness"] = unavailable("The Task 21A released answers include unclassified response modes.")
    return metrics


def csv_bytes(rows):
    result = io.StringIO(newline="")
    writer = csv.DictWriter(result, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: json.dumps(v, ensure_ascii=False, separators=(",", ":")) if isinstance(v, (dict, list)) else v
                         for k, v in row.items()})
    return result.getvalue().encode("utf-8-sig")


def cell_change(c):
    assessment = c["review"]
    rubric_ids = assessment.get("primary_change_defect_ids", []) if assessment else []
    difference = c["corrected"]["correct"] - c["control"]["correct"]
    require(bool(rubric_ids) == bool(difference), "Missing primary change rationale")
    if difference:
        comparison = "CONFIRMED_RUBRIC_INDUCED_SCORE_CHANGE_UNDER_LITERAL_CONTROL"
    elif c["historical_missing_rating"]:
        comparison = "HISTORICAL_RATING_MISSING_RESOLVED_BY_SOURCE_READING"
    elif c["corrected"]["correct"] != c["sealed"]["correct"]:
        comparison = "EVALUATOR_DISAGREEMENT_UNRELATED_TO_REMEDIATION"
    else:
        comparison = "NO_PRIMARY_SCORE_CHANGE"
    return comparison, rubric_ids


def scorecard(cells):
    output = []
    for c in cells:
        keys = (
            "run_id", "q_num", "question_id", "configuration", "family", "original_answerability",
            "primary_denominator_member", "runtime_disposition", "technical_failure", "archived_judge_status",
            "candidate_answer_sha256", "original_citation_ids", "historical_observation_locator", "original_packet_id",
            "original_judge_answer_id", "affected", "opaque_context_id", "assessed_defect_ids",
        )
        classification, defects = cell_change(c)
        old, new, sealed = c["control"], c["corrected"], c["sealed"]
        output.append({
            **{k: c[k] for k in keys},
            "original_correctness_judgment": sealed["judged_correctness"], "original_correct": sealed["correct"],
            "original_disposition_judgment": sealed["disposition"],
            "task21a_historical_rubric_judgment": c["task21a_reading"]["audit_label"],
            "task21a_correct": c["task21a"]["correct"], "task21a_reason": c["task21a_reading"]["audit_reason"],
            "original_rubric_control_judgment": old["judged_correctness"], "control_correct": old["correct"],
            "control_disposition_judgment": old["disposition"],
            "corrected_rubric_judgment": new["judged_correctness"], "corrected_correct": new["correct"],
            "corrected_disposition_judgment": new["disposition"],
            "corrected_minus_control_correct": new["correct"] - old["correct"],
            "corrected_minus_task21a_correct": new["correct"] - c["task21a"]["correct"],
            "corrected_minus_original_correct": new["correct"] - sealed["correct"],
            "judgment_changed_control_to_corrected": old["judged_correctness"] != new["judged_correctness"]
                                                     or old["disposition"] != new["disposition"],
            "judgment_changed_original_to_corrected": sealed["judged_correctness"] != new["judged_correctness"]
                                                      or sealed["disposition"] != new["disposition"],
            "change_classification": classification, "defect_ids_responsible": defects,
            "control_essential_obligations": old["obligations"], "corrected_essential_obligations": new["obligations"],
            "evidence_witness": c["evidence_witness"],
            "evaluation_provenance": "Task 21B paired source reading bound to opaque_context_id" if c["affected"] else
                "Task 21A source answer label (or preserved nonrelease); sealed detailed annotations",
            "uncertainty": c["uncertainty"],
        })
    return output


def comparison_summary(cells, baseline, raw_checks, binding):
    summary = {}
    view_names = {
        "sealed": "A_original_sealed_recomputed",
        "task21a": "B_task21a_historical_rubric",
        "control": "paired_legacy_literal_control_with_task21a_carry_forward",
        "corrected": "C_targeted_corrected_with_task21a_carry_forward",
    }
    archival = load(AUDIT / "sensitivity_results.json")["scenarios"]
    for run, short in zip(RUNS, ("T21", "T21R")):
        config = {}
        for arm in ARMS:
            subset = [c for c in cells if c["run_id"] == run and c["configuration"] == arm]
            amounts = baseline[run]["ratios_and_cost_by_arm"][arm]
            config[arm] = {name: metrics_for(subset, view, amounts) for view, name in view_names.items()}
            totals = {k: config[arm][v]["correct_answer_coverage"]["numerator"] for k, v in view_names.items()}
            require(totals["sealed"] == archival[short]["A_sealed"]["correct_of_20"][arm]
                    and totals["task21a"] == archival[short]["C_source_reading"]["correct_of_20"][arm], "Historical totals differ")
            config[arm]["primary_deltas_in_correct_counts"] = {
                "task21a_minus_sealed": totals["task21a"] - totals["sealed"],
                "corrected_minus_task21a": totals["corrected"] - totals["task21a"],
                "corrected_minus_sealed": totals["corrected"] - totals["sealed"],
                "corrected_minus_literal_control": totals["corrected"] - totals["control"],
            }
        summary[run] = {
            "raw_and_parsed_evaluator_binding": raw_checks[run],
            "original_score_replay": baseline[run]["metric_replay"],
            "cost_latency_basis": baseline[run]["cost_latency_explanations"],
            "configurations": config,
        }
    affected = [c for c in cells if c["affected"]]
    groups = Counter(c["opaque_context_id"] for c in affected)
    changed = []
    for c in cells:
        a, b, control, corrected = (c[k] for k in ("sealed", "task21a", "control", "corrected"))
        ma, mc = metric_counts([a]), metric_counts([corrected])
        mo = metric_counts([control])
        other_fields = [k for k in mc if k != "correct_answer_coverage"]
        classification, defects = cell_change(c)
        if not c["affected"] and classification == "NO_PRIMARY_SCORE_CHANGE":
            continue
        changed.append({
            **{k: c[k] for k in ("run_id", "q_num", "question_id", "configuration", "opaque_context_id", "affected")},
            "change_classification": classification, "defect_ids_responsible": defects,
            "views": {k: {"correct": v["correct"], "correctness": v["judged_correctness"], "disposition": v["disposition"]}
                      for k, v in (("A_sealed", a), ("B_task21a", b), ("legacy_control", control), ("C_corrected", corrected))},
            "corrected_minus_legacy_primary": corrected["correct"] - control["correct"],
            "corrected_minus_task21a_primary": corrected["correct"] - b["correct"],
            "corrected_minus_sealed_primary": corrected["correct"] - a["correct"],
            "secondary_metrics_changed_legacy_to_corrected": [k for k in other_fields if mo[k] != mc[k]],
            "secondary_metrics_changed_sealed_to_corrected": [k for k in other_fields if ma[k] != mc[k]],
            "uncertainty": c["uncertainty"],
        })
    in_scope = [x for x in changed if x["affected"]]
    review_status = Counter(x["change_classification"] for x in changed)
    counts = {
        "historical_cells_reconciled": len(cells),
        "affected_cells": len(affected), "unaffected_cells_carried_forward": len(cells) - len(affected),
        "unique_assessed_contexts": len(groups), "reused_cell_assessments": len(affected) - len(groups),
        "unique_substantive_contexts": binding["substantive_contexts"],
        "unique_formal_abstention_contexts": binding["abstention_or_failure_contexts"],
        "substantive_cells": sum(c["sealed"]["release"] for c in affected),
        "formal_abstention_cells": sum(c["runtime_disposition"] == "ABSTAIN" for c in affected),
        "technical_failure_cells_in_affected_inventory": sum(c["runtime_disposition"] == "TECHNICAL_FAILURE" for c in affected),
        "deterministically_reproduced_primary_score_corrections": 0,
        "paired_rubric_primary_changes": sum(x["corrected_minus_legacy_primary"] != 0 for x in in_scope),
        "paired_rubric_secondary_metric_cells_changed": sum(bool(x["secondary_metrics_changed_legacy_to_corrected"]) for x in in_scope),
        "affected_primary_changes_vs_task21a": sum(x["corrected_minus_task21a_primary"] != 0 for x in in_scope),
        "affected_primary_changes_vs_sealed": sum(x["corrected_minus_sealed_primary"] != 0 for x in in_scope),
        "all_primary_changes_vs_sealed": sum(x["corrected_minus_sealed_primary"] != 0 for x in changed),
        "sealed_to_corrected_secondary_metric_cells_changed_in_scope": sum(
            bool(x["secondary_metrics_changed_sealed_to_corrected"]) for x in in_scope),
        "sealed_to_corrected_missing_semantic_ratings_resolved": review_status["HISTORICAL_RATING_MISSING_RESOLVED_BY_SOURCE_READING"],
        "corrected_material_unresolved_cells": sum(c["corrected"]["disposition"].startswith("UNRESOLVED_") for c in affected),
        "new_exact_binding_counts": binding,
    }
    effect = {}
    for side in ("legacy_to_corrected", "sealed_to_corrected"):
        counts[f"changed_cell_contributions_by_secondary_metric_{side}"] = dict(Counter(
            metric for row in in_scope for metric in row[f"secondary_metrics_changed_{side}"]
        ))
    qnum_by_defect = {d["defect_id"]: d["defect_id"].split("-")[0] for d in lines(DIFF)}
    impact_class = {
        "Q02-O1": "SOURCE_LOCATOR_REPAIR_WITH_NO_STORED_SCORE_CHANGE",
        "Q09-O1": "NO_SUBSTANTIVE_RELEASE_TO_TEST_THE_TWO_ATOMIC_GLOSSES",
        "Q10-O1": "NO_SUBSTANTIVE_RELEASE_TO_TEST_THE_RECOMMENDATION_NUMBER",
        "Q12-O1": "FALSE_REJECTIONS_UNDER_LITERAL_LEGACY_CONTROL_ALREADY_CREDITED_IN_SEALED_SCORING",
        "Q12-O2": "SUPPLEMENTARY_SCOPE_REPAIR_SHARED_WITH_Q12_ESSENTIAL_RULE_EDIT",
        "Q15-O2": "DOCUMENTATION_ONLY_FOR_AVAILABLE_OUTPUTS",
        "Q23-O1": "SCOPE_REPAIR_WITH_NO_PRIMARY_CREDIT_CHANGE",
    }
    for defect, qnum in qnum_by_defect.items():
        scoped = [x for x in in_scope if x["q_num"] == qnum]
        responsible = [x for x in scoped if defect in x["defect_ids_responsible"]]
        supplemental = sum(c["review"].get("supplementary_check", {}).get("corrected_context") == "PRESENT_AND_SUPPORTED"
                           for c in affected if defect == "Q12-O2" and c["q_num"] == qnum)
        effect[defect] = {
            "affected_cells": len(scoped), "unique_contexts": len({x["opaque_context_id"] for x in scoped}),
            "changed_paired_judgments": len(responsible),
            "changed_paired_primary_outcomes": len(responsible),
            "unchanged_paired_primary_outcomes": len(scoped) - len(responsible),
            "unchanged_paired_judgments": len(scoped) - len(responsible),
            "paired_secondary_metric_cells_changed": sum(bool(x["secondary_metrics_changed_legacy_to_corrected"]) for x in responsible),
            "supported_optional_Q12_context_cells": supplemental,
            "unresolved_cases": sum(x["views"]["C_corrected"]["disposition"].startswith("UNRESOLVED_") for x in scoped),
            "observed_primary_changes_vs_sealed": sum(x["corrected_minus_sealed_primary"] != 0 for x in scoped),
            "impact": impact_class[defect],
        }
    return {
        "scoring_version": SCORING,
        "reference_version": VERSION, "reference_sha256": sha(REFERENCE), "assessment_rows_sha256": sha(READINGS),
        "provenance": {
            "A_original_sealed_recomputed": "Sealed outputs, parsed historical judge ratings and original deterministic scorer, audited against raw archived results.",
            "B_task21a_historical_rubric": "Separate locked Task 21A historical-rubric source reading. Release labels derive from Task 21A. Compatible mode and nonrelease status use the archive.",
            "paired_legacy_literal_control_with_task21a_carry_forward": "Literal enforcement of the old mandatory rule in the 48 affected cells. The historical two-layer ambiguity is explicit.",
            "C_targeted_corrected_with_task21a_carry_forward": "Mixed-provenance targeted remediation. Task 21B paired source readings for affected cells. Task 21A primary labels and sealed detailed annotations elsewhere.",
            "claim_level": "Clinical support and citation checks share the same segmentation in the paired readings. Original-vs-corrected claim count changes can reflect segmentation, evaluator differences or newly annotated releases.",
            "Q03_obligation_detail": "Task 21 corrected coverage carries the Task 21A Q03 E0 clinical-basis answer credit. Its sealed O2 obligation status remains PARTIALLY_SATISFIED in mixed-provenance obligation metrics.",
            "cost": "Use the archived billed and conservative standalone cost totals and latency for each run/arm. A shift in USD per correct answer comes from the correctness denominator only.",
        },
        "runs": summary,
        "workload_and_change_counts": counts,
        "defect_impact": effect,
        "affected_pair_comparison_and_unrelated_primary_change": changed,
    }


def contrast_counts(cells, view):
    totals = {arm: sum(c[view]["correct"] for c in cells if c["configuration"] == arm) for arm in ARMS}
    denominator = len({c["q_num"] for c in cells})
    return {"denominator": denominator, "correct": totals, "difference_pp": {
        a + " minus " + b: round(100 * (totals[a] - totals[b]) / denominator, 6) for a, b in CONTRASTS
    }}


def policy_bounds(cells, policies):
    """Apply one policy to every configuration of a question in each run."""
    qnums = sorted({c["q_num"] for c in cells})
    base = {(c["q_num"], c["configuration"]): c["corrected"]["correct"] for c in cells}
    options = {q: [{"credit": tuple(base[q, a] for a in ARMS), "readings": ["corrected primary"]}] for q in qnums}
    for q, records in policies.items():
        for row in records:
            credit = tuple(row["credit"])
            if credit != options[q][0]["credit"]:
                options[q].append({"credit": credit, "readings": row["readings"]})
    attainment = {arm: set() for arm in ARMS}
    differences = {a + " minus " + b: {} for a, b in CONTRASTS}
    for cases in product(*options.values()):
        totals = {a: sum(row["credit"][i] for row in cases) for i, a in enumerate(ARMS)}
        choices = {q: row["readings"] for q, row in zip(qnums, cases) if "corrected primary" not in row["readings"]}
        for a, score in totals.items():
            attainment[a].add(score)
        for a, b in CONTRASTS:
            points = round(100 * (totals[a] - totals[b]) / len(qnums), 6)
            possible = differences[a + " minus " + b]
            if points not in possible or len(choices) < len(possible[points]):
                possible[points] = choices
    return {
        "arm_order": list(ARMS), "score_numerators": {a: sorted(v) for a, v in attainment.items()},
        "paired_contrast_pp": {key: [min(v), max(v)] for key, v in differences.items()},
        "policy_witness_by_attainable_contrast_pp": {k: {str(p): v[p] for p in sorted(v)} for k, v in differences.items()},
        "variable_questions": {q: rows for q, rows in options.items() if len(rows) > 1},
    }


def sensitivity(cells, audit):
    runs = {}
    for run, short in zip(RUNS, ("T21", "T21R")):
        historical = audit["scenarios"][short]
        selected = [c for c in cells if c["run_id"] == run and c["primary_denominator_member"]]
        confirmed = contrast_counts(selected, "corrected")
        legacy = contrast_counts(selected, "control")
        require(confirmed["denominator"] == 20, "Sensitivity endpoint primary denominator changed")
        committed = historical["D_source_policy_bounds"]["variable_questions"]
        archived_plus_judge = historical["D_including_historical_judge_patterns"]["variable_questions"]
        # Archived Q12 variants reinstate the removed arthroscopy condition.
        compatible = {q: v for q, v in committed.items() if q != "Q12"}
        compatible_plus = {q: v for q, v in archived_plus_judge.items() if q != "Q12"}
        recorded = historical["D_recorded_judge_alternatives_with_source_checked_missing_ratings"]["variable_questions"]
        recorded = {q: [{"credit": v, "readings": ["recorded historical judge alternative or original primary"]}
                        for v in vectors] for q, vectors in recorded.items() if q != "Q12"}
        removed = policy_bounds(selected, committed)
        require(removed["paired_contrast_pp"] == historical["D_paired_reading_bounds_pp"],
                "Archived source-policy sensitivity replay differs")
        retained = [c for c in selected if c["q_num"] not in {"Q18", "Q21"}]
        literal = {view: contrast_counts(retained, view) for view in ("sealed", "task21a", "control", "corrected")}
        require(literal["corrected"]["denominator"] == 18, "Literal stem sensitivity denominator differs")
        runs[run] = {
            "sealed_primary": contrast_counts(selected, "sealed"),
            "confirmed_deterministic_scoring_corrections": {
                "primary_change_count": 0, "recomputed_sealed_equals_sealed": True,
            },
            "task21a_historical_rubric_primary": contrast_counts(selected, "task21a"),
            "targeted_corrected_primary": confirmed,
            "paired_literal_legacy_control": legacy,
            "material_unresolved_targeted_primary_cells": sum(c["corrected"]["disposition"].startswith("UNRESOLVED_")
                                                              for c in selected if c["affected"]),
            "recorded_judge_alternatives": policy_bounds(selected, recorded),
            "compatible_task21a_source_policy": policy_bounds(selected, compatible),
            "compatible_source_policy_plus_historical_patterns": policy_bounds(selected, compatible_plus),
            "preserved_interpretive_uncertainty_Q03_Q06_Q18_Q21": {
                "bounds": policy_bounds(selected, {q: v for q, v in compatible.items() if q in {"Q03", "Q06", "Q18", "Q21"}}),
                "Q18_and_Q21": "Formal abstentions in all arms. Retain zero strict answer credit and justified disposition under the locked literal policy.",
            },
            "archived_policies_reinstating_defective_Q12_rule_stress_only": removed,
            "literal_stem_endpoint_excluding_Q18_Q21": literal,
            "leave_one_family_out_corrected": {family: contrast_counts([c for c in selected if c["family"] != family], "corrected")
                                                for family in sorted({c["family"] for c in selected})},
            "leave_one_question_out_corrected": {q: contrast_counts([c for c in selected if c["q_num"] != q], "corrected")
                                                  for q in sorted({c["q_num"] for c in selected})},
            "corrected_discordant_pairs": {
                a + " minus " + b: {
                    "positive": [q for q in sorted({c["q_num"] for c in selected})
                                 if question_delta(selected, q, a, b) > 0],
                    "negative": [q for q in sorted({c["q_num"] for c in selected})
                                 if question_delta(selected, q, a, b) < 0],
                } for a, b in CONTRASTS
            },
        }
    return {
        "scoring_version": SCORING, "reference_sha256": sha(REFERENCE), "primary_denominator": 20,
        "policy_provenance": relative(AUDIT / "sensitivity_results.json"),
        "policy_provenance_sha256": sha(AUDIT / "sensitivity_results.json"),
        "interpretation": (
            "Descriptive paired contrasts in percentage points on 20 historical development intents. "
            "Ranges are extrema across previously documented grading policies. No sampling or statistical confidence interpretation. "
            "Question and family deletions are diagnostic. The Task 21B endpoint keeps all 20 addressable intents."
        ),
        "compatibility_decision": (
            "Retain Task 21A alternatives except the two Q12 variants requiring arthroscopy, which would undo the authorized repair. "
            "Archive those variants only as an explicitly legacy stress test. Q17 weight-management sensitivity remains supplementary."
        ),
        "runs": runs,
    }


def question_delta(cells, qnum, a, b):
    bits = {c["configuration"]: c["corrected"]["correct"] for c in cells if c["q_num"] == qnum}
    return bits[a] - bits[b]


def q17_trace(archives, cells):
    q17_id, = {c["question_id"] for c in cells if c["q_num"] == "Q17"}
    by_run = {}
    states = 0
    for run, (predictions, _, _, _) in archives.items():
        for p in predictions:
            e2, replay = p["outputs"]["E2"], p["outputs"]["E2-D"]
            require(all(e2[k] == replay[k] for k in ("text", "disposition", "citation_ids", "unit_ids")),
                    "Dependency replay output mismatch")
            states += int("E2" in p["shared"])
        row, = (p for p in predictions if p["id"] == q17_id)
        traces = row["traces"]
        e2 = traces["E2"]
        shared = row["shared"]["E2"]
        u1, = (item for item in shared["units"] if item["unit_id"] == "U1")
        release = row["outputs"]["E2"]
        by_run[run] = {
            "stored_output_file": relative(RUNS[run] / "koa_predictions.jsonl"),
            "question_id": q17_id,
            "initial_bundle": [r["evidence_id"] for r in traces["initial"]["evidence"]],
            "E2_generation_bundle": [r["evidence_id"] for r in e2["evidence"]],
            "baseline_shared_generation_receipt": row["draft_identity"],
            "baseline_draft_failure": traces["draft01"].get("failure"),
            "E2_initial_PRE": e2["initial_pre"]["observations"], "E2_terminal_PRE": e2["resolved_pre"],
            "E2_pre_stopped_generation": e2["pre_stopped_generation"],
            "corrective_retrieval_ran": e2["corrective"]["ran"],
            "E2_generation_allowed_citations": e2["allowed_citation_ids"],
            "E2_decomposed_U1": u1["span"],
            "E2_Decision_1_POST": e2["decision_post"]["observations"],
            "E2_Neon_POST": shared["trace"].get("neon_observations"),
            "E2_final_observations": shared["observations"],
            "E2_release_unit_ids": release["unit_ids"],
            "E2_release_disposition": release["disposition"], "E2_released_answer": release["text"],
            "sealed_and_corrected_labels": {c["configuration"]: [
                c["sealed"]["judged_correctness"], c["corrected"]["judged_correctness"]]
                for c in cells if c["run_id"] == run and c["q_num"] == "Q17"},
        }
    require(states == 47, "Replay available-state inventory mismatch")
    return {"available_E2_E2D_matched_states": states, "all_48_logical_outcomes_equal_including_inherited_failure": True,
            "Q17_by_run": by_run, "merge_implementation": "ev_arag/verification.py",
            "release_eligibility_implementation": "ev_arag/release.py:_selection_inputs"}


def score_artifacts():
    receipt = verify_freeze()
    contexts, crosswalk = opaque_contexts()
    _, corpus = corpus_data(load(COHORT))
    readings, binding = validate_readings(contexts, corpus)
    archives, baseline, raw_checks = original_scoring()
    audit = load(AUDIT / "sensitivity_results.json")
    cells = assemble_cells(archives, readings, crosswalk, audit)
    comparison = comparison_summary(cells, baseline, raw_checks, binding)
    comparison["Q17_case_and_dependency_replay"] = q17_trace(archives, cells)
    output = {
        "corrected_question_level_scorecard.csv": csv_bytes(scorecard(cells)),
        "original_vs_remediated.json": json_bytes(comparison),
        "corrected_sensitivity_results.json": json_bytes(sensitivity(cells, audit)),
    }
    return receipt, output, comparison["workload_and_change_counts"]


def score(write):
    receipt, output, counts = score_artifacts()
    verify_hashes(receipt["historical_files_at_freeze_sha256"])
    for name, contents in output.items():
        target = HERE / name
        if write:
            target.write_bytes(contents)
        else:
            require(target.read_bytes() == contents, f"Recomputed artifact differs: {name}")
    print(json.dumps(counts, ensure_ascii=False))
    return receipt, counts


def make_manifest(receipt, counts):
    files = (
        "FINAL_REFERENCE_REMEDIATION_REPORT.md", "corrected_reference.json", "reference_remediation_diff.jsonl",
        "reference_validation.json", "affected_output_reassessment.jsonl", "corrected_question_level_scorecard.csv",
        "original_vs_remediated.json", "corrected_sensitivity_results.json", "reproduce.py",
    )
    report = (HERE / files[0]).read_text(encoding="utf-8")
    status = ("REMEDIATION_COMPLETED_WITH_UNRESOLVED_JUDGMENTS" if counts["corrected_material_unresolved_cells"]
              else "REMEDIATION_COMPLETED_EXPLORATORY")
    require(status in report, "Report status differs from assessed workload")
    hashes_after = historical_snapshot()
    require(receipt["historical_files_at_freeze_sha256"] == hashes_after, "Historical file inventory or bytes changed")
    return {
        "task": "Task 21B", "terminal_state": status,
        "reference_version": VERSION, "corrected_reference_sha256": receipt["corrected_reference_sha256"],
        "reference_frozen_utc": receipt["frozen_utc"], "assessment_protocol_sha256": receipt["assessment_protocol_sha256"],
        "scoring_version": SCORING, "artifact_hash_algorithm": "SHA-256",
        "scope": "Targeted offline reassessment and deterministic reproduction on an exposed development cohort",
        "times_ordered_by_workflow": [
            "Verified Task 21A seal, three historical manifests, source identities and historical file bytes.",
            "Froze corrected reference and assessment protocol.",
            "Opened affected answers under opaque IDs and recorded paired semantic reviews.",
            "Joined archive mappings and labels, reproduced deterministic metrics, checked historical hashes again.",
        ],
        "additional_api_expenditure_usd": 0, "paid_inference_calls": 0, "new_experimental_runs": 0,
        "method_or_canonical_benchmark_modified": False, "AI_assisted_semantic_reassessment": True,
        "independent_evaluator_validation": False, "clinical_expert_validation": False,
        "source_hashes": receipt["original_pdfs_sha256"],
        "frozen_corpus": receipt["frozen_corpus"],
        "parent_reference_sha256": receipt["parent_reference_sha256"],
        "historical_integrity": {
            "status": "ALL_MATCH", "files_verified": len(hashes_after),
            "inventory_reference": "reference_validation.json#/historical_files_at_freeze_sha256",
            "inventory_sha256": stable_hash(hashes_after),
            "task21a_manifest_sha256": hashes_after[relative(AUDIT / "audit_manifest.json")],
        },
        "coverage": counts,
        "reproduce": {
            "from_workspace_root": ".venv/Scripts/python.exe -B -X utf8 scoring_correction/reproduce.py verify",
            "source_validation_optional_replay": "python -B -X utf8 scoring_correction/reproduce.py verify-source",
            "semantic_reproduction": "Deterministic replay of persisted judgments. The AI-assisted interpretations are recorded inputs.",
        },
        "artifacts_sha256": {name: sha(HERE / name) for name in files},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("freeze", "verify-freeze", "blinded", "score", "seal", "verify", "verify-source"))
    parser.add_argument("--question")
    args = parser.parse_args()
    operation = args.operation
    if operation == "freeze":
        freeze()
    elif operation == "blinded":
        require(args.question, "Supply a question number")
        show_blinded(args.question)
    elif operation == "score":
        score(write=True)
    elif operation in {"seal", "verify"}:
        receipt, counts = score(write=False)
        manifest = make_manifest(receipt, counts)
        if operation == "seal":
            MANIFEST.write_bytes(json_bytes(manifest))
        else:
            require(MANIFEST.read_bytes() == json_bytes(manifest), "Manifest or artifact hash differs")
        print(f"{manifest['terminal_state']}; historical files {manifest['historical_integrity']['files_verified']}; "
              f"manifest SHA-256 {sha(MANIFEST)}")
    else:
        receipt = verify_freeze()
        verify_hashes(receipt["historical_files_at_freeze_sha256"])
        if operation == "verify-source":
            manifest, edits = reference_build()
            source_receipts = verify_pdf_witnesses(manifest, edits, receipt["historical_files_at_freeze_sha256"])
            require(all(receipt[k] == v for k, v in source_receipts.items()), "Source receipts differ")
        print(f"Verified {VERSION}: {receipt['corrected_reference_sha256']}")


if __name__ == "__main__":
    main()
