"""Drawing primitives for the academic figures (1 drawing unit = 1 mm, y grows downward)."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import (Circle, Ellipse, FancyArrowPatch, FancyBboxPatch, Polygon,
                                Rectangle, Wedge)
from matplotlib.path import Path as MPath

HERE = Path(__file__).resolve().parent
MM = 1 / 25.4

plt.rcParams.update({
    "font.family": ["Arial", "Segoe UI Symbol", "DejaVu Sans"],
    "mathtext.fontset": "stix",
    "svg.fonttype": "none",
    "pdf.fonttype": 42,
    "axes.linewidth": 0.6,
    "xtick.major.width": 0.6,
    "ytick.major.width": 0.6,
    "xtick.major.size": 2.5,
    "ytick.major.size": 2.5,
    "font.size": 7.5,
})

# A restrained palette: neutral structure, one hue per component family, semantic verdict colours.
INK = "#1D2733"
TEXT = "#2F3B47"
MUTED = "#66727F"
RULE = "#8F9BA7"
FAINT = "#C9D1D9"
PAPER = "#F4F6F8"
GEN, GEN_L = "#2C5F8A", "#E9F1F8"      # generative model (Hydrogen)
VER, VER_L = "#9A4A1C", "#FBEFE6"      # verifier models (Decision-1, Neon)
DET, DET_L = "#46505A", "#EEF0F2"      # deterministic policy / orchestration
RET, RET_L = "#1F6F5C", "#E6F2EE"      # local retrieval
OK, BAD, AMB = "#2E7D4F", "#B83A32", "#B07A12"


def canvas(width, height):
    fig = plt.figure(figsize=(width * MM, height * MM))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, width)
    ax.set_ylim(height, 0)
    ax.axis("off")
    return fig, ax


def _extent(ax, artist):
    renderer = ax.figure.canvas.get_renderer()
    bb = artist.get_window_extent(renderer).transformed(ax.transData.inverted())
    x0, x1 = sorted((bb.x0, bb.x1))
    y0, y1 = sorted((bb.y0, bb.y1))
    return x0, y0, x1, y1


def _patch_shape(p):
    """Return ('rect', x0, y0, x1, y1) or ('rhombus', cx, cy, hw, hh) in data units."""
    if isinstance(p, FancyBboxPatch):
        return ("rect", p.get_x(), p.get_y(), p.get_x() + p.get_width(), p.get_y() + p.get_height())
    if isinstance(p, Polygon):
        xy = p.get_xy()[:-1] if len(p.get_xy()) > 4 else p.get_xy()
        if len(xy) == 4:
            xs, ys = xy[:, 0], xy[:, 1]
            return ("rhombus", (xs.min() + xs.max()) / 2, (ys.min() + ys.max()) / 2,
                    (xs.max() - xs.min()) / 2, (ys.max() - ys.min()) / 2)
    return None


def audit(fig, stem, tol=0.2):
    """Every text whose anchor lies inside a box/diamond must stay entirely inside it.
    Texts with a background (labels on lines, stage titles on frames) are exempt."""
    ax = fig.axes[0]
    fig.canvas.draw()
    shapes = [s for s in (_patch_shape(p) for p in ax.patches) if s]
    problems = []
    for t in ax.texts:
        if not t.get_text().strip() or t.get_bbox_patch() is not None:
            continue
        x0, y0, x1, y1 = _extent(ax, t)
        ax_, ay_ = (x0 + x1) / 2, (y0 + y1) / 2
        best, area = None, 1e9
        for s in shapes:
            if s[0] == "rect":
                inside = s[1] <= ax_ <= s[3] and s[2] <= ay_ <= s[4]
                a = (s[3] - s[1]) * (s[4] - s[2])
            else:
                inside = abs(ax_ - s[1]) / s[3] + abs(ay_ - s[2]) / s[4] <= 1
                a = 2 * s[3] * s[4]
            if inside and a < area:
                best, area = s, a
        if best is None:
            continue
        if best[0] == "rect":
            over = max(best[1] - x0, x1 - best[3], best[2] - y0, y1 - best[4])
        else:
            over = max(abs(cx - best[1]) / best[3] + abs(cy - best[2]) / best[4]
                       for cx in (x0, x1) for cy in (y0, y1)) - 1
            over *= min(best[3], best[4])
        if over > tol:
            problems.append(f"{stem}: '{t.get_text()[:40]!s}' overflows by {over:.2f} mm")
    # Text-on-text collisions (including labels with a background).
    items = [(t, _extent(ax, t)) for t in ax.texts if t.get_text().strip()]
    for k, (t1, e1) in enumerate(items):
        for t2, e2 in items[k + 1:]:
            dx = min(e1[2], e2[2]) - max(e1[0], e2[0])
            dy = min(e1[3], e2[3]) - max(e1[1], e2[1])
            if dx > 0.3 and dy > 0.3:
                problems.append(f"{stem}: '{t1.get_text()[:25]}' collides with '{t2.get_text()[:25]}'")
    return problems


AUDIT_PROBLEMS = []
SHRINK_LOG = []


def save(fig, stem, dpi=400):
    if fig.axes and not fig.axes[0].axison:
        AUDIT_PROBLEMS.extend(audit(fig, stem))
    for ext in ("png", "svg"):
        kwargs = {"dpi": dpi} if ext == "png" else {}
        fig.savefig(HERE / f"{stem}.{ext}", facecolor="white", **kwargs)
    plt.close(fig)


def box(ax, x, y, w, h, fc="white", ec=RULE, lw=0.6, r=1.0, ls="-", z=2):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle=f"round,pad=0,rounding_size={r}",
                                fc=fc, ec=ec, lw=lw, ls=ls, zorder=z))


def group(ax, x, y, w, h, label, fc="#FAFBFC", lx=2.2):
    """Dashed stage frame with a small label tab, as in pipeline overviews."""
    box(ax, x, y, w, h, fc=fc, ec=RULE, lw=0.6, r=1.6, ls=(0, (3, 2)), z=0)
    t = ax.text(x + lx, y, label, fontsize=7.2, fontweight="bold", color=INK, va="center",
                ha="left", zorder=3)
    t.set_bbox(dict(fc="white", ec="none", pad=1.8))


def text(ax, x, y, s, size=7.0, color=TEXT, weight="normal", ha="left", va="top", style="normal",
         z=5, ls=1.25, family=None):
    kw = {"fontfamily": family} if family else {}
    return ax.text(x, y, s, fontsize=size, color=color, fontweight=weight, ha=ha, va=va,
                   fontstyle=style, zorder=z, linespacing=ls, **kw)


def fitted_size(ax, specs, size=7.0, min_size=5.4):
    """Largest common font size at which every (w, h, title, sub, icon) spec fits its box."""
    best = size
    for w, h, title, sub, icon in specs:
        tx = 1.4 + (5.3 if icon else 0)
        s = size
        while s > min_size:
            arts = [text(ax, tx, 0, title, size=s, weight="bold")]
            if sub:
                arts.append(text(ax, tx, 0, sub, size=s - 0.8))
            ax.figure.canvas.draw()
            ext = [_extent(ax, a) for a in arts]
            for a in arts:
                a.remove()
            if max(e[2] for e in ext) <= w - 1.0 and sum(e[3] - e[1] for e in ext) + 0.5 * (len(arts) - 1) <= h - 1.2:
                break
            s -= 0.2
        best = min(best, s)
    return round(best, 1)


def module(ax, x, y, w, h, title, sub=None, kind="det", icon=None, size=7.0, min_size=5.4):
    """Module box whose text is measured, vertically centred and shrunk until it fits."""
    stroke, fill = {"gen": (GEN, GEN_L), "ver": (VER, VER_L), "det": (DET, DET_L),
                    "ret": (RET, RET_L), "io": (INK, "white")}[kind]
    box(ax, x, y, w, h, fc=fill, ec=stroke, lw=0.7, r=1.0)
    pad = 1.4
    tx = x + pad
    if icon:
        ICONS[icon](ax, x + pad + 2.2, y + h / 2, 2.1, stroke)
        tx = x + pad + 5.3
    right, gap = x + w - 1.0, 0.5
    s = size
    while True:
        arts = [text(ax, tx, 0, title, size=s, color=INK, weight="bold")]
        if sub:
            arts.append(text(ax, tx, 0, sub, size=s - 0.8, color=TEXT))
        ax.figure.canvas.draw()
        heights = [(_extent(ax, a)[3] - _extent(ax, a)[1]) for a in arts]
        width = max(_extent(ax, a)[2] for a in arts)
        total = sum(heights) + gap * (len(arts) - 1)
        if (width <= right and total <= h - 1.2) or s <= min_size:
            break
        for a in arts:
            a.remove()
        s -= 0.2
    if s < size - 1e-6:
        SHRINK_LOG.append(f"{title.splitlines()[0]}: {size} -> {s:.1f}")
    top = y + (h - total) / 2
    for a, hh in zip(arts, heights):
        a.set_y(top)
        top += hh + gap
    return s


def arrow(ax, points, color=INK, lw=0.75, dashed=False, head=True, z=4):
    pts = list(points)
    style = (0, (2.6, 1.6)) if dashed else "-"
    for a, b in zip(pts[:-2], pts[1:-1]):
        ax.plot([a[0], b[0]], [a[1], b[1]], color=color, lw=lw, ls=style, zorder=z,
                solid_capstyle="butt")
    ax.add_patch(FancyArrowPatch(pts[-2], pts[-1], arrowstyle="-|>" if head else "-",
                                 mutation_scale=5.5, color=color, lw=lw, ls=style,
                                 shrinkA=0, shrinkB=0, zorder=z))


def label(ax, x, y, s, size=6.2, color=MUTED, ha="center", va="bottom", style="italic", bg=True):
    t = text(ax, x, y, s, size=size, color=color, ha=ha, va=va, style=style, z=6)
    if bg:
        t.set_bbox(dict(fc="white", ec="none", pad=0.6))
    return t


def chip(ax, x, y, s, state, size=6.4, w=None):
    """Verdict tag: state in {'ok','bad','amb','none'}."""
    colour = {"ok": OK, "bad": BAD, "amb": AMB, "none": MUTED}[state]
    mark = {"ok": "✓", "bad": "✗", "amb": "◐", "none": "–"}[state]
    t = text(ax, x + 3.4, y + 1.8, s, size=size, color=INK, va="center", z=7)
    ax.figure.canvas.draw()
    natural = _extent(ax, t)[2] - x + 0.9
    if w is None:
        width = natural
    else:
        width = w
        while natural > width and size > 5.0:      # shrink text rather than spill over the tag
            size -= 0.2
            t.set_fontsize(size)
            ax.figure.canvas.draw()
            natural = _extent(ax, t)[2] - x + 0.9
    box(ax, x, y, width, 3.6, fc="white", ec=colour, lw=0.6, r=0.8, z=6)
    text(ax, x + 1.0, y + 1.8, mark, size=size, color=colour, weight="bold", va="center", z=7)
    return width


# ----------------------------------------------------------------------------------------------
# Glyph-style icons (vector, monochrome) for module families.

def icon_llm(ax, cx, cy, s, c):
    box(ax, cx - s, cy - s, 2 * s, 2 * s, fc="white", ec=c, lw=0.6, r=0.5, z=6)
    nodes = [(-0.45, -0.45), (0.45, -0.45), (0, 0), (-0.45, 0.45), (0.45, 0.45)]
    for a, b in ((0, 2), (1, 2), (2, 3), (2, 4)):
        ax.plot([cx + nodes[a][0] * s, cx + nodes[b][0] * s], [cy + nodes[a][1] * s, cy + nodes[b][1] * s],
                color=c, lw=0.5, zorder=7)
    for nx, ny in nodes:
        ax.add_patch(Circle((cx + nx * s, cy + ny * s), 0.17 * s, fc=c, ec="none", zorder=8))


def icon_check(ax, cx, cy, s, c):
    shield = [(cx, cy - s), (cx + 0.85 * s, cy - 0.65 * s), (cx + 0.75 * s, cy + 0.35 * s),
              (cx, cy + s), (cx - 0.75 * s, cy + 0.35 * s), (cx - 0.85 * s, cy - 0.65 * s)]
    ax.add_patch(Polygon(shield, closed=True, fc="white", ec=c, lw=0.6, zorder=6))
    ax.plot([cx - 0.38 * s, cx - 0.08 * s, cx + 0.42 * s], [cy, cy + 0.32 * s, cy - 0.34 * s],
            color=c, lw=0.8, zorder=7, solid_capstyle="round")


def icon_gear(ax, cx, cy, s, c):
    import numpy as np
    angles = np.linspace(0, 2 * np.pi, 33)
    radius = [s if (k // 2) % 2 == 0 else 0.72 * s for k in range(33)]
    ax.add_patch(Polygon([(cx + r * np.cos(a), cy + r * np.sin(a)) for r, a in zip(radius, angles)],
                         closed=True, fc="white", ec=c, lw=0.6, zorder=6))
    ax.add_patch(Circle((cx, cy), 0.3 * s, fc="white", ec=c, lw=0.6, zorder=7))


def icon_search(ax, cx, cy, s, c):
    ax.add_patch(Circle((cx - 0.2 * s, cy - 0.2 * s), 0.6 * s, fc="white", ec=c, lw=0.7, zorder=6))
    ax.plot([cx + 0.22 * s, cx + 0.85 * s], [cy + 0.22 * s, cy + 0.85 * s], color=c, lw=1.1, zorder=6,
            solid_capstyle="round")


def icon_doc(ax, cx, cy, s, c, fc="white"):
    w, h, f = 1.5 * s, 2 * s, 0.5 * s
    x0, y0 = cx - w / 2, cy - h / 2
    ax.add_patch(Polygon([(x0, y0), (x0 + w - f, y0), (x0 + w, y0 + f), (x0 + w, y0 + h), (x0, y0 + h)],
                         closed=True, fc=fc, ec=c, lw=0.6, zorder=6))
    for k in range(3):
        yy = y0 + 0.75 * s + k * 0.38 * s
        ax.plot([x0 + 0.28 * s, x0 + w - 0.28 * s], [yy, yy], color=c, lw=0.45, zorder=7)


def icon_stack(ax, cx, cy, s, c):
    for k in (2, 1, 0):
        icon_doc(ax, cx + 0.35 * s * k, cy - 0.3 * s * k, s * 0.85, c)


def icon_db(ax, cx, cy, s, c):
    w, h = 1.8 * s, 2.0 * s
    x0, top = cx - w / 2, cy - h / 2
    ax.add_patch(Rectangle((x0, top), w, h, fc="white", ec="none", zorder=6))
    ax.plot([x0, x0], [top, top + h], color=c, lw=0.6, zorder=7)
    ax.plot([x0 + w, x0 + w], [top, top + h], color=c, lw=0.6, zorder=7)
    for yy, full in ((top, True), (top + h * 0.5, False), (top + h, False)):
        e = Ellipse((cx, yy), w, 0.55 * s, fc="white" if full else "none", ec=c, lw=0.6, zorder=8)
        if not full:
            e.set_clip_box(None)
        ax.add_patch(e)
    ax.add_patch(Rectangle((x0 + 0.05, top + h * 0.5 + 0.01), w - 0.1, 0.28 * s, fc="white", ec="none",
                           zorder=8))
    ax.add_patch(Rectangle((x0 + 0.05, top + h + 0.01), w - 0.1, 0.28 * s, fc="white", ec="none", zorder=8))


ICONS = {"llm": icon_llm, "check": icon_check, "gear": icon_gear, "search": icon_search,
         "doc": icon_doc, "stack": icon_stack, "db": icon_db}


def diamond(ax, cx, cy, w, h, s, size=6.4, ec=DET):
    ax.add_patch(Polygon([(cx, cy - h / 2), (cx + w / 2, cy), (cx, cy + h / 2), (cx - w / 2, cy)],
                         closed=True, fc="white", ec=ec, lw=0.7, zorder=3))
    text(ax, cx, cy, s, size=size, color=INK, ha="center", va="center", ls=1.15)


