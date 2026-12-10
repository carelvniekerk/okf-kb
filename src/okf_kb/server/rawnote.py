"""Add one session note to a knowledge base's ``<raw>/notes/``.

This is the one write ``kb-mcp`` makes, and the server reaches bundles from
wherever it runs. So the writer takes a name from the user config and never a
path, writes only into a bundle whose ``okf.toml`` opts in, and only creates a
file. It runs no git: ``/kb:compile`` lists the uncommitted note, asks and
commits it.
"""

from __future__ import annotations

import hashlib
import itertools
import re
import unicodedata
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from okf_kb.core import config
from okf_kb.core import frontmatter as fm

if TYPE_CHECKING:
    from datetime import date
    from pathlib import Path

type SourceType = Literal["discussion", "technical", "experiment"]

#: Folder of the raw zone that notes go into, as ``/kb-capture:capture`` uses.
NOTES_DIRNAME = "notes"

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


class NoteError(RuntimeError):
    """Raised when a note is refused or cannot be written."""


def write_note(note: Note, today: date) -> Written:
    """Validate a note and add it to its bundle's ``<raw>/notes/``.

    Args:
        note: The note to write.
        today: The date the note is filed under.

    Returns:
        The file written, its origin id and any warnings.

    Raises:
        NoteError: If the bundle takes no notes, a field is invalid, the notes
            folder is not where it should be, the same note already exists or
            the file cannot be written.
        ConfigError: If the user config does not name the bundle, or a
            configuration is malformed.

    """
    bundle = config.user_bundle(note.bundle)
    if not bundle.config.accepts_notes:
        msg = (
            f"{bundle.config.root / config.CONFIG_FILENAME} does not set "
            f"[bundle] accepts_notes = true, so {bundle.name!r} takes no notes"
        )
        raise NoteError(msg)
    _check_fields(note)
    folder = _folder(bundle.config)
    stem = f"{today.isoformat()}-{_slug(note.title)}"
    origin_id = _origin_id(note)
    warnings = _refuse_duplicate(origin_id, folder)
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


def _check_fields(note: Note) -> None:
    """Refuse a blank or multi-line field and an author that is no actor id.

    Args:
        note: The note to check.

    Raises:
        NoteError: Naming the first field that is invalid.

    """
    for key in ("title", "description", "body"):
        if not getattr(note, key).strip():
            msg = f"{key} must not be blank"
            raise NoteError(msg)
    # A `---` line inside a frontmatter value would end the block early, and
    # the note could then no longer be read or recognised as a duplicate.
    one_line = [("title", note.title), ("description", note.description)]
    for key, value in [*one_line, *(("tags", tag) for tag in note.tags)]:
        if len(value.splitlines()) > 1:
            msg = f"{key} must be a single line"
            raise NoteError(msg)
    if _AUTHOR_RE.fullmatch(note.author) is None:
        msg = (
            f"author {note.author!r} must have the form <producer>/<id>, for "
            f"example claude-code/<model id>"
        )
        raise NoteError(msg)


def _folder(cfg: config.Config) -> Path:
    """Locate a bundle's notes folder and check that it is where it claims to be.

    Args:
        cfg: The bundle's configuration.

    Returns:
        ``<raw>/notes``, resolved. It may not exist yet.

    Raises:
        NoteError: If the folder is a link, or lies outside the bundle, inside
            its wiki or inside another bundle.

    """
    root = cfg.root.resolve()
    folder = cfg.raw.resolve() / NOTES_DIRNAME
    # A shared wiki can ship a link, which would put the file somewhere that
    # neither the user nor compile looks.
    if (
        folder.resolve() != folder
        or not folder.is_relative_to(root)
        or folder.is_relative_to(cfg.wiki.resolve())
        or config.find_root(folder) != root
    ):
        msg = (
            f"{cfg.raw / NOTES_DIRNAME} resolves to {folder.resolve()}, which is "
            f"not the notes folder of this knowledge base; nothing was written"
        )
        raise NoteError(msg)
    return folder


def _slug(title: str) -> str:
    """Derive a file name slug from a title.

    Args:
        title: The note's title.

    Returns:
        Lower-case ASCII words joined by hyphens, at most :data:`SLUG_LENGTH`
        characters.

    Raises:
        NoteError: If the title has no ASCII letter or digit.

    """
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore")
    words = re.sub(r"[^a-z0-9]+", "-", ascii_title.decode().lower()).strip("-")
    slug = words[:SLUG_LENGTH].rstrip("-")
    if not slug:
        msg = f"title {title!r} needs at least one ASCII letter or digit"
        raise NoteError(msg)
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


def _refuse_duplicate(origin_id: str, folder: Path) -> tuple[str, ...]:
    """Refuse a note that the folder already holds, in it or below it.

    Args:
        origin_id: The new note's origin id.
        folder: The notes folder. A missing folder holds nothing.

    Returns:
        One warning per file that could not be read, since it might be the copy.

    Raises:
        NoteError: Naming the file that already holds the note.

    """
    # The listing below silently skips a folder it may not read, at any depth,
    # so walk the tree once to hear about those.
    unlisted: list[OSError] = []
    for _ in folder.walk(on_error=unlisted.append):
        pass
    warnings = [
        f"not checked for a duplicate: {exc.filename}: {exc}"
        for exc in unlisted
        if not isinstance(exc, FileNotFoundError)
    ]
    for path in fm.iter_markdown(folder):
        try:
            existing = fm.load(path).frontmatter.get("origin_id")
        except (fm.FrontmatterError, UnicodeDecodeError, OSError) as exc:
            warnings.append(f"not checked for a duplicate: {path}: {exc}")
            continue
        if existing == origin_id:
            msg = f"this note already exists: {path}"
            raise NoteError(msg)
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
        NoteError: If the folder or the file cannot be written.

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
        raise NoteError(msg) from exc
    raise AssertionError  # itertools.count never ends
