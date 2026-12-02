import json
import os
from pathlib import Path
import re
import subprocess
import sys

SECRET = re.compile(rb"sk-or-v1-[0-9a-f]{32,}|sk-(proj|ant)-[A-Za-z0-9_-]{28,}|AIza[0-9A-Za-z_-]{35}|"
                    rb"gh[pousr]_[A-Za-z0-9]{30,}")
SKIP = {".git", ".superpowers", ".pytest_cache", "__pycache__"}


def files(root):
    for directory, children, filenames in os.walk(root):
        folder = Path(directory)
        excluded = SKIP
        if folder == root:
            # Local Manim installation and render cache; shipped videos live in assets/demo.
            excluded = SKIP | {".venv-demo", "media"}
        children[:] = [child for child in children if child not in excluded]
        for filename in filenames:
            yield folder / filename


def test_verify_results_passes_from_repo_root(repo_root):
    run = subprocess.run([sys.executable, "-B", "src/verify_results.py"], cwd=repo_root,
                         capture_output=True, text=True, encoding="cp1252",
                         env={**os.environ, "PYTHONIOENCODING": "cp1252"})
    assert run.returncode == 0, run.stderr[-2000:]
    result = json.loads(run.stdout)
    assert result["files_verified"] == 132
    assert result["model_calls"] == 0


def test_no_midterm_or_build_artifacts(repo_root):
    bad = []
    for p in files(repo_root):
        rel = p.relative_to(repo_root).as_posix()
        if rel.startswith(("report/", "slides/")) or "_build" in rel or (p.suffix == ".pptx"):
            bad.append(rel)
    assert not bad, bad[:10]


def test_repo_size_budget(repo_root):
    assert sum(p.stat().st_size for p in files(repo_root)) < 15_000_000


def test_no_secrets(repo_root):
    hits = [p.relative_to(repo_root).as_posix() for p in files(repo_root) if SECRET.search(p.read_bytes())]
    assert not hits, hits


def test_licences_present(repo_root):
    assert "MIT License" in (repo_root / "LICENSE").read_text(encoding="utf-8")
    assert "not redistributed" in (repo_root / "data" / "LICENSE-DATA.md").read_text(encoding="utf-8")
