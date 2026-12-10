"""Write the wiki's ``log.md`` in the OKF v0.3 form (§9).

Date headings run newest first, and each entry is one list item under its date.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import TYPE_CHECKING, Annotated

import typer

from okf_kb.core import article, config

if TYPE_CHECKING:
    from pathlib import Path

#: Entry types and the emoji each one carries.
TYPES: dict[str, str] = {
    "ingest": "📥",
    "compile": "📚",
    "qa": "❓",
    "lint": "🩺",
    "verify": "✅",
    "transcribe": "✍️",
    "init": "🏗️",
    "refactor": "🔀",
}

TITLE = "# 📜 Operations Log"

_DATE_HEADING = re.compile(r"^## (\d{4}-\d{2}-\d{2})\s*$")
_OLD_HEADING = re.compile(r"^## \[(\d{4}-\d{2}-\d{2})\]\s*(.*)$")


def format_entry(
    kind: str,
    title: str,
    lines: list[str],
    emoji: str | None = None,
) -> str:
    """Render one entry as a list item with an indented body.

    Args:
        kind: Entry type, such as ``compile``.
        title: One-line summary.
        lines: Body lines, which may hold their own Markdown lists.
        emoji: Overrides the type's usual emoji. ``""`` writes none, which keeps
            an old heading that had no emoji as it was.

    Returns:
        The item without a trailing newline.

    """
    mark = TYPES.get(kind, "") if emoji is None else emoji
    head = " ".join(
        part for part in (f"* **{kind.capitalize()}**:", mark, title) if part
    )
    body = "\n".join(f"  {line}".rstrip() for line in "\n".join(lines).split("\n"))
    return _trim_body(f"{head}\n{body}")


def _old_entry(match: re.Match[str]) -> tuple[str, str]:
    """Turn an old-form heading into its date and one rendered list item."""
    date, rest = match[1], match[2]
    head, bar, title = rest.partition("|")
    words = head.split() if bar else []
    emoji = words[0] if len(words) > 1 else ""
    kind = words[-1] if words else "update"
    return date, format_entry(kind, (title if bar else rest).strip(), [], emoji)


def _parse(text: str) -> tuple[list[str], dict[str, list[str]], dict[str, list[str]]]:
    """Split a log into its preamble, old-form entries and new-form entries.

    Returns:
        The lines before the first dated heading, the old entries by date in file
        order, and the new-form items by date in file order.

    Raises:
        ValueError: If a ``##`` heading is in neither form, or a dated section
            holds text outside a list item.

    """
    preamble: list[str] = []
    old: dict[str, list[str]] = {}
    new: dict[str, list[str]] = {}
    state: tuple[str, str] | None = None  # ("old" or "new", date)

    for number, line in enumerate(text.split("\n"), start=1):
        if match := _OLD_HEADING.match(line):
            date, entry = _old_entry(match)
            old.setdefault(date, []).append(entry)
            state = ("old", date)
        elif match := _DATE_HEADING.match(line):
            new.setdefault(match[1], [])
            state = ("new", match[1])
        elif line.startswith("## "):
            msg = f"line {number}: unrecognised heading {line!r}"
            raise ValueError(msg)
        elif state is None:
            preamble.append(line)
        elif state[0] == "old":
            old[state[1]][-1] += "\n" + f"  {line}".rstrip()
        elif line.startswith(("* ", "- ")):
            new[state[1]].append(line.rstrip())
        elif not line.strip() or line.startswith((" ", "\t")):
            if new[state[1]]:
                new[state[1]][-1] += "\n" + line.rstrip()
        else:
            msg = f"line {number}: text outside a list item: {line!r}"
            raise ValueError(msg)
    return preamble, old, new


def convert(text: str) -> str:
    """Rewrite a log in the pre-0.3 form, keeping any entry already converted.

    The old form has one ``## [YYYY-MM-DD] emoji type | Title`` heading per
    entry, oldest first. Preamble lines that describe that form are dropped,
    as is a trailing horizontal rule.

    Args:
        text: The whole log.

    Returns:
        The log with one heading per date, newest first. Converting a converted
        log returns it unchanged.

    Raises:
        ValueError: If a ``##`` heading is in neither form, or a dated section
            holds text outside a list item.

    """
    preamble, old, new = _parse(text)
    kept = [line for line in preamble if "## [" not in line]
    head = "\n".join(kept).strip()
    head = re.sub(r"\n*^---$", "", head, flags=re.MULTILINE).strip() or TITLE

    blocks = [head]
    for date in sorted(old.keys() | new.keys(), reverse=True):
        # Entries still in the old form were appended later, newest at the end.
        entries = [*reversed(old.get(date, [])), *new.get(date, [])]
        items = "\n\n".join(_trim_body(entry) for entry in entries)
        blocks.append(f"## {date}\n\n{items}")
    return "\n\n".join(blocks) + "\n"


def _trim_body(entry: str) -> str:
    """Leave exactly one blank line between an item's head and its body."""
    head, _, body = entry.rstrip().partition("\n")
    body = body.strip("\n")
    # The blank line stops Markdown from running the title into the first sentence.
    return f"{head}\n\n{body}" if body else head


