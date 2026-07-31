from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXT_SUFFIXES = {
    ".css",
    ".html",
    ".js",
    ".json",
    ".md",
    ".py",
    ".txt",
    ".yaml",
}
USER_FACING_FILES = (
    ROOT / "README.md",
    ROOT / "_conf_schema.json",
    ROOT / "metadata.yaml",
    *sorted((ROOT / "docs").glob("*.md")),
    ROOT / "pages" / "newapi-gift" / "index.html",
)


def test_repository_text_files_are_valid_utf8_without_replacement_chars() -> None:
    replacement_character = chr(0xFFFD)
    for path in ROOT.rglob("*"):
        if (
            not path.is_file()
            or path.suffix.lower() not in TEXT_SUFFIXES
            or any(
                part in {".git", ".pytest_cache", ".ruff_cache", "__pycache__", "data"}
                for part in path.parts
            )
        ):
            continue
        text = path.read_text(encoding="utf-8")
        assert replacement_character not in text, path


def test_user_facing_files_do_not_contain_unknown_question_mark_placeholders() -> None:
    replacement_character = chr(0xFFFD)
    for path in USER_FACING_FILES:
        text = path.read_text(encoding="utf-8")
        assert "???" not in text, path
        assert replacement_character not in text, path
