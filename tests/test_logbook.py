"""Tests for writing and converting the operations log (OKF §9)."""

# ruff: noqa: S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from okf_kb.maintain import logbook

runner = CliRunner()

OLD_LOG = """# 📜 Operations Log

Chronological record of all knowledge base operations.
Each entry uses the format: `## [YYYY-MM-DD] type | Title`.

---

## [2026-04-04] 🏗️ init | Knowledge base setup

Created the structure.

Second paragraph.

## [2026-04-07] 🩺 lint | First

- a
  - b

## [2026-04-07] 📚 compile | Second

**Sources processed:**
- x
"""

NEW_LOG = """# 📜 Operations Log

Chronological record of all knowledge base operations.

## 2026-04-07

* **Compile**: 📚 Second

  **Sources processed:**
  - x

* **Lint**: 🩺 First

  - a
    - b

## 2026-04-04

* **Init**: 🏗️ Knowledge base setup

  Created the structure.

  Second paragraph.
"""


def test_conversion_orders_newest_first_and_keeps_bodies():
    assert logbook.convert(OLD_LOG) == NEW_LOG


def test_conversion_is_idempotent():
    assert logbook.convert(NEW_LOG) == NEW_LOG


def test_conversion_takes_up_old_entries_appended_later():
    mixed = NEW_LOG + "\n## [2026-04-07] 📥 ingest | Third\n"
    converted = logbook.convert(mixed)
    assert converted.index("Third") < converted.index("Second")
    assert logbook.convert(converted) == converted


def test_conversion_refuses_an_unknown_heading():
    with pytest.raises(ValueError, match="unrecognised heading"):
        logbook.convert("# Log\n\n## Notes\n")


def test_insert_adds_to_today_or_opens_a_section():
    entry = logbook.format_entry("lint", "Fix", ["one"])
    same = logbook.insert(NEW_LOG, "2026-04-07", entry)
    newer = logbook.insert(NEW_LOG, "2026-05-01", entry)
    middle = logbook.insert(NEW_LOG, "2026-04-05", entry)
    older = logbook.insert(NEW_LOG, "2026-01-01", entry)

    assert same.index("Fix") < same.index("Second")
    assert newer.index("## 2026-05-01") < newer.index("## 2026-04-07")
    assert (
        middle.index("## 2026-04-07")
        < middle.index("## 2026-04-05")
        < middle.index("## 2026-04-04")
    )
    assert older.rstrip().endswith("* **Lint**: 🩺 Fix\n\n  one")
    for log in (same, newer, middle, older):
        assert logbook.convert(log) == log


def test_insert_refuses_the_old_form():
    with pytest.raises(ValueError, match="kb-upgrade"):
        logbook.insert(OLD_LOG, "2026-05-01", "* **Lint**: x")


def test_an_old_heading_without_an_emoji_gets_none():
    converted = logbook.convert("# Log\n\n## [2026-04-07] ingest | Plain title\n")

    assert "* **Ingest**: Plain title" in converted
    assert "📥" not in converted


def test_an_old_heading_with_an_emoji_keeps_it():
    converted = logbook.convert("# Log\n\n## [2026-04-07] 📥 ingest | Kept\n")

    assert "* **Ingest**: 📥 Kept" in converted


def test_kb_log_add_keeps_a_crlf_log(tmp_path, monkeypatch):
    (tmp_path / "okf.toml").write_text("", encoding="utf-8")
    wiki = tmp_path / "wiki"
    wiki.mkdir()
    (wiki / "index.md").write_text('---\nokf_version: "0.3"\n---\n', encoding="utf-8")
    log = wiki / "log.md"
    log.write_bytes(b"# Log\r\n\r\n## 2026-04-07\r\n\r\n* **Update**: older\r\n")
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(
        logbook.app,
        ["add", "--type", "compile", "--title", "New", "--date", "2026-04-08"],
    )

    assert result.exit_code == 0, result.output
    data = log.read_bytes()
    assert data.count(b"\n") == data.count(b"\r\n")
    assert b"older" in data