def insert(text: str, date: str, entry: str) -> str:
    """Place an entry at the top of its date section, creating the section.

    Args:
        text: A log in the 0.3 form.
        date: ``YYYY-MM-DD``.
        entry: The output of :func:`format_entry`.

    Returns:
        The new log. Existing lines are unchanged.

    Raises:
        ValueError: If the log still holds old-form headings.

    """
    lines = text.rstrip("\n").split("\n")
    if any(_OLD_HEADING.match(line) for line in lines):
        msg = "log.md is in the pre-0.3 form; run kb-upgrade first"
        raise ValueError(msg)

    for index, line in enumerate(lines):
        match = _DATE_HEADING.match(line)
        if match is None or match[1] > date:
            continue
        if match[1] == date:
            rest = lines[index + 1 :]
            while rest and not rest[0].strip():
                rest.pop(0)
            merged = [*lines[: index + 1], "", entry, "", *rest]
        else:
            merged = [*lines[:index], f"## {date}", "", entry, "", *lines[index:]]
        return "\n".join(merged).rstrip("\n") + "\n"

    return "\n".join(lines).rstrip("\n") + f"\n\n## {date}\n\n{entry}\n"


app = typer.Typer(help="Maintain the wiki's operations log.")


@app.callback()
def callback() -> None:
    """Keep ``add`` as a subcommand."""


@app.command()
def add(
    kind: Annotated[str, typer.Option("--type", help="Entry type.")],
    title: Annotated[str, typer.Option("--title", help="One-line summary.")],
    line: Annotated[
        list[str] | None,
        typer.Option("--line", help="A body line. Repeatable."),
    ] = None,
    date: Annotated[
        str | None,
        typer.Option("--date", help="YYYY-MM-DD. Defaults to today."),
    ] = None,
) -> None:
    """Add one entry to the log of the enclosing bundle.

    Raises:
        BadParameter: If the type or date is not recognised.
        Exit: With status 1 when the bundle or its log is in an older format.

    """
    if kind not in TYPES:
        msg = f"expected one of {', '.join(TYPES)}, got {kind!r}"
        raise typer.BadParameter(msg, param_hint="--type")
    try:
        day = dt.date.fromisoformat(date) if date else dt.date.today()  # noqa: DTZ011
    except ValueError as exc:
        msg = f"expected YYYY-MM-DD, got {date!r}"
        raise typer.BadParameter(msg, param_hint="--date") from exc

    cfg = config.load()
    log: Path = cfg.wiki / "log.md"
    try:
        article.require_current(cfg)
        raw = log.read_text(encoding="utf-8", newline="") if log.is_file() else ""
        crlf = "\r\n" in raw
        text = raw.replace("\r\n", "\n") if raw else f"{TITLE}\n"
        updated = insert(text, day.isoformat(), format_entry(kind, title, line or []))
        if crlf:
            updated = updated.replace("\n", "\r\n")
    except (ValueError, config.ConfigError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(updated, encoding="utf-8", newline="")
    typer.echo(f"Added a {kind} entry to {log}")
