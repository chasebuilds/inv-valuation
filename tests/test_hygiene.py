"""Repository hygiene: no em dash characters in any text file."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EM_DASH = chr(0x2014)
TEXT = {".py", ".md", ".toml", ".csv", ".yml", ".yaml", ".html", ".txt", ".cfg", ".json", ""}
SKIP_DIRS = {"venv", ".venv", "build", "dist", "__pycache__"}


def text_files():
    for path in ROOT.rglob("*"):
        rel = path.relative_to(ROOT).parts
        if any(p in SKIP_DIRS or p.endswith(".egg-info") for p in rel):
            continue
        if any(p.startswith(".") and p != ".github" for p in rel[:-1]):
            continue
        if path.is_file() and (path.suffix in TEXT or path.name.startswith(".git")):
            yield path


def test_scan_finds_files():
    names = {p.name for p in text_files()}
    assert {"README.md", "pyproject.toml", "ci.yml", "engine.py"} <= names


def test_no_em_dash_anywhere():
    bad = [str(p.relative_to(ROOT)) for p in text_files() if EM_DASH in p.read_text(encoding="utf-8", errors="ignore")]
    assert bad == []
