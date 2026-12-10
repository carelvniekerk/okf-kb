"""OKF v0.2 schema construction for wiki articles.

Builds the Open Knowledge Format frontmatter families from the repository's
existing metadata plus git history:

* provenance (§5.1) — ``sources``, replacing the legacy ``sources: <int>`` count
  and ``source_files`` string list with a list of mappings carrying ``id``,
  ``resource``, ``title``, ``author`` and ``last_modified``;
* trust (§5.2) — ``generated``, stamped with the producing model, timestamp and
  skill version;
* lifecycle (§5.4-5.5) — ``status`` and ``stale_after``.

The bundle root is ``wiki/`` and ``raw/`` sits outside it, so ``sources[].resource``
uses repo-root-relative paths rather than bundle-absolute ones. That keeps the
values byte-identical to the ``source_files`` entries they replace and stable
under article moves, at the cost of needing the repo root as the resolution base
— which the bundle-root index declares.

`verified` is deliberately never written here. Under §5.2 an absent ``verified``
key means *unverified*, which is the honest state for agent-written articles
that no human has signed off. Only an explicit human review may add it.
"""

from __future__ import annotations

import copy
import os
import re
from datetime import UTC
from html import unescape
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from okf_kb.core import article as article_model
from okf_kb.core import config, links
from okf_kb.core import frontmatter as fm
from okf_kb.maintain import gitmeta

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import date

#: Extension keys that okf-kb itself writes. OKF §4.1 asks for an ``x-`` prefix,
#: but these predate it, and ``kb-health`` does not report them.
KNOWN_EXTENSION_KEYS: frozenset[str] = frozenset(
    {"kb_format", "source_type", "date_added", "date_updated", "arxiv", "source_files"},
)

#: Canonical key order for a migrated article. OKF core first, then the trust
#: and lifecycle families, then provenance, then local extensions. Keys absent
#: from an article are simply skipped.
KEY_ORDER: tuple[str, ...] = (
    # OKF core (§4.1)
    "type",
    "title",
    "description",
    "tags",
    "resource",
    # OKF trust (§5.2)
    "generated",
    "verified",
    # OKF lifecycle (§5.4-5.5)
    fm.STATUS,
    "stale_after",
    # OKF provenance (§5.1)
    "sources",
    # local extensions, preserved under §11's tolerance of unknown keys
    "source_type",
    "date_added",
    "date_updated",
    "arxiv",
)

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_HEADING = re.compile(r"^#\s+(.+)$", re.MULTILINE)
#: Notion exports append a 32-character hex id to the filename stem.
_NOTION_SUFFIX = re.compile(r"\s+[0-9a-f]{32}$")
#: `kb-ingest arxiv` writes a `# arXiv: <id>` banner above the real title, so
#: the first heading in a fetched paper is never the paper's name.
_ARXIV_BANNER = re.compile(r"^arxiv:\s*[\d.v]+$", re.IGNORECASE)
#: Upper bound on a generated source id, to keep footnote keys typable.
_MAX_ID_LENGTH = 40

#: Qualifier appended when two sources in one article resolve to the same title.
#: Reading notes about a paper usually repeat the paper's own heading, so the
#: bare titles collide and give the reader nothing to choose between.
_ZONE_QUALIFIER: dict[str, str] = {
    "notes": "reading notes",
    "papers": "paper",
    "meetings": "meeting notes",
    "transcriptions": "transcription",
    "research": "research brief",
    "videos": "video",
    "clippings": "web clipping",
    "daily-briefs": "daily brief",
}


#: Leading key order for a normalised ``raw/`` reference file. Deliberately
#: shorter than :data:`KEY_ORDER`: ``raw/`` is OKF's *references* zone (§6.3), so
#: it carries just enough identity to be citable and is not held to full bundle
#: conformance. Every other key keeps its original relative position.
RAW_KEY_ORDER: tuple[str, ...] = (
    "type",
    "title",
    "description",
    "author",
    "date_added",
)

