"""Build the English EV-ARAG diagrams adapted from the final report and poster."""

from pathlib import Path

from figkit import (
    AMB, BAD, DET, DET_L, FAINT, GEN, INK, MUTED, OK, PAPER, RET, RULE,
    TEXT, VER, VER_L, arrow, audit, box, canvas, chip, diamond, fitted_size,
    group, icon_check, icon_doc, icon_gear, icon_llm, icon_search, label, module, text,
)

import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

OUT = Path(__file__).resolve().parents[2] / "assets" / "figures"


def _save(fig, out, stem):
    problems = audit(fig, stem)
    for ext in ("png", "svg"):
        fig.savefig(Path(out) / f"{stem}.{ext}", dpi=660 if stem == "data-construction" else 400,
                    facecolor="white", transparent=False)
    plt.close(fig)
    return problems


def legend_row(ax, x, y, items, size=6.3):
    for kind, name, width in items:
        if kind == "dashed":
            arrow(ax, [(x, y), (x + 6, y)], dashed=True)
        else:
            colour = {"llm": GEN, "check": VER, "gear": DET, "search": RET}[kind]
            {"llm": icon_llm, "check": icon_check, "gear": icon_gear, "search": icon_search}[kind](
                ax, x + 3, y, 1.7, colour)
        text(ax, x + 7.5, y, name, size=size, va="center", color=TEXT)
        x += width


