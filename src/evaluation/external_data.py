"""Materialize an annotation-blind abstract replay of the official MedAESQA release."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time
import unicodedata
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from ev_arag.common import digest, file_hash, read_jsonl, write_json, write_jsonl


DIRECTORY = Path(__file__).with_name("external")
RELEASE = "https://osf.io/download/9d3qs/"
RELEASE_SHA = "a062742c1678b4379121ad030a06bda574afd376f331df41575938dd9849c383"
EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
SEED = 2101
RELATIONS = {"supporting": "SUPPORT", "contradicting": "CONTRADICT", "neutral": "NEUTRAL",
             "not relevant": "NOT_RELEVANT"}
MAP = {"SUPPORT": "SUPPORT", "CONTRADICT": "CONTRADICT", "NEUTRAL": "NEI", "NOT_RELEVANT": "NEI"}
CALIBRATION = {"supporting": 2, "contradicting": 2, "neutral": 1, "not relevant": 1}
DEFAULT_EVALUATION = {"supporting": 30, "contradicting": 30, "neutral": 30, "not relevant": 30}
NUMERIC_CITATION = re.compile(r"\[(?:PMIDs?\s*:?\s*)?\d{5,}(?:\s*[,;]\s*\d{5,})*\s*\]", re.I)
INLINE_PMID = re.compile(r"\(PMIDs?\s*:?\s*\d{5,}(?:\s*[,;]\s*\d{5,})*\s*\)", re.I)


def collapse(text):
    return " ".join(text.split())


def claim_text(text):
    return re.sub(r"\s+([.,;:!?])", r"\1", collapse(INLINE_PMID.sub("", NUMERIC_CITATION.sub("", text))))


def normalized(text):
    """Minimal normalization preserves numbers, negation, and qualifier punctuation."""
    text = unicodedata.normalize("NFKC", text).casefold().translate(str.maketrans("–—−‘’“”", "---''\"\""))
    return collapse(text)


def rank(namespace, value):
    return digest([SEED, namespace, value])


def raw_pairs(records):
    duplicates = defaultdict(list)
    counts = Counter()
    exclusions = Counter()
    for question in records:
        for method, answer in question["machine_generated_answers"].items():
            for sentence in answer["answer_sentences"] or ():
                claim = claim_text(sentence["answer_sentence"])
                assessments = sentence["citation_assessment"]
                if not assessments:
                    exclusions["sentences_without_citation_assessment"] += 1
                    continue
                for ordinal, citation in enumerate(assessments, 1):
                    label = citation["evidence_relation"]
                    counts[label] += 1
                    pmid = citation["cited_pmid"]
                    if label == "invalid citation":
                        exclusions["invalid_citation_annotation_rows"] += 1
                        continue
                    if label not in RELATIONS:
                        raise ValueError("Unexpected MedAESQA evidence relation")
                    if not isinstance(pmid, str) or not re.fullmatch(r"[1-9]\d{0,8}", pmid) or not claim:
                        exclusions["invalid_source_identifier_or_empty_assertion_rows"] += 1
                        continue
                    duplicates[normalized(claim), pmid].append({
                        "question_id": question["question_id"], "method": method,
                        "answer_sentence_id": sentence["answer_sentence_id"], "citation_index": ordinal,
                        "original_assertion": sentence["answer_sentence"], "assertion": claim,
                        "answer_sentence_relevance": sentence["answer_sentence_relevance"],
                        "original_citation_annotation": citation,
                    })
    pairs = []
    for (assertion_key, pmid), annotations in sorted(duplicates.items()):
        labels = {row["original_citation_annotation"]["evidence_relation"] for row in annotations}
        if len(labels) != 1:
            exclusions["conflicting_relation_pairs"] += 1
            continue
        exclusions["duplicate_annotation_rows_retained_as_provenance"] += len(annotations) - 1
        pairs.append({"id": "MX-" + digest([assertion_key, pmid])[:20], "pair_key": assertion_key,
                      "claim": annotations[0]["assertion"], "pmid": pmid,
                      "question_ids": sorted({row["question_id"] for row in annotations}),
                      "original_label": next(iter(labels)), "annotations": annotations})
    return pairs, dict(counts), exclusions


def select_shortlist(pairs, evaluation):
    """Fetch a bounded number of sources, prioritizing label and question representation."""
    result = []
    for label in RELATIONS:
        members = [pair for pair in pairs if pair["original_label"] == label]
        if label == "contradicting":
            result.extend(members)
            continue
        for pair in members:
            pair["question_group"] = pair["question_ids"][0]
        result.extend(stratified(members, (evaluation[label] + CALIBRATION[label]) * 2 + 12,
                                 "question_group", "shortlist"))
        for pair in members:
            pair.pop("question_group")
    return result


def text_content(element):
    return "".join(element.itertext()).strip() if element is not None else ""


def parse_pubmed(blob):
    root = ElementTree.fromstring(blob)
    if root.tag != "PubmedArticleSet" or root.find("ERROR") is not None:
        raise ValueError("Unexpected PubMed EFetch response")
    result = {}
    for node in root.findall("./PubmedArticle/MedlineCitation"):
        pmid = node.find("PMID")
        title = text_content(node.find("./Article/ArticleTitle"))
        parts = [collapse(text_content(section)) for section in node.findall("./Article/Abstract/AbstractText")]
        sections = [part for part in parts if part]
        url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid.text}/"
        if sections:
            result[pmid.text] = {"title": collapse(title), "abstract": "\n".join(sections), "url": url,
                                 "pubmed_pmid_version": pmid.get("Version"),
                                 "pubmed_date_revised": "-".join(node.findtext(f"./DateRevised/{key}", "")
                                                                 for key in ("Year", "Month", "Day")),
                                 "copyright_statement": text_content(node.find("./Article/Abstract/CopyrightInformation"))}
    return result


def download_sources(shortlist, path):
    if path.exists():
        cache = json.loads(path.read_text(encoding="utf-8"))
    else:
        cache = {"sources": {}, "requested_ids": [], "batches": []}
    remaining = sorted({pair["pmid"] for pair in shortlist} - set(cache["requested_ids"]))
    for start in range(0, len(remaining), 60):
        chunk = remaining[start:start + 60]
        query = urlencode({"db": "pubmed", "id": ",".join(chunk), "retmode": "xml", "tool": "koa_research"})
        request = Request(EFETCH + "?" + query, headers={"Accept": "application/xml"})
        with urlopen(request, timeout=30) as response:
            raw = response.read(8_000_001)
        if len(raw) > 8_000_000:
            raise ValueError("Unexpectedly large PubMed batch")
        parsed = parse_pubmed(raw)
        if not parsed.keys() <= set(chunk):
            raise ValueError("PubMed batch returned unrequested sources")
        cache["sources"].update(parsed)
        cache["requested_ids"].extend(chunk)
        cache["batches"].append({"ids": chunk, "returned_with_abstract": len(parsed), "url": request.full_url,
                                 "retrieved_utc": datetime.now(timezone.utc).isoformat()})
        write_json(path, cache)
        time.sleep(.4)
    return cache["sources"]


def align_sources(shortlist, available, exclusions, *, record_unrequested=False):
    aligned = []
    for pair in shortlist:
        source = available.get(pair["pmid"])
        if source is None:
            if record_unrequested:
                exclusions[f"abstract_unavailable:{pair['original_label']}"] += 1
            continue
        evidence = "Title: " + source["title"] + "\nAbstract:\n" + source["abstract"]
        if len(evidence.encode("utf-8")) > 7_500:
            exclusions[f"whole_evidence_exceeds_byte_limit:{pair['original_label']}"] += 1
            continue
        witnesses = {normalized(row["original_citation_annotation"]["evidence_support"] or "").strip(" .")
                     for row in pair["annotations"]}
        found = any(witness and witness in normalized(source["title"] + " " + source["abstract"])
                    for witness in witnesses)
        if pair["original_label"] != "not relevant" and not found:
            exclusions[f"annotation_witness_not_located_in_current_abstract:{pair['original_label']}"] += 1
            continue
        aligned.append({**pair, "source": source, "evidence": evidence, "source_witness_located": found})
    return aligned


def group_pairs(pairs):
    """Connect all observed eligible alignments sharing an original question, PMID, or assertion."""
    parents = {}

    def root(key):
        parents.setdefault(key, key)
        while parents[key] != key:
            key = parents[key]
        return key

    for pair in pairs:
        keys = ["q:" + qid for qid in pair["question_ids"]]
        keys.extend(("p:" + pair["pmid"], "a:" + pair["pair_key"]))
        roots = sorted({root(key) for key in keys})
        for member in roots[1:]:
            parents[member] = roots[0]
    questions = defaultdict(list)
    for key in parents:
        if key.startswith("q:"):
            questions[root(key)].append(key[2:])
    for pair in pairs:
        pair["group_id"] = "MQ-" + "-".join(sorted(questions[root("q:" + pair["question_ids"][0])]))


def stratified(rows, number, group_field, purpose, *, balance_length=False):
    """Round-robin across question/source groups, with optional short/long evidence alternation."""
    groups = defaultdict(list)
    for row in rows:
        groups[row[group_field]].append(row)
    order = sorted(groups, key=lambda group: rank(purpose + "-group", group))
    for group, members in groups.items():
        members.sort(key=lambda row: rank(purpose, row["id"]))
        if balance_length:
            short = [row for row in members if len(row["evidence"].encode("utf-8")) < 1900]
            long = [row for row in members if len(row["evidence"].encode("utf-8")) >= 1900]
            members[:] = []
            queues = (short, long) if int(rank(purpose, group)[-1], 16) % 2 == 0 else (long, short)
            for index in range(max(map(len, queues))):
                members.extend(queue[index] for queue in queues if index < len(queue))
    result = []
    for index in range(max(map(len, groups.values()), default=0)):
        for group in order:
            if index < len(groups[group]):
                result.append(groups[group][index])
                if len(result) == number:
                    return result
    return result


def sample(rows, evaluation):
    group_info = defaultdict(Counter)
    for row in rows:
        group_info[row["group_id"]][row["original_label"]] += 1
    # Take the smallest deterministic group prefix supporting all calibration
    # strata. Prioritize label breadth, then one-topic clusters and seeded order.
    candidates = sorted(group_info, key=lambda g: (-len(group_info[g]), g.count("-"), rank("cal-groups", g)))
    cal_groups = set()
    supply = Counter()
    for group in candidates:
        cal_groups.add(group)
        supply.update(group_info[group])
        if all(supply[label] >= size for label, size in CALIBRATION.items()):
            break
    splits = {}
    for name, quotas in (("calibration", CALIBRATION), ("evaluation", evaluation)):
        eligible = [row for row in rows if (row["group_id"] in cal_groups) == (name == "calibration")]
        selected = []
        for label, count in quotas.items():
            sampled = stratified([row for row in eligible if row["original_label"] == label], count,
                                 "group_id", name + label, balance_length=True)
            if len(sampled) != count:
                raise ValueError(f"External {name} {label} quota {count} exceeds eligible count {len(sampled)}")
            selected.extend(sampled)
        splits[name] = sorted(selected, key=lambda row: rank(name + "-execution-order", row["id"]))
    for field in ("id", "pmid", "group_id", "pair_key"):
        if ({row[field] for row in splits["calibration"]} & {row[field] for row in splits["evaluation"]}):
            raise ValueError(f"External split overlap: {field}")
    return splits


def prepare(directory=DIRECTORY, evaluation=None):
    evaluation = DEFAULT_EVALUATION if evaluation is None else evaluation
    directory.mkdir(parents=True, exist_ok=True)
    dataset_file = directory / "medaesqa_v1.json"
    manifest_file = directory / "manifest.json"
    if manifest_file.exists():
        raise ValueError("Frozen external manifest already exists")
    if not dataset_file.exists():
        with urlopen(RELEASE, timeout=45) as response:
            dataset_file.write_bytes(response.read(8_000_001))
    if file_hash(dataset_file) != RELEASE_SHA:
        raise ValueError("MedAESQA archive does not match the OSF version 1 checksum")
    records = json.loads(dataset_file.read_text(encoding="utf-8"))
    pairs, raw_counts, exclusions = raw_pairs(records)
    shortlist = select_shortlist(pairs, evaluation)
    available = download_sources(shortlist, directory / "pubmed_abstract_cache.json")
    rows = align_sources(shortlist, available, exclusions, record_unrequested=True)
    group_pairs(rows)
    splits = sample(rows, evaluation)
    split_manifests = {}
    for name, selected in splits.items():
        inference = [{k: row[k] for k in ("id", "claim", "evidence")} for row in selected]
        references = [{"id": row["id"], "dataset": "MedAESQA", "question_ids": row["question_ids"],
                       "group_id": row["group_id"], "original_label": row["original_label"],
                       "four_class_label": RELATIONS[row["original_label"]],
                       "mapped_label": MAP[RELATIONS[row["original_label"]]], "pmid": row["pmid"],
                       "source": {k: v for k, v in row["source"].items() if k not in ("title", "abstract")},
                       "source_evidence_sha256": digest(row["evidence"]),
                       "source_evidence_bytes": len(row["evidence"].encode("utf-8")),
                       "source_witness_located": row["source_witness_located"],
                       "inclusion_reason": "nonconflicting_original_relation_with_blind_full_abstract_replay",
                       "annotations": row["annotations"]} for row in selected]
        runtime_path = directory / (name + "_runtime.jsonl")
        reference_path = directory / (name + "_reference.jsonl")
        write_jsonl(runtime_path, inference)
        write_jsonl(reference_path, references)
        split_manifests[name] = {
            "runtime_file": runtime_path.name, "runtime_sha256": file_hash(runtime_path),
            "reference_file": reference_path.name, "reference_sha256": file_hash(reference_path),
            "ids": [row["id"] for row in references], "size": len(references),
            "group_count": len({row["group_id"] for row in references}),
            "question_group_ids": sorted({row["group_id"] for row in references}),
            "label_counts": dict(Counter(row["original_label"] for row in references)),
            "source_evidence_bytes_max": max(row["source_evidence_bytes"] for row in references),
        }
    manifest = {
        "dataset": "MedAESQA", "dataset_license": "CC0-1.0", "version": "medaesqa_v1.json OSF file version 1",
        "dataset_doi": "https://doi.org/10.17605/OSF.IO/ydbzq", "download": RELEASE,
        "license_sources": ["https://api.osf.io/v2/licenses/563c1cf88c5e4a3877f9e96c/",
                            "https://api.datacite.org/dois/10.17605/OSF.IO/ydbzq"],
        "official_file_metadata": "https://api.osf.io/v2/files/67fec8ed8d5db3b196c106bc/",
        "raw_sha256": RELEASE_SHA, "schema_readme": "https://osf.io/download/n684t/",
        "paper": "https://doi.org/10.1038/s41597-025-05233-z",
        "official_evaluator": "https://github.com/deepaknlp/MedAESQA/blob/d997d8776a1e9f84df7acfe76eed02a8ce9a987b/src/medaesqa_eval.py",
        "native_unit": "machine-generated answer sentence × cited PMID",
        "annotation_contract": "Published human assessments of citation relations. Supporting agreement requires a corroborating assertion and absence of contradiction in the reference. Contradicting entails directional disagreement. Neutral overlaps in topic without establishing or refuting the assertion. Not relevant lacks topical relevance. Official answer-level evaluation uses supporting and contradicting citation counts. This experiment scores replay of individual citation judgments.",
        "four_class_encoding": RELATIONS, "three_class_mapping": MAP,
        "source": {"endpoint": EFETCH, "attribution": "PubMed, U.S. National Library of Medicine",
                   "terms": "https://www.ncbi.nlm.nih.gov/home/about/policies/",
                   "rights_scope": "MedAESQA CC0 applies to the deposited data. PubMed abstracts may retain third-party copyright. This local research cohort uses the cited text as evidence and is not a redistribution license.",
                   "snapshot": "pubmed_abstract_cache.json", "snapshot_sha256": file_hash(directory / "pubmed_abstract_cache.json"),
                   "selection": "Complete title and abstract only, without label-dependent evidence extraction. For supporting, contradicting and neutral require at least one original witness to align lexically. Not-relevant originals provide no selected excerpts. Current abstract replay can differ from the annotation-time record."},
        "sampling": {"seed": SEED, "evaluation_target": evaluation, "contract_target": CALIBRATION,
                     "method": "Deduplicate normalized assertion+PMID, exclude any conflicting original labels. Source-fetch shortlist spreads across published questions; all contradicting candidates eligible for a fetch. Group eligible pairs by connected original question, PMID, or normalized assertion. Round-robin within label by group and alternate shorter/longer abstracts where available. Freeze before model outputs.",
                     "split_status": "Local stratified replay split of public MedAESQA; no official hidden test or independent training exposure claim.",
                     "scope": "Label quotas oversample rare original relations and do not estimate prevalence-weighted MedAESQA performance. Eligibility can favor readily alignable source excerpts and excludes annotation conflicts."},
        "raw_question_count": len(records), "raw_relation_occurrence_counts": raw_counts,
        "eligible_abstract_pairs_by_label": dict(Counter(row["original_label"] for row in rows)),
        "excluded_or_collapsed_counts": dict(exclusions),
        "eligible_unselected_pairs": len(rows) - sum(info["size"] for info in split_manifests.values()),
        "deduplicated_valid_relation_pairs": len(pairs), "shortlisted_pairs": len(shortlist),
        "deduplicated_pairs_outside_source_fetch_shortlist": len(pairs) - len(shortlist),
        "splits": split_manifests,
        "optional_sentence_retention": "Not run. Purposefully stratified single citation pairs do not constitute complete answers with all linked citations.",
    }
    write_json(manifest_file, manifest)
    return manifest


def _load(split, kind, directory):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))["splits"][split]
    path = directory / manifest[kind + "_file"]
    if file_hash(path) != manifest[kind + "_sha256"]:
        raise ValueError(f"External {split} {kind} checksum changed")
    rows = read_jsonl(path)
    if [row["id"] for row in rows] != manifest["ids"]:
        raise ValueError(f"External {split} {kind} cohort order changed")
    return rows


def load_split(split, directory=DIRECTORY):
    rows = _load(split, "runtime", directory)
    if any(set(row) != {"id", "claim", "evidence"} for row in rows):
        raise ValueError("External premise envelope contains unapproved fields")
    return rows


def load_references(split, directory=DIRECTORY):
    return _load(split, "reference", directory)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--per-label", type=int, default=30, choices=range(1, 46), metavar="N")
    settings = parser.parse_args()
    result = prepare(evaluation=dict.fromkeys(RELATIONS, settings.per_label))
    print(json.dumps({name: {"size": split["size"], "groups": split["group_count"], "counts": split["label_counts"]}
                      for name, split in result["splits"].items()}, indent=2))