#: Document type for each ``raw/`` subdirectory, used only when the file does not
#: already declare one. Named after what the material *is*, not what a wiki
#: article made of it would be.
_RAW_TYPE_BY_ZONE: dict[str, str] = {
    "papers": "paper",
    "notes": "note",
    "documents": "document",
    "clippings": "clipping",
    "research": "research-brief",
    "transcriptions": "transcription",
    "daily-briefs": "daily-brief",
    "meetings": "meeting-log",
}

#: Compilation update strategy for each zone (see the `source_type` table in
#: CLAUDE.md). Daily briefs are classified ``meeting`` because they are
#: chronological logs of decisions and action items, which is the strategy that
#: label selects — not because they record a meeting.
_RAW_SOURCE_TYPE_BY_ZONE: dict[str, str] = {
    "meetings": "meeting",
    "daily-briefs": "meeting",
}

#: Fallback when a zone has no explicit entry above.
_DEFAULT_RAW_SOURCE_TYPE = "technical"

#: Headings written by an ingestion tool rather than by the document's author:
#: the ``# arXiv: <id>`` banner from ``kb-ingest arxiv`` and the bare ``# <id>``
#: that PDF extraction leaves when the paper's own title never became a heading.
_INGEST_BANNER = re.compile(r"^(arxiv:\s*)?\d{4}\.\d{4,5}(v\d+)?$", re.IGNORECASE)


#: An INDEX.md article entry: `- <emoji> [Title](./path.md) — one-line summary`.
_INDEX_ENTRY = re.compile(
    r"^-\s+\S+\s+\[([^\]]+)\]\(\./([^)]+\.md)\)\s+—\s+(.+?)\s*$",
    re.MULTILINE,
)


def descriptions_from_index(index_path: Path) -> dict[str, str]:
    """Harvest per-article one-line summaries from a hand-written INDEX.

    The existing INDEX entries are already the one-sentence descriptions OKF
    §4.1 recommends, written by hand and reviewed over time. Seeding
    ``description`` from them keeps the wording rather than inventing new
    summaries, and lets the index be regenerated from frontmatter afterwards.

    Args:
        index_path: Path to the INDEX file.

    Returns:
        A mapping from wiki-relative article path to its summary. Empty if the
        index does not exist.

    """
    if not index_path.is_file():
        return {}

    text = index_path.read_text(encoding="utf-8")
    found: dict[str, str] = {}
    for _title, path, summary in _INDEX_ENTRY.findall(text):
        # INDEX entries are rendered markdown, so entities and emphasis leak in.
        clean = unescape(summary).replace("**", "").strip()
        found[path] = clean
    return found


_ACTOR_RE = re.compile(r"[^\s/:]+/\S+|[A-Za-z][A-Za-z0-9+.-]*:\S+")
_MODEL_RE = re.compile(r"claude-[a-z0-9.-]+")
_TOP_KEY_RE = re.compile(r"^([A-Za-z_][\w-]*):")
_FIELD_RE = re.compile(r"^(\s*(?:-\s+)?)(resource|author|by):(\s+)(.+?)\s*$")


class FrontmatterEditError(ValueError):
    """Raised when frontmatter cannot be edited line by line without changing it."""


def is_actor(value: object) -> bool:
    """Say whether a value is an OKF actor id (§7).

    Args:
        value: Any frontmatter value.

    Returns:
        ``True`` for ``<producer>/<version>`` and ``<scheme>:<id>``, ``False`` for
        every other value, including a bare name and a non-string.

    """
    return isinstance(value, str) and _ACTOR_RE.fullmatch(value) is not None


def as_actor(value: str) -> str:
    """Put a recorded author into the OKF actor form (§7).

    Args:
        value: The author as recorded.

    Returns:
        ``process:claude`` for ``claude``, ``claude-code/<model>`` for a bare
        model name, and the value unchanged when it already is an actor or is not
        recognised.

    """
    if is_actor(value):
        return value
    if value == "claude":
        return "process:claude"
    if _MODEL_RE.fullmatch(value):
        return f"claude-code/{value}"
    return value


