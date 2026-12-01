"""Render the archived Q01 replay as an original UI walkthrough and README GIF."""

from bisect import bisect_right
from dataclasses import dataclass
from functools import lru_cache
from itertools import accumulate
from pathlib import Path
from shutil import which
import subprocess
from tempfile import TemporaryDirectory

from matplotlib import get_data_path
from PIL import Image, ImageDraw, ImageFont

from scene import (
    CORRECTIVE_CANDIDATES, INITIAL_SOURCES, INITIAL_UNIT_COUNT,
    NODE_SUBTITLES, QUESTION, RELEASE_ANSWER, RELEASE_CITATIONS, STEPS,
)


OUT = Path(__file__).resolve().parents[2] / "assets" / "demo"
WIDTH, HEIGHT, FPS = 1440, 900, 24
END_TIMES = tuple(accumulate((3, 3.5, 3.5, 4, 4, 3.5, 4.5, 6)))
SECONDS = END_TIMES[-1]
STEM = "ev-arag-walkthrough"

INK, MUTED = "#142E3C", "#526673"
NAVY, TEAL = "#133847", "#056A64"
WHITE, CANVAS, BORDER = "#FFFFFF", "#F6FAFA", "#D3E1E2"
PAPER, SELECTED = "#EDF5F5", "#E2F1EF"
TONES = {
    "neutral": (PAPER, INK),
    "verified": ("#DDF3E9", "#176448"),
    "partial": ("#FFF1D9", "#854C0A"),
}


@dataclass(frozen=True)
class Row:
    label: str
    value: str
    tone: str = "neutral"


@dataclass(frozen=True)
class Panel:
    title: str
    summary: str
    rows: tuple[Row, ...] = ()
    note: str = ""


PANELS = {
    "question": Panel(
        "A question with a condition",
        "The answer must identify inappropriate tests and preserve when first-line imaging applies.",
        (Row("Question type", "Guideline QA"), Row("Clinical topic", "Knee osteoarthritis")),
    ),
    "plan": Panel(
        "Two answer obligations",
        "Hydrogen breaks the question into two requirements for the evidence to support.",
        (Row("O1 · Inappropriate imaging", "For diagnosis"),
         Row("O2 · First-line imaging", "When warranted")),
    ),
    "retrieve": Panel(
        "Initial evidence bundle",
        f"Multilingual MiniLM retrieves {INITIAL_UNIT_COUNT} evidence units from three guideline sources.",
        tuple(Row(source, f"{count} {'unit' if count == 1 else 'units'}") for source, count in INITIAL_SOURCES),
    ),
    "pre-one": Panel(
        "PRE finds an evidence gap",
        "Decision-1 checks each obligation against the bundle before answer generation.",
        (Row("O1 · Inappropriate imaging", "Sufficient", "verified"),
         Row("O2 · First-line imaging", "Partial", "partial")),
        "The gap in O2 triggers corrective retrieval.",
    ),
    "corrective": Panel(
        "Target the missing evidence",
        "The controller queries for O2 and keeps evidence already pinned to supported obligations.",
        (Row("Corrective retrieval", "1 pass"), Row("Ranked results", f"{CORRECTIVE_CANDIDATES} candidates")),
        "The revised bundle goes through PRE again.",
    ),
    "pre-two": Panel(
        "Both obligations are sufficient",
        "Decision-1 checks the revised evidence bundle.",
        (Row("O1 · Inappropriate imaging", "Sufficient", "verified"),
         Row("O2 · First-line imaging", "Sufficient", "verified")),
        "The bundle is ready for grounded generation.",
    ),
    "verify": Panel(
        "POST verifies claim unit U1",
        "Hydrogen drafts the answer and extracts U1. Decision-1 verifies it against the final bundle.",
        (Row("Claim support", "Supported", "verified"), Row("Citation entailment", "Entailed", "verified"),
         Row("Counter-evidence", "None found", "verified")),
    ),
    "release": Panel(
        "Released answer",
        RELEASE_ANSWER,
        tuple(Row(source, ref) for source, ref in RELEASE_CITATIONS),
        f"Paraphrased from the archived run · {len(RELEASE_CITATIONS)} citation IDs",
    ),
}


@lru_cache(maxsize=None)
def font(size, face="regular"):
    filenames = {"regular": "DejaVuSans.ttf", "bold": "DejaVuSans-Bold.ttf", "mono": "DejaVuSansMono.ttf"}
    return ImageFont.truetype(str(Path(get_data_path()) / "fonts" / "ttf" / filenames[face]), size)


