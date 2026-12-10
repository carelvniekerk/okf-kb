"""Tests for upgrading a bundle from OKF v0.2 to v0.3."""

# ruff: noqa: S101, S603, S607, D100, D101, D102, D103, ANN001, ANN201, PLR2004, INP001, RUF100

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

from okf_kb.core import config
from okf_kb.core import frontmatter as fm
from okf_kb.maintain import index_gen, logbook, okf, provenance, upgrade

if TYPE_CHECKING:
    from pathlib import Path

runner = CliRunner()

TOML = """[bundle]
title = "Notes"
description = "Test notes."
okf_version = "0.2"
kb_format = "1.0"

[directories]
topic = "Topic"

[[groups]]
title = "Group"
directories = ["topic"]
"""

PAGE = """---
type: concept
title: Page
generated:
  by: claude-opus-4-6
  at: '2026-04-07T14:38:10Z'
verified:
  - { by: human:carel, at: 2026-05-01T00:00:00Z }
# a comment that must survive
sources:
  - id: s
    resource: raw/notes/A b.md
    author: claude
stale_after: 2027-01-01
---

# Page

## Sources

- [A](../../raw/notes/A%20b.md)
"""

SOURCE = """---
type: note
author: claude-sonnet-4-6
---
Body stays.
"""


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


@pytest.fixture
def bundle(tmp_path, monkeypatch) -> Path:
    files = {
        "okf.toml": TOML,
        "wiki/topic/page.md": PAGE,
        "wiki/INDEX.md": '---\nokf_version: "0.2"\n---\n\n# Notes\n',
        "wiki/topic/INDEX.md": "# Topic\n",
        "wiki/log.md": "# Log\n\n## [2026-04-07] \U0001f4da compile | First\n\nDone.\n",
        "raw/notes/A b.md": SOURCE,
    }
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.name", "Test")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and ".git" not in p.parts
    }


def test_dry_run_writes_nothing(bundle):
    before = _snapshot(bundle)
    result = runner.invoke(upgrade.app, ["--dry-run"])
    assert result.exit_code == 0, result.output
    assert _snapshot(bundle) == before


def test_upgrade_changes_only_what_it_must(bundle):
    result = runner.invoke(upgrade.app, [])
    assert result.exit_code == 0, result.output

    page = (bundle / "wiki/topic/page.md").read_text(encoding="utf-8")
    expected = (
        PAGE.replace("by: claude-opus-4-6", "by: claude-code/claude-opus-4-6")
        .replace("resource: raw/notes/A b.md", "resource: ../../raw/notes/A%20b.md")
        .replace("author: claude\n", "author: process:claude\n")
    )
    assert page == expected
    source = (bundle / "raw/notes/A b.md").read_text(encoding="utf-8")
    assert source == SOURCE.replace(
        "claude-sonnet-4-6",
        "claude-code/claude-sonnet-4-6",
    )
    names = sorted(p.name for p in (bundle / "wiki").rglob("*.md"))
    assert names == ["index.md", "index.md", "log.md", "page.md"]
    meta = fm.load(bundle / "wiki/index.md").frontmatter
    assert meta["okf_version"] == "0.3"
    assert (meta["title"], meta["description"]) == ("Notes", "Test notes.")
    assert "## 2026-04-07\n" in (bundle / "wiki/log.md").read_text(encoding="utf-8")
    assert "okf_version" not in (bundle / "okf.toml").read_text(encoding="utf-8")
    assert config.load().groups[0].title == "Group"


def test_a_second_run_does_nothing(bundle):
    runner.invoke(upgrade.app, [])
    before = _snapshot(bundle)
    result = runner.invoke(upgrade.app, [])
    assert "Nothing to do" in result.output
    assert _snapshot(bundle) == before


def test_uncommitted_work_stops_the_upgrade(bundle):
    (bundle / "wiki/topic/page.md").write_text(PAGE + "x\n", encoding="utf-8")
    result = runner.invoke(upgrade.app, [])
    assert result.exit_code == 1
    assert (bundle / "wiki/INDEX.md").exists()


def test_a_page_that_cannot_be_edited_safely_stops_before_any_write(bundle):
    flow = "---\ntype: concept\nsources: [{id: s, resource: raw/notes/A b.md}]\n---\n"
    (bundle / "wiki/topic/flow.md").write_text(flow, encoding="utf-8")
    _git(bundle, "add", "-A")
    _git(bundle, "commit", "-qm", "flow")
    before = _snapshot(bundle)
    result = runner.invoke(upgrade.app, [])
    assert result.exit_code == 1
    assert "flow.md" in result.output
    assert _snapshot(bundle) == before