def non_actor_authors(data: fm.Frontmatter) -> list[str]:
    """List the identity values that are still not actors after :func:`as_actor`.

    Args:
        data: Parsed frontmatter.

    Returns:
        Each ``author``, ``generated.by`` and ``sources[].author`` string that
        :func:`is_actor` rejects, in document order.

    """
    candidates: list[object] = [data.get("author")]
    generated = data.get("generated")
    if isinstance(generated, dict):
        candidates.append(generated.get("by"))
    candidates.extend(
        entry.get("author")
        for entry in fm.as_list(data.get("sources"))
        if isinstance(entry, dict)
    )
    return [
        value
        for value in candidates
        if isinstance(value, str) and not is_actor(as_actor(value))
    ]


def relative_resource(resource: str, page: Path, cfg: config.Config) -> str:
    """Rewrite a source path relative to the page that declares it.

    Also repairs a path whose depth went wrong because the page moved: leading
    ``./`` and ``../`` segments are dropped and the rest is looked up from the
    repository root.

    Args:
        resource: The value as written.
        page: The declaring article, as an absolute path.
        cfg: The bundle's configuration.

    Returns:
        The percent-encoded relative path. A URL, a ``/`` path and a value whose
        file cannot be found come back unchanged.

    """
    if links.is_external(resource) or resource.startswith("/"):
        return resource
    # A fragment or query rides along unchanged: only the path part is looked up.
    cut = re.search(r"[#?]", resource)
    bare, suffix = (
        (resource, "")
        if cut is None
        else (
            resource[: cut.start()],
            resource[cut.start() :],
        )
    )
    path = links.source_path(bare, page, cfg.wiki, cfg.root, legacy=True)
    if path is None or not links.exists(path):
        tail = re.sub(r"^(?:\.{1,2}/)+", "", bare)
        path = links.source_path(tail, page, cfg.wiki, cfg.root, legacy=True)
        if path is None or not links.exists(path):
            return resource
    return quote(Path(os.path.relpath(path, page.parent)).as_posix()) + suffix


def _expected(
    data: fm.Frontmatter,
    resource: Callable[[str], str],
    *,
    actors: bool,
) -> fm.Frontmatter:
    """Say what the frontmatter must parse to after the line edits."""
    wanted = copy.deepcopy(data)
    if actors and isinstance(wanted.get("author"), str):
        wanted["author"] = as_actor(wanted["author"])
    generated = wanted.get("generated")
    if actors and isinstance(generated, dict) and isinstance(generated.get("by"), str):
        generated["by"] = as_actor(generated["by"])
    for entry in fm.as_list(wanted.get("sources")):
        if not isinstance(entry, dict):
            continue
        if isinstance(entry.get("resource"), str):
            entry["resource"] = resource(entry["resource"])
        if actors and isinstance(entry.get("author"), str):
            entry["author"] = as_actor(entry["author"])
    return wanted


def _line_edit(top: str, name: str, indent: str) -> bool | None:
    """Say which edit a frontmatter line gets: ``True`` actor, ``False`` path."""
    if top == "sources" and name == "resource":
        return False
    if (
        (top == "sources" and name == "author")
        or (top == "generated" and name == "by")
        or (top == name == "author" and not indent)
    ):
        return True
    return None


