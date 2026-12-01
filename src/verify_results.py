"""Verify the saved numerical results shipped with the EV-ARAG source package."""

import csv
from collections import Counter, defaultdict
from fractions import Fraction
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from statistics import mean

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data"
VERIFIERS = ("V0", "V1", "V2")
QA_CONFIGURATIONS = ("E0", "E1", "E2", "E2-D")
CONTRASTS = (("E1", "E0"), ("E2", "E1"), ("E2", "E0"), ("E2-D", "E2"))
LABEL = {"E0": "RAG", "E1": "RAG+POST", "E2": "EV-ARAG", "E2-D": "EV-ARAG+DC",
         "V0": "Hydrogen", "V1": "Decision-1", "V2": "Decision-1 + Neon"}
RUN_LABEL = {"KOA-T21-transport-v2": "Initial Evaluation",
             "KOA-T21R-final-v2": "Hardened Replication"}
RANKER_LABEL = {"dense": "MedCPT", "bm25_heading": "BM25 có tiêu đề", "rrf_text": "RRF chỉ văn bản",
                "rrf_heading": "RRF có tiêu đề", "multilingual_dense": "MiniLM"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def verify_hashes():
    names = read_json(HERE / "package_files.json")["sha256"]
    for name, expected in names.items():
        path = (HERE / name).resolve()
        require(path.is_relative_to(HERE.parent), f"Unexpected file location: {name}")
        require(sha256(path.read_bytes()).hexdigest() == expected, f"Changed package input: {name}")
    return len(names)


def verify_retrieval(expected):
    rows = read_csv(DATA / "retrieval_scores.csv")
    groups = defaultdict(dict)
    for row in rows:
        key = row["method"], row["cluster_id"]
        language = row["language"]
        require(language not in groups[key] and row["status"] == "completed", "Invalid retrieval cell")
        groups[key][language] = Fraction(int(row["covered"]), int(row["obligations"]))
    clusters = {row["cluster_id"] for row in rows}
    require(len(rows) == 200 and len(clusters) == 20 and len(groups) == 100, "Unexpected retrieval matrix")
    require(all(set(block) == {"en", "vi"} for block in groups.values()), "Unpaired language variants")

    result = {}
    for method, saved in expected["summary"].items():
        relevant = [row for row in rows if row["method"] == method]
        require(len(relevant) == saved["questions"] == 40, "Missing retrieval score")
        macro = mean(mean(groups[method, cluster].values()) for cluster in clusters)
        covered = sum(int(row["covered"]) for row in relevant)
        total = sum(int(row["obligations"]) for row in relevant)
        require(covered == saved["covered"] and total == saved["obligations"] == 52, "Wrong coverage counts")
        require(abs(float(macro) - saved["macro"]) < 1e-12, "Wrong macro Coverage@8")
        result[RANKER_LABEL[method]] = {"macro_coverage_at_8": float(macro), "micro_units": [covered, total]}

    paired = {}
    for saved in expected["effects"]:
        first, second = saved["comparison"].split(" - ")
        diffs = [mean(groups[first, c].values()) - mean(groups[second, c].values()) for c in sorted(clusters)]
        require((sum(d > 0 for d in diffs), sum(d == 0 for d in diffs), sum(d < 0 for d in diffs)) ==
                (saved["wins"], saved["ties"], saved["losses"]), "Wrong paired comparison outcomes")
        active = [d for d in diffs if d]
        magnitude = abs(sum(active))
        extreme = sum(abs(sum(d * sign for d, sign in zip(active, signs))) >= magnitude
                      for signs in product((-1, 1), repeat=len(active)))
        p = extreme / 2 ** len(active)
        require(p == saved["p_exact"] and abs(float(mean(diffs)) - saved["difference"]) < 1e-12,
                "Wrong exact paired contrast")
        paired[saved["comparison"]] = p
    secondary = sorted((effect for effect in expected["effects"] if effect["family"] == "secondary"),
                       key=lambda item: paired[item["comparison"]])
    adjusted = 0
    for i, saved in enumerate(secondary):
        adjusted = max(adjusted, min(1, (len(secondary) - i) * paired[saved["comparison"]]))
        require(adjusted == saved["p_adjusted"], "Wrong adjusted paired retrieval p-value")
    return result


def verify_external(expected):
    from evaluation.external_data import MAP, RELATIONS
    from evaluation.external_metrics import BIN_LABELS, UNAVAILABLE, classification

    rows = read_csv(DATA / "external_relations.csv")
    require(len(rows) == 240, "Unexpected external verifier matrix")
    original_labels = {label: name for name, label in RELATIONS.items()}
    result = {}
    reference_order = None
    for run, archive in expected.items():
        block = [row for row in rows if row["run_id"] == run]
        references = {row["pair_id"]: (row["group_id"], row["gold_relation"]) for row in block}
        require(len(block) == len(references) == 120, "Unexpected number of pairs in run")
        require(len({row["group_id"] for row in block}) == 39, "Unexpected number of external groups")
        require(Counter(row["gold_relation"] for row in block) == {k: 30 for k in RELATIONS},
                "Unexpected original relation balance")
        require(reference_order is None or reference_order == references, "Mismatched external references")
        reference_order = references
        result[RUN_LABEL[run]] = {}
        for arm in VERIFIERS:
            saved = archive["arms"][arm]
            original = [(row["gold_relation"], original_labels.get(row[arm], row[arm])) for row in block]
            mapped = [(MAP[RELATIONS[row["gold_relation"]]], MAP.get(row[arm], row[arm])) for row in block]
            for labels, population, kind, positive in (
                (tuple(RELATIONS), original, "original_four_class", "supporting"),
                (BIN_LABELS, mapped, "mapped_three_class", "SUPPORT"),
            ):
                valid = [(gold, pred) for gold, pred in population if pred not in UNAVAILABLE]
                require(classification(population, labels, positive) == saved[f"{kind}_planned"],
                        f"{run}/{arm} {kind} planned")
                require(classification(valid, labels, positive) == saved[f"{kind}_valid"], f"{run}/{arm} {kind} valid")
            result[RUN_LABEL[run]][LABEL[arm]] = saved["mapped_three_class_planned"]["accuracy"]
        require(sum(row["escalated"] == "True" for row in block) == archive["neon_called_for_pairs"],
                "External escalation count differs")
    return result


def qa_metric(rows, field):
    count_by_arm = Counter(row["configuration"] for row in rows)
    require(len(set(count_by_arm.values())) == 1 and set(count_by_arm) == set(QA_CONFIGURATIONS),
            "Unbalanced planned QA denominators")
    denominator = count_by_arm["E0"]
    correct = {arm: sum(int(row[field]) for row in rows if row["configuration"] == arm) for arm in QA_CONFIGURATIONS}
    return {"denominator": denominator, "correct": correct,
            "difference_pp": {f"{a} minus {b}": round(100 * (correct[a] - correct[b]) / denominator, 6)
                              for a, b in CONTRASTS}}


def verify_koa(expected):
    rows = read_csv(DATA / "koa_scorecard.csv")
    require(len(rows) == len({(row["run_id"], row["q_num"], row["configuration"]) for row in rows}) == 192,
            "Unexpected or duplicated QA cells")
    result = {}
    for run, archive in expected.items():
        block = [row for row in rows if row["run_id"] == run]
        require(len(block) == 96 and len({row["q_num"] for row in block}) == 24, "Wrong QA cohort")
        addressable = [row for row in block if row["primary_denominator_member"] == "True"]
        require(all(int(row["corrected_correct"]) == 0 for row in block
                    if row["runtime_disposition"] in {"ABSTAIN", "TECHNICAL_FAILURE"}), "Nonrelease credited")
        views = (("original_correct", "sealed_primary"), ("task21a_correct", "task21a_historical_rubric_primary"),
                 ("control_correct", "paired_literal_legacy_control"), ("corrected_correct", "targeted_corrected_primary"))
        for field, key in views:
            require(qa_metric(addressable, field) == archive[key], f"Wrong primary QA view {run}/{key}")
        remove_q17 = [row for row in addressable if row["q_num"] != "Q17"]
        remove_family = [row for row in addressable if row["family"] != "non-pharmacological"]
        require(qa_metric(remove_q17, "corrected_correct") == archive["without_q17"], "Wrong Q17 sensitivity")
        require(qa_metric(remove_family, "corrected_correct") == archive["without_nonpharmacological"],
                "Wrong recommendation-family sensitivity")
        result[RUN_LABEL[run]] = {
            "Original Evaluation": {LABEL[k]: [v, 20] for k, v in archive["sealed_primary"]["correct"].items()},
            "Corrected Reference Evaluation": {LABEL[k]: [v, 20]
                                               for k, v in archive["targeted_corrected_primary"]["correct"].items()},
        }
    return result


def main():
    checked = verify_hashes()
    expected = read_json(DATA / "expected_results.json")
    result = {
        "files_verified": checked,
        "Bilingual Retrieval Evaluation": verify_retrieval(expected["retrieval"]),
        "External Verifier Evaluation": verify_external(expected["external"]),
        "End-to-End KOA Evaluation": verify_koa(expected["koa"]),
        "model_calls": 0,
    }
    # ASCII-safe JSON also works when Windows redirects stdout to a legacy code page.
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
