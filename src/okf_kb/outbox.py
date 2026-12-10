"""Write one session note to the outbox, for import into a knowledge base later.

The outbox is ``~/wiki-outbox/<bundle>/``, outside every knowledge base. That is
what lets ``kb-mcp`` offer a writing tool at all: the server reaches every
declared bundle from wherever it runs, so the writer takes a bundle *name* and
never a path, and refuses any target that resolves into a bundle.

This module reads bundles (their names, and the notes already imported, to
refuse a duplicate) and writes nothing inside one.
"""

from __future__ import annotations

import hashlib
import itertools
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from okf_kb import config
from okf_kb import frontmatter as fm

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import date

type SourceType = Literal["discussion", "technical", "experiment"]

#: Directory under the home folder holding one folder of notes per bundle.
OUTBOX_DIRNAME = "wiki-outbox"

#: Longest slug taken from a title.
SLUG_LENGTH = 50

# A producer holds no colon, which is what keeps `human:<id>` out: a note
# written through the tool must not claim a person as its author.
_AUTHOR_RE = re.compile(r"[^\s/:]+/\S+")


@dataclass(frozen=True)
class Note:
    """One fact to export, and the knowledge base it is meant for."""

    bundle: str
    title: str
    description: str
    body: str
    author: str
    source_type: SourceType
    tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class Written:
    """Where a note went.

    Attributes:
        path: The file that was created.
        origin_id: The hash that identifies this note's content.
        warnings: One line per existing note that could not be checked for a
            duplicate.

    """

    path: Path
    origin_id: str
    warnings: tuple[str, ...] = ()


class OutboxError(RuntimeError):
    """Raised when a note is refused or cannot be written."""


def write_note(note: Note, today: date) -> Written:
    """Validate a note and write it to its bundle's outbox folder.

    Args:
        note: The note to write.
        today: The date the note is filed under.

    Returns:
        The file written, its origin id and any warnings.

    Raises:
        OutboxError: If the bundle is not declared, a field is invalid, the
            outbox folder lies inside a knowledge base, the same note already
            exists or the file cannot be written.
        ConfigError: If the configuration is malformed or declares no bundle.

    """
    declared = config.resolve_roots([config.ALL_BUNDLES])
    bundle = _bundle(note.bundle, declared)
    _check_fields(note)
    folder = _folder(bundle.name, declared)
    stem = f"{today.isoformat()}-{_slug(note.title)}"
    origin_id = _origin_id(note)
    warnings = _refuse_duplicate(origin_id, (folder, bundle.config.raw / "notes"))
    text = fm.dumps(
        {
            "type": "note",
            "title": note.title,
            "description": note.description,
            "author": note.author,
            "date_added": today,
            "source_type": note.source_type,
            "tags": list(note.tags),
            "origin_id": origin_id,
        },
        f"\n# {note.title}\n\n{note.body.rstrip()}\n",
    )
    return Written(_create(folder, stem, text), origin_id, warnings)


def _bundle(name: str, declared: Sequence[config.Bundle]) -> config.Bundle:
    """Find a declared bundle by name.

    Args:
        name: The name the caller gave.
        declared: Every bundle in scope.

    Returns:
        The bundle of that name.

    Raises:
        OutboxError: If no bundle has the name, or the name could not be used as
            a folder name. A path is never accepted.

    """
    # The name becomes a folder name, and a quoted TOML key may hold anything.
    if name != ".." and Path(name).name == name:
        for bundle in declared:
            if bundle.name == name:
                return bundle
    known = ", ".join(sorted(b.name for b in declared))
    msg = f"unknown knowledge base {name!r}; known: {known}"
    raise OutboxError(msg)


def _check_fields(note: Note) -> None:
    """Refuse a blank or multi-line field and an author that is no actor id.

    Args:
        note: The note to check.

    Raises:
        OutboxError: Naming the first field that is invalid.

    """
    for key in ("title", "description", "body"):
        if not getattr(note, key).strip():
            msg = f"{key} must not be blank"
            raise OutboxError(msg)
    # A `---` line inside a frontmatter value would end the block early, and
    # the note could then no longer be read or recognised as a duplicate.
    one_line = [("title", note.title), ("description", note.description)]
    for key, value in [*one_line, *(("tags", tag) for tag in note.tags)]:
        if len(value.splitlines()) > 1:
            msg = f"{key} must be a single line"
            raise OutboxError(msg)
    if _AUTHOR_RE.fullmatch(note.author) is None:
        msg = (
            f"author {note.author!r} must have the form <producer>/<id>, for "
            f"example claude-code/<model id>"
        )
        raise OutboxError(msg)


