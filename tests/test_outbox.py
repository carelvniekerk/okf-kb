"""Tests for ``okf_kb.outbox``, beyond the acceptance criteria.

The note writer turns two strings it does not control, a bundle name and a
title, into a path. These pin down what each is reduced to, and what counts as
the same note twice.
"""

# ruff: noqa: S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100

from __future__ import annotations

import dataclasses
import datetime as dt
from typing import IO, TYPE_CHECKING

import pytest

from okf_kb import config, outbox

if TYPE_CHECKING:
    from pathlib import Path

TODAY = dt.date(2026, 1, 2)


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    """One declared bundle, and one whose name would leave the outbox."""
    for root in ("work", "escape"):
        (tmp_path / root / "wiki").mkdir(parents=True)
        (tmp_path / root / "okf.toml").write_text("", encoding="utf-8")
    user_config = tmp_path / "xdg" / "okf-kb" / "config.toml"
    user_config.parent.mkdir(parents=True)
    user_config.write_text(
        f'[bundles]\nwork = "{tmp_path / "work"}"\n"../up" = "{tmp_path / "escape"}"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv(config.ENV_ROOT, raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path / "home"


def _note(**changes: object) -> outbox.Note:
    note = outbox.Note(
        bundle="work",
        title="A title",
        description="A note.",
        body="First line.\nSecond line.",
        author="claude-code/claude-sonnet-5-5",
        source_type="technical",
    )
    return dataclasses.replace(note, **changes)


def test_a_declared_name_that_is_a_path_is_refused(home):
    with pytest.raises(outbox.OutboxError, match="unknown knowledge base"):
        outbox.write_note(_note(bundle="../up"), TODAY)

    assert not home.exists()


def test_the_slug_is_short_ascii(home):
    title = "Über Tülu: " + "very long title " * 5

    path = outbox.write_note(_note(title=title), TODAY).path

    assert path.parent == home / "wiki-outbox" / "work"
    slug = path.stem.removeprefix("2026-01-02-")
    assert slug.startswith("uber-tulu-very-long-title")
    assert len(slug) <= outbox.SLUG_LENGTH
    assert not slug.endswith("-")


@pytest.mark.usefixtures("home")
def test_line_endings_and_trailing_space_make_the_same_note():
    outbox.write_note(_note(), TODAY)

    with pytest.raises(outbox.OutboxError, match="already exists"):
        outbox.write_note(_note(body="First line.  \r\nSecond line.\n\n"), TODAY)


@pytest.mark.parametrize("author", ["claude", "anthropic/", "a b/c"])
def test_an_author_without_a_producer_and_id_is_refused(home, author):
    with pytest.raises(outbox.OutboxError, match="author"):
        outbox.write_note(_note(author=author), TODAY)

    assert not home.exists()


@pytest.mark.parametrize(
    "changes",
    [{"title": "a\n---\nb"}, {"description": "a\n---"}, {"tags": ("a\nb",)}],
)
def test_a_multi_line_frontmatter_value_is_refused(home, changes):
    with pytest.raises(outbox.OutboxError, match="single line"):
        outbox.write_note(_note(**changes), TODAY)

    assert not home.exists()


def test_an_unreadable_folder_is_reported(home):
    folder = home / "wiki-outbox" / "work"
    folder.mkdir(parents=True)
    folder.chmod(0o300)  # writable, but not listable
    try:
        written = outbox.write_note(_note(), TODAY)
    finally:
        folder.chmod(0o700)

    assert any(str(folder) in warning for warning in written.warnings)


def test_a_failed_write_leaves_no_file(home, monkeypatch):
    real_open = type(home).open

    def full_disk(path: Path, mode: str = "r", **kwargs: str) -> IO[str]:
        handle = real_open(path, mode, **kwargs)
        if mode == "x":

            def fail(_text: str) -> int:
                msg = "no space left on device"
                raise OSError(msg)

            handle.write = fail
        return handle

    monkeypatch.setattr(type(home), "open", full_disk)

    with pytest.raises(outbox.OutboxError, match="no space left"):
        outbox.write_note(_note(), TODAY)

    assert list((home / "wiki-outbox" / "work").iterdir()) == []
