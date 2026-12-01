"""Numbers shown in the README and figures, recomputed from data/ (no model calls)."""
import csv
import math
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "data"
RUNS = {"initial": "KOA-T21-transport-v2", "hardened": "KOA-T21R-final-v2"}
ARMS = {"E0": "RAG", "E1": "RAG+POST", "E2": "EV-ARAG", "E2-D": "EV-ARAG+DC"}
VERIFIERS = {"V0": "Hydrogen", "V1": "Decision-1", "V2": "Decision-1 + Neon"}
RANKERS = ["dense", "bm25_heading", "rrf_text", "rrf_heading", "multilingual_dense"]
GOLD = {"supporting": 0, "contradicting": 1, "neutral": 2, "not relevant": 2}
PRED = {"SUPPORT": 0, "CONTRADICT": 1, "NEUTRAL": 2, "NOT_RELEVANT": 2}


@lru_cache(maxsize=None)
def _rows(name: str) -> tuple:
    with open(DATA / name, encoding="utf-8-sig", newline="") as f:
        return tuple(csv.DictReader(f))


def retrieval_by_language() -> dict:
    out = {}
    for m in RANKERS:
        per = {}
        for lang in ("en", "vi"):
            v = [float(r["fraction"]) for r in _rows("retrieval_scores.csv") if r["method"] == m and r["language"] == lang]
            per[lang] = round(100 * sum(v) / len(v), 4)
        per["mean"] = round((per["en"] + per["vi"]) / 2, 4)
        out[m] = per
    return out


def verifier_confusion(run: str) -> dict:
    out = {}
    for col, name in VERIFIERS.items():
        m = [[0, 0, 0] for _ in range(3)]
        for r in _rows("external_relations.csv"):
            if r["run_id"] == RUNS[run] and r[col] in PRED:
                m[GOLD[r["gold_relation"]]][PRED[r[col]]] += 1
        out[name] = m
    return out


def _koa():
    return [r for r in _rows("koa_scorecard.csv") if r["primary_denominator_member"] == "True"]


def cac(run: str) -> dict:
    rows = [r for r in _koa() if r["run_id"] == RUNS[run]]
    return {name: (sum(r["corrected_correct"] == "1" for r in rows if r["configuration"] == cfg),
                   sum(r["configuration"] == cfg for r in rows)) for cfg, name in ARMS.items()}


def wilson(k: int, n: int, z: float = 1.959964) -> tuple:
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return c - h, c + h


def outcomes() -> dict:
    out = {}
    for cfg, name in list(ARMS.items())[:3]:
        rows = [r for r in _koa() if r["configuration"] == cfg]
        wrong = [r for r in rows if r["corrected_correct"] == "0"]
        out[name] = {"correct": len(rows) - len(wrong),
                     "released_wrong": sum(r["runtime_disposition"] in ("FULL", "PARTIAL", "CONFLICT") for r in wrong),
                     "abstain": sum(r["runtime_disposition"] == "ABSTAIN" for r in wrong),
                     "technical_failure": sum(r["runtime_disposition"] == "TECHNICAL_FAILURE" for r in wrong)}
    return out


def run_flips() -> dict:
    tab = {(r["run_id"], r["configuration"], r["q_num"]): r["corrected_correct"] for r in _koa()}
    qs = sorted({q for _, _, q in tab})
    return {ARMS[c]: sum(tab[(RUNS["initial"], c, q)] != tab[(RUNS["hardened"], c, q)] for q in qs)
            for c in ("E0", "E1", "E2")}