def _architecture(out):
    fig, ax = canvas(160, 122)
    # Input
    box(ax, 4, 2.5, 152, 7.5, fc="white", ec=INK, lw=0.7, r=1.0)
    text(ax, 6.5, 6.25, "Question $q_i$", size=7.2, weight="bold", color=INK, va="center")
    text(ax, 24, 6.25, "“Which imaging tests are inappropriate for knee OA, and which is first-line "
         "when indicated?”  (Q01, paraphrased)", size=6.6, style="italic", va="center")
    arrow(ax, [(19, 10), (19, 19)])

    s12 = fitted_size(ax, [
        (24, 12, "Obligation\nplanner", "Hydrogen", "llm"),
        (24, 12, "Multilingual\ndense retrieval", "MiniLM · top-8", "search"),
        (24, 11, "Corpus $\\mathcal{K}$", "276 units\n5 guidelines", "db"),
        (26, 12, "PRE", "Decision-1\nlabel $s_{ij}$ per $o_{ij}$", "check"),
        (35, 12, "Corrective retrieval", "≤ 1 pass · new IDs only", "search"),
        (35, 10.5, "Re-pack $\\mathcal{E}_i^{(1)}$", "pin support · ≤ 8 units", "gear"),
        (35, 10, "PRE round 2", "only if bundle changed", "check")], size=7.0)
    # Stage 1
    group(ax, 4, 14, 57, 49, "(1) Plan and retrieve")
    module(ax, 7, 19, 24, 12, "Obligation\nplanner", "Hydrogen", "gen", "llm", size=s12)
    module(ax, 35, 19, 24, 12, "Multilingual\ndense retrieval", "MiniLM · top-8", "ret", "search", size=s12)
    arrow(ax, [(31, 25), (35, 25)])
    module(ax, 35, 37, 24, 11, "Corpus $\\mathcal{K}$", "276 units\n5 guidelines", "ret", "db", size=s12)
    arrow(ax, [(47, 37), (47, 31)])
    box(ax, 7, 35, 24, 24.5, fc=PAPER, ec="none", r=0.8, z=1)
    text(ax, 8.5, 36.5, "$\\mathcal{O}_i$ (example)", size=6.4, weight="bold", color=MUTED)
    text(ax, 8.5, 41, "$o_{1}$  inappropriate\n       imaging\n$o_{2}$  first-line imaging\n"
         "       | when indicated", size=6.3, ls=1.35)
    arrow(ax, [(19, 31), (19, 35)])
    box(ax, 35, 50.5, 24, 10.5, fc=PAPER, ec="none", r=0.8, z=1)
    text(ax, 36.5, 51.8, "$\\mathcal{E}_i^{(0)}$: 8 units", size=6.4, weight="bold", color=MUTED)
    text(ax, 36.5, 55.4, "ACSQHC 4 · NICE 3\nVA/DoD 1", size=6.0)

    # Stage 2
    group(ax, 65, 14, 91, 49, "(2) Sufficiency gate (PRE) with ≤ 1 corrective retrieval")
    arrow(ax, [(59, 25), (67, 25)])
    label(ax, 63, 23.4, "$\\mathcal{E}_i^{(0)}$", bg=False)
    module(ax, 67, 19, 26, 12, "PRE", "Decision-1\nlabel $s_{ij}$ per $o_{ij}$", "ver", "check", size=s12)
    text(ax, 67.5, 34.2, "R1", size=5.8, color=MUTED, va="center")
    chip(ax, 71.5, 32.4, "$o_1$ suff.", "ok", w=12.5, size=6.0)
    chip(ax, 85, 32.4, "$o_2$ partial", "amb", w=14.5, size=6.0)
    text(ax, 67.5, 39.2, "R2", size=5.8, color=MUTED, va="center")
    chip(ax, 71.5, 37.4, "$o_1$ suff.", "ok", w=12.5, size=6.0)
    chip(ax, 85, 37.4, "$o_2$ suff.", "ok", w=14.5, size=6.0)
    diamond(ax, 105, 25, 20, 13, "any $o_{ij}$\ninsufficient?")
    arrow(ax, [(93, 25), (95, 25)])
    module(ax, 118, 19, 35, 12, "Corrective retrieval", "≤ 1 pass · new IDs only",
           "ret", "search", size=s12)
    arrow(ax, [(115, 25), (118, 25)])
    label(ax, 116.5, 23.4, "yes")
    module(ax, 118, 35, 35, 10.5, "Re-pack $\\mathcal{E}_i^{(1)}$", "pin support · ≤ 8 units",
           "det", "gear", size=s12)
    arrow(ax, [(135.5, 31), (135.5, 35)])
    module(ax, 118, 49, 35, 10, "PRE round 2", "only if bundle changed", "ver", "check", size=s12)
    arrow(ax, [(135.5, 45.5), (135.5, 49)])
    box(ax, 67, 47.5, 30, 12, fc="white", ec=INK, lw=0.7, r=1.0)
    text(ax, 69, 48.8, "Final bundle $\\mathcal{E}_i^{(*)}$ and\nallowed IDs $\\mathcal{A}_i$", size=6.6,
         weight="bold", color=INK)
    text(ax, 69, 56.4, "$\\mathcal{A}_i=\\emptyset$ → abstain", size=6.0, color=BAD)
    arrow(ax, [(118, 54), (97, 54)])
    arrow(ax, [(105, 31.5), (105, 50.5), (97, 50.5)])
    label(ax, 105, 41.5, "no", va="center")

    # Stage 3
    xs = [6.5, 31.9, 57.3, 82.7, 108.1, 133.5]
    w = 20.9
    s3 = fitted_size(ax, [
        (w, 13, "Grounded\ngeneration", "Hydrogen", "llm"),
        (w, 13, "Claim\ndecomposition", "$a_i \\rightarrow \\mathcal{C}_i$", "llm"),
        (w, 13, "POST", "Decision-1\n8 judgements", "check"),
        (w, 13, "Deep\ncheck", "Neon", "check"),
        (w, 13, "Aggregate", "$v_{ij}$; keep\nnegative verdict", "gear"),
        (w, 13, "Segment\nrelease", "$\\pi_{rel} \\rightarrow \\hat{a}_i$", "gear")], size=7.0)
    group(ax, 4, 67, 152, 46, "(3) Generate, verify claims (POST) and selective release", lx=24)
    arrow(ax, [(82, 59.5), (82, 64.5), (18, 64.5), (18, 73)])
    module(ax, xs[0], 73, w, 13, "Grounded\ngeneration", "Hydrogen", "gen", "llm", size=s3)
    module(ax, xs[1], 73, w, 13, "Claim\ndecomposition", "$a_i \\rightarrow \\mathcal{C}_i$", "gen", "llm", size=s3)
    module(ax, xs[2], 73, w, 13, "POST", "Decision-1\n8 judgements", "ver", "check", size=s3)
    module(ax, xs[3], 73, w, 13, "Deep\ncheck", "Neon", "ver", "check", size=s3)
    box(ax, xs[3], 73, w, 13, fc="none", ec=VER, lw=0.7, r=1.0, ls=(0, (2.4, 1.4)), z=3)
    module(ax, xs[4], 73, w, 13, "Aggregate", "$v_{ij}$; keep\nnegative verdict", "det", "gear", size=s3)
    module(ax, xs[5], 73, w, 13, "Segment\nrelease", "$\\pi_{rel} \\rightarrow \\hat{a}_i$", "det", "gear", size=s3)
    for a, b in ((0, 1), (1, 2), (4, 5)):
        arrow(ax, [(xs[a] + w, 79.5), (xs[b], 79.5)])
    arrow(ax, [(xs[2] + w, 79.5), (xs[3], 79.5)], dashed=True, color=VER)
    arrow(ax, [(xs[3] + w, 79.5), (xs[4], 79.5)], dashed=True, color=VER)
    arrow(ax, [(xs[2] + w - 4, 86), (xs[2] + w - 4, 88.8), (xs[4] + 4, 88.8), (xs[4] + 4, 86)])
    label(ax, (xs[3] + xs[3] + w) / 2, 88.8, "no uncertainty signal", va="center")
    label(ax, (xs[2] + w + xs[3]) / 2, 72.4, "uncertain, conflict", va="bottom", color=VER)
    # Running example strip
    box(ax, 7, 91.5, 149 - 7 + 4.5, 19.5, fc=PAPER, ec="none", r=0.8, z=1)
    text(ax, 8.5, 92.6, "Example Q01 · hardened run", size=6.1, weight="bold", color=MUTED)
    text(ax, 8.5, 96.6, "$a_i$: “MRI, CT and\nultrasound are not\nappropriate; X-ray is\n"
         "first-line when\nimaging is indicated”", size=5.9, style="italic", ls=1.3)
    text(ax, 34, 96.6, "$c_{i1}$ cites 3 IDs:", size=6.0)
    for k, s in enumerate(("ACSQHC · 794b", "VA/DoD · becf", "ACSQHC · 0c21")):
        box(ax, 34, 99.6 + k * 3.6, 19, 3.0, fc="white", ec=FAINT, lw=0.5, r=0.5, z=3)
        text(ax, 35, 101.1 + k * 3.6, s, size=5.6, va="center", family="Arial")
    chip(ax, 59.0, 96.0, "supported", "ok", w=20.5, size=5.6)
    chip(ax, 59.0, 100.4, "citation entailed", "ok", w=20.5, size=5.6)
    chip(ax, 59.0, 104.8, "no counter-evidence", "ok", w=20.5, size=5.6)
    text(ax, 84.8, 97, "not triggered", size=6.0, color=MUTED, style="italic")
    text(ax, 110.3, 97, "$v_{i1}$ = supported\ncovers $o_1$, $o_2$", size=6.0)
    chip(ax, 135.8, 96.0, "keep $c_{i1}$", "ok", w=18.5)
    box(ax, 135.8, 101.4, 18.5, 7.6, fc="white", ec=INK, lw=0.7, r=0.8, z=3)
    text(ax, 137.2, 102.1, "$\\hat{a}_i$: FULL", size=6.3, weight="bold", color=INK)
    text(ax, 137.2, 106.0, "3 citations", size=5.9)

    legend_row(ax, 6, 117.5, [("llm", "generator LLM", 27), ("check", "verifier LLM", 28),
                              ("search", "local retrieval", 30), ("gear", "deterministic rule", 31),
                              ("dashed", "conditional branch", 30)])
    return _save(fig, out, "architecture")


