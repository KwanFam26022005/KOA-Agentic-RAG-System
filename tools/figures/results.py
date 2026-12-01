"""English result figures for the README, built from data/ via stats.py.

Run: python tools/figures/results.py   (writes assets/figures/results-*.png|svg)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

import figkit  # noqa: E402,F401  (sets rcParams)
import stats  # noqa: E402
from figkit import INK, RET  # noqa: E402

OUT = Path(__file__).resolve().parents[2] / "assets" / "figures"
CM = 1 / 2.54
LIGHT, DARK, GRAY, GRAY_L, ORANGE, ORANGE_L = "#AFC3D6", "#2C5F8A", "#B4BDC6", "#E3B7A6", "#C0522B", "#E3B7A6"
NAMES = {"dense": "MedCPT", "bm25_heading": "BM25\n+heading", "rrf_text": "RRF\ntext",
         "rrf_heading": "RRF\n+heading", "multilingual_dense": "MiniLM\n(multilingual)"}


def _style(ax, grid="y"):
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(INK)
    ax.tick_params(colors=INK, labelsize=10)
    ax.grid(axis=grid, color="#E3E7EB", lw=0.8, zorder=0)
    ax.set_axisbelow(True)


def _save(fig, out_dir, stem):
    paths = []
    for ext in ("png", "svg"):
        p = out_dir / f"{stem}.{ext}"
        fig.savefig(p, dpi=300, facecolor="white", transparent=False)
        paths.append(p)
    plt.close(fig)
    return paths


def retrieval(out_dir):
    r = stats.retrieval_by_language()
    keys = stats.RANKERS
    fig, ax = plt.subplots(figsize=(16 * CM, 7 * CM))
    x = np.arange(len(keys))
    w = 0.38
    for off, lang in ((-w / 2, "en"), (w / 2, "vi")):
        vals = [r[k][lang] for k in keys]
        cols = [(RET if lang == "en" else ORANGE) if k == "multilingual_dense" else (GRAY if lang == "en" else GRAY_L)
                for k in keys]
        bars = ax.bar(x + off, vals, w, color=cols, zorder=3)
        for b, v in zip(bars, vals):
            ax.text(b.get_x() + w / 2, v + 1.5, f"{v:.1f}", ha="center", va="bottom", fontsize=8.5, color=INK)
    ax.set_xticks(x, [NAMES[k] for k in keys], fontsize=9)
    ax.set_ylim(0, 100)
    ax.set_ylabel("Coverage@8 (%)", fontsize=10, color=INK)
    ax.set_title("Bilingual retrieval: 20 intents x {English, Vietnamese} queries", fontsize=10.5, color=INK,
                 loc="left")
    _style(ax)
    ax.legend([Patch(color=GRAY), Patch(color=GRAY_L)], ["English query", "Vietnamese query"], fontsize=9,
              frameon=False, loc="upper left", ncol=2)
    fig.tight_layout()
    return _save(fig, out_dir, "results-retrieval")


def verifier(out_dir):
    cmap = LinearSegmentedColormap.from_list("v", ["#FFFFFF", "#9DB8CF", DARK])
    conf = stats.verifier_confusion("hardened")
    fig, axes = plt.subplots(1, 3, figsize=(16 * CM, 6.2 * CM))
    for ax, (name, m) in zip(axes, conf.items()):
        m = np.array(m, float)
        norm = m / np.array([30, 30, 60])[:, None]
        ax.imshow(norm, cmap=cmap, vmin=0, vmax=1)
        for i in range(3):
            for j in range(3):
                bad = (j == 0 and i != 0) or (i == 1 and j != 1)
                ax.text(j, i, int(m[i, j]), ha="center", va="center", fontsize=10,
                        color="white" if norm[i, j] > 0.55 else (ORANGE if bad and m[i, j] else INK),
                        fontweight="bold" if i == j or bad else "normal")
        ax.set_xticks(range(3), ["S", "C", "N"])
        ax.set_yticks(range(3), ["Support", "Contradict", "Neutral"] if name == "Hydrogen" else ["", "", ""])
        ax.tick_params(length=0, colors=INK, labelsize=9)
        for s in ax.spines.values():
            s.set_visible(False)
        ax.set_title(f"{name}\nacc {int(np.trace(m))}/120", fontsize=9.5, color=INK, fontweight="bold")
    fig.suptitle("Claim verifiers on 120 MedAESQA pairs (hardened run). Always-neutral baseline = 60/120",
                 fontsize=10, color=INK, x=0.02, ha="left")
    fig.text(0.02, 0.02, "Rows: gold label (30 / 30 / 60). Columns: predicted S / C / N. Orange = accepts "
             "unsupported claims or misses contradictions.", fontsize=8, color=INK)
    fig.subplots_adjust(left=0.13, right=0.99, top=0.74, bottom=0.14, wspace=0.12)
    return _save(fig, out_dir, "results-verifier")


def cac(out_dir):
    arms = list(stats.ARMS.values())
    fig, ax = plt.subplots(figsize=(16 * CM, 6.8 * CM))
    x = np.arange(4)
    w = 0.36
    for off, run, col, lab in ((-w / 2, "initial", LIGHT, "initial run"), (w / 2, "hardened", DARK, "hardened replication")):
        c = stats.cac(run)
        vals = [100 * c[a][0] / c[a][1] for a in arms]
        ci = [stats.wilson(*c[a]) for a in arms]
        ax.bar(x + off, vals, w, color=col, zorder=3, label=lab)
        ax.errorbar(x + off, vals, yerr=[[v - 100 * lo for v, (lo, _) in zip(vals, ci)],
                                         [100 * hi - v for v, (_, hi) in zip(vals, ci)]],
                    fmt="none", ecolor=INK, elinewidth=1, capsize=3, zorder=4)
        for xi, a in zip(x, arms):
            ax.text(xi + off, 4, f"{c[a][0]}/{c[a][1]}", ha="center", fontsize=8.5, fontweight="bold",
                    color=INK if col == LIGHT else "white")
    ax.set_xticks(x, arms, fontsize=9.5)
    ax.set_ylim(0, 100)
    ax.set_ylabel("Correct-answer coverage (%)", fontsize=9.5, color=INK)
    ax.set_title("End-to-end KOA QA (20 answerable intents), 95% Wilson CI", fontsize=10.5, color=INK, loc="left")
    _style(ax)
    ax.legend(fontsize=9, frameon=False, loc="upper right", ncol=2)
    fig.tight_layout()
    return _save(fig, out_dir, "results-cac")


def outcomes(out_dir):
    o = stats.outcomes()
    cats = [("correct", "Correct", DARK), ("released_wrong", "Released but wrong", ORANGE),
            ("abstain", "Abstained", "#C9D1D9"), ("technical_failure", "Technical failure", "#7A8591")]
    fig, ax = plt.subplots(figsize=(16 * CM, 5.6 * CM))
    arms = list(o)
    y = np.arange(len(arms))[::-1]
    left = np.zeros(len(arms))
    for key, lab, col in cats:
        vals = np.array([o[a][key] for a in arms])
        ax.barh(y, vals, left=left, color=col, height=0.6, zorder=3, label=lab, edgecolor="white")
        for yy, l, v in zip(y, left, vals):
            if v >= 2:
                ax.text(l + v / 2, yy, str(v), ha="center", va="center", fontsize=9.5, fontweight="bold",
                        color=INK if col == "#C9D1D9" else "white")
        left += vals
    ax.set_yticks(y, arms, fontsize=9.5)
    ax.set_xlim(0, 40)
    ax.set_xlabel("answers (20 intents x 2 runs)", fontsize=9.5, color=INK)
    ax.set_title("What each system released", fontsize=10.5, color=INK, loc="left")
    _style(ax, "x")
    ax.legend(fontsize=8.5, frameon=False, ncol=4, loc="upper center", bbox_to_anchor=(0.45, -0.32))
    fig.tight_layout()
    return _save(fig, out_dir, "results-outcomes")


def build_all(out_dir: Path) -> list:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    return retrieval(out_dir) + verifier(out_dir) + cac(out_dir) + outcomes(out_dir)


if __name__ == "__main__":
    for p in build_all(OUT):
        print(p)
