"""Shared YAML frontmatter parsing and serialisation for the knowledge base.

This module is the single place where frontmatter is read and written.
Every other tool must go through it rather than hand-rolling regexes.

The previous regex-based parsers could not represent nested structures, which
blocks the OKF v0.2 ``sources`` provenance family (a list of mappings). They
also disagreed with one another on whitespace and quoting, so the same article
parsed differently depending on which tool read it.

Round-trip fidelity is deliberate but partial: key order, unicode, bare dates
and the inline ``tags`` flow style are preserved, but comments are not. YAML
comments are not representable in the parsed mapping, so anything that must
survive a rewrite belongs in a key, not a comment.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import yaml

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

type Frontmatter = dict[str, Any]

DELIMITER = "---"

#: The frontmatter keys that other modules read by name. They are defined here so
#: that this module stays the one place that knows which keys carry a path (§6.2)
#: and ``article`` the one that reads ``status`` (§5.4).
STATUS = "status"
SUPERSEDED_BY = "superseded_by"
COMPUTATION = "computation"
EXECUTOR = "executor"
ATTESTER = "attester"

#: Keys serialised as an inline flow sequence (``[a, b, c]``) rather than a
#: block list. Matches the existing hand-written convention in ``wiki/`` and in
#: the meeting notes under ``raw/``, whose ``attendees`` lists are written
#: inline. Keeping them inline means rewriting frontmatter does not churn every
#: meeting note into a block list.
FLOW_SEQUENCE_KEYS: frozenset[str] = frozenset({"tags", "attendees"})

#: Keys whose scalar value must always be quoted, because YAML would otherwise
#: coerce them to a non-string type. ``arxiv: 2104.09864`` parses as a float and
#: silently loses its identity as an identifier.
FORCE_QUOTED_KEYS: frozenset[str] = frozenset(
    {"arxiv", "okf_version", "kb_format", "converted_sha256"},
)


#: Structural files reserved by OKF (§8, §9). They carry no frontmatter and are
#: not concepts, so every article-level check must skip them.
RESERVED_FILENAMES: frozenset[str] = frozenset({"index.md", "INDEX.md", "log.md"})


class FrontmatterError(ValueError):
    """Raised when a frontmatter block is present but cannot be parsed."""


def is_article(path: Path) -> bool:
    """Whether a wiki file counts as an article.

    The single exclusion rule shared by every tool, so they cannot drift into
    disagreeing about what the wiki contains — they previously did, which is why
    ``kb-stats`` reported 29 articles where ``kb-health`` saw 27.

    Args:
        path: Path to a file inside the wiki directory.

    Returns:
        ``True`` for markdown files other than the reserved structural files
        (``INDEX.md``, ``log.md``) and partials (names beginning with ``_``).

    """
    return (
        path.suffix == ".md"
        and path.name not in RESERVED_FILENAMES
        and not path.name.startswith("_")
    )


def iter_markdown(wiki: Path) -> Iterator[Path]:
    """List every markdown file of a wiki, in sorted order.

    Files and directories whose names start with ``.`` below ``wiki`` are not
    part of the bundle (OKF §3.2 rule 4), so an editor's ``.obsidian/`` folder
    is skipped. A dot directory above ``wiki`` does not count.

    Args:
        wiki: The wiki directory, or any directory scanned by the same rule.

    Yields:
        Each ``.md`` path, index and log files included.

    """
    for path in sorted(wiki.rglob("*.md")):
        if not any(part.startswith(".") for part in path.relative_to(wiki).parts):
            yield path


def iter_articles(wiki: Path) -> Iterator[Path]:
    """List a wiki's articles: :func:`iter_markdown` filtered by :func:`is_article`.

    Args:
        wiki: The wiki directory.

    Yields:
        Each article path, in sorted order.

    """
    yield from (path for path in iter_markdown(wiki) if is_article(path))


#: YAML 1.2 core schema scalars (OKF §4). PyYAML implements YAML 1.1, which
#: reads ``yes`` as a boolean and ``0123`` as octal.
_YAML12_RESOLVERS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "tag:yaml.org,2002:bool",
        re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
        "tTfF",
    ),
    (
        "tag:yaml.org,2002:int",
        re.compile(r"^(?:[-+]?[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+)$"),
        "-+0123456789",
    ),
    (
        "tag:yaml.org,2002:float",
        re.compile(
            r"^(?:[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?"
            r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$",
        ),
        "-+0123456789.",
    ),
)

_REPLACED_TAGS = frozenset(tag for tag, _, _ in _YAML12_RESOLVERS)


class _Loader(yaml.SafeLoader):
    """SafeLoader that types scalars by the YAML 1.2 core schema.

    The timestamp resolver stays, because OKF requires consumers to accept
    native YAML timestamps as well as quoted ones.
    """


_Loader.yaml_implicit_resolvers = {
    first: [(tag, rx) for tag, rx in resolvers if tag not in _REPLACED_TAGS]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
for _tag, _pattern, _first in _YAML12_RESOLVERS:
    _Loader.add_implicit_resolver(_tag, _pattern, list(_first))


def _construct_int(loader: _Loader, node: yaml.ScalarNode) -> int:
    value = loader.construct_scalar(node)
    return int(value, {"0o": 8, "0x": 16}.get(value[:2], 10))


def _construct_timestamp(loader: _Loader, node: yaml.ScalarNode) -> Any:  # noqa: ANN401
    """Read a timestamp, keeping an impossible one such as 2026-13-40 as text."""
    try:
        return loader.construct_yaml_timestamp(node)
    except AttributeError, ValueError:
        return loader.construct_scalar(node)


_Loader.add_constructor("tag:yaml.org,2002:int", _construct_int)
_Loader.add_constructor("tag:yaml.org,2002:timestamp", _construct_timestamp)


class _FlowList(list):
    """A list marked for inline flow-style serialisation."""


class _QuotedStr(str):
    """A string marked for forced double-quoted serialisation."""

    __slots__ = ()


class _Dumper(yaml.SafeDumper):
    """SafeDumper that preserves the knowledge base's formatting conventions."""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:  # noqa: FBT001, FBT002, ARG002
        """Indent block sequences under their parent key.

        PyYAML defaults to writing list items flush with the parent key, which
        is legal YAML but does not match the existing hand-written articles.
        """
        return super().increase_indent(flow=flow, indentless=False)


