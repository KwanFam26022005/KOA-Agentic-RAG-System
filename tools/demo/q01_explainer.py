"""Follow archived Q01 through EV-ARAG as one continuous camera move.

See docs/demo-storyboard.md for the archived observations and reconstruction notes.

Render (Manim Community 0.19, FFmpeg on PATH):
    .venv-demo/Scripts/python -m manim -r 1920,1080 --fps 24 tools/demo/q01_explainer.py Q01Explainer
"""
import re
import sys
from pathlib import Path

import numpy as np
from manim import *

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scene import (CORRECTIVE_RANKED, EVIDENCE, INITIAL_BUNDLE, PINNED,  # noqa: E402
                   RELEASE_CITATIONS)

config.background_color = "#08111A"

PAPER, MUTED, DIM = "#F2EFDF", "#9DAEB9", "#3A4B57"
CARD, PANEL = "#122230", "#0E1A24"
CYAN, AMBER, GREEN, VIOLET = "#77D9EF", "#FFBB73", "#9DE6B1", "#B09CFF"
AMBER_SOFT = "#F3D2A8"
SRC = {"ACSQHC": "#5E9BD1", "NICE": "#A68BDB", "VA/DoD": "#4FB3A0", "EULAR": "#6E7F8C"}
SERIF, SANS, MONO = "Georgia", "Bahnschrift", "Consolas"

CW, CH = 2.7, 1.02
O1P, O2P = np.array([0, 1.35, 0]), np.array([0, -1.35, 0])
PRE_X = 4.75
TRAY = np.array([10, 0, 0])
LENS = np.array([14.7, 0, 0])
LIB_X = {"ACSQHC": 17.4, "NICE": 19.8, "VA/DoD": 22.2, "EULAR": 24.6}
DRAFT = np.array([10, -8.2, 0])
NEON = np.array([16.2, -8.2, 0])
GATE_X, GATE_Y = 20.2, (-5.9, -7.3, -8.7, -10.1)
ANSWER = np.array([26.4, -6.4, 0])
DEG = DEGREES


