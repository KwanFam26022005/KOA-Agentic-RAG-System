from PIL import Image


def _check(fn, tmp_path, stem, words):
    import diagrams

    problems = getattr(diagrams, fn)(tmp_path)
    assert problems == []
    png, svg = tmp_path / f"{stem}.png", tmp_path / f"{stem}.svg"
    assert png.exists() and svg.exists()
    with Image.open(png) as image:
        assert image.width >= 2000
        assert image.convert("RGBA").getpixel((0, 0)) == (255, 255, 255, 255)
    text = svg.read_text(encoding="utf-8")
    for w in words:
        assert w in text, w


def test_architecture(tmp_path):
    _check("architecture", tmp_path, "architecture", ["PRE", "POST", "corrective retrieval", "selective release"])


def test_data_construction(tmp_path):
    _check("data_construction", tmp_path, "data-construction", ["276", "87", "24", "v2", "paraphrased example"])
