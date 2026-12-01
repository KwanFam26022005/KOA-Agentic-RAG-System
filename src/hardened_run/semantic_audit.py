"""Audit original labels, observed errors, and bottlenecks without tuning."""
from collections import Counter, defaultdict

from ev_arag.common import Failure, digest, file_hash, read_jsonl, write_json
from ev_arag.retrieval import load_corpus
from evaluation import external, external_data, external_metrics, koa_score
from evaluation.infra import read
from evaluation.koa_data import load_references

from .runner import ORIGINAL, RUN, T21, TASK


def annotation_audit():
    source = T21 / "external"
    release = source / "medaesqa_v1.json"
    pairs, counts, exclusions = external_data.raw_pairs(read(release))
    raw_index = {row["id"]: row for row in pairs}
    manifest = read(source / "manifest.json")
    cache_path = source / manifest["source"]["snapshot"]
    cache = read(cache_path)["sources"]
    runtime = {row["id"]: row for row in external_data.load_split("evaluation")}
    refs = external_data.load_references("evaluation")
    differences, lens = [], []
    for ref in refs:
        rid = ref["id"]
        actual, raw, abstract = runtime[rid], raw_index[rid], cache[ref["pmid"]]
        evidence = "Title: " + abstract["title"] + "\nAbstract:\n" + abstract["abstract"]
        label = external_data.RELATIONS[raw["original_label"]]
        witnesses = [row["original_citation_annotation"]["evidence_support"] for row in raw["annotations"]]
        located = any(text and external_data.normalized(text).strip(" .") in external_data.normalized(
                      abstract["title"] + " " + abstract["abstract"]) for text in witnesses)
        observations = {
            "PMID": raw["pmid"] == ref["pmid"] and ref["source"]["url"].rstrip("/").endswith("/" + raw["pmid"]),
            "claim": raw["claim"] == actual["claim"], "full_snapshot_text": evidence == actual["evidence"],
            "evidence_digest": digest(evidence) == ref["source_evidence_sha256"],
            "annotation_witness_flag": bool(located) == ref["source_witness_located"],
            "full_original_annotation": raw["annotations"] == ref["annotations"],
            "original_label": raw["original_label"] == ref["original_label"],
            "four_class_mapping": label == ref["four_class_label"],
            "three_class_mapping": external_data.MAP[label] == ref["mapped_label"],
        }
        if not all(observations.values()):
            differences.append({"id": rid, "checks_failed": [k for k, ok in observations.items() if not ok]})
        lens.append(len(evidence.encode("utf-8")))
    if file_hash(release) != manifest["raw_sha256"] or file_hash(cache_path) != manifest["source"]["snapshot_sha256"]:
        raise Failure("HISTORICAL_MEDAESQA_SOURCE_HASH_MISMATCH")
    return {
        "source_doi": manifest["dataset_doi"], "paper": manifest["paper"], "official_answer_level_evaluator": manifest["official_evaluator"],
        "raw_occurrence_counts": counts, "raw_pair_exclusions": exclusions,
        "cohort_counts": dict(Counter(r["original_label"] for r in refs)),
        "source_excerpt_lexical_lookup_by_label": {
            label: sum(r["original_label"] == label and r["source_witness_located"] for r in refs)
            for label in external_data.RELATIONS},
        "abstract_payload_byte_distribution": external_metrics.distribution(lens),
        "pairs_checked": len(refs), "mechanical_discrepancies": differences,
        "published_task_and_local_contract": "Published human sentence-to-citation relations are replayed as individual pairs. "
            "The official code summarizes answer-level citation coverage, support and contradiction. The local three-class "
            "macro-F1 merges Neutral and Not Relevant; the four-class results remain available.",
        "scientific_constraints": [
            "The fixed 30-per-label cohort intentionally oversamples contradictions relative to the published occurrences.",
            "Raw claims can contain antecedents outside the sentence and multiple claims or cited sources. Only one abstract "
            "and the sentence without inline PMID markers reach inference.",
            "The text is the full title and abstract in the frozen PubMed snapshot. Annotation-time versions, unseen full "
            "text and unavailable direction/scope context remain possible sources of disagreement.",
            "An exact original witness match verifies textual provenance, not independently adjudicated support for every clause.",
        ],
    }


