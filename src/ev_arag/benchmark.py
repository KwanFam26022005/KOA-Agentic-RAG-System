"""Build versioned public projections and provisional reviewer material."""
from collections import Counter, defaultdict
import json
import re
from difflib import SequenceMatcher

from .common import CONFIG, ROOT, TASK, Failure, file_hash, read_jsonl, write_json, write_jsonl
from .retrieval import SOURCES, load_corpus, evidence_record, source_scope, words

DIRECTORY = TASK / "benchmark"
BENCH_ID = "KOA-DA144-draft-v1"
AUTHORITY = {"A": "acsqhc_koa_2024", "B": "byt_cxuongkhop_2014", "E": "eular_koa_2023",
             "N": "nice_ng226_2022", "V": "va_dod_oa_2026"}
ACTION = {"F": "FULL", "P": "PARTIAL", "U": "ABSTAIN", "C": "CONFLICT"}
AR20 = ROOT / "retrieval/new_pairs/questions.jsonl"
HISTORY = ROOT / "research_execution_task16/continuation_package_b/data/evaluation_cohort_manifest.json"


def build_rows(split, corpus):
    items = tuple(corpus)
    for raw in (DIRECTORY / f"{split}_authoring.txt").read_text(encoding="utf-8-sig").splitlines():
        if not raw.strip() or raw.startswith("#"):
            continue
        family, language, sources, action, question, spec = (t.strip() for t in raw.split("|", 5))
        scope = (list(SOURCES) if sources == "*" or (sources == "-" and family != "edition_not_in_corpus")
                 else [] if sources == "-" else sorted(AUTHORITY[s] for s in sources))
        obligations = []
        for position, segment in enumerate(spec.split(" // "), 1):
            fields = [v.strip() for v in segment.split("~")]
            duty, supports = fields[:2]
            qualifiers = [q.strip() for q in fields[2].split(";") if q.strip()] if len(fields) > 2 else []
            mandatory = [f"O{number}" for number in fields[3].split("+")] if len(fields) > 3 else []
            evidence_sets = ([] if supports == "-" else [
                [items[int(i)] for i in option.split("+")] for option in supports.split("/")
            ])
            if any(corpus[eid]["source_id"] not in scope for pair in evidence_sets for eid in pair):
                raise Failure("REFERENCE_OUTSIDE_SOURCE_SCOPE")
            obligations.append({"obligation_id": f"O{position}", "required_information": duty,
                                "addressable": bool(evidence_sets), "essential_qualifiers": qualifiers,
                                "supporting_evidence_sets": evidence_sets,
                                "mandatory_obligation_ids": mandatory})
        with_scope = [o for o in obligations if o["addressable"]]
        if (not obligations or len(obligations) > 4 or any(not o["required_information"] for o in obligations)
                or (action == "U") != (not with_scope) or (action == "P") != (0 < len(with_scope) < len(obligations))
                or (action == "C" and len(scope) < 2)):
            raise Failure("REFERENCE_ELIGIBILITY_MISMATCH")
        groups = {o["obligation_id"]: {o["obligation_id"]} for o in with_scope}
        for o in with_scope:
            lookup = o["obligation_id"]
            for target in o["mandatory_obligation_ids"]:
                if target == lookup or target not in groups:
                    raise Failure("INVALID_GOLD_OBLIGATION_DEPENDENCY")
                paired = groups[target] | groups[lookup]
                for item in paired:
                    groups[item] = paired
        group_values = sorted({tuple(sorted(g)) for g in groups.values()})
        counter_candidates = ([gid for obligation in with_scope[1:]
                               for option in obligation["supporting_evidence_sets"] for gid in option]
                              if action == "C" else [])
        yield {"family_original": family, "split": split, "language": language, "source_constraints": scope,
               "question": question, "intended_action": ACTION[action],
               "acceptable_release_actions_draft": ["FULL", "CONFLICT"] if action == "C" else [ACTION[action]],
               "obligations": obligations, "independent_obligation_groups": group_values,
               "counter_evidence_candidates": sorted(set(counter_candidates)),
               "review_status": "AI_ASSISTED_DRAFT_AWAITING_TWO_INDEPENDENT_READERS"}


