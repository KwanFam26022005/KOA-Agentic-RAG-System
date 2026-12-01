"""Write the animated SVG and GIF from the same offline Q01 scene."""

from html import escape
from itertools import pairwise
from pathlib import Path

from scene import HEIGHT, LOOP_SECONDS, NODE_SUBTITLES, NODES, QUESTION, STEPS, WIDTH


OUT = Path(__file__).resolve().parents[2] / "assets" / "demo"
INK = "#1D2733"
MUTED = "#526478"
RULE = "#8593A1"
NODE_FILL = "#F5F7FA"
PANEL = "#EDF2F6"
ACTIVE = "#2C5F8A"
ACTIVE_FILL = "#E5EFF8"
PADDING = 36
INNER_WIDTH = WIDTH - 2 * PADDING
PANEL_BOX = (PADDING, 370, INNER_WIDTH, 136)
PROGRESS_Y = 516
DOT_INSET = 12
DOT_RADIUS = 5
TRAVEL_SECONDS = 0.25


def _connections():
    for previous, current in pairwise(STEPS):
        x, y, width, height = NODES[previous.node]
        next_x, next_y, next_width, _ = NODES[current.node]
        if y != next_y:
            track_x = x + width - DOT_INSET
            yield (track_x, y + height + 2), (track_x, next_y - 3)
        elif x < next_x:
            yield (x + width + 2, y + DOT_INSET), (next_x - 3, y + DOT_INSET)
        else:
            yield (x - 2, y + DOT_INSET), (next_x + next_width + 3, y + DOT_INSET)


def _token_track():
    track = []
    for index, step in enumerate(STEPS):
        x, y, width, _ = NODES[step.node]
        anchor = (x + width - DOT_INSET, y + DOT_INSET)
        track.append((step.start, *anchor))
        hold_end = STEPS[index + 1].start - TRAVEL_SECONDS if index + 1 < len(STEPS) else LOOP_SECONDS
        track.append((hold_end, *anchor))
    return track


def _static_labels():
    yield PADDING, 52, "EV-ARAG query flow", 32, INK, True
    yield WIDTH - PADDING, 49, "Hardened run · Archived trace", 16, MUTED, False, "end"
    for index, line in enumerate(QUESTION):
        yield PADDING, 94 + 26 * index, line, 22
    for step in STEPS:
        x, y, _, _ = NODES[step.node]
        yield x + 12, y + 43, step.title, 16, INK, True
        yield x + 12, y + 64, NODE_SUBTITLES[step.node], 15, MUTED


def _caption_labels(step):
    yield PADDING + 16, 405, step.title, 22, INK, True
    for index, line in enumerate(step.detail.splitlines()):
        yield PADDING + 16, 434 + 23 * index, line, 18, INK, False


def _svg_text(x, y, value, size, color=INK, bold=False, anchor="start"):
    weight = 700 if bold else 400
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
            f'font-weight="{weight}" text-anchor="{anchor}">{escape(value)}</text>')


def _svg_box(bounds, fill, stroke="none", stroke_width=1.5):
    x, y, width, height = bounds
    return (f'<rect x="{x}" y="{y}" width="{width}" height="{height}" rx="9" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{stroke_width}"/>')


def _svg_styles(track):
    loop = f"{LOOP_SECONDS:g}s"
    css = ["text { font-family: system-ui, sans-serif; }",
           f".token {{ animation: follow-flow {loop} linear infinite; }}",
           f".progress {{ animation: progress {loop} linear infinite; transform-origin: 0 0; }}",
           "@keyframes progress { from { transform: scaleX(0); } to { transform: scaleX(1); } }"]
    for step in STEPS:
        phase = f"phase-{step.key}"
        end = step.dur / LOOP_SECONDS * 100
        css.append(f".{phase} {{ animation: {phase} {loop} step-end infinite; animation-delay: {step.start:g}s; }}")
        css.append(f"@keyframes {phase} {{ 0% {{ opacity: 1; }} {end:.8f}%, 100% {{ opacity: 0; }} }}")

    css.append("@keyframes follow-flow {")
    for time, x, y in track:
        css.append(f"  {time / LOOP_SECONDS * 100:.8f}% {{ transform: translate({x}px, {y}px); }}")
    css.extend([
        "}",
        "@media (prefers-reduced-motion: reduce) {",
        "  .phase { animation: none; opacity: 0; }",
        "  .phase-release { opacity: 1; }",
        "  .token, .progress { animation: none; display: none; }",
        "}",
    ])
    return "\n".join(css)