EXAMPLES = {
    "MX-0c1d3a1ca79875b32020": (
        "Partial support versus whole sentence", "AMBIGUOUS_REFERENCE_OR_SCOPE",
        "The witness addresses the SSRI example, while the compound sentence also mentions oral contraceptives. "
        "NEUTRAL and SUPPORT reflect different treatment of an individually corroborated clause."),
    "MX-a8a0fc3a45b766cf1293": (
        "Comparator and outcome scope", "AMBIGUOUS_REFERENCE_OR_SCOPE",
        "The selected witness concerns ketogenic-diet glycemic control. It does not establish the stated head-to-head "
        "comparison with metformin on A1c in the stated population."),
    "MX-d89ec36e3614e9cb429e": (
        "Predictive association versus directional contradiction", "AMBIGUOUS_REFERENCE_OR_SCOPE",
        "The source supports hematocrit as a predictor. That assertion can coexist with considering additional clinical "
        "factors and does not directly oppose the recommendation to avoid relying on a single variable."),
    "MX-8503f6ef533b46c01793": (
        "Partial lipid finding and omitted metabolic claims", "AMBIGUOUS_REFERENCE_OR_SCOPE",
        "The anchor describes a possible lipid benefit and discusses different outcomes. Neither a universal support verdict "
        "nor an opposite result for every joint outcome follows from that anchor alone."),
    "MX-efbb8dbc9a166a30c318": (
        "Population extrapolation", "VALID_MODEL_OUTPUT_SCOPE_ERROR",
        "The relevant wound-healing finding concerns aging mice. Generalizing to the full injury sentence loses population "
        "and severity restrictions, consistent with the published Neutral label."),
    "MX-ef0554901c7e83518d40": (
        "Temporal qualifier and compound assertion", "VALID_MODEL_OUTPUT_SCOPE_ERROR",
        "The cited review discusses psychiatric comorbidity but the anchor does not establish persistence of all named "
        "comorbidities after partial recovery. The initial decision and Neon update disagree on the added support."),
    "MX-7fe770f97ef2fd67a03e": (
        "Unresolved antecedent and single-case population", "VALID_MODEL_OUTPUT_SCOPE_ERROR",
        "The source concerns yoga in a single vocal-cord-dysfunction case. The sentence's techniques depend on omitted "
        "antecedents and the source cannot establish the general stated improvement."),
    "MX-05fff0ba7ba440e64a32": (
        "Topical overlap under Not Relevant", "AMBIGUOUS_REFERENCE_OR_SCOPE",
        "The pinned in-vitro source addresses major cannabinoids and CYP inhibition. The apparent relevance of the "
        "abstract is difficult to reconcile with the published label from the sentence alone. Comparator/potency scope remains material."),
}


def _example_rows(result):
    references = {row["id"]: row for row in external_data.load_references("evaluation")}
    return [{"id": row["id"], "pmid": references[row["id"]]["pmid"], "group": row["group_id"],
             "original_label": row["original_label"], "predictions": row["four"], "tag": EXAMPLES[row["id"]][0],
             "assessment": EXAMPLES[row["id"]][1], "review": EXAMPLES[row["id"]][2],
             "scope": "exploratory reread of frozen abstract and annotation; original labels used for metrics"}
            for row in result["scored_pairs"] if row["id"] in EXAMPLES]


def _cost(calls):
    return {
        "attempts": len(calls), "fee_reported_usd": round(sum(r.get("billed_usd") or 0 for r in calls), 9),
        "accounted_usd": round(sum(r.get("accounted_usd", 0) for r in calls), 9),
        "missing_fees": sum(r.get("billed_usd") is None for r in calls),
        "api_service_latency_ms": external_metrics.distribution(r["latency_ms"] for r in calls if "latency_ms" in r),
    }