_Dumper.add_representer(
    _FlowList,
    lambda dumper, data: dumper.represent_sequence(
        "tag:yaml.org,2002:seq",
        data,
        flow_style=True,
    ),
)
_Dumper.add_representer(
    _QuotedStr,
    lambda dumper, data: dumper.represent_scalar(
        "tag:yaml.org,2002:str",
        data,
        style='"',
    ),
)


def _represent_datetime(dumper: _Dumper, data: dt.datetime) -> yaml.ScalarNode:
    """Write a date-time in the RFC 3339 form OKF §5 requires.

    PyYAML writes ``2026-08-16 21:50:00+00:00``, which has a space where the
    spec needs ``T``. A value without an offset stays without one, because
    inventing a time zone would change what the article claims.
    """
    text = data.isoformat()
    if text.endswith("+00:00"):
        text = text.removesuffix("+00:00") + "Z"
    return dumper.represent_scalar("tag:yaml.org,2002:timestamp", text)


_Dumper.add_representer(dt.datetime, _represent_datetime)
# Quote any string that a YAML 1.2 reader would type as a number.
for _tag, _pattern, _first in _YAML12_RESOLVERS:
    if _tag != "tag:yaml.org,2002:bool":
        _Dumper.add_implicit_resolver(_tag, _pattern, list(_first))


@dataclass
class Document:
    """A markdown document split into its frontmatter and body."""

    frontmatter: Frontmatter = field(default_factory=dict)
    body: str = ""
    path: Path | None = None

    @property
    def has_frontmatter(self) -> bool:
        """Whether the document carried a frontmatter block."""
        return bool(self.frontmatter)

    def to_text(self) -> str:
        """Serialise back to full markdown text."""
        return dumps(self.frontmatter, self.body)


def _split(text: str) -> tuple[str | None, str]:
    """Split raw text into the frontmatter block and the body.

    Returns ``(None, text)`` when no leading frontmatter delimiter is present.
    """
    if not text.startswith(DELIMITER):
        return None, text

    lines = text.split("\n")
    # The opening delimiter must be a line of its own, not e.g. a `---` rule
    # immediately followed by content.
    if lines[0].strip() != DELIMITER:
        return None, text

    for index in range(1, len(lines)):
        if lines[index].strip() == DELIMITER:
            block = "\n".join(lines[1:index])
            body = "\n".join(lines[index + 1 :])
            return block, body

    # An opening delimiter with no closing delimiter is malformed, not absent.
    msg = "unterminated frontmatter block: no closing '---' found"
    raise FrontmatterError(msg)


