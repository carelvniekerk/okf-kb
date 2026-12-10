"""Shared builders for the acceptance tests of docs/design/okf-v0.3-consumers.md.

The search fixtures are built so that BM25 scores are positive and ordered by
design: the query term (``tiling``) occurs in fewer than half the articles, and
the article under test mentions it more often than the fillers do. Each test
asserts that ordering as a precondition from an ``include_deprecated`` run, so a
fixture that stops ranking as planned fails loudly instead of passing for the
wrong reason.
"""

# ruff: noqa: ANN202, S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100

from __future__ import annotations

from typing import TYPE_CHECKING

from okf_kb.core import config

if TYPE_CHECKING:
    from pathlib import Path

QUERY = "tiling"

#: Far enough from any run date that a clock never decides a test.
PAST = "2020-01-01T00:00:00Z"
FUTURE = "2099-01-01T00:00:00Z"


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def page(  # noqa: PLR0913
    title: str,
    body: str,
    *,
    type_: str = "concept",
    status: str | None = None,
    superseded_by: str | None = None,
    tags: list[str] | None = None,
    extra: str = "",
) -> str:
    """Render one article. ``status`` and ``superseded_by`` are written as given."""
    lines = ["---", f"type: {type_}", f"title: {title}"]
    if tags:
        lines.append("tags: [" + ", ".join(tags) + "]")
    if status is not None:
        lines.append(f"status: {status}")
    if superseded_by is not None:
        lines.append(f"superseded_by: {superseded_by}")
    if extra:
        lines.append(extra.rstrip("\n"))
    lines.extend(["---", "", f"# {title}", "", body, ""])
    return "\n".join(lines)


def mentions(count: int, total: int = 12) -> str:
    """Return a body of ``total`` words that says the query term ``count`` times.

    The length is fixed so that BM25's length normalisation cannot reorder two
    articles that differ only in how often they say the term.
    """
    return " ".join([QUERY] * count + ["pad"] * (total - count)) + "."


def make_bundle(
    root: Path,
    files: dict[str, str],
    *,
    version: str = "0.3",
) -> config.Bundle:
    """Write ``files`` under ``root/wiki`` with a root index and return the bundle."""
    write(root, "okf.toml", "")
    write(
        root,
        "wiki/index.md",
        f'---\nokf_version: "{version}"\ntitle: KB\ndescription: Test.\n---\n\n# KB\n',
    )
    for rel, text in files.items():
        write(root, f"wiki/{rel}", text)
    return config.Bundle(root.name, config.load_from(root), "flag")


def neutral(
    count: int,
    prefix: str = "n",
    tags: list[str] | None = None,
) -> dict[str, str]:
    """Return ``count`` current articles that never say the query term."""
    return {
        f"{prefix}{i}.md": page(
            f"Neutral {prefix}{i}",
            f"Unrelated text {prefix}{i}.",
            tags=tags,
        )
        for i in range(count)
    }


def rels(results: list[dict]) -> list[str]:
    return [r["rel"] for r in results]