def medaesqa(results, rows, physical_rows=None):
    indexed = {r["id"]: r for r in rows}
    reason_groups = defaultdict(list)
    confidence = defaultdict(list)
    for row in results["scored_pairs"]:
        raw = indexed.get(row["id"], {})
        if row["escalated"]:
            reason_groups[row["escalation_reason"]].append(row)
        d1 = raw.get("arms", {}).get("V1", {}).get("raw_decoded", {})
        if isinstance(d1.get("confidence"), (int, float)):
            key = f'{row["four"]["V1"]}/{"correct" if row["mapped"]["V1"] == row["mapped_label"] else "error"}'
            confidence[key].append(d1["confidence"])
    by_trigger = {}
    for reason, group in sorted(reason_groups.items()):
        transition = Counter()
        details = []
        for row in group:
            left, right = row["mapped"]["V1"], row["mapped"]["V2"]
            before, after = row["four"]["V1"], row["four"]["V2"]
            gold = row["mapped_label"]
            disposition = ("technical_or_missing" if right in external_metrics.UNAVAILABLE else "corrected"
                           if left != gold == right else "introduced_error" if left == gold != right else
                           "retained_correctness" if left == gold else "still_wrong")
            transition[disposition] += 1
            transition["same_four_class_verdict" if before == after else "changed_four_class_verdict"] += 1
            transition["same_primary_verdict" if left == right else "changed_primary_verdict"] += 1
            details.append({"id": row["id"], "v1": before, "neon": after, "reference": row["four_class_label"],
                            "mapped_effect": disposition, "primary_verdict_changed": left != right})
        selected = {row["id"] for row in group}
        calls = [call for row in group for call in indexed[row["id"]]["usage"] if call["stage"] == "external_neon"]
        by_trigger[reason] = {"pairs": len(group), "transitions": dict(transition),
                              "successful_observation_usage": _cost([c for c in calls if c["status"] == "ok"]),
                              "recorded_logical_path_usage": _cost(calls), "observations": details}
        if physical_rows is not None:
            by_trigger[reason]["physical_usage_with_failed_attempts"] = _cost([
                r for r in physical_rows if r["stage"] == "external_neon" and r["cell"].split("/")[-1] in selected])
    return {
        "arms": results["arms"],
        "errors_by_original_gold_and_predicted_label": {
            arm: dict(Counter(f'{r["original_label"]}:{r["four"][arm]}' for r in results["scored_pairs"]
                             if r["mapped"][arm] != r["mapped_label"])) for arm in external.ARMS},
        "decision1_confidence_by_prediction_and_correctness": {
            key: external_metrics.distribution(values) for key, values in sorted(confidence.items())},
        "decision1_confidence_contract": "Choice confidence is native telemetry. The original decision questions and "
            "published-label mapping do not use it for decision or escalation. No threshold was fitted.",
        "neon_triggers": by_trigger, "representative_reviews": _example_rows(results),
        "neon_coverage_limit": "Neon conditional observations cover initial NEUTRAL and CONTRADICT. "
            "Decision 1 SUPPORT false accepts bypass Neon under the frozen design.",
    }


def _fragmentation(evidence, ref, corpus):
    by_id = {record["evidence_id"]: record for record in evidence}
    covered = set(ref["fragment_ids"]) & by_id.keys()
    return [{
        "fragment_id": eid, "parent_id": corpus[eid].get("parent_id"),
        "parent_in_citable_bundle": corpus[eid].get("parent_id") in by_id,
        "parent_context_displayed": bool(by_id[eid].get("parent_context")),
    } for eid in sorted(covered)]