def _folder(name: str, declared: Sequence[config.Bundle]) -> Path:
    """Locate a bundle's outbox folder and check that it is outside every bundle.

    Args:
        name: A declared bundle name.
        declared: Every bundle in scope.

    Returns:
        The folder, with symlinks resolved. It may not exist yet.

    Raises:
        OutboxError: If the folder lies inside a knowledge base.

    """
    folder = (Path.home() / OUTBOX_DIRNAME / name).resolve()
    # A zone may be a symlink to storage that no okf.toml encloses, so the walk
    # up from the folder is not enough on its own.
    zones = (zone.resolve() for b in declared for zone in (b.config.wiki, b.config.raw))
    if config.find_root(folder) is not None or any(
        folder.is_relative_to(zone) for zone in zones
    ):
        msg = (
            f"the outbox folder resolves to {folder}, inside a knowledge base; "
            f"nothing was written"
        )
        raise OutboxError(msg)
    return folder


def _slug(title: str) -> str:
    """Derive a file name slug from a title.

    Args:
        title: The note's title.

    Returns:
        Lower-case ASCII words joined by hyphens, at most :data:`SLUG_LENGTH`
        characters.

    Raises:
        OutboxError: If the title has no ASCII letter or digit.

    """
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore")
    words = re.sub(r"[^a-z0-9]+", "-", ascii_title.decode().lower()).strip("-")
    slug = words[:SLUG_LENGTH].rstrip("-")
    if not slug:
        msg = f"title {title!r} needs at least one ASCII letter or digit"
        raise OutboxError(msg)
    return slug


def _origin_id(note: Note) -> str:
    """Hash what makes two notes the same note.

    Args:
        note: The note.

    Returns:
        ``sha256:`` over the bundle, title and body, so that line endings and
        trailing whitespace make no difference.

    """
    parts = (
        "\n".join(line.rstrip() for line in text.splitlines()).rstrip()
        for text in (note.bundle, note.title, note.body)
    )
    return f"sha256:{hashlib.sha256(chr(0).join(parts).encode()).hexdigest()}"


def _refuse_duplicate(origin_id: str, folders: Sequence[Path]) -> tuple[str, ...]:
    """Refuse a note that one of the folders already holds.

    Args:
        origin_id: The new note's origin id.
        folders: Where a copy of it could be. A missing folder holds nothing.

    Returns:
        One warning per file that could not be read, since it might be the copy.

    Raises:
        OutboxError: Naming the file that already holds the note.

    """
    warnings: list[str] = []
    for folder in folders:
        # The listing below skips a folder it may not read, so ask first.
        try:
            os.scandir(folder).close()
        except FileNotFoundError:
            continue
        except OSError as exc:
            warnings.append(f"not checked for a duplicate: {folder}: {exc}")
            continue
        for path in fm.iter_markdown(folder):
            try:
                existing = fm.load(path).frontmatter.get("origin_id")
            except (fm.FrontmatterError, UnicodeDecodeError, OSError) as exc:
                warnings.append(f"not checked for a duplicate: {path}: {exc}")
                continue
            if existing == origin_id:
                msg = f"this note already exists: {path}"
                raise OutboxError(msg)
    return tuple(warnings)


def _create(folder: Path, stem: str, text: str) -> Path:
    """Write a new file, adding a number to the name when it is taken.

    Args:
        folder: The folder to write into, created when missing.
        stem: The file name without suffix.
        text: The file's content.

    Returns:
        The file created.

    Raises:
        OutboxError: If the folder or the file cannot be written.

    """
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for number in itertools.count(1):
            suffix = "" if number == 1 else f"-{number}"
            path = folder / f"{stem}{suffix}.md"
            try:
                # Exclusive mode, so nothing is ever overwritten.
                with path.open("x", encoding="utf-8") as handle:
                    try:
                        handle.write(text)
                        handle.flush()
                    except OSError:
                        # A cut-off note would later count as already written.
                        path.unlink()
                        raise
            except FileExistsError:
                continue
            return path
    except OSError as exc:
        msg = f"cannot write to {folder}: {exc}"
        raise OutboxError(msg) from exc
    raise AssertionError  # itertools.count never ends