def test_writing_commands_refuse_a_bundle_that_is_not_upgraded(bundle):
    before = _snapshot(bundle)
    for app, args in [
        (index_gen.app, []),
        (logbook.app, ["add", "--type", "lint", "--title", "x"]),
    ]:
        result = runner.invoke(app, args)
        assert result.exit_code != 0, result.output
    assert _snapshot(bundle) == before


def test_a_deleted_source_is_still_traced_to_pages_at_any_depth(bundle):
    root_page = "---\ntype: concept\nsources:\n  - resource: raw/notes/A b.md\n---\n"
    (bundle / "wiki/root.md").write_text(root_page, encoding="utf-8")
    _git(bundle, "add", "-A")
    _git(bundle, "commit", "-qm", "second page")
    assert runner.invoke(upgrade.app, []).exit_code == 0
    (bundle / "raw/notes/A b.md").unlink()

    by_source, _ = provenance.build_provenance_map(bundle / "wiki")

    assert list(by_source) == ["raw/notes/A b.md"]
    assert len(by_source["raw/notes/A b.md"]) == 2
    assert "sources-1-" in (bundle / "wiki/index.md").read_text(encoding="utf-8")


# -- round 1 review: byte-exact edits, rollback on any error, a missing git ----


def test_a_crlf_file_keeps_every_line_ending(bundle):
    crlf = SOURCE.replace("\n", "\r\n")
    raw = bundle / "raw" / "notes" / "crlf.md"
    raw.write_bytes(crlf.encode("utf-8"))
    _git(bundle, "add", "-A")
    _git(bundle, "commit", "-qm", "crlf")
    before = raw.read_bytes()

    result = runner.invoke(upgrade.app, [])

    assert result.exit_code == 0, result.output
    after = raw.read_bytes()
    assert b"\r\n" in after
    assert after.count(b"\n") == after.count(b"\r\n")
    old = before.decode().split("\r\n")
    new = after.decode().split("\r\n")
    assert len(old) == len(new)
    assert [(a, b) for a, b in zip(old, new, strict=True) if a != b] == [
        ("author: claude-sonnet-4-6", "author: claude-code/claude-sonnet-4-6"),
    ]


def test_a_file_with_mixed_line_endings_on_a_page_stops_the_run(bundle):
    page = bundle / "wiki" / "topic" / "mixed.md"
    page.write_bytes(b"---\r\ntype: concept\r\nauthor: claude\n---\r\nbody\r\n")
    _git(bundle, "add", "-A")
    _git(bundle, "commit", "-qm", "mixed")
    before = _snapshot(bundle)

    result = runner.invoke(upgrade.app, [])

    assert result.exit_code == 1
    assert "mixed.md" in result.output
    assert _snapshot(bundle) == before


def test_a_crlf_page_is_restored_byte_for_byte_after_a_failure(bundle, monkeypatch):
    page = bundle / "wiki" / "topic" / "page.md"
    page.write_bytes(PAGE.replace("\n", "\r\n").encode("utf-8"))
    _git(bundle, "add", "-A")
    _git(bundle, "commit", "-qm", "crlf page")
    before = _snapshot(bundle)

    def boom(*_args: object, **_kwargs: object) -> None:
        msg = "the index could not be built"
        raise ValueError(msg)

    monkeypatch.setattr(index_gen, "build_indexes", boom)

    result = runner.invoke(upgrade.app, [])

    assert result.exit_code == 1
    assert "Nothing changed" in result.output
    assert _snapshot(bundle) == before


def test_a_failure_that_is_not_an_oserror_still_restores_the_bundle(
    bundle,
    monkeypatch,
):
    before = _snapshot(bundle)

    def boom(*_args: object, **_kwargs: object) -> None:
        msg = "bad frontmatter in a page"
        raise fm.FrontmatterError(msg)

    monkeypatch.setattr(index_gen, "build_indexes", boom)

    result = runner.invoke(upgrade.app, [])

    assert result.exit_code == 1
    assert "bad frontmatter" in result.output
    assert _snapshot(bundle) == before


