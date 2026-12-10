"""The one markdown link scanner and path resolver.

Wiki articles link to each other with ``[text](./path.md)`` links, and those
links are the actual graph of the wiki: the indexes only mirror the directory
layout. Link targets and OKF path fields resolve by the same rules (OKF §6), so
both live here.
"""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote

from okf_kb.core import frontmatter as fm

if TYPE_CHECKING:
    from okf_kb.core.frontmatter import Frontmatter

#: Matches ``[label](target)``, with the target in group 2. A trailing anchor and
#: an optional title are matched and dropped. A pure-anchor link such as
#: ``[x](#section)`` does not match. The pattern also matches the ``[alt](src)``
#: inside an image reference, which lets the broken-link check validate images.
#: A label may hold one image, so a linked badge ``[![alt](i.png)](a.md)`` matches
#: as a whole. :func:`targets` then scans that label again for the image.
LINK_RE = re.compile(
    r"\[((?:[^\[\]]|!\[[^\]]*\]\([^)]*\))*)\]"
    r"\(\s*([^)#\s]+)(?:#[^)\s]*)?(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)",
)

#: Matches a reference definition ``[label]: target``. Footnotes (``[^x]:``) do
#: not match. Only an optional title may follow the target, so a bibliography
#: line such as ``[1]: Vaswani et al., 2017`` is not read as a link.
REFERENCE_RE = re.compile(
    r"^ {0,3}\[(?!\^)[^\]]+\]:[ \t]*<?([^\s>#]+)(?:#[^\s>]*)?>?"
    r"[ \t]*(?:[\"'(].*)?$",
    re.MULTILINE,
)

_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_CODE_SPAN_RE = re.compile(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)")

#: A URI scheme or a protocol-relative prefix marks a value as external.
_EXTERNAL_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:|//")


@dataclass(frozen=True)
class Link:
    """One internal link, as written and as resolved.

    Attributes:
        raw: The target exactly as written in the markdown, for messages.
        target: The absolute path the link points at.

    """

    raw: str
    target: Path


def is_external(value: str) -> bool:
    """Whether a link target or path field is a URL rather than a path."""
    return _EXTERNAL_RE.match(value) is not None