def rewrite_frontmatter(
    text: str,
    resource: Callable[[str], str],
    *,
    actors: bool = True,
) -> str:
    """Normalise actors and source paths, one line at a time.

    Args:
        text: A whole markdown file.
        resource: Maps an old source path to the new one.
        actors: Whether to put authors into the actor form as well. ``False``
            changes the source paths and nothing else.

    Returns:
        The file with only the affected frontmatter lines changed.

    Raises:
        FrontmatterEditError: If the edited block does not parse to the expected
            data, which happens with flow-style or multi-line values.

    """
    crlf = text.count("\r\n")
    if crlf and crlf != text.count("\n"):
        msg = "mixed line endings; make them all the same by hand first"
        raise FrontmatterEditError(msg)
    # A file written with CRLF keeps it. The edit works on LF text and the
    # endings go back afterwards, so that no body line changes.
    text = text.replace("\r\n", "\n")
    data, _ = fm.parse(text)
    if not data:
        return text.replace("\n", "\r\n") if crlf else text

    lines = text.split("\n")
    top = ""
    for index in range(1, len(lines)):
        line = lines[index]
        if line.strip() == fm.DELIMITER:
            break
        if key := _TOP_KEY_RE.match(line):
            top = key[1]
        match = _FIELD_RE.match(line)
        if match is None:
            continue
        indent, name, gap, written = match.groups()
        kind = _line_edit(top, name, indent)
        if kind is None or (kind and not actors):
            continue
        change = as_actor if kind else resource
        quoting = written[0] if written[0] in "\"'" else ""
        old = written[1:-1] if quoting else written
        new = change(old)
        if new != old:
            lines[index] = f"{indent}{name}:{gap}{quoting}{new}{quoting}"

    updated = "\n".join(lines)
    if fm.parse(updated)[0] != _expected(data, resource, actors=actors):
        msg = "frontmatter cannot be edited line by line; fix it by hand first"
        raise FrontmatterEditError(msg)
    return updated.replace("\n", "\r\n") if crlf else updated


def source_id(resource: str, taken: set[str] | None = None) -> str:
    """Derive a stable, readable id for a source.

    Ids key per-claim footnotes (``[^fa2-paper]``) to ``sources[].id``, so they
    need to be human-typable as well as unique within the article.

    Args:
        resource: The source path, e.g. ``raw/papers/2307.08691.md``.
        taken: Ids already used in this article. A numeric suffix is appended on
            collision. Mutated in place when supplied.

    Returns:
        A kebab-case id unique within ``taken``.

    Examples:
        >>> source_id("raw/papers/2307.08691.md")
        '2307-08691'
        >>> source_id("raw/meetings/2026-08-04-ccep-kpi-discussion.md")
        '2026-08-04-ccep-kpi-discussion'

    """
    stem = resource.rsplit("/", 1)[-1].removesuffix(".md")
    stem = _NOTION_SUFFIX.sub("", stem)
    slug = _NON_ALNUM.sub("-", stem.lower()).strip("-") or "source"
    if len(slug) > _MAX_ID_LENGTH:
        # Trim back to the last word boundary so the id stays readable rather
        # than ending mid-word.
        head = slug[:_MAX_ID_LENGTH]
        boundary = head.rfind("-")
        slug = (head[:boundary] if boundary > 0 else head).rstrip("-")

    if taken is None:
        return slug

    candidate = slug
    counter = 2
    while candidate in taken:
        candidate = f"{slug}-{counter}"
        counter += 1
    taken.add(candidate)
    return candidate


def source_title(resource: str, root: Path) -> str:
    """Derive a human-readable title for a source.

    Prefers the source's own frontmatter ``title``, then its first H1 heading,
    then a prettified filename.

    Args:
        resource: Repo-relative source path.
        root: Repository root, used to resolve ``resource``.

    Returns:
        A display title. Never empty.

    """
    path = root / resource
    if path.is_file():
        try:
            doc = fm.load(path)
        except fm.FrontmatterError:
            doc = None
        if doc is not None:
            declared = doc.frontmatter.get("title")
            if isinstance(declared, str) and declared.strip():
                return declared.strip()
            for heading in _HEADING.finditer(doc.body):
                candidate = heading.group(1).strip()
                if candidate and not _ARXIV_BANNER.match(candidate):
                    return candidate

    stem = resource.rsplit("/", 1)[-1].removesuffix(".md")
    return _NOTION_SUFFIX.sub("", stem).strip() or resource