def write_svg(path: Path) -> None:
    track = _token_track()
    _, start_x, start_y = track[0]
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" '
        f'width="{WIDTH}" height="{HEIGHT}" role="img" aria-labelledby="title desc">',
        '<title id="title">EV-ARAG query flow for Q01</title>',
        '<desc id="desc">The hardened-run trace shows a question planned into two obligations. '
        'PRE finds a partial obligation and triggers one corrective retrieval pass. Both obligations '
        'become sufficient, POST supports one claim unit, and the answer is released with three citations.</desc>',
        f"<style>\n{_svg_styles(track)}\n</style>",
        '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" '
        f'markerHeight="5" orient="auto"><path d="M0 0 L10 5 L0 10 Z" fill="{MUTED}"/></marker></defs>',
        '<rect width="100%" height="100%" fill="white"/>',
    ]
    for (x1, y1), (x2, y2) in _connections():
        lines.append(f'<path d="M{x1} {y1} L{x2} {y2}" stroke="{MUTED}" '
                     'stroke-width="2" marker-end="url(#arrow)"/>')
    for step in STEPS:
        bounds = NODES[step.node]
        lines.append(_svg_box(bounds, NODE_FILL, RULE))
        opacity = int(step.start == 0)
        active_box = _svg_box(bounds, ACTIVE_FILL, ACTIVE, 3)
        lines.append(f'<g class="phase phase-{step.key}" opacity="{opacity}">{active_box}</g>')
    lines.extend(_svg_text(*label) for label in _static_labels())
    lines.append(_svg_box(PANEL_BOX, PANEL))
    for step in STEPS:
        opacity = int(step.start == 0)
        caption = "".join(_svg_text(*label) for label in _caption_labels(step))
        lines.append(f'<g class="phase phase-{step.key}" opacity="{opacity}">{caption}</g>')
    lines.extend([
        f'<circle class="token" r="{DOT_RADIUS}" fill="{ACTIVE}" transform="translate({start_x} {start_y})"/>',
        f'<g transform="translate({PADDING} {PROGRESS_Y})">',
        f'  <rect width="{INNER_WIDTH}" height="3" fill="{PANEL}"/>',
        f'  <rect class="progress" width="{INNER_WIDTH}" height="3" fill="{ACTIVE}"/>',
        '</g>',
        '</svg>',
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def write_gif(path: Path, fps: int = 12) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.patches import Circle, FancyArrowPatch, FancyBboxPatch, Rectangle
    from numpy import interp
    from PIL import Image

    if not 1 <= fps <= 50:
        raise ValueError("GIF frame rate must be between 1 and 50 fps.")

    scale, dpi = 0.9, 100
    fig = Figure(figsize=(WIDTH * scale / dpi, HEIGHT * scale / dpi), dpi=dpi, facecolor="white")
    canvas = FigureCanvasAgg(fig)
    ax = fig.add_axes((0, 0, 1, 1), xlim=(0, WIDTH), ylim=(HEIGHT, 0))
    ax.set_axis_off()
    point_scale = scale * 72 / dpi

    def draw_box(bounds, fill, stroke="none"):
        x, y, width, height = bounds
        box = FancyBboxPatch((x, y), width, height, boxstyle="round,pad=0,rounding_size=9",
                             facecolor=fill, edgecolor=stroke, linewidth=1.5 * point_scale)
        ax.add_patch(box)
        return box

    def draw_text(x, y, value, size, color=INK, bold=False, anchor="start"):
        return ax.text(x, y, value, family="DejaVu Sans", fontsize=size * point_scale, color=color,
                       weight="bold" if bold else "normal", ha="right" if anchor == "end" else "left",
                       va="baseline")

    for start, end in _connections():
        ax.add_patch(FancyArrowPatch(start, end, arrowstyle="-|>", mutation_scale=10 * point_scale,
                                     shrinkA=0, shrinkB=0, color=MUTED, linewidth=2 * point_scale))
    boxes = {node: draw_box(bounds, NODE_FILL, RULE) for node, bounds in NODES.items()}
    for label in _static_labels():
        draw_text(*label)
    draw_box(PANEL_BOX, PANEL)
    # Place all captions once so changing steps only toggles visibility.
    captions = {step.key: [draw_text(*label) for label in _caption_labels(step)] for step in STEPS}
    for artists in captions.values():
        for artist in artists:
            artist.set_visible(False)

    token = Circle((0, 0), DOT_RADIUS, facecolor=ACTIVE, edgecolor="none", zorder=4)
    ax.add_patch(token)
    ax.add_patch(Rectangle((PADDING, PROGRESS_Y), INNER_WIDTH, 3, color=PANEL, linewidth=0))
    progress = Rectangle((PADDING, PROGRESS_Y), 0, 3, color=ACTIVE, linewidth=0)
    ax.add_patch(progress)

    times, token_x, token_y = zip(*_token_track())
    active_step = None
    palette = None
    frames = []
    durations = []
    for index in range(round(LOOP_SECONDS * fps)):
        time = index / fps
        step = next(step for step in reversed(STEPS) if step.start <= time)
        if step != active_step:
            if active_step is not None:
                boxes[active_step.node].set(facecolor=NODE_FILL, edgecolor=RULE, linewidth=1.5 * point_scale)
                for artist in captions[active_step.key]:
                    artist.set_visible(False)
            boxes[step.node].set(facecolor=ACTIVE_FILL, edgecolor=ACTIVE, linewidth=3 * point_scale)
            for artist in captions[step.key]:
                artist.set_visible(True)
            active_step = step

        token.center = (interp(time, times, token_x), interp(time, times, token_y))
        progress.set_width(INNER_WIDTH * time / LOOP_SECONDS)
        canvas.draw()
        frame = Image.frombuffer("RGBA", canvas.get_width_height(), canvas.buffer_rgba()).convert("RGB")
        # Reuse one palette so GIF compression can store small changes between frames.
        if palette is None:
            palette = frame.quantize(colors=128)
            colors = palette.getpalette()
            for offset in range(0, len(colors), 3):
                # Keep white stable when the encoder maps near-white values to one color.
                if min(colors[offset:offset + 3]) >= 248:
                    colors[offset:offset + 3] = [255, 255, 255]
            palette.putpalette(colors)
        frames.append(frame.quantize(palette=palette, dither=Image.Dither.NONE))
        # GIF timing is stored in centiseconds. Round boundaries to avoid drift.
        durations.append(10 * (round(100 * (index + 1) / fps) - round(100 * index / fps)))

    path.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=durations, loop=0, optimize=True)


if __name__ == "__main__":
    write_svg(OUT / "ev-arag-flow.svg")
    write_gif(OUT / "ev-arag-flow.gif")