def parse(text: str) -> tuple[Frontmatter, str]:
    """Parse markdown text into ``(frontmatter, body)``.

    Args:
        text: The full contents of a markdown file.

    Returns:
        A tuple of the parsed frontmatter mapping and the remaining body. When
        the document has no frontmatter block, the mapping is empty and the body
        is the input unchanged.

    Raises:
        FrontmatterError: If a frontmatter block is present but is not valid
            YAML, or does not parse to a mapping, or is unterminated.

    """
    block, body = _split(text)
    if block is None:
        return {}, body

    if not block.strip():
        return {}, body

    try:
        data = yaml.load(block, Loader=_Loader)  # noqa: S506
    except (yaml.YAMLError, ValueError) as exc:
        msg = f"invalid YAML in frontmatter: {exc}"
        raise FrontmatterError(msg) from exc

    if data is None:
        return {}, body
    if not isinstance(data, dict):
        msg = f"frontmatter must be a mapping, got {type(data).__name__}"
        raise FrontmatterError(msg)

    return data, body


def _prepare(value: Any, key: str | None = None) -> Any:  # noqa: ANN401
    """Recursively mark values for style-preserving serialisation."""
    if key in FORCE_QUOTED_KEYS and isinstance(value, str):
        return _QuotedStr(value)
    if isinstance(value, dict):
        return {k: _prepare(v, k) for k, v in value.items()}
    if isinstance(value, list):
        items = [_prepare(item) for item in value]
        return _FlowList(items) if key in FLOW_SEQUENCE_KEYS else items
    return value


def dumps(frontmatter: Frontmatter, body: str) -> str:
    """Serialise frontmatter and body back into markdown text.

    Args:
        frontmatter: The frontmatter mapping. An empty mapping emits no block.
        body: The document body, excluding any frontmatter.

    Returns:
        The full markdown text, with a trailing newline.

    """
    if not frontmatter:
        return body

    prepared = {key: _prepare(value, key) for key, value in frontmatter.items()}
    block = yaml.dump(
        prepared,
        Dumper=_Dumper,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=10**6,
    ).rstrip("\n")

    return f"{DELIMITER}\n{block}\n{DELIMITER}\n{body}"


def load(path: Path) -> Document:
    """Read and parse a markdown file.

    Args:
        path: Path to the markdown file.

    Returns:
        The parsed document, with ``path`` populated.

    Raises:
        FrontmatterError: If the frontmatter block is malformed. The message is
            prefixed with the file path, since callers typically iterate over
            many files and need to know which one failed.

    """
    text = path.read_text(encoding="utf-8")
    try:
        frontmatter, body = parse(text)
    except FrontmatterError as exc:
        msg = f"{path}: {exc}"
        raise FrontmatterError(msg) from exc
    return Document(frontmatter=frontmatter, body=body, path=path)


def save(document: Document, path: Path | None = None) -> None:
    """Write a document back to disk.

    Args:
        document: The document to write.
        path: Target path. Defaults to the document's own ``path``.

    Raises:
        ValueError: If no path is available.

    """
    target = path or document.path
    if target is None:
        msg = "no path given and document has no path of its own"
        raise ValueError(msg)
    target.write_text(document.to_text(), encoding="utf-8")


def as_date(value: Any) -> dt.date | None:  # noqa: ANN401
    """Coerce a frontmatter value to a date.

    YAML parses bare ``YYYY-MM-DD`` into ``datetime.date`` but quoted values
    stay strings, so callers cannot assume either.

    Args:
        value: The raw frontmatter value.

    Returns:
        The corresponding date, or ``None`` if the value is absent or not a
        recognisable date.

    """
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str):
        try:
            return dt.date.fromisoformat(value.strip())
        except ValueError:
            return None
    return None


_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_DATETIME_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:\d{2})",
)


def is_blank(value: Any) -> bool:  # noqa: ANN401
    """Whether OKF §11.2 reads a value as an absent key."""
    return value is None or value in ("", [])


def as_list(value: Any) -> list[Any]:  # noqa: ANN401
    """Read a list field, accepting one item in place of a list (OKF §11.2)."""
    if is_blank(value):
        return []
    return value if isinstance(value, list) else [value]


def as_instant(value: Any) -> dt.datetime | None:  # noqa: ANN401
    """Read an OKF timestamp (§5) as an aware date-time.

    Args:
        value: A string or a native YAML date or date-time.

    Returns:
        The instant, with a date meaning 00:00 UTC. ``None`` when the value is
        absent, malformed or a date-time without an offset.

    """
    if isinstance(value, dt.datetime):
        return value if value.tzinfo else None
    if isinstance(value, dt.date):
        return dt.datetime.combine(value, dt.time(), dt.UTC)
    return _instant_from_text(value.strip()) if isinstance(value, str) else None