def strip_code(text: str) -> str:
    """Remove fenced blocks and code spans, whose brackets are not links.

    Args:
        text: Markdown text.

    Returns:
        The prose, with each fenced block dropped and each code span emptied.

    """
    kept: list[str] = []
    fence = ""
    for line in text.split("\n"):
        marker = _FENCE_RE.match(line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
        elif marker and not (marker[1].startswith("`") and "`" in marker[2]):
            fence = marker[1]
        else:
            kept.append(_CODE_SPAN_RE.sub("", line))
    return "\n".join(kept)


def resolve(link: str, source_file: Path, wiki: Path) -> Path:
    """Resolve a link target or path field to an absolute path (OKF §6).

    Args:
        link: The value as written. Must not be external.
        source_file: The file the value appears in.
        wiki: The bundle root, which a leading ``/`` refers to.

    Returns:
        The path the value points at, with percent-encoding decoded. Symlinks
        are not followed, so a linked directory keeps its place in the bundle.

    """
    clean = unquote(link.split("#", 1)[0].split("?", 1)[0])
    if not clean:
        return source_file
    base = wiki if clean.startswith("/") else source_file.parent
    return Path(os.path.normpath(base / clean.lstrip("/")))


def exists(path: Path, root: Path | None = None) -> bool:
    """Whether a path exists with exactly this spelling.

    macOS volumes ignore case by default, so ``Path.exists`` accepts a link that
    breaks on Linux. OKF paths are case-sensitive.

    Args:
        path: An absolute, normalised path.
        root: A directory to stop at. Components above it are not the bundle's
            to spell, so a lower-case ``--wiki-dir /users/me/wiki`` still
            resolves, and the check lists only the directories below it.

    Returns:
        ``True`` when every component below ``root`` matches a directory entry.
        Unicode forms are normalised first, because macOS may list a name
        decomposed.

    """
    if not path.exists():
        return False
    for node in (path, *path.parents):
        if node in (node.parent, root):
            break
        wanted = unicodedata.normalize("NFC", node.name)
        try:
            names = [entry.name for entry in node.parent.iterdir()]
        except PermissionError:  # an unreadable ancestor cannot be checked
            break
        if wanted not in {unicodedata.normalize("NFC", name) for name in names}:
            return False
    return True


def source_path(
    resource: str,
    article: Path,
    wiki: Path,
    root: Path,
    *,
    legacy: bool,
) -> Path | None:
    """Locate the file a path field such as ``sources[].resource`` names.

    Args:
        resource: The value as written.
        article: Absolute path of the article declaring it.
        wiki: Absolute path of the bundle root.
        root: Absolute path of the directory holding ``okf.toml``.
        legacy: Whether the bundle predates OKF v0.3, whose paths without a
            leading ``/`` may be written from the bundle or repository root.

    Returns:
        ``None`` for a URL. Otherwise the file-relative reading, or in a legacy
        bundle the first root-relative reading that exists. The result may name
        a missing file.

    """
    if is_external(resource):
        return None
    primary = resolve(resource, article, wiki)
    if exists(primary) or not legacy or resource.startswith("/"):
        return primary
    bare = resource.split("#", 1)[0].split("?", 1)[0]
    for base in (wiki, root):
        for spelling in (bare, unquote(bare)):
            candidate = Path(os.path.normpath(base / spelling))
            if exists(candidate):
                return candidate
    return primary


def canonical_source(
    resource: str,
    article: Path,
    wiki: Path,
    root: Path,
    *,
    legacy: bool,
) -> str:
    """Name a source the same way whichever article declares it.

    Returns:
        The repository-relative POSIX path, for comparing and counting sources.
        A URL or a path outside the repository is returned as written.

    """
    path = source_path(resource, article, wiki, root, legacy=legacy)
    if path is None or not path.is_relative_to(root):
        return resource
    anchored = resource.startswith(("./", "../", "/"))
    if legacy and not anchored and not exists(path):
        # Nothing says which directory a bare path to a missing file started from.
        return resource
    return path.relative_to(root).as_posix()


def targets(text: str) -> list[str]:
    """Extract every internal link target, whatever it points at.

    Args:
        text: Markdown text.

    Returns:
        Inline targets in document order followed by reference definitions,
        duplicates kept, external targets and code removed.

    """
    prose = strip_code(text)
    found = _inline_targets(prose)
    found.extend(REFERENCE_RE.findall(prose))
    return [target for target in found if not is_external(target)]


def _inline_targets(prose: str) -> list[str]:
    """List inline targets, an image inside a link label before the link itself."""
    found: list[str] = []
    for label, target in LINK_RE.findall(prose):
        if "](" in label:
            found.extend(_inline_targets(label))
        found.append(target)
    return found


def internal_targets(text: str) -> list[str]:
    """Extract internal link targets that point at markdown files.

    Args:
        text: Markdown text.

    Returns:
        Each internal target ending in ``.md``, duplicates kept.

    """
    return [target for target in targets(text) if target.endswith(".md")]


def outgoing_in(text: str, md_file: Path, wiki: Path) -> tuple[Link, ...]:
    """Resolve the links in markdown text that has already been read.

    Args:
        text: The contents of ``md_file``.
        md_file: The file the text came from.
        wiki: The bundle root.

    Returns:
        One :class:`Link` per internal ``.md`` link, duplicates kept.

    """
    return tuple(
        Link(raw=raw, target=resolve(raw, md_file, wiki))
        for raw in internal_targets(text)
    )


def outgoing(md_file: Path, wiki: Path) -> tuple[Link, ...]:
    """Read a markdown file and resolve its links to other markdown files.

    Args:
        md_file: The file to scan.
        wiki: The bundle root.

    Returns:
        One :class:`Link` per internal ``.md`` link, duplicates kept.

    """
    return outgoing_in(md_file.read_text(encoding="utf-8"), md_file, wiki)


def _page_link(
    value: str,
    article: Path,
    wiki: Path,
    root: Path,
    *,
    legacy: bool,
) -> Link | None:
    """Resolve one path field to an existing markdown file inside the wiki."""
    path = source_path(value, article, wiki, root, legacy=legacy)
    if (
        path is None
        or path.suffix != ".md"
        or not path.is_relative_to(wiki)
        or not exists(path, wiki)
    ):
        return None
    return Link(raw=value, target=path)


def path_field_targets(
    frontmatter: Frontmatter,
    article: Path,
    wiki: Path,
    root: Path,
    *,
    legacy: bool,
) -> list[Link]:
    """Resolve the path fields of an article to the pages they name (OKF §6.4).

    Args:
        frontmatter: The article's parsed frontmatter.
        article: Absolute path of the article.
        wiki: Absolute path of the bundle root.
        root: Absolute path of the directory holding ``okf.toml``.
        legacy: Whether the bundle predates OKF v0.3. See :func:`source_path`.

    Returns:
        One :class:`Link` per value that names an existing markdown file inside
        the wiki. A URL, a missing file, a file outside the wiki and a source
        such as ``raw/paper.md`` yield nothing.

    """
    found = (
        _page_link(value, article, wiki, root, legacy=legacy)
        for value in fm.path_field_values(frontmatter)
    )
    return [link for link in found if link is not None]


def superseded_target(
    frontmatter: Frontmatter,
    article: Path,
    wiki: Path,
    root: Path,
    *,
    legacy: bool,
) -> Link | None:
    """Resolve ``superseded_by`` alone, which is the only field search follows.

    Returns:
        The replacement page, or ``None`` when the field is blank or names
        nothing :func:`path_field_targets` would accept.

    """
    value = fm.superseded_by_value(frontmatter)
    if value is None:
        return None
    return _page_link(value, article, wiki, root, legacy=legacy)
