"""Tests for ``okf_kb.server.rawnote``, beyond the acceptance criteria.

The note writer turns a title it does not control into a file name inside a
bundle. These pin down what the title is reduced to, what counts as the same
note twice and what happens when the disk does not cooperate.
"""

# ruff: noqa: S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100

from __future__ import annotations

import dataclasses
import datetime as dt
from typing import IO, TYPE_CHECKING

import pytest

from okf_kb.core import config
from okf_kb.server import rawnote

if TYPE_CHECKING:
    from pathlib import Path

TODAY = dt.date(2026, 1, 2)


@pytest.fixture
def work(tmp_path, monkeypatch) -> Path:
    """One bundle that takes notes, and one declaration that is broken."""
    root = tmp_path / "work"
    (root / "wiki").mkdir(parents=True)
    (root / "okf.toml").write_text(
        "[bundle]\naccepts_notes = true\n",
        encoding="utf-8",
    )
    user_config = tmp_path / "xdg" / "okf-kb" / "config.toml"
    user_config.parent.mkdir(parents=True)
    user_config.write_text(
        f'[bundles]\nwork = "{root}"\ngone = "{tmp_path / "gone"}"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv(config.ENV_ROOT, raising=False)
    monkeypatch.chdir(tmp_path)
    return root


def _note(**changes: object) -> rawnote.Note:
    note = rawnote.Note(
        bundle="work",
        title="A title",
        description="A note.",
        body="First line.\nSecond line.",
        author="claude-code/claude-sonnet-5-5",
        source_type="technical",
    )
    return dataclasses.replace(note, **changes)


def test_a_bundle_nested_in_the_notes_folder_is_refused(work):
    notes = work / "raw" / "notes"
    notes.mkdir(parents=True)
    (notes / "okf.toml").write_text("", encoding="utf-8")

    with pytest.raises(rawnote.NoteError, match="not the notes folder"):
        rawnote.write_note(_note(), TODAY)

    assert [p.name for p in notes.iterdir()] == ["okf.toml"]


def test_the_slug_is_short_ascii(work):
    title = "Über Tülu: " + "very long title " * 5

    path = rawnote.write_note(_note(title=title), TODAY).path

    assert path.parent == work / "raw" / "notes"
    slug = path.stem.removeprefix("2026-01-02-")
    assert slug.startswith("uber-tulu-very-long-title")
    assert len(slug) <= rawnote.SLUG_LENGTH
    assert not slug.endswith("-")


@pytest.mark.usefixtures("work")
def test_line_endings_and_trailing_space_make_the_same_note():
    rawnote.write_note(_note(), TODAY)

    with pytest.raises(rawnote.NoteError, match="already exists"):
        rawnote.write_note(_note(body="First line.  \r\nSecond line.\n\n"), TODAY)


@pytest.mark.parametrize("author", ["claude", "anthropic/", "a b/c"])
def test_an_author_without_a_producer_and_id_is_refused(work, author):
    with pytest.raises(rawnote.NoteError, match="author"):
        rawnote.write_note(_note(author=author), TODAY)

    assert not (work / "raw").exists()


def test_an_unreadable_folder_is_reported(work):
    folder = work / "raw" / "notes"
    folder.mkdir(parents=True)
    folder.chmod(0o300)  # writable, but not listable
    try:
        written = rawnote.write_note(_note(), TODAY)
    finally:
        folder.chmod(0o700)

    assert any(str(folder) in warning for warning in written.warnings)


def test_an_unreadable_subfolder_is_reported(work):
    folder = work / "raw" / "notes" / "filed"
    folder.mkdir(parents=True)
    folder.chmod(0o000)
    try:
        written = rawnote.write_note(_note(), TODAY)
    finally:
        folder.chmod(0o700)

    assert any(str(folder) in warning for warning in written.warnings)


def test_a_failed_write_leaves_no_file(work, monkeypatch):
    real_open = type(work).open

    def full_disk(path: Path, mode: str = "r", **kwargs: str) -> IO[str]:
        handle = real_open(path, mode, **kwargs)
        if mode == "x":

            def fail(_text: str) -> int:
                msg = "no space left on device"
                raise OSError(msg)

            handle.write = fail
        return handle

    monkeypatch.setattr(type(work), "open", full_disk)

    with pytest.raises(rawnote.NoteError, match="no space left"):
        rawnote.write_note(_note(), TODAY)

    assert list((work / "raw" / "notes").iterdir()) == []
