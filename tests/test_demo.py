from xml.etree import ElementTree

from PIL import Image, ImageSequence


def test_q01_scene():
    from scene import LOOP_SECONDS, NODES, STEPS

    assert len(STEPS) == 8
    assert len({step.key for step in STEPS}) == len(STEPS)
    assert all(step.node in NODES and step.dur > 0 for step in STEPS)
    assert STEPS[0].start == 0
    assert all(a.start + a.dur <= b.start for a, b in zip(STEPS, STEPS[1:]))
    assert STEPS[-1].start + STEPS[-1].dur == LOOP_SECONDS == 14.0

    assert "ACSQHC 4 · NICE 3 · VA/DoD 1" in STEPS[2].detail
    assert "O1 sufficient · O2 partial" in STEPS[3].detail
    assert "1 pass · 8 candidates" in STEPS[4].detail
    assert "O1 sufficient · O2 sufficient" in STEPS[5].detail
    assert "3 citations" in STEPS[-1].detail
    assert all(citation in STEPS[-1].detail for citation in ("794b", "0c21", "becf"))


def test_write_svg(tmp_path):
    from build_demo import write_svg
    from scene import LOOP_SECONDS, STEPS

    path = tmp_path / "assets" / "flow.svg"
    write_svg(path)
    root = ElementTree.parse(path).getroot()
    ns = {"svg": "http://www.w3.org/2000/svg"}
    assert root.tag == f"{{{ns['svg']}}}svg"
    assert root.attrib["viewBox"] == "0 0 960 540"
    assert root.find(".//svg:script", ns) is None
    assert all(value.startswith("#") for node in root.iter()
               for attr, value in node.attrib.items() if attr.split("}")[-1] == "href")

    styles = root.find("svg:style", ns).text
    assert "@import" not in styles
    assert "prefers-reduced-motion" in styles
    assert f"{LOOP_SECONDS:g}s" in styles
    assert all(f"@keyframes phase-{step.key}" in styles for step in STEPS)
    text = set(root.itertext())
    assert {step.title for step in STEPS} <= text


def test_write_gif(tmp_path):
    from build_demo import write_gif
    from scene import LOOP_SECONDS

    path = tmp_path / "flow.gif"
    write_gif(path)
    assert path.stat().st_size < 5_000_000
    with Image.open(path) as image:
        assert image.width <= 900
        assert image.n_frames >= LOOP_SECONDS * 8
        assert image.info["loop"] == 0
        duration = 0
        for frame in ImageSequence.Iterator(image):
            assert frame.crop((0, 0, 1, 1)).convert("RGBA").getpixel((0, 0)) == (255, 255, 255, 255)
            duration += frame.info["duration"]
        assert duration == LOOP_SECONDS * 1000
