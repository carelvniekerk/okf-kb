"""Check a wiki against OKF v0.3 and report each finding with a level.

The rules follow the reference validator, ``skills/okf-generate/scripts/
validate.py`` in ``open-knowledge-format/open-knowledge-format`` at commit
``527e81a`` (Apache-2.0), whose rule codes they reuse. They were written from
reading it, and no code or text was copied. okf-kb decides the levels: only a
finding of level ``error`` fails ``kb-health``, and some rows the validator
reports as warnings are errors here, because okf-kb's own skills write those
values and an invalid one is most likely a bug in a skill.

A bundle that predates v0.3 skips the reserved-file rules and has every other
error downgraded to a warning, because a v0.2 bundle legitimately holds values
that v0.3 rejects.

The rule functions take text and parsed frontmatter and touch no file, so a test
can call one with a string. :func:`check_wiki` is the one function that reads.
"""

from __future__ import annotations

import dataclasses
import itertools
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from okf_kb.core import article, links
from okf_kb.core import frontmatter as fm
from okf_kb.maintain import okf

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path


class Level(StrEnum):
    """How serious a finding is. Only ``ERROR`` fails ``kb-health``."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True)
class Finding:
    """One problem in one file.

    Attributes:
        level: How serious it is.
        code: The rule's code, such as ``E007``.
        path: The file, relative to the bundle root once :func:`check_wiki`
            returns it.
        line: The line, where the rule knows it.
        message: What is wrong, for a person.

    """

    level: Level
    code: str
    path: Path
    line: int | None
    message: str


@dataclass(frozen=True)
class Context:
    """What every concept rule reads: the file once, parsed once."""

    path: Path
    text: str
    frontmatter: fm.Frontmatter
    body: str
    legacy: bool

    def strict(self) -> Level:
        """Return the level of a rule that is an error in a 0.3 bundle."""
        return Level.WARNING if self.legacy else Level.ERROR

    def finding(self, level: Level, code: str, message: str) -> Finding:
        """Build a finding for this file."""
        return Finding(level, code, self.path, None, message)


type Rule = Callable[[Context], Iterable[Finding]]

#: Keys that OKF v0.3 defines on a concept (§4.1, §5, §10).
SPEC_KEYS: frozenset[str] = frozenset(
    {
        "type",
        "title",
        "description",
        "resource",
        "tags",
        "sources",
        "usage_window",
        "generated",
        "verified",
        fm.STATUS,
        fm.SUPERSEDED_BY,
        "stale_after",
        fm.COMPUTATION,
        "runtime",
        fm.EXECUTOR,
        fm.ATTESTER,
        "parameters",
    },
)

_STATUSES = frozenset({"draft", "stable", "deprecated"})
_LOG_HEADING = re.compile(r"^## \d{4}-\d{2}-\d{2}\s*$")
_FOOTNOTE = re.compile(r"\[\^([^\]\s]+)\]")


def _mappings(value: Any) -> list[dict[str, Any]]:  # noqa: ANN401
    """Return the mapping entries of a list field, accepting one item (§11.2)."""
    return [entry for entry in fm.as_list(value) if isinstance(entry, dict)]


def _timestamps(data: fm.Frontmatter) -> list[tuple[str, Any]]:
    """List every timestamp value (§5) with the name of its key."""
    found: list[tuple[str, Any]] = [("stale_after", data.get("stale_after"))]
    generated = data.get("generated")
    if isinstance(generated, dict):
        found.append(("generated.at", generated.get("at")))
    found.extend(
        ("verified[].at", e.get("at")) for e in _mappings(data.get("verified"))
    )
    found.extend(
        ("sources[].last_modified", e.get("last_modified"))
        for e in _mappings(data.get("sources"))
    )
    window = data.get("usage_window")
    if isinstance(window, dict):
        found.extend(
            (f"usage_window.{edge}", window.get(edge)) for edge in ("from", "to")
        )
    return [(key, value) for key, value in found if not fm.is_blank(value)]


def rule_duplicate_keys(ctx: Context) -> Iterable[Finding]:
    """E007: frontmatter repeats a key (§4)."""
    return [
        ctx.finding(ctx.strict(), "E007", f"frontmatter repeats the key {key!r}")
        for key in fm.duplicate_keys(ctx.text)
    ]


def rule_timestamps(ctx: Context) -> Iterable[Finding]:
    """W101: a timestamp does not parse, or a date-time has no offset (§5)."""
    return [
        ctx.finding(
            ctx.strict(),
            "W101",
            f"{key} is not a date or a date-time with an offset: {value!r}",
        )
        for key, value in _timestamps(ctx.frontmatter)
        if fm.as_instant(value) is None
    ]


def rule_actors(ctx: Context) -> Iterable[Finding]:
    """W103: an identity field is not an actor (§7)."""
    data = ctx.frontmatter
    values: list[tuple[str, Any]] = []
    generated = data.get("generated")
    if isinstance(generated, dict):
        values.append(("generated.by", generated.get("by")))
    values.extend(
        ("verified[].by", e.get("by")) for e in _mappings(data.get("verified"))
    )
    values.extend(
        ("sources[].author", e.get("author")) for e in _mappings(data.get("sources"))
    )
    return [
        ctx.finding(ctx.strict(), "W103", f"{key} is not an actor: {value!r}")
        for key, value in values
        if isinstance(value, str) and value.strip() and not okf.is_actor(value)
    ]


def rule_status(ctx: Context) -> Iterable[Finding]:
    """W105 and W123: an unknown status, or ``superseded_by`` on a live page (§5.4)."""
    status = ctx.frontmatter.get(fm.STATUS)
    found: list[Finding] = []
    if not fm.is_blank(status) and str(status).strip() not in _STATUSES:
        found.append(
            ctx.finding(
                Level.WARNING,
                "W105",
                f"status {status!r} is not draft, stable or deprecated",
            ),
        )
    if not fm.is_blank(ctx.frontmatter.get(fm.SUPERSEDED_BY)) and (
        str(status).strip() != "deprecated"
    ):
        found.append(
            ctx.finding(
                Level.WARNING,
                "W123",
                "superseded_by has a meaning only with status: deprecated",
            ),
        )
    return found


def rule_required_keys(ctx: Context) -> Iterable[Finding]:
    """W102, W104 and W106: an entry without its required key (§5.1, §5.2)."""
    data = ctx.frontmatter
    found: list[Finding] = []
    generated = data.get("generated")
    if not fm.is_blank(generated) and (
        not isinstance(generated, dict) or fm.is_blank(generated.get("by"))
    ):
        found.append(ctx.finding(Level.WARNING, "W102", "generated has no by"))
    found.extend(
        ctx.finding(
            Level.WARNING,
            "W104",
            f"a verified entry needs by and at, so it does not count: {event!r}",
        )
        for event in fm.as_list(data.get("verified"))
        if not isinstance(event, dict)
        or any(fm.is_blank(event.get(key)) for key in ("by", "at"))
    )
    found.extend(
        ctx.finding(
            Level.WARNING,
            "W106",
            f"a sources entry has no resource: {entry!r}",
        )
        for entry in _mappings(data.get("sources"))
        if fm.is_blank(entry.get("resource"))
    )
    return found


def rule_footnotes(ctx: Context) -> Iterable[Finding]:
    """W108: a hyphenated footnote label names no ``sources[].id`` (§5.1)."""
    ids = {str(e.get("id")) for e in _mappings(ctx.frontmatter.get("sources"))}
    labels = dict.fromkeys(_FOOTNOTE.findall(links.strip_code(ctx.body)))
    return [
        ctx.finding(
            Level.WARNING,
            "W108",
            f"footnote [^{label}] matches no sources[].id",
        )
        for label in labels
        if "-" in label and label not in ids
    ]


def rule_stale(ctx: Context) -> Iterable[Finding]:
    """I-stale: the page is past its ``stale_after`` (§5.5)."""
    if article.standing(ctx.frontmatter).freshness != article.FRESH_STALE:
        return []
    expiry = ctx.frontmatter.get("stale_after")
    return [ctx.finding(Level.INFO, "I-stale", f"stale since {expiry}")]


def rule_extension_keys(ctx: Context) -> Iterable[Finding]:
    """I-ext: an extension key without the ``x-`` prefix (§4.1)."""
    return [
        ctx.finding(
            Level.INFO,
            "I-ext",
            f"the extension key {key!r} has no x- prefix",
        )
        for key in ctx.frontmatter
        if key not in SPEC_KEYS
        and key not in okf.KNOWN_EXTENSION_KEYS
        and not str(key).startswith("x-")
    ]


def rule_superseded_events(ctx: Context) -> Iterable[Finding]:
    """I-superseded: a verification is older than the content (§5.3)."""
    generated = ctx.frontmatter.get("generated")
    changed = (
        fm.as_instant(generated.get("at")) if isinstance(generated, dict) else None
    )
    if changed is None:
        return []
    found: list[Finding] = []
    for event in _mappings(ctx.frontmatter.get("verified")):
        checked = fm.as_instant(event.get("at"))
        if checked is not None and checked < changed:
            found.append(
                ctx.finding(
                    Level.INFO,
                    "I-superseded",
                    f"the check by {event.get('by')!r} predates the content, "
                    "so it does not count",
                ),
            )
    return found


#: The concept rules, run in this order. A new rule is one function here.
RULES: tuple[Rule, ...] = (
    rule_duplicate_keys,
    rule_timestamps,
    rule_actors,
    rule_status,
    rule_required_keys,
    rule_footnotes,
    rule_stale,
    rule_extension_keys,
    rule_superseded_events,
)


def check_concept(path: Path, text: str, wiki: Path, *, legacy: bool) -> list[Finding]:
    """Run every concept rule over one article.

    Args:
        path: The article.
        text: Its whole text.
        wiki: The wiki root.
        legacy: Whether the bundle predates OKF v0.3.

    Returns:
        The findings. Frontmatter that does not parse gives one ``E002`` finding
        and no other, and no rule raises on a field of the wrong shape.

    """
    del wiki  # the rules read text only; kept for a rule that resolves a path
    try:
        data, body = fm.parse(text)
    except fm.FrontmatterError as exc:
        return [Finding(Level.ERROR, "E002", path, None, str(exc))]
    ctx = Context(path=path, text=text, frontmatter=data, body=body, legacy=legacy)
    # Read through the module, so that a rule appended to RULES is run.
    return [finding for rule in RULES for finding in rule(ctx)]


def _has_frontmatter(text: str) -> bool:
    return text.split("\n", 1)[0].strip() == fm.DELIMITER


def check_index(path: Path, text: str, wiki: Path, *, legacy: bool) -> list[Finding]:
    """Check an index file: no frontmatter below the root, a quoted root version.

    Args:
        path: The index file.
        text: Its whole text.
        wiki: The wiki root, which tells the root index from the others.
        legacy: Whether the bundle predates OKF v0.3.

    Returns:
        ``E004`` for frontmatter in a subdirectory index (skipped in a legacy
        bundle), and ``W117`` for a root ``okf_version`` that is not a string.

    """
    if path.parent != wiki:
        if legacy or not _has_frontmatter(text):
            return []
        return [
            Finding(
                Level.ERROR,
                "E004",
                path,
                1,
                "an index file below the bundle root has frontmatter",
            ),
        ]
    try:
        data, _ = fm.parse(text)
    except fm.FrontmatterError as exc:
        return [Finding(Level.ERROR, "E002", path, None, str(exc))]
    version = data.get("okf_version")
    if fm.is_blank(version) or isinstance(version, str):
        return []
    level = Level.WARNING if legacy else Level.ERROR
    return [
        Finding(
            level,
            "W117",
            path,
            None,
            f'quote okf_version as a string, such as "0.3"; found {version!r}',
        ),
    ]


def check_log(path: Path, text: str, *, legacy: bool) -> list[Finding]:
    """Check ``log.md``: no frontmatter, ``## YYYY-MM-DD`` headings, newest first.

    Args:
        path: The log file.
        text: Its whole text.
        legacy: Whether the bundle predates OKF v0.3, which skips every rule.

    Returns:
        ``E006``, ``E005`` and ``W118`` findings, all errors.

    """
    if legacy:
        return []
    found: list[Finding] = []
    if _has_frontmatter(text):
        found.append(Finding(Level.ERROR, "E006", path, 1, "log.md has frontmatter"))
    dates: list[str] = []
    for number, line in enumerate(text.split("\n"), start=1):
        if not line.startswith("## "):
            continue
        if _LOG_HEADING.match(line):
            dates.append(line[3:13])
            continue
        found.append(
            Finding(
                Level.ERROR,
                "E005",
                path,
                number,
                f"a log heading must be ## YYYY-MM-DD, found {line.strip()!r}",
            ),
        )
    if any(newer < older for newer, older in itertools.pairwise(dates)):
        found.append(
            Finding(Level.ERROR, "W118", path, None, "log dates are not newest first"),
        )
    return found


def check_wiki(wiki: Path, root: Path, *, legacy: bool) -> list[Finding]:
    """Check every file of a wiki, reading each one once.

    Args:
        wiki: The wiki root.
        root: The bundle root, which finding paths are made relative to.
        legacy: Whether the bundle predates OKF v0.3.

    Returns:
        Every finding, in file order, with paths relative to ``root``.

    """
    findings: list[Finding] = []
    for path in fm.iter_markdown(wiki):
        text = path.read_text(encoding="utf-8")
        if article.is_index_filename(path.name):
            found = check_index(path, text, wiki, legacy=legacy)
        elif path.name == "log.md":
            found = check_log(path, text, legacy=legacy)
        elif fm.is_article(path):
            found = check_concept(path, text, wiki, legacy=legacy)
        else:
            continue
        rel = path.relative_to(root) if path.is_relative_to(root) else path
        findings.extend(dataclasses.replace(f, path=rel) for f in found)
    return findings