def _construction(out):
    fig, ax = canvas(80, 63)
    HUMAN, HUMAN_L = OK, "#E8F3EC"

    def header(y, label, colour):
        text(ax, 1.0, y + 1.9, label, size=6.5, color=colour, weight="bold", va="center")
        ax.plot([1.0, 79.0], [y + 3.7, y + 3.7], color=colour, lw=0.6, zorder=1)
        return y + 4.6


    y = header(0.2, "A  Evidence corpus: verbatim extraction, parent–child links", RET)
    sources = [("NICE 2022", "84"), ("ACSQHC 2024", "32"), ("EULAR 2023/24", "24"),
               ("VA/DoD 2026", "97"), ("Vietnam MoH 2014", "39")]
    for k, (name, n) in enumerate(sources):
        cy = y + 1.6 + k * 3.55
        hl = k == 1
        icon_doc(ax, 2.3, cy, 0.95, RET if hl else MUTED)
        text(ax, 4.2, cy - 0.55, name, size=4.5, color=INK if hl else TEXT, weight="bold" if hl else "normal",
             va="center")
        text(ax, 4.2, cy + 0.95, f"{n} units", size=4.2, color=MUTED, va="center")
    arrow(ax, [(16.6, y + 5.15), (19.7, y + 5.15)], color=RET, lw=0.6)

    gx, gw, gh = 20.0, 27.0, 17.6
    box(ax, gx, y, gw, gh, fc="white", ec=RET, lw=0.6, r=0.6, z=2)
    text(ax, gx + 1.0, y + 0.9, "Guidance unit (parent)", size=5.0, color=RET, weight="bold")
    text(ax, gx + 1.0, y + 3.3, "ACSQHC · Quality statement 2\np. 22 · paraphrased example", size=4.3,
         color=MUTED, ls=1.25)
    text(ax, gx + 1.0, y + 7.4, "No routine imaging to diagnose\nknee OA. When indicated:\n"
         "X-ray first-line; MRI, CT and\nultrasound not appropriate.", size=4.2, color=TEXT, ls=1.25)

    atoms = [("…:atomic:e00b", "No routine imaging for\nsuspected knee OA", False),
             ("…:atomic:ddaa", "When clinically indicated,\nX-ray is first-line", True),
             ("…:atomic:794b", "MRI, CT, ultrasound not\nappropriate for knee OA", False)]
    ax_, aw, ah = 51.0, 28.0, 5.7
    for k, (aid, txt, hl) in enumerate(atoms):
        ay = y + k * (ah + 0.25)
        ax.plot([gx + gw, gx + gw + 2.0, gx + gw + 2.0, ax_], [y + gh / 2, y + gh / 2, ay + ah / 2, ay + ah / 2],
                color=RULE, lw=0.45, zorder=1)
        box(ax, ax_, ay, aw, ah, fc=HUMAN_L if hl else "white", ec=HUMAN if hl else RULE, lw=0.55 if hl else 0.4,
            r=0.5, z=2)
        text(ax, ax_ + 0.8, ay + 0.55, aid, size=3.9, color=MUTED, family="monospace")
        text(ax, ax_ + 0.8, ay + 2.05, txt, size=4.2, color=TEXT, ls=1.15)
    text(ax, 79.0, y + 18.6, "The parent link preserves the context for the highlighted imaging condition.",
         size=4.2, color=HUMAN, style="italic", ha="right", va="center")
    y += 20.3

    total = 276
    x0, bw = 1.0, 78.0
    segs = [(245, HUMAN, "accepted 245"), (31, AMB, "31")]
    cx = x0
    for n, col, lab in segs:
        w = bw * n / total
        ax.add_patch(Rectangle((cx, y), w, 2.6, fc=col, ec="white", lw=0.5, zorder=2))
        text(ax, cx + w / 2 if n < 100 else cx + 1.0, y + 1.3, lab, size=4.6, color="white", weight="bold",
             va="center", ha="center" if n < 100 else "left")
        cx += w
    text(ax, x0, y + 3.9, "276 units = 90 parents + 186 atomic; 31 MoH units still pending review.\n"
         "Extraction: manual annotation 179 units · rule-based 97 units (VA/DoD).", size=4.3, color=TEXT, ls=1.3)
    y += 8.6


    y = header(y, "B  Question set and answer references", GEN)
    funnel = [(87, "LLM-authored, corpus-grounded questions", DET),
              (77, "Drop 10 duplicate-topic or umbrella questions", DET),
              (55, "Group related questions into clusters", DET),
              (24, "Select one intent from each chosen cluster", GEN),
              (20, "CAC denominator (16 full + 4 partial)", GEN)]
    bar_x, bar_max = 41.0, 37.0
    for k, (n, lab, col) in enumerate(funnel):
        by = y + k * 3.15
        w = bar_max * n / 87
        ax.add_patch(Rectangle((bar_x, by), w, 2.45, fc=col if k >= 3 else DET_L, ec=col, lw=0.45, zorder=2))
        text(ax, bar_x + 0.7, by + 1.22, str(n), size=5.6, color="white" if k >= 3 else col, weight="bold",
             va="center")
        text(ax, bar_x - 1.0, by + 1.22, lab, size=4.7, color=TEXT, ha="right", va="center")
    y += 5 * 3.15 + 1.2
    chain = [("LLM drafts references", "per obligation", DET, DET_L),
             ("Owner review", "12 kept · 12 corrected", HUMAN, HUMAN_L),
             ("Source audit", "46 obligations checked", HUMAN, HUMAN_L),
             ("Reference v2", "6 obligations fixed", VER, VER_L)]
    cw, gap = 18.0, 2.0
    for k, (t, s, ec, fc) in enumerate(chain):
        cx = 1.0 + k * (cw + gap)
        box(ax, cx, y, cw, 6.0, fc=fc, ec=ec, lw=0.5, r=0.5, z=2)
        text(ax, cx + cw / 2, y + 1.9, t, size=4.6, color=INK, weight="bold", ha="center", va="center")
        text(ax, cx + cw / 2, y + 4.1, s, size=4.3, color=TEXT, ha="center", va="center")
        if k < len(chain) - 1:
            arrow(ax, [(cx + cw + 0.2, y + 3.0), (cx + cw + gap - 0.2, y + 3.0)], lw=0.55)
    return _save(fig, out, "data-construction")


def architecture(out: Path) -> list[str]:
    Path(out).mkdir(parents=True, exist_ok=True)
    return _architecture(out)


def data_construction(out: Path) -> list[str]:
    Path(out).mkdir(parents=True, exist_ok=True)
    return _construction(out)


if __name__ == "__main__":
    print("architecture:", architecture(OUT))
    print("data-construction:", data_construction(OUT))
