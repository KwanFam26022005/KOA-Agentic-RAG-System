import json
import re
from urllib.parse import unquote, urlsplit

import stats


LINK = re.compile(r"(!?)\[[^\]\n]*\]\(([^)\n]+)\)")
OVERCLAIM = re.compile(r"\b(?:outperform\w*|state[- ]of[- ]the[- ]art|sota|clinically validated|beats)\b", re.I)


def _showcase_docs(root):
    return [root / "README.md", *sorted((root / "docs").glob("*.md")), root / "data" / "README.md"]


def test_links_resolve(repo_root):
    """Check the relative inline links and images used by the showcase docs."""
    for path in _showcase_docs(repo_root):
        for _, destination in LINK.findall(path.read_text(encoding="utf-8")):
            link = urlsplit(destination.strip("<>"))
            if link.scheme or link.netloc or not link.path:
                continue
            target = (path.parent / unquote(link.path)).resolve()
            assert target.is_relative_to(repo_root) and target.exists(), (path.name, destination)


def test_no_overclaim(repo_root):
    for path in _showcase_docs(repo_root):
        text = path.read_text(encoding="utf-8")
        text = re.sub(r"\bnot clinically validated\b", "", text, flags=re.I)
        assert not OVERCLAIM.search(text), path.name


def test_honesty_statements(repo_root):
    readme = (repo_root / "README.md").read_text(encoding="utf-8").lower()
    for phrase in ("no established advantage", "ai-assisted", "not clinically validated", "95%"):
        assert phrase in readme, phrase


def test_numbers_match_data(repo_root):
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    retrieval = stats.retrieval_by_language()["multilingual_dense"]["mean"]
    initial, hardened = (stats.cac(run) for run in ("initial", "hardened"))
    ev_correct, ev_n = hardened["EV-ARAG"]
    hydrogen = stats.verifier_confusion("hardened")["Hydrogen"]
    verifier_correct = sum(hydrogen[i][i] for i in range(3))
    verifier_n = sum(map(sum, hydrogen))
    always_neutral_correct = sum(hydrogen[2])

    expected = json.loads((repo_root / "data" / "expected_results.json").read_text(encoding="utf-8"))
    aggregates = expected["koa_corrected_secondary_archived_aggregates"][stats.RUNS["hardened"]]
    ev_cost = aggregates["E2"]["standalone_conservative_usd_per_correct_answer"]["value"]
    freeze = json.loads((repo_root / "src" / "evaluation" / "method_freeze.json").read_text(encoding="utf-8"))
    corpus_basis = freeze["component_decisions"]["frozen_corpus"]["basis"]
    corpus_units = re.search(r"\b(\d+) evidence units\b", corpus_basis)[1]

    for value in (f"{retrieval:.2f}%", f"{ev_correct}/{ev_n}", f"{initial['RAG'][0]} → {hardened['RAG'][0]}",
                  f"{verifier_correct}/{verifier_n}", f"{always_neutral_correct}/{verifier_n}",
                  corpus_units, f"{ev_cost:.3f}"):
        assert value in readme, value


def test_demo_first(repo_root):
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    intro = readme.split("\n## ", 1)[0]
    cover = re.search(r"\[!\[[^\]]+\]\(([^)]+)\)\]\(([^)]+)\)", intro)
    assert cover and cover.groups() == (
        "assets/demo/ev-arag-flight-preview.webp",
        "https://cdn.jsdelivr.net/gh/KwanFam26022005/KOA-Agentic-RAG-System@main/assets/demo/ev-arag-flight.mp4",
    )
    assert (repo_root / cover[1]).is_file()
    assert ("", "assets/demo/ev-arag-walkthrough.mp4") in LINK.findall(intro)
