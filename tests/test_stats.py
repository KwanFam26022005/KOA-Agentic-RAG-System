import pytest
from PIL import Image


def test_retrieval_by_language():
    import stats
    r = stats.retrieval_by_language()
    assert r["multilingual_dense"] == {"en": 82.5, "vi": 70.0, "mean": 76.25}
    assert r["dense"]["mean"] == 45.0
    assert r["rrf_heading"]["mean"] == r["bm25_heading"]["mean"] == r["rrf_text"]["mean"] == 52.5


def test_cac_by_run():
    import stats
    assert stats.cac("initial")["RAG"] == (10, 20)
    assert stats.cac("hardened")["RAG"] == (13, 20)
    assert stats.cac("hardened")["EV-ARAG"] == (12, 20)
    assert stats.cac("initial")["EV-ARAG+DC"] == (12, 20)


def test_verifier_confusion_accuracy():
    import stats
    acc = {name: sum(m[i][i] for i in range(3)) for name, m in stats.verifier_confusion("hardened").items()}
    assert acc == {"Hydrogen": 70, "Decision-1": 66, "Decision-1 + Neon": 63}
    acc0 = {name: sum(m[i][i] for i in range(3)) for name, m in stats.verifier_confusion("initial").items()}
    assert acc0 == {"Hydrogen": 66, "Decision-1": 65, "Decision-1 + Neon": 61}


def test_outcomes_and_flips():
    import stats
    assert stats.outcomes()["EV-ARAG"] == {"correct": 24, "released_wrong": 5, "abstain": 10, "technical_failure": 1}
    assert stats.outcomes()["RAG"] == {"correct": 23, "released_wrong": 6, "abstain": 9, "technical_failure": 2}
    assert stats.run_flips() == {"RAG": 3, "RAG+POST": 3, "EV-ARAG": 2}


def test_wilson():
    import stats
    lo, hi = stats.wilson(12, 20)
    assert lo == pytest.approx(0.387, abs=0.001) and hi == pytest.approx(0.781, abs=0.001)


def test_figures_built(tmp_path):
    import results
    out = results.build_all(tmp_path)
    assert len(out) == 8
    for p in out:
        assert p.exists()
        if p.suffix == ".png":
            im = Image.open(p).convert("RGBA")
            assert im.getpixel((2, 2)) == (255, 255, 255, 255)