def text(draw, x, y, value, size, color=INK, face="regular", anchor="lt"):
    draw.text((x, y), value, font=font(size, face), fill=color, anchor=anchor)


def paragraph(draw, x, y, value, size, width, *, color=INK, face="regular"):
    line = ""
    for word in value.split():
        candidate = f"{line} {word}".lstrip()
        if line and draw.textlength(candidate, font=font(size, face)) > width:
            text(draw, x, y, line, size, color, face)
            y += round(1.3 * size)
            line = word
        else:
            line = candidate
    text(draw, x, y, line, size, color, face)


def pill(draw, right, center_y, value, tone="neutral"):
    background, foreground = TONES[tone]
    width = round(draw.textlength(value, font=font(19, "bold"))) + 28
    bounds = (right - width, center_y - 17, right, center_y + 17)
    draw.rounded_rectangle(bounds, 10, fill=background)
    text(draw, right - width / 2, center_y, value, 19, foreground, "bold", "mm")


def workspace():
    frame = Image.new("RGB", (WIDTH, HEIGHT), "#102633")
    draw = ImageDraw.Draw(frame)
    # A quiet backdrop keeps the window boundary legible on light and dark pages.
    for y in range(0, HEIGHT, 9):
        shade = round(13 * y / HEIGHT)
        draw.rectangle((0, y, WIDTH, y + 8), fill=(16 + shade, 38 + shade, 51 + shade))
    draw.rounded_rectangle((48, 44, 1392, 856), 23, fill=CANVAS, outline="#8EADB3", width=1)
    draw.rounded_rectangle((49, 45, 1391, 123), 22, fill=NAVY)
    draw.rectangle((49, 96, 1391, 123), fill=NAVY)
    draw.rounded_rectangle((81, 64, 121, 104), 10, fill="#BFE7DB")
    draw.line(((92, 84), (99, 91), (111, 77)), fill=NAVY, width=3, joint="curve")
    text(draw, 139, 72, "EV-ARAG", 28, WHITE, "bold")
    draw.line((300, 69, 300, 99), fill="#638084", width=1)
    text(draw, 324, 76, "Evidence replay", 22, "#DCEFEF")
    text(draw, 1356, 78, "Archived trace · 0 model calls", 21, "#DCEFEF", anchor="rt")

    text(draw, 82, 147, "Q01  /  HARDENED RUN", 18, TEAL, "mono")
    for index, line in enumerate(QUESTION):
        text(draw, 82, 190 + 46 * index, line, 35, face="bold")
    return frame


def draw_button(draw, index):
    idle = index in (0, len(STEPS) - 1)
    fill, color = (TEAL, WHITE) if idle else (SELECTED, TEAL)
    draw.rounded_rectangle((1158, 134, 1358, 176), 10, fill=fill)
    if idle:
        draw.polygon(((1179, 147), (1179, 163), (1193, 155)), fill=color)
    else:
        draw.ellipse((1180, 149, 1192, 161), fill=color)
    text(draw, 1274, 155, "Replay Q01" if idle else "Replaying", 21, color, "bold", "mm")


def draw_timeline(draw, active):
    draw.rounded_rectangle((82, 288, 542, 786), 15, fill=PAPER, outline=BORDER)
    text(draw, 110, 316, "Run timeline", 29, face="bold")
    draw.line((119, 382, 119, 739), fill="#C0D4D6", width=2)

    for index, step in enumerate(STEPS):
        y = 382 + 51 * index
        if index == active:
            draw.rounded_rectangle((97, y - 23, 526, y + 25), 10, fill=SELECTED)
            draw.rectangle((97, y - 12, 100, y + 13), fill=TEAL)
        fill = TEAL if index <= active else PAPER
        draw.ellipse((110, y - 9, 128, y + 9), fill=fill, outline=TEAL if index <= active else "#789093", width=2)
        if index < active:
            draw.line(((114, y), (118, y + 4), (124, y - 4)), fill=WHITE, width=2, joint="curve")
        elif index == active:
            draw.ellipse((116, y - 3, 122, y + 3), fill=WHITE)

        if index <= active:
            text(draw, 147, y - 17, step.title, 22, INK, "bold")
            color = TONES["partial"][1] if step.key == "pre-one" else MUTED
            text(draw, 147, y + 8, NODE_SUBTITLES[step.node], 17, color)
        else:
            text(draw, 147, y, step.title, 21, MUTED, anchor="lm")