def slot(i):
    return np.array([8.6 + 2.8 * (i % 2), 2.0 - 1.33 * (i // 2), 0])


def lib(source, row):
    return np.array([LIB_X[source], 2.4 - 0.5 * row, 0])


def one_path(shapes):
    """Draw like-styled contours together when they always move as one."""
    paths = shapes.family_members_with_points()
    result = VMobject().match_style(paths[0])
    result.set_points(np.concatenate([path.points for path in paths]))
    return result


def T(text, size=20, color=PAPER, font=SANS, glyphs=False, **kw):
    label = Text(text, font=font, font_size=size, color=color, **kw)
    return label if glyphs else one_path(label)


def part(text_mob, phrase):
    """Glyphs of a phrase. Text drops whitespace from .text, so match without it."""
    key = re.sub(r"\s", "", phrase)
    i = text_mob.text.find(key)
    if i < 0:
        raise ValueError(f"{phrase!r} not in {text_mob.text!r}")
    return text_mob.chars[i:i + len(key)]


def chip(text, color, size=14, font=MONO, fill=0.0):
    label = T(text, size, color, font)
    box = RoundedRectangle(corner_radius=0.06, width=label.width + 0.22, height=label.height + 0.16,
                           stroke_color=color, stroke_width=1.4, fill_color=color, fill_opacity=fill)
    return VGroup(box, label.move_to(box))


class Fly(Animation):
    """Move along an arc that rises out of the table plane.

    The start is read when the animation begins, so flights can be chained.
    """

    def __init__(self, mob, end=None, height=2.0, width=None, fade=None, shift=None, **kwargs):
        self.end, self.shift_by, self.height = end, shift, height
        self.width_to, self.fade = width, fade
        super().__init__(mob, **kwargs)

    def begin(self):
        self.start = self.mobject.get_center().copy()
        self.w0 = self.mobject.width
        self.target = np.array(self.end if self.end is not None else self.start + self.shift_by, float)
        super().begin()

    def interpolate_mobject(self, alpha):
        a = self.rate_func(alpha)
        m = self.mobject
        if self.width_to:
            m.scale_to_fit_width(self.w0 + (self.width_to - self.w0) * a)
        m.move_to(self.start + (self.target - self.start) * a + OUT * self.height * np.sin(PI * a))
        if self.fade is not None:
            m.set_opacity(1 - (1 - self.fade) * a)


def fly(mob, end=None, height=2.0, width=None, fade=None, shift=None):
    return Fly(mob, end, height, width, fade, shift)


def beam(start, end, color, height=0.0, n=7, speed=0.55, width=2.0):
    """A faint guide line with particles streaming along it."""
    start, end = np.array(start, float), np.array(end, float)

    def f(u):
        return start + (end - start) * u + OUT * height * np.sin(PI * u)
    guide = ParametricFunction(f, t_range=[0, 1], stroke_color=color, stroke_width=width, stroke_opacity=0.4)
    dots = VGroup(*[Dot(radius=0.055, color=color) for _ in range(n)])
    clock = [0.0]

    def flow(m, dt):
        clock[0] += dt * speed
        for k, d in enumerate(m):
            u = (clock[0] + k / n) % 1
            d.move_to(f(u)).set_opacity(np.sin(PI * u))
    dots.add_updater(flow)
    flow(dots, 0)
    return VGroup(guide, dots)


class Card(VGroup):
    def __init__(self, key=None, source=None):
        super().__init__()
        quote, page = None, ""
        if key in EVIDENCE:
            source, page, quote = EVIDENCE[key]
        color = SRC[source]
        self.key = key
        self.box = RoundedRectangle(corner_radius=0.07, width=CW, height=CH, stroke_color=color,
                                    stroke_width=2, fill_color=CARD, fill_opacity=1)
        self.tag = T(f"{source} · {key}" if key else source, 14, color, MONO)
        self.tag.move_to(self.box.get_corner(UL) + RIGHT * (0.12 + self.tag.width / 2)
                         + DOWN * (0.1 + self.tag.height / 2))
        if quote:
            self.body = T(quote, 12, MUTED, SERIF, glyphs=key in (*PINNED, "6163"), line_spacing=0.8)
            if self.body.width > CW - 0.24:
                self.body.scale_to_fit_width(CW - 0.24)
            if self.body.height > 0.62:
                self.body.scale_to_fit_height(0.62)
        else:
            self.body = VGroup(*[Line(ORIGIN, RIGHT * w, stroke_width=5, color="#22323F") for w in (2.2, 1.9, 1.3)])
            self.body.arrange(DOWN, aligned_edge=LEFT, buff=0.14)
        self.body.next_to(self.tag, DOWN, buff=0.08, aligned_edge=LEFT)
        self.add(self.box, self.tag, self.body)
        if page:
            self.page = T(page, 10, MUTED)
            self.page.move_to(self.box.get_corner(UR) + LEFT * (0.12 + self.page.width / 2)
                              + DOWN * (0.1 + self.page.height / 2))
            self.add(self.page)

    def phrase(self, text):
        return part(self.body, text)


def obligation(oid, color, duty, condition):
    box = RoundedRectangle(corner_radius=0.12, width=4.6, height=2.1, stroke_color=color, stroke_width=2.6,
                           fill_color=PANEL, fill_opacity=1)
    head = VGroup(T(oid, 30, color), T("OBLIGATION", 12, MUTED, MONO)).arrange(RIGHT, buff=0.18, aligned_edge=DOWN)
    head.move_to(box.get_corner(UL) + RIGHT * (0.22 + head.width / 2) + DOWN * (0.2 + head.height / 2))
    text = T(duty, 24, PAPER, SERIF).next_to(head, DOWN, buff=0.16, aligned_edge=LEFT)
    cond = chip(condition, color, 15, SANS).next_to(text, DOWN, buff=0.14, aligned_edge=LEFT)
    foot = T("duty · applicability · conditions · corrective_query", 10, DIM, MONO)
    foot.move_to(box.get_corner(DL) + RIGHT * (0.22 + foot.width / 2) + UP * (0.14 + foot.height / 2))
    card = VGroup(box, head, text, cond, foot)
    card.box, card.text, card.cond = box, text, cond
    return card


def back_face(color):
    box = RoundedRectangle(corner_radius=0.12, width=4.6, height=2.1, stroke_color=color, stroke_width=2.6,
                           fill_color="#16202A", fill_opacity=1)
    lines = VGroup(T("O2 · reverse side", 13, MUTED, MONO), T("corrective_query", 26, color, MONO),
                   T("a targeted search for O2 alone,", 16, PAPER, SERIF),
                   T("written by the planner, held for later", 16, PAPER, SERIF))
    lines.arrange(DOWN, aligned_edge=LEFT, buff=0.12).move_to(box)
    return VGroup(box, lines)


def badge(text, color):
    return chip(text, color, 15, SANS, fill=0.18)


class Q01Explainer(ThreeDScene):
    def construct(self):
        self.set_camera_orientation(phi=0, theta=-90 * DEG, zoom=0.95, frame_center=ORIGIN)
        self.hud()
        self.query()
        self.plan()
        self.retrieve()
        self.pre()
        self.corrective()
        self.pre_again()
        self.draft()
        self.post()
        self.release()
        self.architecture()

    # ------------------------------------------------------------------ HUD
    def hud(self):
        bar = Rectangle(width=14.3, height=1.15, stroke_width=0, fill_color="#060D14", fill_opacity=0.92)
        bar.move_to(DOWN * 3.43)
        rule = Line(LEFT * 7.15, RIGHT * 7.15, stroke_width=1, color="#22313C").move_to(DOWN * 2.86)
        brand = T("EV-ARAG  ·  Q01", 17, PAPER).to_corner(UL, buff=0.35)
        note = T("ARCHIVED RUN · PARAPHRASED", 13, MUTED).to_corner(UR, buff=0.38)
        names = ("PLAN", "RETRIEVE", "PRE", "CORRECT", "DRAFT", "DECOMP", "POST", "NEON", "RELEASE")
        self.map = VGroup()
        for i, name in enumerate(names):
            dot = Dot(radius=0.07, color=DIM)
            label = T(name, 9, DIM, MONO).next_to(dot, DOWN, buff=0.07)
            self.map.add(VGroup(dot, label).move_to(RIGHT * (0.53 * i)))
        self.map.move_to(RIGHT * 4.7 + DOWN * 3.42)
        rail = Line(self.map[0][0].get_center(), self.map[-1][0].get_center(), stroke_width=1, color=DIM)
        self.caption_title, self.caption_detail = VMobject(), VMobject()
        # The HUD must stay above world objects added later.
        for z, mob in enumerate((bar, rule, brand, note, rail, self.map)):
            mob.set_z_index(100 + z)
        self.add_fixed_in_frame_mobjects(bar, rule, brand, note, rail, self.map,
                                         self.caption_title, self.caption_detail)
        self.hud_items = (bar, rule, brand, note, rail, self.map)
        self.current = None

    def caption(self, title, detail, node=None):
        new_title = T(title, 26, PAPER, SERIF).move_to(LEFT * 6.75 + DOWN * 3.17, aligned_edge=LEFT)
        new_detail = T(detail, 20, PAPER).move_to(LEFT * 6.75 + DOWN * 3.62, aligned_edge=LEFT)
        if new_detail.width > 9.3:
            new_detail.scale_to_fit_width(9.3).move_to(LEFT * 6.75 + DOWN * 3.62, aligned_edge=LEFT)
        new_title.set_z_index(110)
        new_detail.set_z_index(110)
        self.add_fixed_in_frame_mobjects(new_title, new_detail)
        self.remove(self.caption_title, self.caption_detail)
        anims = [FadeIn(new_title), FadeIn(new_detail)]
        self.caption_title, self.caption_detail = new_title, new_detail
        if node is not None and node != self.current:
            if self.current is not None:
                anims.append(self.map[self.current].animate.set_color(MUTED))
            anims.append(self.map[node].animate.set_color(GREEN))
            self.current = node
        return anims

    def go(self, *anims, run_time=1.0, **camera):
        anims = [a for group in anims for a in (group if isinstance(group, list) else [group])]
        if not anims and not camera:
            self.wait(run_time)
            return
        self.move_camera(added_anims=anims, run_time=0.9 * run_time, **camera)

    # ---------------------------------------------------------------- 0 · Q
    def query(self):
        q = T("Which imaging tests are inappropriate for diagnosing knee OA,\n"
              "and which is first-line when imaging is warranted?", 34, PAPER, SERIF, glyphs=True, line_spacing=1.1)
        q.scale_to_fit_width(min(q.width, 9.6))
        self.q = q
        self.go(self.caption("Query", "One question about imaging for knee osteoarthritis."),
                AddTextLetterByLetter(q, time_per_char=0.03), run_time=3.2, zoom=1.08)
        self.go(part(q, "Which imaging tests are inappropriate").animate.set_color(CYAN),
                part(q, "for diagnosing knee OA").animate.set_color(CYAN).set_opacity(0.75),
                run_time=1.1, zoom=1.14)
        self.go(part(q, "which is first-line").animate.set_color(AMBER),
                part(q, "when imaging is warranted").animate.set_color(AMBER).set_opacity(0.75),
                run_time=1.1, zoom=1.2)
        conj = part(q, "and")
        self.go(Wiggle(conj, scale_value=1.25, rotation_angle=0.04 * TAU), run_time=1.4, zoom=1.24)

    # ------------------------------------------------------------- 1 · PLAN
    def plan(self):
        q = self.q
        conj = part(q, "and")
        cut = Line(conj.get_top() + UP * 0.35, conj.get_bottom() + DOWN * 0.35, stroke_width=4, color=PAPER)
        self.go(self.caption("Hydrogen · Planner", "The planner turns each request into an obligation the answer must satisfy.", 0),
                Create(cut), run_time=0.8, zoom=1.2)
        self.o1 = obligation("O1", CYAN, "Imaging tests inappropriate\nfor diagnosis", "for diagnosing knee OA")
        self.o2 = obligation("O2", AMBER, "First-line imaging test", "when imaging is warranted")
        self.o1.move_to(O1P)
        self.o2.move_to(O2P)
        used = [part(q, "Which imaging tests are inappropriate"), part(q, "for diagnosing knee OA"),
                part(q, "which is first-line"), part(q, "when imaging is warranted")]
        ids = {id(c) for g in used for c in g}
        rest = VGroup(*[c for c in q.chars if id(c) not in ids])
        self.remove(q)
        self.add(rest, *used)
        self.go(FadeOut(cut), FadeOut(rest, scale=0.6),
                used[0].animate.shift(UP * 0.5 + LEFT * 0.4), used[1].animate.shift(UP * 0.5 + RIGHT * 0.4),
                used[2].animate.shift(DOWN * 0.5 + LEFT * 0.4), used[3].animate.shift(DOWN * 0.5 + RIGHT * 0.4),
                run_time=1.2, zoom=1.05, phi=20 * DEG)
        anims = []
        for card, core, cond in ((self.o1, used[0], used[1]), (self.o2, used[2], used[3])):
            anims += [FadeIn(card.box), FadeIn(card[1]), FadeIn(card[4]), FadeIn(card.cond[0]),
                      ReplacementTransform(core, card.text), ReplacementTransform(cond, card.cond[1])]
        self.go(*anims, run_time=1.8, zoom=1.15, phi=34 * DEG, theta=-100 * DEG)
        for card in (self.o1, self.o2):
            self.remove(card.box, card[1], card[4], card.cond[0], card.text, card.cond[1])
            self.add(card)
        # The corrective query is written now and only used if PRE finds a gap.
        back = back_face(AMBER).move_to(O2P).rotate(-PI / 2, axis=RIGHT)
        self.go(Rotate(self.o2, PI / 2, axis=RIGHT), run_time=0.45, zoom=1.35,
                frame_center=O2P + RIGHT * 0.5, phi=46 * DEG)
        self.remove(self.o2)
        self.add(back)
        self.go(Rotate(back, PI / 2, axis=RIGHT), run_time=0.45, zoom=1.45)
        self.go(run_time=1.6, zoom=1.5, theta=-94 * DEG)
        self.go(Rotate(back, PI / 2, axis=RIGHT), run_time=0.4)
        self.remove(back)
        self.add(self.o2)
        self.go(Rotate(self.o2, -PI / 2, axis=RIGHT), run_time=0.45, zoom=1.2, frame_center=ORIGIN)
        self.back = back_face(AMBER).move_to(O2P)

    # --------------------------------------------------------- 2 · RETRIEVE
    def retrieve(self):
        self.library = VGroup()
        for source, x in LIB_X.items():
            col = SRC[source]
            head = T(source, 22, col).move_to(np.array([x, 3.15, 0]))
            rows = VGroup(*[RoundedRectangle(corner_radius=0.04, width=2.0, height=0.34, stroke_color=col,
                                             stroke_width=1, stroke_opacity=0.5, fill_color=CARD, fill_opacity=0.6)
                            .move_to(lib(source, r)) for r in range(10)])
            fade = 0.35 if source == "EULAR" else 1
            self.library.add(VGroup(head, rows).set_opacity(fade) if fade < 1 else VGroup(head, rows))
        more = T("+ other guidelines", 16, DIM).move_to(np.array([24.6, -2.85, 0]))
        corpus = T("GUIDELINE CORPUS", 14, MUTED, MONO).move_to(np.array([21.0, 3.75, 0]))
        tray = RoundedRectangle(corner_radius=0.15, width=6.0, height=6.6, stroke_color=DIM, stroke_width=1.5,
                                fill_color="#0B1620", fill_opacity=0.8).move_to(TRAY)
        seats = VGroup(*[RoundedRectangle(corner_radius=0.07, width=CW, height=CH, stroke_color=DIM, stroke_width=1)
                         .set_stroke(opacity=0.7).move_to(slot(i)) for i in range(8)])
        seats = VGroup(*[one_path(DashedVMobject(s, num_dashes=32)) for s in seats])
        self.tray_label = T("EVIDENCE BUNDLE · 8 SEATS", 14, MUTED, MONO).move_to(TRAY + UP * 3.65)
        lens = VGroup(DashedVMobject(Circle(radius=0.95, color=PAPER, stroke_width=2), num_dashes=24),
                      Circle(radius=0.6, color=MUTED, stroke_width=1),
                      T("MiniLM", 18, PAPER)).move_to(LENS)
        lens[2].move_to(LENS)
        lens_label = T("rank locally", 13, MUTED, MONO).next_to(lens, DOWN, buff=0.15)
        self.lens = VGroup(lens, lens_label)
        self.go(self.caption("MiniLM · Retrieve", "One rewritten query ranks the guideline corpus. The top units fill the bundle.", 1),
                FadeIn(tray), FadeIn(seats), FadeIn(self.tray_label), FadeIn(self.lens),
                FadeIn(self.library, lag_ratio=0.1), FadeIn(more), FadeIn(corpus),
                run_time=2.2, phi=58 * DEG, theta=-78 * DEG, zoom=0.52, frame_center=np.array([11.5, 0.3, 0]))
        query = chip("rewritten query", PAPER, 14).move_to(np.array([3.6, 0, 0.0]))
        feeds = VGroup(beam(self.o1.box.get_right(), query.get_left(), CYAN, n=4),
                       beam(self.o2.box.get_right(), query.get_left(), AMBER, n=4))
        out = beam(query.get_right(), LENS + LEFT * 0.95, PAPER, height=1.6, n=10, speed=0.45)
        spread = VGroup(*[beam(LENS + RIGHT * 0.95, np.array([x - 1.05, 0.2, 0]), PAPER, n=4, speed=0.7)
                          for x in list(LIB_X.values())[:3]])
        self.go(FadeIn(query), Create(feeds[0][0]), Create(feeds[1][0]), run_time=0.8)
        self.add(feeds[0][1], feeds[1][1])
        self.go(Create(out[0]), run_time=1.0, frame_center=np.array([12.5, 0.3, 0]), theta=-74 * DEG)
        self.add(out[1])
        self.go(Rotate(lens[0], PI, about_point=LENS), *[Create(s[0]) for s in spread], run_time=1.2)
        self.add(*[s[1] for s in spread])

        rows = {"ACSQHC": iter((1, 3, 5, 7)), "NICE": iter((2, 4, 6)), "VA/DoD": iter((3,))}
        self.cards = []
        flights = []
        for i, (source, key) in enumerate(INITIAL_BUNDLE):
            card = Card(key, source).set_z_index(4)
            target_w = card.width
            card.scale_to_fit_width(0.5).move_to(lib(source, next(rows[source])))
            self.cards.append(card)
            self.add(card)
            flights.append(fly(card, slot(i), height=2.4, width=target_w))
        self.go(LaggedStart(*flights, lag_ratio=0.16), Rotate(lens[0], PI, about_point=LENS),
                run_time=3.4, frame_center=np.array([11.0, 0.2, 0]), theta=-86 * DEG, zoom=0.56)
        self.remove(*[s[1] for s in spread], out[1], feeds[0][1], feeds[1][1])
        counts = T("ACSQHC 4  ·  NICE 3  ·  VA/DoD 1", 14, PAPER, MONO).move_to(TRAY + DOWN * 3.65)
        a, b = self.cards[0], self.cards[1]
        thread = ArcBetweenPoints(a.box.get_top() + RIGHT * 0.3, b.box.get_top() + LEFT * 0.3, angle=-PI / 3,
                                  stroke_color=PAPER, stroke_width=1.5)
        thread = DashedVMobject(thread, num_dashes=18)
        thread_label = T("parent context", 12, MUTED, MONO).next_to(thread, UP, buff=0.05)
        self.go(FadeOut(spread[0][0], spread[1][0], spread[2][0], out[0], feeds[0][0], feeds[1][0], query),
                FadeIn(counts), Create(thread), FadeIn(thread_label),
                run_time=1.4, frame_center=slot(0) + RIGHT * 0.8 + UP * 0.2, zoom=1.75, phi=30 * DEG, theta=-90 * DEG)
        self.go(a.phrase("not appropriate investigations").animate.set_color(CYAN),
                run_time=1.6, zoom=1.9, frame_center=slot(0) + RIGHT * 0.5)
        self.counts, self.thread = counts, VGroup(thread, thread_label)

    # -------------------------------------------------------------- 3 · PRE
    def panel(self, oid, color, verdict, y, quick=False):
        rows = VGroup()
        head = T(f"DECISION-1 asks about {oid}", 15, color, MONO)
        specs = [("support", ["full", "partial", "missing", "refuted", "conflict", "uncertain"]),
                 ("primary", None), ("additional", None), ("premise", None),
                 ("condition", ["clear", "essential", "exception", "scope_ambiguous"])]
        if quick:
            specs = specs[:1]
        for name, options in specs:
            label = T(name, 12, MUTED, MONO)
            if options:
                chips = VGroup(*[chip(o, MUTED, 11) for o in options]).arrange(RIGHT, buff=0.07)
            else:
                ids = VGroup(*[Square(0.17, stroke_color=MUTED, stroke_width=1) for _ in range(8)]).arrange(RIGHT, buff=0.06)
                chips = VGroup(chip("none", MUTED, 11), ids).arrange(RIGHT, buff=0.1)
            if chips.width > 3.55:
                chips.scale_to_fit_width(3.55)
            row = VGroup(label, chips).arrange(DOWN, aligned_edge=LEFT, buff=0.06)
            row.options = chips
            rows.add(row)
        rows.arrange(DOWN, aligned_edge=LEFT, buff=0.12)
        body = VGroup(head, rows).arrange(DOWN, aligned_edge=LEFT, buff=0.16)
        frame = RoundedRectangle(corner_radius=0.1, width=3.95, height=body.height + 0.3, stroke_color=color,
                                 stroke_width=1.4, fill_color=PANEL, fill_opacity=0.96)
        frame.move_to(np.array([PRE_X, y, 0]))
        body.move_to(frame)
        panel = VGroup(frame, body)
        panel.rows = rows
        chips = rows[0].options
        pick = ["full", "partial", "missing", "refuted", "conflict", "uncertain"].index(verdict)
        cursor = SurroundingRectangle(chips[0], buff=0.03, color=PAPER, stroke_width=2)
        scan = [chips[k] for k in (0, 1, 2, 3, 4, 5, 2, 1, 0)[:9]] + [chips[pick]]
        scan = scan if not quick else [chips[k] for k in (1, 3, 0)]
        steps = [Transform(cursor, SurroundingRectangle(c, buff=0.03, color=PAPER, stroke_width=2)) for c in scan]
        hue = GREEN if verdict == "full" else AMBER
        marks = [Dot(radius=0.045, color=MUTED).next_to(r[0], RIGHT, buff=0.12) for r in rows[1:]]
        return panel, cursor, steps, chips[pick], hue, marks

    def interrogate(self, card, oid, color, verdict, quick=False):
        panel, cursor, steps, chosen, hue, marks = self.panel(oid, color, verdict, card.get_center()[1], quick)
        self.go(FadeIn(panel, shift=LEFT * 0.3), FadeIn(cursor), run_time=0.7)
        self.go(Succession(*steps), run_time=1.6 if not quick else 0.9)
        self.go(chosen[0].animate.set_fill(hue, 0.85).set_stroke(hue), chosen[1].animate.set_color("#08111A"),
                FadeOut(cursor), *[FadeIn(m, scale=2) for m in marks], run_time=0.6)
        mark = badge(verdict.upper(), hue).move_to(card.box.get_corner(UR) + LEFT * 0.75 + DOWN * 0.32)
        self.go(FadeOut(panel, target_position=mark.get_center(), scale=0.1), FadeOut(*marks),
                FadeIn(mark, scale=1.6), run_time=0.7)
        return mark

    def pre(self):
        self.go(self.caption("Decision-1 · PRE", "Five checks per obligation. Is there enough evidence to write an answer?", 2),
                run_time=1.4, frame_center=np.array([4.0, 0.0, 0]), zoom=0.95, phi=24 * DEG, theta=-92 * DEG)
        self.badge1 = self.interrogate(self.o1, "O1", CYAN, "full")
        self.badge2 = self.interrogate(self.o2, "O2", AMBER, "partial")
        gap_box = DashedVMobject(Rectangle(width=0.85, height=1.55, color=AMBER, stroke_width=2.5), num_dashes=22)
        gap_box.move_to(self.o2.box.get_right() + LEFT * 0.62 + DOWN * 0.12)
        gap_label = T("gap", 13, AMBER, MONO).move_to(gap_box)
        self.gap = VGroup(gap_box, gap_label)
        self.gap.add_updater(lambda m, dt: m.set_opacity(0.55 + 0.45 * np.sin(4 * self.renderer.time)))
        self.go(FadeIn(self.gap), run_time=0.8)
        self.pins = {}
        anims = []
        for key in PINNED:
            card = next(c for c in self.cards if c.key == key)
            base = card.box.get_corner(UR) + LEFT * 0.22 + DOWN * 0.22
            pin = VGroup(Line(base, base + OUT * 0.45, stroke_width=3, color="#C9D3DA"),
                         Dot(base + OUT * 0.45, radius=0.09, color=GREEN)).set_z_index(6)
            self.pins[key] = pin
            anims.append(GrowFromPoint(pin, base))
        pinned = T("3 retained IDs · inferred from packing order", 14, GREEN, MONO).move_to(TRAY + UP * 4.2)
        self.go(self.caption("Decision-1 · PRE", "O1 has enough evidence. O2 still has a gap. Three earlier units survive repacking."),
                LaggedStart(*anims, lag_ratio=0.3), FadeIn(pinned),
                run_time=2.0, frame_center=np.array([7.0, 0.4, 0]), zoom=0.72, phi=48 * DEG, theta=-82 * DEG)
        self.pinned_label = pinned

    # ------------------------------------------------------- 4 · CORRECTIVE
    def corrective(self):
        o2, back = self.o2, self.back
        self.go(self.caption("Corrective retrieval", "Only the obligation with a gap searches again, using its own query.", 3),
                run_time=1.0, frame_center=np.array([4.5, -1.0, 0]), zoom=0.95, phi=50 * DEG, theta=-84 * DEG)
        self.gap.clear_updaters()
        flip_out = VGroup(o2, self.badge2, self.gap)
        self.remove(o2, self.badge2, self.gap)
        self.add(flip_out)
        back.rotate(-PI / 2, axis=RIGHT, about_point=O2P)
        self.go(Rotate(flip_out, PI / 2, axis=RIGHT, about_point=O2P), run_time=0.45)
        self.remove(flip_out)
        self.add(back)
        self.go(Rotate(back, PI / 2, axis=RIGHT, about_point=O2P), run_time=0.45)
        veils = VGroup(*[RoundedRectangle(corner_radius=0.07, width=CW, height=CH, stroke_width=0,
                                          fill_color="#08111A", fill_opacity=0.6).move_to(c).set_z_index(5)
                         for c in self.cards])
        exclude = T("exclude: IDs already in the bundle", 13, MUTED, MONO).move_to(TRAY + DOWN * 4.2)
        search = beam(back[0].get_right(), LENS + LEFT * 0.95, AMBER, height=3.2, n=12, speed=0.5)
        onward = VGroup(*[beam(LENS + RIGHT * 0.95, np.array([x - 1.05, -0.2, 0]), AMBER, n=4, speed=0.7)
                          for x in list(LIB_X.values())[:3]])
        self.go(Create(search[0]), FadeIn(veils), FadeIn(exclude), run_time=1.3,
                frame_center=np.array([10.5, -0.8, 0]), zoom=0.55, phi=60 * DEG, theta=-76 * DEG)
        self.add(search[1])
        self.go(*[Create(s[0]) for s in onward], Rotate(self.lens[0][0], PI, about_point=LENS), run_time=0.9)
        self.add(*[s[1] for s in onward])

        rows = {"c4f5": 0, "365e": 8, "070a": 1, "6163": 5, "6901": 8, "6f8f": 9, "ed84": 6, "b21b": 9}
        queue = []
        flights = []
        for rank, key in enumerate(CORRECTIVE_RANKED):
            card = Card(key).set_z_index(7)
            card.scale_to_fit_width(0.5).move_to(lib(EVIDENCE[key][0], rows[key]))
            number = T(str(rank + 1), 20, AMBER).set_z_index(8)
            card.number = number
            queue.append(card)
            self.add(card)
            spot = np.array([7.2 + 1.45 * rank, -5.0, 0])
            flights.append(fly(card, spot, height=2.8, width=1.3))
        self.go(LaggedStart(*flights, lag_ratio=0.12), run_time=2.6,
                frame_center=np.array([11.5, -2.2, 0]), zoom=0.6, theta=-86 * DEG)
        for card in queue:
            card.number.next_to(card, DOWN, buff=0.08)
        self.go(*[FadeIn(c.number, shift=UP * 0.1) for c in queue], FadeOut(exclude),
                *[FadeOut(s) for s in onward], FadeOut(search), run_time=0.6)

        keep = [c for c in self.cards if c.key in PINNED]
        evicted = [c for c in self.cards if c.key not in PINNED]
        self.go(*[Indicate(self.pins[k][1], color=GREEN, scale_factor=1.8) for k in PINNED],
                FadeOut(veils), run_time=0.9)
        self.go(*[fly(c, shift=UP * 6.5 + RIGHT * 0.5, height=1.5, fade=0.12) for c in evicted], FadeOut(self.counts),
                run_time=1.4, frame_center=np.array([10.5, -1.2, 0]), zoom=0.62)
        open_slots = [i for i, (s, k) in enumerate(INITIAL_BUNDLE) if k not in PINNED]
        admitted = queue[:len(open_slots)]
        overflow = queue[len(open_slots):]
        moves = [AnimationGroup(fly(card, slot(i), height=1.8, width=CW), FadeOut(card.number))
                 for card, i in zip(admitted, open_slots)]
        self.go(LaggedStart(*moves, lag_ratio=0.25), run_time=2.4)
        drops = [Succession(fly(card, shift=UP * 1.3 + RIGHT * 0.3, height=0.6),
                            AnimationGroup(fly(card, shift=IN * 2.5, height=0, fade=0), FadeOut(card.number)))
                 for card in overflow]
        overflow_label = T("no seat left · 8-unit limit", 14, AMBER, MONO).move_to(np.array([15.9, -3.6, 0]))
        self.go(LaggedStart(*drops, lag_ratio=0.2), FadeIn(overflow_label), run_time=1.8)
        self.remove(*evicted)
        self.cards = keep + admitted
        self.cards.sort(key=lambda c: -c.get_center()[1] * 10 + c.get_center()[0])
        tally = T("3 pinned kept  ·  5 admitted  ·  3 overflow", 14, PAPER, MONO).move_to(TRAY + DOWN * 3.65)
        new = next(c for c in admitted if c.key == "6163")
        self.go(self.caption("Corrective retrieval", "Three retained units leave room for five of the eight new candidates."),
                FadeOut(overflow_label), FadeIn(tally), run_time=1.2,
                frame_center=new.get_center() + RIGHT * 0.3, zoom=1.8, phi=28 * DEG, theta=-90 * DEG)
        self.go(new.phrase("Diagnose osteoarthritis clinically without").animate.set_color(AMBER_SOFT),
                new.phrase("imaging").animate.set_color(AMBER_SOFT), run_time=1.4, zoom=1.9)
        self.tally = tally
        # Return O2 to its front face for the second PRE round.
        self.go(Rotate(back, PI / 2, axis=RIGHT, about_point=O2P), run_time=0.4,
                frame_center=np.array([3.5, -0.6, 0]), zoom=0.95, phi=26 * DEG)
        self.remove(back)
        self.add(flip_out)
        self.go(Rotate(flip_out, -PI / 2, axis=RIGHT, about_point=O2P), run_time=0.45)

    # ------------------------------------------------------------ 5 · PRE 2
    def pre_again(self):
        self.go(self.caption("Decision-1 · PRE, again", "The bundle changed, so PRE runs again on the new evidence.", 2),
                run_time=0.6)
        panel, cursor, steps, chosen, hue, _ = self.panel("O2", AMBER, "full", O2P[1], quick=True)
        self.go(FadeIn(panel, shift=LEFT * 0.3), FadeIn(cursor), run_time=0.5)
        self.go(Succession(*steps), run_time=0.8)
        self.go(chosen[0].animate.set_fill(GREEN, 0.85).set_stroke(GREEN), chosen[1].animate.set_color("#08111A"),
                FadeOut(cursor), run_time=0.4)
        full = badge("FULL", GREEN).move_to(self.badge2)
        self.go(FadeOut(panel, target_position=full.get_center(), scale=0.1), FadeOut(self.gap, scale=0.2),
                ReplacementTransform(self.badge2, full), self.o1.box.animate.set_stroke(GREEN),
                self.o2.box.animate.set_stroke(GREEN), run_time=0.9)
        self.badge2 = full
        screen = VGroup(*[Line(np.array([7.3 + 0.3 * k, -4.35, 0]), np.array([7.3 + 0.3 * k, -4.95, 0]),
                               stroke_width=1, color=GREEN) for k in range(19)],
                        Line(np.array([7.3, -4.35, 0]), np.array([12.7, -4.35, 0]), stroke_width=1, color=GREEN),
                        Line(np.array([7.3, -4.95, 0]), np.array([12.7, -4.95, 0]), stroke_width=1, color=GREEN))
        screen.set_opacity(0.7)
        screen_label = T("citable: only IDs that PRE selected", 13, GREEN, MONO).next_to(screen, RIGHT, buff=0.3)
        self.cites = {}
        for key in PINNED:
            card = next(c for c in self.cards if c.key == key)
            self.cites[key] = chip(f"[{key}]", PAPER, 15).move_to(card).set_z_index(9)
        self.go(self.caption("Decision-1 · PRE, again", "Both obligations are now fully supported. The permitted citations come from PRE."),
                FadeIn(screen), FadeIn(screen_label), FadeOut(self.tally), FadeOut(self.pinned_label),
                run_time=1.2, frame_center=np.array([9.5, -2.0, 0]), zoom=0.7, phi=50 * DEG, theta=-84 * DEG)
        self.go(LaggedStart(*[fly(c, np.array([8.8 + 1.2 * i, -4.65, 0]), height=1.0)
                              for i, c in enumerate(self.cites.values())], lag_ratio=0.2), run_time=1.4)
        self.screen = VGroup(screen, screen_label)

    # ------------------------------------------------------- 6 · DRAFT
    def draft(self):
        para = T("MRI, CT and ultrasound are inappropriate for diagnosis.\nX-ray is first-line when indicated.",
                 30, PAPER, SERIF, glyphs=True, line_spacing=1.15)
        para.scale_to_fit_width(10.5).move_to(DRAFT + LEFT * 5.45, aligned_edge=LEFT).set_z_index(2)
        part(para, "MRI, CT and ultrasound are inappropriate for diagnosis.").set_color(CYAN)
        part(para, "X-ray is first-line when indicated.").set_color(AMBER)
        cites = VGroup(*[chip(f"[{k}]", PAPER, 15) for k in PINNED]).arrange(RIGHT, buff=0.1)
        cites.next_to(para, DOWN, buff=0.10, aligned_edge=RIGHT).set_z_index(3)
        sheet = RoundedRectangle(corner_radius=0.12, width=12.4, height=2.6, stroke_color=DIM, stroke_width=1.2,
                                 fill_color=PANEL, fill_opacity=0.95).move_to(DRAFT + RIGHT * 0.3)
        tag = T("HYDROGEN · DRAFT", 13, MUTED, MONO).move_to(sheet.get_corner(UL) + RIGHT * 1.15 + DOWN * 0.25)
        self.go(self.caption("Hydrogen · Draft", "Hydrogen writes from the final bundle and may cite only permitted IDs.", 4),
                FadeIn(sheet), FadeIn(tag), run_time=1.4,
                frame_center=DRAFT + UP * 0.9, zoom=0.95, phi=30 * DEG, theta=-90 * DEG)
        self.go(AddTextLetterByLetter(para, time_per_char=0.035), run_time=2.6, zoom=1.02)
        self.go(*[ReplacementTransform(self.cites[k], c) for k, c in zip(PINNED, cites)], run_time=1.1)
        check = VGroup(T("✓", 15, GREEN, "Segoe UI Symbol"), T("every inline ID is permitted", 13, GREEN, MONO))
        check.arrange(RIGHT, buff=0.12).next_to(sheet, DOWN, buff=0.15, aligned_edge=RIGHT)
        self.go(FadeIn(check, shift=UP * 0.1), run_time=0.6)

        # Decompose: the paragraph is annotated, never rewritten.
        self.go(self.caption("Hydrogen · Decompose", "The paragraph becomes one verification unit, U1. Its text is kept verbatim.", 5),
                FadeOut(check), run_time=1.0, phi=64 * DEG, theta=-58 * DEG, zoom=0.82,
                frame_center=DRAFT + UP * 0.8 + OUT * 1.2)
        layers = VGroup()
        specs = [("obligation_ids", VGroup(chip("O1", CYAN, 15), chip("O2", AMBER, 15)).arrange(RIGHT, buff=0.15)),
                 ("citation_ids", VGroup(*[chip(k, PAPER, 15) for k in PINNED]).arrange(RIGHT, buff=0.15)),
                 ("proposition · qualifiers", VGroup(*[Line(ORIGIN, RIGHT * w, stroke_width=6, color="#2A3A47")
                                                      for w in (3.2, 2.2)]).arrange(RIGHT, buff=0.2)),
                 ("support_sets  ≤ 3", VGroup(*[RoundedRectangle(corner_radius=0.05, width=1.1, height=0.35,
                                                                 stroke_color=MUTED, stroke_width=1) for _ in range(2)])
                  .arrange(RIGHT, buff=0.15))]
        for depth, (name, content) in enumerate(specs, start=1):
            plate = RoundedRectangle(corner_radius=0.1, width=9.6, height=1.15, stroke_color=MUTED, stroke_width=1,
                                     fill_color="#13212C", fill_opacity=0.75)
            label = T(name, 15, PAPER, MONO).move_to(plate.get_left() + RIGHT * (0.3 + 1.3), aligned_edge=LEFT)
            label.align_to(plate.get_left() + RIGHT * 0.3, LEFT)
            content.next_to(label, RIGHT, buff=0.5)
            layer = VGroup(plate, label, content).move_to(DRAFT + OUT * 0.02)
            layers.add(layer)
        not_in = T("not in replay", 11, MUTED, MONO).next_to(layers[2][2], RIGHT, buff=0.25)
        layers[2].add(not_in)
        self.add(layers)
        self.go(*[layer.animate.shift(OUT * 1.0 * (k + 1)) for k, layer in enumerate(layers)],
                run_time=2.0, theta=-50 * DEG)
        self.go(run_time=1.8, theta=-64 * DEG, zoom=0.86)
        unit = VGroup(para, cites)
        frame = SurroundingRectangle(unit, buff=0.22, color=GREEN, stroke_width=2.5, corner_radius=0.1)
        stamp = T("U1", 30, GREEN).next_to(frame, LEFT, buff=0.25)
        self.go(*[layer.animate.move_to(DRAFT).set_opacity(0) for layer in layers], Create(frame), FadeIn(stamp, scale=1.5),
                FadeOut(tag), run_time=1.4, phi=32 * DEG, theta=-90 * DEG, zoom=0.95, frame_center=DRAFT + UP * 0.6)
        self.remove(layers)
        self.unit = VGroup(sheet, unit, frame, stamp)
        self.para, self.cite_chips = para, cites

    # ------------------------------------------------------------ 7 · POST
    def post(self):
        unit = self.unit
        self.go(self.caption("Decision-1 · POST", "Eight checks on U1, including evidence it does not cite.", 6),
                unit.animate.scale(0.5).move_to(DRAFT), FadeOut(self.screen), run_time=1.3,
                frame_center=DRAFT + UP * 1.6, zoom=0.72, phi=46 * DEG, theta=-88 * DEG)
        checks = ("support", "covers", "dependencies", "counter", "citations", "qualifiers", "scope", "structure")
        gauges = VGroup()
        for k, name in enumerate(checks):
            angle = PI / 2 - k * TAU / 8
            center = DRAFT + np.array([4.6 * np.cos(angle), 2.6 * np.sin(angle), 0])
            ring = Circle(radius=0.42, color=MUTED, stroke_width=2).move_to(center)
            label = T(name, 13, MUTED, MONO).next_to(ring, DOWN, buff=0.08)
            gauges.add(VGroup(ring, label))
        self.go(LaggedStart(*[FadeIn(g, scale=0.6) for g in gauges], lag_ratio=0.08), run_time=1.0)

        def settle(k, value, color=GREEN):
            ring, label = gauges[k]
            text = T(value, 12, color, MONO).move_to(ring)
            if text.width > 0.74:
                text.scale_to_fit_width(0.74)
            return [ring.animate.set_stroke(color, 3), label.animate.set_color(PAPER), FadeIn(text, scale=1.4)], text

        values = VGroup()
        # support and citations: U1 is tied to the three cards it cites.
        a, t1 = settle(0, "supported")
        b, t2 = settle(4, "entails")
        cited = [c for c in self.cards if c.key in PINNED]
        ties = VGroup(*[Line(gauges[4][0].get_center(), c.box.get_bottom(), stroke_width=1.6, color=GREEN)
                        .set_opacity(0.6) for c in cited])
        self.go(*a, *b, Create(ties), run_time=1.4, frame_center=np.array([10.0, -3.6, 0]), zoom=0.56, phi=56 * DEG)
        values.add(t1, t2)
        # covers: both obligations are answered by this unit.
        c, t3 = settle(1, "O1 + O2")
        reach = VGroup(*[Line(gauges[1][0].get_center(), o.box.get_right(), stroke_width=1.6, color=col).set_opacity(0.6)
                         for o, col in ((self.o1, CYAN), (self.o2, AMBER))])
        self.go(*c, Create(reach), run_time=1.1, frame_center=np.array([6.5, -3.3, 0]), theta=-80 * DEG)
        values.add(t3)
        # counter: sweep every card in the bundle, cited or not.
        counter = gauges[3][0]
        sweep = Line(counter.get_center(), self.cards[0].get_center(), stroke_width=2.5, color=AMBER)
        self.add(sweep)
        steps = []
        for card in self.cards:
            target = Line(counter.get_center(), card.get_center(), stroke_width=2.5, color=AMBER)
            linger = card.key in ("6163", "6901")
            steps.append(AnimationGroup(Transform(sweep, target),
                                        Indicate(card.box, color=AMBER if linger else PAPER, scale_factor=1.04),
                                        run_time=0.75 if linger else 0.3))
        self.go(Succession(*steps), run_time=4.0, frame_center=np.array([11.0, -3.2, 0]), theta=-96 * DEG, zoom=0.58)
        d, t4 = settle(3, "clear")
        self.go(*d, FadeOut(sweep), run_time=0.7)
        values.add(t4)
        rest = []
        # FULL establishes eligibility but does not identify every raw verifier label.
        for k, v in ((2, "pass"), (5, "pass"), (6, "valid"), (7, "pass")):
            anims, t = settle(k, v)
            rest += anims
            values.add(t)
        footnote = T("Support, citations and counter-evidence are archived. Other checks illustrate release eligibility.",
                     11, MUTED, MONO).move_to(DRAFT + DOWN * 3.5)
        self.go(LaggedStart(*rest, lag_ratio=0.15), FadeIn(footnote), FadeOut(ties), FadeOut(reach),
                run_time=1.4, frame_center=DRAFT + UP * 0.2 + RIGHT * 2.2, zoom=0.78, phi=40 * DEG, theta=-88 * DEG)
        gate = VGroup(RoundedRectangle(corner_radius=0.08, width=1.9, height=2.6, stroke_color=VIOLET, stroke_width=2.5),
                      *[Line(np.array([-0.8, y, 0]), np.array([0.8, y, 0]), stroke_width=3, color=VIOLET)
                        for y in np.linspace(-0.9, 0.9, 5)],
                      T("NEON", 22, VIOLET).shift(UP * 1.65)).move_to(NEON)
        gate_label = T("no flag raised\nNeon review skipped", 13, VIOLET, MONO).next_to(gate, DOWN, buff=0.2)
        self.go(self.caption("Decision-1 · POST", "U1 raises no flag for review by Neon.", 6),
                FadeIn(gate), FadeIn(gate_label), run_time=1.3, frame_center=DRAFT + RIGHT * 3.6, zoom=0.8)
        self.go(run_time=1.0, theta=-82 * DEG)
        self.post_ring = VGroup(gauges, values, footnote, gate, gate_label)

    # --------------------------------------------------------- 8 · RELEASE
    def release(self):
        names = ("FULL", "PARTIAL", "CONFLICT", "ABSTAIN")
        notes = ("", "Q17 left here", "", "Q18 left here")
        gates = VGroup()
        for name, note, y in zip(names, notes, GATE_Y):
            color = GREEN if name == "FULL" else DIM
            frame = RoundedRectangle(corner_radius=0.08, width=2.6, height=1.05, stroke_color=color, stroke_width=2.5)
            label = T(name, 20, color if name == "FULL" else MUTED)
            group = VGroup(frame, label).move_to(np.array([GATE_X, y, 0]))
            if note:
                group.add(T(note, 12, MUTED, MONO).next_to(frame, RIGHT, buff=0.2))
            gates.add(group)
        self.go(self.caption("Controller · Release", "U1 passes the release checks and covers both obligations. Q01 receives a full answer.", 8),
                FadeIn(gates, lag_ratio=0.15), run_time=1.3,
                frame_center=np.array([16.5, -7.6, 0]), zoom=0.62, phi=44 * DEG, theta=-84 * DEG)
        unit = self.unit
        self.go(fly(unit, np.array([GATE_X, GATE_Y[0], 0]), height=1.6), run_time=1.6,
                frame_center=np.array([19.5, -6.6, 0]), zoom=0.7)
        answer = VGroup(T("MRI, CT and ultrasound are inappropriate for diagnosis.", 26, CYAN, SERIF, glyphs=True),
                        T("X-ray is first-line when indicated.", 26, AMBER, SERIF, glyphs=True)).arrange(DOWN, aligned_edge=LEFT, buff=0.2)
        full = badge("FULL", GREEN)
        refs = T("   ·   ".join(f"{s} {k}" for s, k in RELEASE_CITATIONS), 15, PAPER, MONO)
        final = VGroup(full, answer, refs).arrange(DOWN, aligned_edge=LEFT, buff=0.3).move_to(ANSWER)
        self.go(FadeOut(unit), FadeOut(gates), FadeIn(final), run_time=1.6, frame_center=ANSWER + UP * 1.3, zoom=0.82,
                phi=34 * DEG, theta=-90 * DEG)
        # Each clause points back to the phrase it restates in the cited evidence.
        copies = {}
        for key in ("794b", "becf", "0c21"):
            card = next(c for c in self.cards if c.key == key)
            copy = card.copy().set_z_index(9)
            copies[key] = copy
            self.add(copy)
        self.go(*[fly(copies[k], ANSWER + np.array([x, 3.0, 0]), height=2.5, width=CW * 1.05)
                  for x, k in zip((-2.95, 0.0, 2.95), ("794b", "becf", "0c21"))],
                run_time=1.8, zoom=0.9, frame_center=ANSWER + UP * 1.5)
        spots = [(copies["794b"].phrase("not appropriate investigations"), CYAN, part(answer[0], "inappropriate")),
                 (copies["becf"].phrase("suggest against"), CYAN, part(answer[0], "inappropriate")),
                 (copies["0c21"].phrase("X-ray is the first-line imaging"), AMBER, part(answer[1], "first-line"))]
        rays = VGroup(*[Line(target.get_top(), source.get_bottom(), stroke_width=2, color=color)
                        for source, color, target in spots])
        targets = list({id(t): t for _, _, t in spots}.values())
        self.go(*[s.animate.set_color(c) for s, c, _ in spots], *[t.animate.set_color(PAPER) for t in targets],
                LaggedStart(*[Create(r) for r in rays], lag_ratio=0.3),
                run_time=2.0, zoom=1.05, frame_center=ANSWER + UP * 1.4)
        self.go(run_time=1.6, zoom=1.12, theta=-94 * DEG)
        self.final = VGroup(final, rays, *copies.values())

    # ----------------------------------------------------- 9 · ARCHITECTURE
    def architecture(self):
        journey = [ORIGIN, np.array([3.6, 0, 0]), LENS, np.array([19.8, 0, 0]), TRAY, np.array([PRE_X, 1.3, 0]),
                   np.array([PRE_X, -1.3, 0]), LENS + DOWN * 0.8, np.array([19.8, -1.0, 0]), TRAY + DOWN * 1.2,
                   np.array([PRE_X, -1.6, 0]), np.array([9.5, -4.65, 0]), DRAFT, NEON + LEFT * 1.6,
                   np.array([GATE_X, GATE_Y[0], 0]), ANSWER]
        trail = VMobject(stroke_color=GREEN, stroke_width=5).set_points_smoothly(journey)
        glow = trail.copy().set_stroke(GREEN, 14, opacity=0.18)
        fixed = self.renderer.camera.fixed_in_frame_mobjects
        world = VGroup(*[m for m in self.mobjects if isinstance(m, VMobject) and m not in fixed])
        self.go(self.caption("EV-ARAG", "That path is the architecture.", None),
                world.animate.set_opacity(0.12), run_time=1.6,
                frame_center=np.array([13.5, -3.6, 0]), zoom=0.36, phi=52 * DEG, theta=-80 * DEG)
        self.go(Create(glow), Create(trail), run_time=3.0, theta=-92 * DEG, zoom=0.38)

        steps = ["Plan", "Retrieve", "PRE", "Draft", "Decompose", "POST", "Release"]
        nodes = VGroup()
        for name in steps:
            box = RoundedRectangle(corner_radius=0.15, width=3.0, height=1.25, stroke_color=GREEN, stroke_width=3,
                                   fill_color=PANEL, fill_opacity=1)
            nodes.add(VGroup(box, T(name, 34, PAPER).move_to(box)))
        nodes.arrange(RIGHT, buff=0.85).move_to(np.array([13.5, -3.4, 0]))
        arrows = VGroup(*[Arrow(a.get_right(), b.get_left(), buff=0.08, stroke_width=4, color=MUTED,
                                max_tip_length_to_length_ratio=0.35) for a, b in zip(nodes, nodes[1:])])
        loop = CurvedArrow(nodes[2].get_top() + UP * 0.05, nodes[1].get_top() + UP * 0.05, angle=PI / 1.6,
                           color=AMBER, stroke_width=4)
        loop_label = T("corrective retrieval · 1 pass", 24, AMBER).next_to(loop, UP, buff=0.15)
        neon_box = RoundedRectangle(corner_radius=0.15, width=3.0, height=1.25, stroke_color=VIOLET, stroke_width=2)
        neon = VGroup(DashedVMobject(neon_box, num_dashes=30), T("Neon", 34, VIOLET))
        neon[1].move_to(neon_box)
        neon.next_to(nodes[5], DOWN, buff=1.2)
        neon_link = DashedLine(nodes[5].get_bottom(), neon.get_top(), color=VIOLET, stroke_width=3)
        neon_label = T("skipped for Q01", 22, VIOLET).next_to(neon, DOWN, buff=0.22)
        outs = VGroup(*[chip(n, GREEN if n == "FULL" else DIM, 22, SANS, fill=0.2 if n == "FULL" else 0)
                        for n in ("FULL", "PARTIAL", "CONFLICT", "ABSTAIN")]).arrange(DOWN, buff=0.18)
        outs.next_to(nodes[6], DOWN, buff=0.6)
        title = VGroup(T("EV-ARAG", 64, PAPER), T("Evidence-Verified Agentic Retrieval-Augmented Generation", 28, MUTED))
        title.arrange(DOWN, buff=0.2).next_to(nodes, UP, buff=2.6)
        diagram = VGroup(nodes, arrows, loop, loop_label, neon, neon_link, neon_label, outs)
        self.go(FadeOut(glow), FadeOut(trail), FadeIn(nodes), FadeOut(world), run_time=2.2,
                frame_center=np.array([13.5, -2.6, 0]), zoom=0.47, phi=0, theta=-90 * DEG)
        # A grouped fade can leave previously animated children in the scene.
        self.clear()
        self.add(*self.hud_items, self.caption_title, self.caption_detail, nodes)
        self.go(LaggedStart(GrowArrow(arrows[0]), *[GrowArrow(a) for a in arrows[1:]], lag_ratio=0.12),
                Create(loop), FadeIn(loop_label), run_time=1.6)
        self.go(Create(neon_link), FadeIn(neon), FadeIn(neon_label), FadeIn(outs, lag_ratio=0.15),
                FadeIn(title, shift=DOWN * 0.2), run_time=1.6, zoom=0.45)
        self.go(run_time=3.0, zoom=0.43)
        self.diagram = diagram