def source_zone(resource: str, raw_name: str) -> str:
    """Return the raw-zone subdirectory a source lives in.

    Args:
        resource: Repo-relative source path.
        raw_name: Directory name of the raw zone, from the bundle's config, so a
            bundle that calls its sources ``notes/`` still resolves zones.

    Returns:
        The zone name, or an empty string for files directly under the raw zone.

    """
    parts = resource.split("/")
    if len(parts) >= 3 and parts[0] == raw_name:  # noqa: PLR2004
        return parts[1]
    return ""


def source_author(resource: str, root: Path, raw_name: str) -> str | None:
    """Name the model that wrote a source, when its creation commit says so.

    Git records who committed a file and not who wrote it, so the only evidence
    of an agent author is the model trailer on the commit that created the
    file. Nothing is inferred from the source's directory, because a guessed
    author reads as a fact in the trust signal.

    Args:
        resource: Repo-relative source path.
        root: Repository root.
        raw_name: Directory name of the raw zone, which bounds rename tracking.

    Returns:
        The model's OKF actor id, or ``None`` when the creation commit names no
        model or the file has no history.

    """
    sha = gitmeta.creation_commit(Path(resource), zone=raw_name, cwd=root)
    if sha is None:
        return None
    model = gitmeta.commit_info(sha, cwd=root).model
    return as_actor(model) if model else None


def build_sources(
    frontmatter: fm.Frontmatter,
    root: Path,
    raw_name: str,
    *,
    article: Path | None = None,
    wiki_name: str = "wiki",
) -> list[dict[str, Any]]:
    """Build the OKF ``sources`` list from an article's existing metadata.

    Args:
        frontmatter: The article's current frontmatter. Read via
            :func:`okf_kb.core.frontmatter.source_resources`, so both the
            legacy ``source_files`` and an already-migrated ``sources`` work.
        root: Repository root.
        raw_name: Directory name of the raw zone.
        article: Repo-relative path of the declaring article. With it, each
            ``resource`` is written relative to that page and percent-encoded
            (OKF §6). Without it, the repo-relative path is kept.
        wiki_name: Directory name of the wiki zone, for the legacy lookups.

    Returns:
        A list of OKF source mappings in the original declaration order.

    """
    taken: set[str] = set()
    entries: list[dict[str, Any]] = []
    repo_paths: list[str] = []
    page = None if article is None else root / article
    wiki = root / wiki_name

    for declared in fm.source_resources(frontmatter):
        # Everything below looks the file up from the repository root, whatever
        # form the declaration took.
        resource = (
            declared
            if page is None
            else links.canonical_source(declared, page, wiki, root, legacy=True)
        )
        written = declared
        if page is not None and not links.is_external(resource):
            written = quote(
                Path(os.path.relpath(root / resource, page.parent)).as_posix(),
            )
        entry: dict[str, Any] = {
            "id": source_id(resource, taken),
            "resource": written,
            "title": source_title(resource, root),
        }
        author = source_author(resource, root, raw_name)
        if author:
            entry["author"] = author
        modified = gitmeta.last_modified(Path(resource), cwd=root)
        if modified:
            # A real date object serialises bare (`2026-04-07`), matching the
            # existing `date_added` / `date_updated` style rather than quoting.
            entry["last_modified"] = fm.as_date(modified) or modified
        entries.append(entry)
        repo_paths.append(resource)

    _disambiguate_titles(entries, repo_paths, raw_name)
    return entries