def _post_unit_reviews(rows, judgments, mapping):
    judgment_by_id = {r["blind_id"]: r.get("rating", {}) for r in judgments}
    observations = []
    for row in rows:
        link = mapping.get(row["id"], {})
        rating = judgment_by_id.get(link.get("blind_id"), {})
        for arm in ("E1", "E2"):
            aid = link.get("drafts", {}).get(arm)
            entry = rating.get("answers", {}).get(aid, {})
            artifact = row["shared"].get(arm)
            if not artifact or not koa_score._good_answer(entry):
                continue
            clinical = [c for c in entry["claims"] if c["kind"] == "CLINICAL_CLAIM"]
            evidence = {r["evidence_id"] for r in artifact["evidence"]}
            emitted = set(row["outputs"][arm]["unit_ids"])
            by_unit = {obs["unit_id"]: obs for obs in artifact["observations"]}
            for unit in artifact["units"]:
                uid = unit["unit_id"]
                matched = [c for c in clinical if c["span"] in unit["span"]]
                if not matched:
                    continue
                supported = all(c["support"] == "SUPPORTED" and c["witness_id"] in evidence for c in matched)
                unsupported = any(c["support"] in {"UNSUPPORTED", "CONTRADICTED"} for c in matched)
                observations.append({
                    "id": row["id"], "arm": arm, "unit_id": uid, "released": uid in emitted,
                    "judged_claims_in_unit": len(matched), "all_bound_claims_supported_in_bundle": supported,
                    "any_bound_claim_unsupported_or_contradicted": unsupported,
                    "merged_post": by_unit.get(uid),
                })
    return {
        "scope": "Only units whose original draft spans contain locally validated evaluator claim spans. "
                 "A supported subclaim can remain unsuitable for standalone release because of binding, qualifiers or corpus scope.",
        "observations": observations,
        "counts": {arm: {
            "reference_bound_units": sum(r["arm"] == arm for r in observations),
            "supported_observation_suppressed": sum(r["arm"] == arm and r["all_bound_claims_supported_in_bundle"]
                                                    and not r["released"] for r in observations),
            "unsupported_observation_released": sum(r["arm"] == arm and r["any_bound_claim_unsupported_or_contradicted"]
                                                    and r["released"] for r in observations),
        } for arm in ("E1", "E2")},
    }