def draw_details(draw, step):
    panel = PANELS[step.key]
    released = step.key == "release"
    draw.rounded_rectangle((563, 288, 1358, 786), 15, fill=WHITE, outline=BORDER)
    text(draw, 595, 321, "RUN DETAILS", 18, TEAL, "mono")
    text(draw, 595, 363, panel.title, 39, face="bold")
    if released:
        pill(draw, 1326, 382, "FULL", "verified")
    paragraph(draw, 595, 419, panel.summary, 25, 727, color=INK if released else MUTED)

    for index, row in enumerate(panel.rows):
        y = 507 + 66 * index
        draw.rounded_rectangle((595, y, 1326, y + 56), 12, fill=CANVAS, outline=BORDER)
        text(draw, 614, y + 28, row.label, 23, face="bold", anchor="lm")
        pill(draw, 1312, y + 28, row.value, row.tone)

    if panel.note:
        text(draw, 595, 749, panel.note, 20, TEAL)


def draw_cursor(draw, seconds):
    if seconds < 0.4 or seconds > 3.14:
        return
    progress = min((seconds - 0.4) / 2.2, 1)
    ease = progress * progress * (3 - 2 * progress)
    x, y = round(1340 - 119 * ease), round(265 - 104 * ease)
    if seconds >= 2.66:
        radius = round(9 + 15 * (seconds - 2.66) / 0.48)
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), outline="#91CEC2", width=2)
    outline = ((x, y), (x + 3, y + 27), (x + 9, y + 21),
               (x + 16, y + 30), (x + 20, y + 27), (x + 14, y + 18), (x + 24, y + 17))
    draw.polygon(outline, fill=WHITE, outline=INK, width=2)


class Walkthrough:
    def __init__(self):
        template = workspace()
        self.scenes = []
        for index, step in enumerate(STEPS):
            image = template.copy()
            draw = ImageDraw.Draw(image)
            draw_button(draw, index)
            draw_timeline(draw, index)
            draw_details(draw, step)
            self.scenes.append(image)

    def frame(self, seconds):
        index = min(bisect_right(END_TIMES, seconds), len(STEPS) - 1)
        if index and seconds - END_TIMES[index - 1] < 0.25:
            opacity = (seconds - END_TIMES[index - 1]) / 0.25
            image = Image.blend(self.scenes[index - 1], self.scenes[index], opacity)
        else:
            image = self.scenes[index].copy()
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((82, 817, 1358, 824), 3, fill=BORDER)
        played = 82 + round(1276 * seconds / SECONDS)
        draw.rounded_rectangle((82, 817, played, 824), 3, fill=TEAL)
        draw_cursor(draw, seconds)
        return image


def write_walkthrough(output=OUT):
    ffmpeg = which("ffmpeg")
    if ffmpeg is None:
        raise SystemExit("Install FFmpeg with libx264 to build the walkthrough.")

    output.mkdir(parents=True, exist_ok=True)
    movie, preview = output / f"{STEM}.mp4", output / f"{STEM}.gif"
    renderer = Walkthrough()
    with TemporaryDirectory(prefix="walkthrough-", dir=output) as scratch:
        temporary_movie, temporary_preview = (Path(scratch) / target.name for target in (movie, preview))
        flags = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
        encode = [
            *flags, "-f", "rawvideo", "-pix_fmt", "rgb24", "-s:v", f"{WIDTH}x{HEIGHT}",
            "-framerate", str(FPS), "-i", "pipe:0", "-an", "-c:v", "libx264", "-crf", "17",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(temporary_movie),
        ]
        with subprocess.Popen(encode, stdin=subprocess.PIPE) as process:
            with process.stdin as stream:
                for index in range(round(SECONDS * FPS)):
                    stream.write(renderer.frame(index / FPS).tobytes())
            if process.wait():
                raise subprocess.CalledProcessError(process.returncode, encode)

        palette = (
            "fps=10,scale=896:-2:flags=lanczos,split[frames][sample];"
            "[sample]palettegen=max_colors=192:stats_mode=diff[palette];"
            "[frames][palette]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle"
        )
        subprocess.run([*flags, "-i", str(temporary_movie), "-vf", palette, "-loop", "0", str(temporary_preview)],
                       check=True)
        temporary_movie.replace(movie)
        temporary_preview.replace(preview)
    return movie, preview


if __name__ == "__main__":
    for path in write_walkthrough():
        print(path)