def _disambiguate_titles(
    entries: list[dict[str, Any]],
    repo_paths: list[str],
    raw_name: str,
) -> None:
    """Qualify duplicate source titles in place with their zone's role.

    Args:
        entries: Source mappings, each with ``title``.
        repo_paths: The repo-relative path of each entry, in the same order.
        raw_name: Directory name of the raw zone.

    """
    counts: dict[str, int] = {}
    for entry in entries:
        counts[entry["title"]] = counts.get(entry["title"], 0) + 1

    for entry, path in zip(entries, repo_paths, strict=True):
        if counts[entry["title"]] < 2:  # noqa: PLR2004
            continue
        qualifier = _ZONE_QUALIFIER.get(source_zone(path, raw_name))
        if qualifier:
            entry["title"] = f"{entry['title']} ({qualifier})"


def build_generated(article: Path, root: Path, wiki_name: str) -> dict[str, Any] | None:
    """Build the OKF ``generated`` block for an article from git history.

    Args:
        article: Repo-relative path to the article.
        root: Repository root.
        wiki_name: Directory name of the wiki zone, which bounds rename tracking.

    Returns:
        A mapping with ``by``, ``at`` and (where known) ``skill`` and ``commit``,
        or ``None`` if the article has no git history.

    """
    prov = gitmeta.provenance(article, zone=wiki_name, cwd=root)
    if prov is None:
        return None

    block: dict[str, Any] = {}
    if prov.commit.model:
        block["by"] = as_actor(prov.commit.model)
    # OKF §5.2 shows `at` as ISO 8601 UTC. Normalised to `Z` so timestamps are
    # comparable across articles regardless of the committer's local offset.
    block["at"] = (
        prov.commit.date.astimezone(UTC)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    if prov.skill_ref:
        block["skill"] = prov.skill_ref
    block["commit"] = prov.commit.sha
    return block


def reorder(frontmatter: fm.Frontmatter) -> fm.Frontmatter:
    """Return the frontmatter with keys in the canonical OKF-first order.

    Keys not listed in :data:`KEY_ORDER` are preserved and appended after the
    known ones, in their original relative order.

    Args:
        frontmatter: The mapping to reorder.

    Returns:
        A new mapping with the same contents in canonical order.

    """
    ordered = {key: frontmatter[key] for key in KEY_ORDER if key in frontmatter}
    for key, value in frontmatter.items():
        if key not in ordered:
            ordered[key] = value
    return ordered


def migrate(  # noqa: PLR0913 (zone names are required keywords)
    document: fm.Document,
    article: Path,
    root: Path,
    description: str | None = None,
    *,
    wiki_name: str,
    raw_name: str,
) -> fm.Document:
    """Migrate one article's frontmatter to the OKF v0.2 shape.

    Replaces the ``sources`` integer count and ``source_files`` list with the
    OKF ``sources`` family, stamps ``generated`` from git history, defaults
    ``status`` to ``stable``, and reorders keys canonically. Existing values are
    not overwritten, so re-running is idempotent.

    Args:
        document: The parsed article.
        article: Repo-relative path to the article, used for git lookups.
        root: Repository root.
        description: One-sentence summary for OKF ``description``. Ignored when
            the article already declares one.
        wiki_name: Directory name of the wiki zone.
        raw_name: Directory name of the raw zone.

    Returns:
        A new document with migrated frontmatter and an unchanged body.

    """
    data = dict(document.frontmatter)

    if description and "description" not in data:
        data["description"] = description

    if "title" not in data:
        heading = _HEADING.search(document.body)
        if heading:
            data["title"] = heading.group(1).strip()

    if "resource" not in data and data.get("arxiv"):
        # The canonical URI of the underlying asset (OKF §4.1). For a paper
        # summary that is the arXiv abstract page.
        data["resource"] = f"https://arxiv.org/abs/{data['arxiv']}"

    # Hand-written ids, titles and authors live in an existing list of mappings,
    # and rebuilding it from the bare resource paths would drop them.
    declared = data.get("sources")
    keeps_sources = (
        isinstance(declared, list)
        and bool(declared)
        and all(isinstance(entry, dict) for entry in declared)
    )
    if not keeps_sources:
        sources = build_sources(
            data,
            root,
            raw_name,
            article=article,
            wiki_name=wiki_name,
        )
        if sources:
            data["sources"] = sources
        else:
            data.pop("sources", None)
    data.pop("source_files", None)

    if "generated" not in data:
        generated = build_generated(article, root, wiki_name)
        if generated:
            data["generated"] = generated

    data.setdefault(fm.STATUS, article_model.DEFAULT_STATUS)

    return fm.Document(
        frontmatter=reorder(data),
        body=document.body,
        path=document.path,
    )


def raw_type(resource: str, raw_name: str) -> str | None:
    """Derive the document type for a ``raw/`` file from its zone.

    Args:
        resource: Repo-relative source path, e.g. ``raw/papers/2307.08691.md``.
        raw_name: Directory name of the raw zone.

    Returns:
        The type name, or ``None`` for a zone with no mapping (including files
        directly under ``raw/``), where the caller must supply one.

    Examples:
        >>> raw_type("raw/papers/2307.08691.md", "raw")
        'paper'
        >>> raw_type("raw/notes/vllm-mac-installation.md", "raw")
        'note'

    """
    return _RAW_TYPE_BY_ZONE.get(source_zone(resource, raw_name))


def raw_source_type(resource: str, raw_name: str) -> str:
    """Derive the compilation update strategy for a ``raw/`` file from its zone.

    Args:
        resource: Repo-relative source path.
        raw_name: Directory name of the raw zone.

    Returns:
        One of ``technical``, ``discussion``, ``experiment`` or ``meeting``.

    """
    return _RAW_SOURCE_TYPE_BY_ZONE.get(
        source_zone(resource, raw_name),
        _DEFAULT_RAW_SOURCE_TYPE,
    )


def raw_title(body: str) -> str | None:
    """Extract a document's own title from its body.

    Ingestion tools prepend a provenance banner above the real title, so the
    first heading in a fetched paper names the arXiv id rather than the paper.
    Those headings are skipped.

    Args:
        body: The document body, excluding frontmatter.

    Returns:
        The first heading that is not an ingestion banner, or ``None`` when the
        document has no usable heading and the caller must supply a title.

    """
    for heading in _HEADING.finditer(body):
        candidate = heading.group(1).strip()
        if candidate and not _INGEST_BANNER.match(candidate):
            return candidate
    return None


def creation_date(resource: str, root: Path, raw_name: str) -> date | None:
    """Find the date a ``raw/`` file first entered the repository.

    Args:
        resource: Repo-relative source path.
        root: Repository root.
        raw_name: Directory name of the raw zone.

    Returns:
        The creating commit's date, or ``None`` when the path has no history in
        the ``raw/`` zone.

    """
    sha = gitmeta.creation_commit(Path(resource), zone=raw_name, cwd=root)
    if sha is None:
        return None
    return gitmeta.commit_info(sha, cwd=root).date.date()


def strip_self_reference(frontmatter: fm.Frontmatter, resource: str) -> bool:
    """Drop provenance keys that name the file as its own source.

    Several ``raw/`` files were written from the wiki article template and
    inherited a ``sources: 1`` / ``source_files: [<itself>]`` pair. A source is
    not its own source, and leaving the pair in place makes
    ``kb-provenance map`` report the file as feeding itself.

    A ``sources`` count with no ``source_files`` list is left alone: on the
    research briefs it counts the external works consulted, which is real
    provenance rather than a self-reference.

    Args:
        frontmatter: The mapping to clean, mutated in place.
        resource: Repo-relative path of the file the mapping belongs to.

    Returns:
        ``True`` if anything was removed.

    """
    declared = frontmatter.get("source_files")
    if not isinstance(declared, list) or not declared:
        return False
    if any(str(entry) != resource for entry in declared):
        return False

    del frontmatter["source_files"]
    frontmatter.pop("sources", None)
    return True


def reorder_raw(frontmatter: fm.Frontmatter) -> fm.Frontmatter:
    """Return the frontmatter with the raw-reference identity keys first.

    Args:
        frontmatter: The mapping to reorder.

    Returns:
        A new mapping holding the same items, with :data:`RAW_KEY_ORDER` leading
        and every other key following in its original relative order.

    """
    ordered = {key: frontmatter[key] for key in RAW_KEY_ORDER if key in frontmatter}
    for key, value in frontmatter.items():
        if key not in ordered:
            ordered[key] = value
    return ordered


def migrate_raw(  # noqa: PLR0913 (zone names are required keywords)
    document: fm.Document,
    resource: str,
    root: Path,
    title: str | None = None,
    description: str | None = None,
    *,
    raw_name: str,
) -> fm.Document:
    """Normalise one ``raw/`` reference file's frontmatter.

    Gives every source the minimum identity needed to cite it — what it is, what
    it is called, what it contains, who produced it and when — and removes the
    self-referencing provenance pair. Existing values always win, so re-running
    is idempotent and no hand-written metadata is overwritten.

    The body is returned untouched.

    Args:
        document: The parsed source file.
        resource: Repo-relative path to the file, used for zone lookups and git
            archaeology.
        root: Repository root.
        title: Title to use when the file declares none in its frontmatter.
            Overrides the body heading, which lets the caller correct the cases
            where extraction picks up LaTeX cruft or a mid-document heading.
        description: One-sentence summary of what the document contains.
            Ignored when the file already declares one.
        raw_name: Directory name of the raw zone.

    Returns:
        A new document with normalised frontmatter and an unchanged body.

    """
    data = dict(document.frontmatter)
    strip_self_reference(data, resource)

    if "type" not in data:
        derived_type = raw_type(resource, raw_name)
        if derived_type:
            data["type"] = derived_type

    if "title" not in data:
        derived_title = title or raw_title(document.body)
        if derived_title:
            data["title"] = derived_title

    if description and "description" not in data:
        data["description"] = description

    if "author" not in data:
        author = source_author(resource, root, raw_name)
        if author:
            data["author"] = author

    if "date_added" not in data:
        added = creation_date(resource, root, raw_name)
        if added:
            data["date_added"] = added

    data.setdefault("source_type", raw_source_type(resource, raw_name))

    return fm.Document(
        frontmatter=reorder_raw(data),
        body=document.body,
        path=document.path,
    )


def render_sources_section(sources: list[dict[str, Any]], article: Path) -> str:
    """Render the body ``## Sources`` list from the OKF ``sources`` array.

    Used when creating a new article. It is deliberately NOT used to rewrite
    existing ones: several articles carry per-source annotations explaining what
    each source contributed, and nest a ``### Bibliography`` subsection of
    published work beneath the heading. Both hold information frontmatter does
    not, so regenerating over them would lose content. ``check_sources_listed``
    in :mod:`okf_kb.maintain.health` enforces agreement instead.

    Note this is *provenance* — which files in this knowledge base the article
    was compiled from. It is not a bibliography: several articles additionally
    carry numbered ``[^N]`` footnotes citing published work, which is a separate
    system and is deliberately left alone.

    Args:
        sources: The article's ``sources`` frontmatter array.
        article: Repo-relative path to the article, used to compute link depth.

    Returns:
        The complete section including its heading, ending in a newline.

    """
    depth = len(article.parent.parts)
    prefix = "../" * depth

    lines = ["## Sources", ""]
    for entry in sources:
        resource = str(entry.get("resource", ""))
        title = str(entry.get("title") or resource)
        # A file-relative or external resource is already a usable link target,
        # and a bare repo-relative one needs the climb to the repository root.
        anchored = resource.startswith(("./", "../", "/")) or links.is_external(
            resource,
        )
        href = resource if anchored else prefix + quote(resource)
        lines.append(f"- [{title}]({href})")
    lines.append("")
    return "\n".join(lines)