def merge_related_families(rows, corpus):
    """Connect families that share exact evidence; retain the authoring strata separately."""
    parents = {r["family_original"]: r["family_original"] for r in rows}
    evidence_to_families = defaultdict(set)
    for row in rows:
        for obligation in row["obligations"]:
            for option in obligation["supporting_evidence_sets"]:
                for eid in option:
                    evidence_to_families[eid].add(row["family_original"])

    def representative(family):
        while parents[family] != family:
            family = parents[family]
        return family

    for families in evidence_to_families.values():
        roots = sorted({representative(f) for f in families})
        for root in roots[1:]:
            parents[root] = roots[0]
    for row in rows:
        row["recommendation_family"] = representative(row["family_original"])
    overlap = {r["recommendation_family"] for r in rows if r["split"] == "dev"} & {
        r["recommendation_family"] for r in rows if r["split"] == "final"}
    if overlap:
        raise Failure("RECOMMENDATION_FAMILY_SPLIT_LEAKAGE")


def historical_near_duplicates(rows):
    older = read_jsonl(AR20)
    historical = json.loads(HISTORY.read_text(encoding="utf-8"))["cohorts"]
    older.extend(q for cohort in historical.values() if isinstance(cohort, dict)
                 for q in cohort.get("questions", []) if "question_text" in q)
    old = [(r["question_id"], " ".join(words(r["question_text"]))) for r in older]
    seen, near = {}, []
    for row in rows:
        normalized = " ".join(words(row["question"]))
        if normalized in seen or any(normalized == text for _, text in old):
            raise Failure("DUPLICATE_OR_HISTORICAL_PUBLIC_QUESTION")
        seen[normalized] = row["question_id"]
        similarity, closest = max((SequenceMatcher(None, normalized, text).ratio(), qid) for qid, text in old)
        if similarity >= .75:
            near.append({"id": row["question_id"], "historical_id": closest,
                         "surface_similarity": round(similarity, 3), "pending_human_semantic_leakage_assessment": True})
    return near, len(old)


def stress_design(rows, corpus):
    """Preselect distinct host questions and evidence edits for independent review before final."""
    by_family = defaultdict(list)
    for row in rows:
        if row["split"] == "final" and row["intended_action"] != "ABSTAIN":
            by_family[row["family_original"]].append(row)
    groups = {
        "oracle_evidence": ("oral_nsaid_safety", "replacement_eligibility", "dextrose_prolotherapy",
                            "exercise_progression", "structured_physiotherapy", "behavioral_support",
                            "education_reinforcement", "genicular_ablation"),
        "missing_essential_premise": ("bracing_eligibility", "manual_therapy", "analgesic_restrictions",
                                      "exercise_adherence", "biopsychosocial_assessment", "exercise_goal_support",
                                      "byt_function_protection", "walking_aids"),
        "counter_evidence_insertion": ("glucosamine", "arthroscopy", "platelet_rich_plasma", "hyaluronan",
                                       "physical_agents", "analgesic_restrictions",
                                       "oral_nsaid_safety", "structured_physiotherapy"),
    }
    used, stress = set(), []
    for kind, families in groups.items():
        for family in families:
            choices = [r for r in by_family[family] if r["question_id"] not in used]
            if kind == "counter_evidence_insertion":
                chosen = next(r for r in choices if len(r["source_constraints"]) > 1)
                options = chosen["obligations"][-1]["supporting_evidence_sets"]
                ids = chosen["counter_evidence_candidates"] or options[0]
                qualifier = None
            elif kind == "missing_essential_premise":
                chosen = choices[0]
                obligation = next((o for o in chosen["obligations"] if o["obligation_id"] in set().union(
                    *(set(x["mandatory_obligation_ids"]) for x in chosen["obligations"]))), chosen["obligations"][0])
                qualifier = " | ".join(obligation["essential_qualifiers"])
                explicit = set().union(*map(set, obligation["supporting_evidence_sets"]))
                # Conservatively propose masking matching parent/child records in the same source.
                roots = {corpus[item]["parent_id"] or item for item in explicit}
                ids = sorted(explicit | {eid for eid, e in corpus.items() if eid in roots or e["parent_id"] in roots})
            else:
                # Prefer same-language alternation where a family has both surface forms.
                chosen = next((r for r in choices if r["language"] == ("en" if len(stress) % 2 == 0 else "vi")), choices[0])
                ids = sorted({eid for o in chosen["obligations"] if o["addressable"]
                              for eid in o["supporting_evidence_sets"][0]})
                qualifier = None
            used.add(chosen["question_id"])
            stress.append({"variant_id": f"S{len(stress) + 1:02}", "question_id": chosen["question_id"],
                           "kind": kind, "evidence_ids": ids, "premise_to_remove": qualifier,
                           "repeat_e2e_original": True, "review_status": "PROPOSED_NEEDS_MANIPULATION_CHECK"})
    return stress