def _instant_from_text(text: str) -> dt.datetime | None:
    """Read a quoted OKF date or date-time, ``None`` when it is not one."""
    try:
        if _DATE_RE.fullmatch(text):
            return dt.datetime.combine(dt.date.fromisoformat(text), dt.time(), dt.UTC)
        if _DATETIME_RE.fullmatch(text):
            return dt.datetime.fromisoformat(text.upper())
    except ValueError:
        return None
    return None


def duplicate_keys(text: str) -> list[str]:
    """List the mapping keys that a frontmatter block declares twice (OKF §4).

    Parsing keeps the last value, so that one bad article does not stop an index
    run. ``kb-health`` calls this to report the fault.

    Args:
        text: The full contents of a markdown file.

    Returns:
        Each repeated key once, in document order. Empty when the block is
        absent or does not parse.

    """
    try:
        block, _ = _split(text)
        root = None if block is None else yaml.compose(block, Loader=_Loader)
    except FrontmatterError, yaml.YAMLError:
        return []

    found: dict[str, None] = {}
    pending: list[yaml.Node] = [] if root is None else [root]
    visited: set[int] = set()
    while pending:
        node = pending.pop(0)
        if id(node) in visited:  # an alias can point back at its own anchor
            continue
        visited.add(id(node))
        if isinstance(node, yaml.MappingNode):
            seen: set[tuple[str, str]] = set()
            for key, value in node.value:
                if isinstance(key, yaml.ScalarNode):
                    identity = (key.tag, key.value)
                    if identity in seen:
                        found[key.value] = None
                    seen.add(identity)
                pending.append(value)
        elif isinstance(node, yaml.SequenceNode):
            pending.extend(node.value)
    return list(found)


def source_resources(frontmatter: Frontmatter) -> list[str]:
    """Extract source paths, accepting both the OKF and legacy shapes.

    Reads OKF ``sources`` (a list of mappings with ``resource``) when present,
    and otherwise falls back to the legacy ``source_files`` string list. This
    lets tooling migrate ahead of the articles.

    Args:
        frontmatter: The parsed frontmatter mapping.

    Returns:
        Source paths in declaration order. Entries without a ``resource`` key
        are skipped.

    """
    sources = frontmatter.get("sources")
    if isinstance(sources, dict):  # one mapping stands for a list of one
        sources = [sources]
    if isinstance(sources, list):
        resources: list[str] = []
        for entry in sources:
            if isinstance(entry, dict) and entry.get("resource"):
                resources.append(str(entry["resource"]))
            elif isinstance(entry, str):
                resources.append(entry)
        return resources

    legacy = frontmatter.get("source_files")
    if isinstance(legacy, list):
        return [str(item) for item in legacy]
    return []


def superseded_by_value(frontmatter: Frontmatter) -> str | None:
    """Read the ``superseded_by`` path field (OKF §5.4).

    Args:
        frontmatter: The parsed frontmatter mapping.

    Returns:
        The value as a string, or ``None`` when it is absent or blank.

    """
    value = frontmatter.get(SUPERSEDED_BY)
    return None if is_blank(value) else str(value)


def _resource_of(entry: Any) -> str | None:  # noqa: ANN401
    """Read ``resource`` from a mapping, ignoring anything else."""
    if not isinstance(entry, dict):
        return None
    value = entry.get("resource")
    return None if is_blank(value) else str(value)


def path_field_values(frontmatter: Frontmatter) -> list[str]:
    """List the values of every field that holds a path (OKF §6.2).

    Args:
        frontmatter: The parsed frontmatter mapping.

    Returns:
        The values of ``resource``, ``sources[].resource``, ``computation``,
        ``executor.resource``, ``attester.resource`` and ``superseded_by``, in
        that order. Blank values and entries that are not mappings are skipped.

    """
    values: list[str | None] = [_resource_of(frontmatter)]
    values.extend(source_resources(frontmatter))
    computation = frontmatter.get(COMPUTATION)
    values.append(None if is_blank(computation) else str(computation))
    values.append(_resource_of(frontmatter.get(EXECUTOR)))
    values.append(_resource_of(frontmatter.get(ATTESTER)))
    values.append(superseded_by_value(frontmatter))
    return [value for value in values if value]