def koa_bottlenecks(results, rows, directory):
    references, corpus = load_references(), load_corpus()
    scoring = {arm_rows["E0"]["id"]: arm_rows for arm_rows in results["scoring_rows"]}
    tags = defaultdict(Counter)
    for row in results["error_analysis"]:
        tags[row["arm"]].update(row["tags"])
    details = []
    for row in rows:
        qid = row["id"]
        ref = references[qid]
        trace = row["traces"]
        init, end = trace["initial"], trace["E2"]
        evidence0 = {r["evidence_id"] for r in init.get("evidence", [])}
        evidence2 = {r["evidence_id"] for r in end.get("evidence", [])}
        anchors = set(ref["standalone_ids"])
        hits0 = {r["evidence_id"] for r in init.get("initial_hits", [])}
        hits2 = {r["evidence_id"] for r in end.get("corrective", {}).get("hits", [])}
        observed = scoring[qid]
        prior = observed["E0"]["judged_bundle_sufficiency"]
        later = observed["E2"]["judged_bundle_sufficiency"]
        details.append({
            "id": qid, "cluster": ref["cluster"], "family": ref["family"], "addressability": ref["answerability"],
            "scope": init.get("scope"), "reference_source_ids": sorted({corpus[eid]["source_id"] for eid in anchors}),
            "anchor_ids_present_in_frozen_corpus": sorted(anchors & corpus.keys()),
            "initial_reference_anchor_hits": sorted(anchors & hits0), "initial_packed_anchors": sorted(anchors & evidence0),
            "initial_anchor_packing_omissions": sorted((anchors & hits0) - evidence0),
            "corrective_anchor_hits": sorted(anchors & hits2), "corrective_packed_anchors": sorted(anchors & evidence2),
            "corrective_anchor_packing_omissions": sorted((anchors & hits2) - evidence2),
            "reference_fragments_in_initial_bundle": _fragmentation(init.get("evidence", []), ref, corpus),
            "reference_fragments_in_e2_bundle": _fragmentation(end.get("evidence", []), ref, corpus),
            "correction_invoked": bool(end.get("corrective", {}).get("ran")),
            "additional_pre_invoked": bool(end.get("corrective", {}).get("pre_changed")),
            "pre_initial": end.get("initial_pre", {}).get("observations"), "pre_final": end.get("resolved_pre"),
            "pre_stopped_generation": bool(end.get("pre_stopped_generation")),
            "bundle_sufficiency_before_after": [prior, later],
            "model_stage_failures": {arm: a.get("failure") for arm, a in row["outputs"].items() if a.get("failure")},
            "scoring": {arm: {name: s[name] for name in (
                "runtime_disposition", "disposition", "judged_correctness", "alternative_correctness",
                "correct", "unjustified", "unsupported_release", "severity", "semantic_issues")}
                for arm, s in observed.items()},
        })
    ran = [row for row in details if row["correction_invoked"]]
    e2_shared = [r["shared"]["E2"] for r in rows if "E2" in r["shared"]]
    return {
        "scope_status_counts": dict(Counter((r["scope"] or {}).get("status", "unavailable") for r in details)),
        "initial_to_final_sufficiency": dict(Counter(" to ".join(r["bundle_sufficiency_before_after"]) for r in ran)),
        "corrective_invocations": len(ran), "corrective_second_pre_calls": sum(r["additional_pre_invoked"] for r in ran),
        "corrections_gaining_reference_anchors": sum(bool(set(r["corrective_packed_anchors"]) - set(r["initial_packed_anchors"]))
                                                   for r in ran),
        "pre_stops": sum(r["pre_stopped_generation"] for r in details),
        "failure_and_error_tags_by_arm": {k: dict(v) for k, v in sorted(tags.items())},
        "cases": details, "release_metrics": results["arms"], "deep_diagnosis": results["deep_diagnosis"],
        "post_bound_draft_unit_review": _post_unit_reviews(
            rows, read_jsonl(directory / "koa-judge_predictions.jsonl"), read(directory / "koa_blind_mapping.json")),
        "dependency_replay": {**results["dependency_replay"],
                              "e2_decomposition_proposed_edges": sum(len(u["dependency_proposals"])
                                                                     for a in e2_shared for u in a["units"]),
                              "e2_post_mandatory_edges": sum(len(o["mandatory"])
                                                             for a in e2_shared for o in a["observations"])},
        "interpretation": [
            "Corpus absence uses the frozen reference. Retrieval gap and verified-evidence errors are diagnosed against "
            "bundle judgments and locked IDs separately. Citation or anchor presence is a provenance observation.",
            "Corrective retrieval, generation eligibility, and the PRE context exposed to POST all differ between E1 and E2. "
            "The paired contrast measures the full policy bundle.",
            "The evaluator is blinded where feasible but shares the Hydrogen model family and uses exposed AI-assisted reference "
            "judgments without clinical review. Quote and ID checks cover structural evidence only.",
        ],
    }


def build(med_new=None, koa_new=None, run=RUN, calls_new=None, calls_orig=None):
    base_med = read(ORIGINAL / "external_results.json")["results"]
    base_koa = read(ORIGINAL / "koa_results.json")["results"]
    audit = {
        "annotation_integrity": annotation_audit(),
        "original": {
            "medaesqa": medaesqa(base_med, read_jsonl(ORIGINAL / "external_predictions.jsonl"), calls_orig),
            "koa": koa_bottlenecks(base_koa, read_jsonl(ORIGINAL / "koa_predictions.jsonl"), ORIGINAL),
        },
    }
    if med_new is not None and koa_new is not None:
        audit["hardened"] = {
            "medaesqa": medaesqa(med_new, read_jsonl(run / "external_predictions.jsonl"), calls_new),
            "koa": koa_bottlenecks(koa_new, read_jsonl(run / "koa_predictions.jsonl"), run),
        }
    return audit


if __name__ == "__main__":
    write_json(TASK / "semantic_bottlenecks.json", build())