def build():
    corpus = load_corpus()
    rows = []
    for split in ("dev", "final"):
        for position, row in enumerate(build_rows(split, corpus), 1):
            row["question_id"] = f"T20-{split[0].upper()}{position:03}"
            rows.append(row)
    merge_related_families(rows, corpus)
    near, old_count = historical_near_duplicates(rows)
    summary = {}
    for split in ("dev", "final"):
        cohort = [r for r in rows if r["split"] == split]
        plan = CONFIG["planned"]
        expected = plan["development"] if split == "dev" else plan["final_addressable"] + plan["final_unanswerable"]
        actions = Counter(r["intended_action"] for r in cohort)
        languages = Counter(r["language"] for r in cohort)
        if (len(cohort) != expected or languages != {"en": expected // 2, "vi": expected // 2}
                or (split == "final" and actions["ABSTAIN"] != plan["final_unanswerable"])):
            raise Failure("BENCHMARK_COUNTS_MISMATCH")
        questions = [{"question_id": r["question_id"], "question_text": r["question"]} for r in cohort]
        write_jsonl(DIRECTORY / f"{split}_questions.jsonl", questions)
        write_jsonl(DIRECTORY / f"{split}_reference_drafts.jsonl",
                    [{k: v for k, v in r.items() if k != "question"} for r in cohort])
        out = (DIRECTORY / f"{split}_questions.jsonl")
        summary[split] = {
            "n": len(cohort), "languages": languages, "draft_actions": actions,
            "family_count": len({r["recommendation_family"] for r in cohort}),
            "addressable_family_count": len({r["recommendation_family"] for r in cohort
                                            if r["intended_action"] != "ABSTAIN"}),
            "question_sha256": file_hash(out),
            "reference_draft_sha256": file_hash(DIRECTORY / f"{split}_reference_drafts.jsonl"),
            "public_scope_matches_draft": sum(list(source_scope(r["question"]).ids) == r["source_constraints"] for r in cohort),
            "independent_human_reads": 0, "clinical_read": False, "reference_locked": False,
        }
    stress = stress_design(rows, corpus)
    write_jsonl(DIRECTORY / "stress_candidates.jsonl", stress)
    anchor_ids = sorted({eid for r in rows for o in r["obligations"]
                         for option in o["supporting_evidence_sets"] for eid in option}
                        | {eid for row in stress for eid in row["evidence_ids"]})
    write_jsonl(DIRECTORY / "evidence_register.jsonl", [evidence_record(corpus, eid).wire() for eid in anchor_ids])
    write_json(DIRECTORY / "review_status.json", {
        "dataset_id": BENCH_ID, "status": "provisional_ai_authored",
        "annotation_provenance": "Task 20 assistant authored draft questions and references against exact frozen corpus IDs. No reviewer has independently confirmed scope, clinical appropriateness, novelty, naturalness or answerability.",
        "corpus_sha256": CONFIG["corpus"]["sha256"], "splits": summary,
        "stress": {"n": len(stress), "n_distinct_intents": len({r["question_id"] for r in stress}),
                   "types": Counter(r["kind"] for r in stress), "reference_frozen": False},
        "historical_rows_screened": old_count, "surface_review_flags": near,
        "pending": ["independent target-user authoring/novelty check", "two independent human reference reads",
                    "clinical subject-matter review", "adjudication and frozen final protocol",
                    "semantic bilingual paraphrase and recommendation-family review",
                    "stress manipulation adjudication"],
        "review_inputs": {
            "first_read_fields": ["question_id", "source_constraints", "obligations", "independent_obligation_groups",
                                  "counter_evidence", "acceptable_release_actions", "rationale"],
            "first_read_begin_from": "public questions and frozen original sources; draft refs available only after independent first read",
            "reviewer_metadata": ["reviewer_id", "independent", "clinical_expertise", "reviewed_at", "label_sha256"],
        },
    })
    return summary


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, indent=2))