@pytest.mark.usefixtures("bundle")
def test_a_missing_git_is_a_message_and_not_a_traceback(monkeypatch):
    def no_git(cmd: list[str], *_args: object, **_kwargs: object) -> None:
        raise FileNotFoundError(cmd[0])

    monkeypatch.setattr(upgrade.subprocess, "run", no_git)

    result = runner.invoke(upgrade.app, [])

    assert result.exit_code == 1
    assert "git" in result.output.lower()


def test_relink_keeps_crlf(bundle):
    assert runner.invoke(upgrade.app, []).exit_code == 0
    _git(bundle, "add", "-A")
    _git(bundle, "commit", "-qm", "upgraded")
    page = bundle / "wiki" / "topic" / "page.md"
    moved = bundle / "wiki" / "page.md"
    text = page.read_text(encoding="utf-8")
    moved.write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
    page.unlink()

    result = runner.invoke(provenance.app, ["relink", "--write"])

    assert result.exit_code == 0, result.output
    data = moved.read_bytes()
    assert data.count(b"\n") == data.count(b"\r\n")


# -- round 2 review: an interrupted run keeps the title; relink; fragments ------


class _Stop(BaseException):
    """A hard stop that no ``except Exception`` can intercept."""


def test_a_retry_after_a_stop_before_the_root_index_keeps_the_title(
    bundle,
    monkeypatch,
):
    real = type(bundle).write_text

    def kill(self: Path, data: str, *args: object, **kwargs: object) -> int:
        if self.name == "index.md" and self.parent.name == "wiki" and "0.3" in data:
            raise _Stop
        return real(self, data, *args, **kwargs)

    monkeypatch.setattr(type(bundle), "write_text", kill)
    with pytest.raises(_Stop):
        runner.invoke(upgrade.app, [], catch_exceptions=False)
    monkeypatch.setattr(type(bundle), "write_text", real)
    _git(bundle, "add", "-A")
    _git(bundle, "commit", "-qm", "settle", "--allow-empty")

    result = runner.invoke(upgrade.app, [])

    assert result.exit_code == 0, result.output
    meta = fm.load(bundle / "wiki" / "index.md").frontmatter
    assert meta["title"] == "Notes"
    assert meta["description"] == "Test notes."


@pytest.mark.usefixtures("bundle")
def test_the_dry_run_names_every_edited_file():
    result = runner.invoke(upgrade.app, ["--dry-run"])

    assert result.exit_code == 0, result.output
    for rel in ("wiki/topic/page.md", "wiki/log.md", "raw/notes/A b.md"):
        assert rel in result.output
    assert "seed    wiki/INDEX.md" in result.output


def test_relink_leaves_actors_alone(bundle):
    assert runner.invoke(upgrade.app, []).exit_code == 0
    _git(bundle, "add", "-A")
    _git(bundle, "commit", "-qm", "upgraded")
    page = bundle / "wiki" / "topic" / "page.md"
    moved = bundle / "wiki" / "page.md"
    text = page.read_text(encoding="utf-8").replace(
        "by: claude-code/claude-opus-4-6",
        "by: claude",
    )
    moved.write_text(text, encoding="utf-8")
    page.unlink()

    result = runner.invoke(provenance.app, ["relink", "--write"])

    assert result.exit_code == 0, result.output
    after = moved.read_text(encoding="utf-8")
    assert "by: claude\n" in after
    assert "by: process:claude" not in after


def test_a_source_fragment_survives_the_rewrite(bundle):
    cfg = config.load(bundle)
    page = bundle / "wiki" / "topic" / "page.md"

    assert okf.relative_resource("raw/notes/A b.md#part", page, cfg).endswith(
        "A%20b.md#part",
    )


def test_a_failing_page_stops_relink_before_any_write(bundle):
    assert runner.invoke(upgrade.app, []).exit_code == 0
    _git(bundle, "add", "-A")
    _git(bundle, "commit", "-qm", "upgraded")
    first = bundle / "wiki" / "topic" / "page.md"
    moved = bundle / "wiki" / "page.md"
    moved.write_text(first.read_text(encoding="utf-8"), encoding="utf-8")
    first.unlink()
    flow = bundle / "wiki" / "z.md"
    flow.write_text(
        "---\ntype: concept\nsources: [{id: x, resource: raw/notes/A%20b.md}]\n---\n",
        encoding="utf-8",
    )
    before = _snapshot(bundle)

    result = runner.invoke(provenance.app, ["relink", "--write"])

    assert result.exit_code == 1
    assert _snapshot(bundle) == before
