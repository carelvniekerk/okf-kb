"""Full-text BM25 search over one or more wikis, with tag and type filters.

Several bundles can be in scope at once. They are searched as one corpus with
one BM25 index rather than one index each merged afterwards, so document
frequencies are computed jointly and a score from one bundle is comparable
with a score from another.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

# Typer resolves these annotations at runtime to parse CLI arguments, so
# Path cannot move into a type-checking block.
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import typer

from okf_kb.core import article, config, frontmatter, links
from okf_kb.core.article import CURRENT_STATUSES, split_emoji
from okf_kb.core.frontmatter import iter_articles

if TYPE_CHECKING:
    from collections.abc import Sequence

app = typer.Typer(help="Search the knowledge base wiki.")


class Field(StrEnum):
    """Which part of each article BM25 indexes."""

    BODY = "body"
    TITLE = "title"


#: Frontmatter ``status`` value that marks an article as superseded.
DEPRECATED_STATUS = "deprecated"


def source_count(fm: dict[str, Any]) -> int:
    """Count the sources an article declares.

    The ``sources`` key carries a plain integer in the legacy shape and a list
    of source mappings in the OKF shape, so callers cannot assume either.

    Args:
        fm: The parsed frontmatter mapping.

    Returns:
        The number of declared sources, or ``0`` when the key is absent or of an
        unrecognised type.

    """
    sources = fm.get("sources")
    if isinstance(sources, bool):
        return 0
    if isinstance(sources, int):
        return sources
    if isinstance(sources, (list, tuple)):
        return len(sources)
    return 0


def _split(text: str) -> tuple[dict[str, Any], str]:
    """Split markdown into frontmatter and body, tolerating malformed blocks."""
    try:
        return frontmatter.parse(text)
    except frontmatter.FrontmatterError:
        return {}, text


def parse_frontmatter(text: str) -> dict:
    """Extract the search-relevant frontmatter fields from a markdown document.

    Args:
        text: The full contents of a markdown file.

    Returns:
        A mapping with ``tags`` (list of strings), ``type``, ``date_added``,
        ``sources`` (a count, see :func:`source_count`), ``status`` (the raw
        value, see :func:`okf_kb.core.article.read_status`), ``tier`` and
        ``freshness``, and the parsed ``frontmatter`` itself. A document with no
        parsable frontmatter yields empty/``None`` values and a source count of
        ``0``.

    """
    fm, _ = _split(text)

    declared = frontmatter.as_list(fm.get("tags"))
    tags = [str(t).strip() for t in declared if not frontmatter.is_blank(t)]

    article_type = fm.get("type")
    date_added = fm.get("date_added")
    standing = article.standing(fm)

    return {
        "tags": tags,
        "type": str(article_type) if article_type is not None else None,
        "date_added": str(date_added) if date_added is not None else None,
        "sources": source_count(fm),
        frontmatter.STATUS: article.read_status(fm),
        "tier": standing.tier,
        "freshness": standing.freshness,
        "frontmatter": fm,
    }


def strip_frontmatter(text: str) -> str:
    """Remove YAML frontmatter from markdown text before indexing.

    Args:
        text: The full contents of a markdown file.

    Returns:
        The body with any leading frontmatter block removed.

    """
    _, body = _split(text)
    return body


def _display_fields(text: str, md_file: Path) -> tuple[str, str | None]:
    """Read the title and description an agent needs to judge a hit.

    Args:
        text: The full contents of the article.
        md_file: The article's path, whose stem stands in for a missing title.

    Returns:
        The title with any leading emoji removed, and the description or
        ``None``.

    """
    fm, _ = _split(text)
    title = fm.get("title")
    raw_title = title if isinstance(title, str) and title.strip() else md_file.stem
    description = fm.get("description")
    return (
        split_emoji(raw_title)[1],
        description.strip() if isinstance(description, str) else None,
    )


def load_documents(
    bundles: Sequence[config.Bundle],
) -> list[tuple[Path, str, str, dict]]:
    """Load every article of every bundle in scope, parsing frontmatter.

    Args:
        bundles: The bundles to read.

    Returns:
        One ``(path, bundle name, raw text, metadata)`` tuple per article, in
        bundle order and then path order. The metadata is
        :func:`parse_frontmatter`'s, plus ``rel`` (the wiki-relative POSIX
        path), ``title`` and ``description``.

    """
    docs = []
    for bundle in bundles:
        wiki = bundle.config.wiki
        for md_file in iter_articles(wiki):
            text = md_file.read_text(encoding="utf-8")
            meta = parse_frontmatter(text)
            meta["rel"] = md_file.relative_to(wiki).as_posix()
            meta["title"], meta["description"] = _display_fields(text, md_file)
            docs.append((md_file, bundle.name, text, meta))
    return docs


def tokenise(text: str) -> list[str]:
    """Simple whitespace + punctuation tokeniser."""  # noqa: D401
    return re.findall(r"\w+", text.lower())


def _passes(meta: dict, filter_tag: str | None, filter_type: str | None) -> bool:
    """Whether an article survives the tag and type filters."""
    if filter_tag and filter_tag not in meta["tags"]:
        return False
    return not (filter_type and meta["type"] != filter_type)


type _Doc = tuple[Path, str, str, dict]


def _result(doc: _Doc, score: float, query_tokens: list[str]) -> dict:
    """Build one result dictionary for an article."""
    path, bundle, text, meta = doc
    return {
        "path": str(path),
        "bundle": bundle,
        "rel": meta["rel"],
        "title": meta["title"],
        "description": meta["description"],
        "score": round(score, 3),
        "snippet": _extract_snippet(strip_frontmatter(text), query_tokens),
        "tags": meta["tags"],
        "type": meta["type"],
        "date_added": meta["date_added"],
        "sources": meta["sources"],
        frontmatter.STATUS: meta[frontmatter.STATUS],
        "tier": meta["tier"],
        "freshness": meta["freshness"],
    }


class _Replacements:
    """Follow ``superseded_by`` from a hidden article to its current successor."""

    def __init__(self, bundles: Sequence[config.Bundle], docs: dict) -> None:
        self._docs = docs
        self._where = {
            b.name: (
                b.config.wiki,
                b.config.root,
                article.is_legacy(article.bundle_version(b.config)),
            )
            for b in bundles
        }

    def next_of(self, bundle: str, path: Path, meta: dict) -> tuple[Path, dict] | None:
        """Resolve the article ``superseded_by`` names, inside the same bundle.

        Returns:
            The target's path and metadata, or ``None`` when the field is blank,
            names a missing file, a URL or a file outside the wiki, or names an
            article that was not loaded.

        """
        wiki, root, legacy = self._where[bundle]
        link = links.superseded_target(
            meta["frontmatter"],
            path,
            wiki,
            root,
            legacy=legacy,
        )
        if link is None:
            return None
        found = self._docs.get((bundle, link.target))
        return None if found is None else (link.target, found[1])

    def current_successor(
        self,
        bundle: str,
        path: Path,
        meta: dict,
    ) -> tuple[Path, dict] | None:
        """Follow the chain to the first current article.

        A visited set ends the walk on a cycle.
        """
        seen = {path}
        while (step := self.next_of(bundle, path, meta)) is not None:
            path, meta = step
            if path in seen:
                return None
            seen.add(path)
            if meta[frontmatter.STATUS] in CURRENT_STATUSES:
                return path, meta
        return None


def search(  # noqa: PLR0913, PLR0917
    query: str,
    bundles: Sequence[config.Bundle],
    top_k: int = 5,
    filter_tag: str | None = None,
    filter_type: str | None = None,
    include_deprecated: bool = False,  # noqa: FBT001, FBT002
    fields: Field = Field.BODY,
) -> list[dict]:
    """Search the wikis in scope and return ranked results with snippets.

    Every article that passes the tag and type filters is ranked, deprecated ones
    included, so a hit on a deprecated article can lead to its replacement. The
    ranked hits are then walked until ``top_k`` results are held.

    Args:
        query: Search query string.
        bundles: The bundles to search, ranked together as one corpus.
        top_k: Maximum number of results to return.
        filter_tag: If set, only return articles that include this tag.
        filter_type: If set, only return articles of this type.
        include_deprecated: If ``True``, keep articles whose ``status`` is
            neither ``draft`` nor ``stable``, such as ``deprecated`` or an
            unknown value (OKF §5.4), with the path ``superseded_by`` names.
            If ``False``, such a hit is replaced by the current article its
            ``superseded_by`` chain ends in, which takes its position and
            score and lists the hidden hits it stands for under ``replaces``.
        fields: Index the article body, or only its title as a cheap first
            probe. The snippet always comes from the body.

    Returns:
        List of result dicts with path, bundle, rel, title, description,
        score, snippet, tags, type, date_added, sources, status, tier and
        freshness, and where they apply ``superseded_by`` and ``replaces``,
        which hold wiki-relative paths.

    """
    from rank_bm25 import BM25Okapi  # noqa: PLC0415

    all_docs = load_documents(bundles)
    if not all_docs:
        return []

    docs = [d for d in all_docs if _passes(d[3], filter_tag, filter_type)]
    if not docs:
        return []

    # Build BM25 index on frontmatter-stripped text, or on titles alone
    corpus = [
        tokenise(meta["title"] if fields == Field.TITLE else strip_frontmatter(text))
        for _, _, text, meta in docs
    ]
    bm25 = BM25Okapi(corpus)

    query_tokens = tokenise(query)
    scores = bm25.get_scores(query_tokens)

    ranked = sorted(
        zip(scores, docs, strict=True),
        key=lambda x: x[0],
        reverse=True,
    )

    by_path = {(bundle, path): (text, meta) for path, bundle, text, meta in all_docs}
    return _walk(
        ranked,
        by_path,
        _Replacements(bundles, by_path),
        _Walk(top_k, query_tokens, include_deprecated, filter_tag, filter_type),
    )


@dataclass(frozen=True)
class _Walk:
    """What the walk over the ranked hits needs besides the hits."""

    top_k: int
    query_tokens: list[str]
    include_deprecated: bool
    filter_tag: str | None
    filter_type: str | None


def _walk(
    ranked: list,
    by_path: dict[tuple[str, Path], tuple[str, dict]],
    follow: _Replacements,
    walk: _Walk,
) -> list[dict]:
    """Turn ranked hits into results, replacing hidden ones (decision D2).

    The walk goes on past a dropped hit until ``top_k`` results are held, and
    one result survives per article: the occurrence that ranks first.
    """
    held: dict[tuple[str, Path], dict] = {}
    results: list[dict] = []
    for score, doc in ranked:
        path, bundle, _, meta = doc
        if score <= 0 or len(results) >= walk.top_k:
            break
        if (bundle, path) in held:
            continue
        held_path = path
        if meta[frontmatter.STATUS] in CURRENT_STATUSES:
            hit = _result(doc, score, walk.query_tokens)
        elif walk.include_deprecated:
            hit = _result(doc, score, walk.query_tokens)
            step = follow.next_of(bundle, path, meta)
            if step is not None:
                hit[frontmatter.SUPERSEDED_BY] = step[1]["rel"]
        else:
            successor = follow.current_successor(bundle, path, meta)
            if successor is None or not _passes(
                successor[1],
                walk.filter_tag,
                walk.filter_type,
            ):
                continue
            target, target_meta = successor
            if (bundle, target) in held:
                held[bundle, target].setdefault("replaces", []).append(meta["rel"])
                continue
            target_doc = (target, bundle, by_path[bundle, target][0], target_meta)
            hit = _result(target_doc, score, walk.query_tokens)
            hit["replaces"] = [meta["rel"]]
            held_path = target
        held[bundle, held_path] = hit
        results.append(hit)
    return results


def _extract_snippet(
    text: str,
    query_tokens: list[str],
    context_chars: int = 200,
) -> str:
    """Extract the most relevant snippet from the text."""
    text_lower = text.lower()
    best_pos = 0
    best_count = 0

    window = context_chars * 2
    for i in range(0, len(text_lower), context_chars // 2):
        chunk = text_lower[i : i + window]
        count = sum(1 for token in query_tokens if token in chunk)
        if count > best_count:
            best_count = count
            best_pos = i

    start = max(0, best_pos - 50)
    end = min(len(text), best_pos + context_chars)
    snippet = text[start:end].strip()

    if start > 0:
        snippet = "..." + snippet
    if end < len(text):
        snippet = snippet + "..."

    return snippet


@app.command()
def main(  # noqa: PLR0913, PLR0917
    query: str,
    wiki_dir: Annotated[
        Path | None,
        typer.Option(exists=True, help="Wiki directory. Defaults to the bundle's."),
    ] = None,
    top_k: Annotated[int, typer.Option(help="Number of results to return.")] = 5,
    tag: Annotated[
        str | None,
        typer.Option(help="Filter results to articles with this tag."),
    ] = None,
    article_type: Annotated[
        str | None,
        typer.Option(
            "--type",
            help="Filter results to articles of this type (paper-summary, concept, etc.).",  # noqa: E501
        ),
    ] = None,
    include_deprecated: Annotated[  # noqa: FBT002
        bool,
        typer.Option(
            "--include-deprecated/--no-include-deprecated",
            help="Include articles whose status is not `draft` or `stable`.",
        ),
    ] = False,
    json_output: Annotated[  # noqa: FBT002
        bool,
        typer.Option(
            "--json-output/--no-json-output",
            help="Output as JSON (for LLM tool use).",
        ),
    ] = False,
    kb: Annotated[
        list[str] | None,
        typer.Option(
            "--kb",
            help="Knowledge base to search: a name, a path, or 'all'. Repeatable. "
            "Defaults to the enclosing bundle, the project's .okf-kb.toml, or "
            "the user config's default.",
        ),
    ] = None,
    fields: Annotated[
        Field,
        typer.Option(help="Index article bodies, or titles only as a cheap probe."),
    ] = Field.BODY,
) -> None:
    """Search the knowledge base wiki with optional tag/type filtering.

    Raises:
        BadParameter: If ``--wiki-dir`` and ``--kb`` are both given.
        Exit: With status 1 when no knowledge base can be resolved.

    """
    if wiki_dir is not None and kb:
        msg = "--wiki-dir and --kb are mutually exclusive"
        raise typer.BadParameter(msg)
    try:
        bundles = (
            (config.bundle_for_wiki(wiki_dir),)
            if wiki_dir is not None
            else config.resolve_roots(kb)
        )
    except config.ConfigError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc

    for warning in article.legacy_warnings(bundles):
        typer.echo(warning, err=True)

    results = search(
        query,
        bundles,
        top_k,
        filter_tag=tag,
        filter_type=article_type,
        include_deprecated=include_deprecated,
        fields=fields,
    )

    if json_output:
        import json  # noqa: PLC0415

        typer.echo(json.dumps(results, indent=2))
    else:
        _print_results(
            results,
            multi_bundle=len(bundles) > 1,
            tag=tag,
            article_type=article_type,
        )


def _badges(result: dict) -> list[str]:
    """List the rich-markup badges of one result: type, date, status and tags."""
    from rich.markup import escape  # noqa: PLC0415

    parts = []
    if result["type"]:
        parts.append(f"[cyan]{result['type']}[/cyan]")
    if result["date_added"]:
        parts.append(f"[dim]{result['date_added']}[/dim]")
    status = result[frontmatter.STATUS]
    if status == DEPRECATED_STATUS:
        parts.append("[red]deprecated[/red]")
    elif status not in CURRENT_STATUSES:
        # §5.4: an unknown status is shown as written.
        parts.append(f"[yellow]status: {escape(status)}[/yellow]")
    if result["tags"]:
        parts.append(" ".join(f"[green]#{t}[/green]" for t in result["tags"]))
    return parts


def _print_results(
    results: list[dict],
    *,
    multi_bundle: bool,
    tag: str | None,
    article_type: str | None,
) -> None:
    """Render search results as rich panels.

    Args:
        results: What :func:`search` returned.
        multi_bundle: Whether to prefix each path with its bundle's name.
        tag: The tag filter, echoed when nothing matched.
        article_type: The type filter, echoed when nothing matched.

    """
    from rich.console import Console, Group  # noqa: PLC0415
    from rich.markup import escape  # noqa: PLC0415
    from rich.panel import Panel  # noqa: PLC0415
    from rich.text import Text  # noqa: PLC0415

    console = Console()

    if not results:
        msg = "No results found."
        if tag:
            msg += f" (tag filter: {tag})"
        if article_type:
            msg += f" (type filter: {article_type})"
        console.print(f"[yellow]{msg}[/yellow]")
        return

    for result in results:
        meta_parts = _badges(result)
        meta_line = Text.from_markup("  ".join(meta_parts)) if meta_parts else Text("")

        label = result["path"]
        if multi_bundle:
            label = f"[{result['bundle']}] {label}"
        console.print(
            Panel(
                # Two renderables: interpolating a Text into a string would
                # keep its words and lose its colours.
                Group(Text(result["snippet"], style="dim"), meta_line),
                title=f"[bold]{escape(label)}[/bold]",
                subtitle=f"score: {result['score']}",
            ),
        )


if __name__ == "__main__":
    app()
