"""Acceptance tests of docs/design/okf-v0.3-consumers.md: ``read`` and the graph.

AC-10 pins the standing line that ``kb-read`` and the MCP ``read`` tool print
(decision D3). AC-11, AC-12, AC-13 and AC-25 pin the edges that path fields add to
the link graph (decision D5): ``superseded_by`` and ``sources[].resource`` point at
other articles, and §6.2 lets a legacy bundle write them from the bundle root.

Choice the design leaves open: ``Graph.from_wiki(wiki)`` is called with the wiki
alone, as ``kb-health`` and ``kb-stats`` call it, so it has to learn the bundle's
vintage from the bundle that owns the wiki. AC-25 would otherwise depend on an
argument that two of its three callers cannot supply.
"""

# ruff: noqa: ANN202, S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100

from __future__ import annotations

import anyio
import pytest
from mcp import Client
from mcp.types import TextContent
from okf_kb.core import article, config, links
from okf_kb.maintain import health
from okf_kb.query import graph, read, stats
from okf_kb.server import mcp_server
from typer.testing import CliRunner
from v03_consumers_support import make_bundle, page, write

runner = CliRunner()

# -- AC-10 ------------------------------------------------------------------------

STANDING_FILE = """\
---
type: concept
title: Alpha
status: draft
generated:
  by: claude-code/claude-opus-4-6
  at: "2026-04-01T12:00:00Z"
verified:
  - by: human:carel
    at: "2026-04-02T09:00:00Z"
stale_after: "2020-01-01T00:00:00Z"
---

# Alpha

Intro.

## Details

Some detail."""

# The formatter strips trailing spaces from a literal, so the whitespace that
# distinguishes rstrip() from rstrip("\n") is added here.
STANDING_FILE += "   \n\t\n\n"


BROKEN_FILE = "---\ntype: [unclosed\n---\n\n# Broken\n\nBody.\n"

STANDING = "status: draft | trust: human-reviewed | freshness: stale"


@pytest.fixture
def kb(tmp_path, monkeypatch):
    bundle = make_bundle(
        tmp_path / "kb",
        {"a.md": STANDING_FILE, "broken.md": BROKEN_FILE},
    )
    monkeypatch.chdir(tmp_path / "kb")
    return bundle


def _mcp_read(root, arguments: dict) -> str:
    async def go():
        async with Client(mcp_server.server) as client:
            result = await client.call_tool(
                "read",
                {"kb": [str(root)], **arguments},
            )
            assert not result.is_error, result
            return "".join(b.text for b in result.content if isinstance(b, TextContent))

    return anyio.run(go)


MODES = [
    pytest.param({}, [], id="plain"),
    pytest.param(
        {"section": "## Details"},
        ["--section", "## Details"],
        id="section",
    ),
    pytest.param(
        {"strip_frontmatter": True},
        ["--strip-frontmatter"],
        id="strip-frontmatter",
    ),
]


@pytest.mark.parametrize(("tool_args", "cli_args"), MODES)
def test_ac_10_read_prints_the_standing_line(kb, tool_args, cli_args):
    heading = tool_args.get("section")
    strip = tool_args.get("strip_frontmatter", False)
    bundle, rel, text = read.read_article("a.md", [kb], heading, strip)

    rendered = read.render(bundle, rel, text)

    lines = rendered.split("\n")
    assert lines[0] == f"==> {kb.name}: a.md <=="
    assert lines[1] == STANDING
    assert "\n".join(lines[2:]) == text.rstrip()
    assert text != text.rstrip("\n"), "fixture must end in spaces or a tab"
    assert rendered == rendered.rstrip()
    result = runner.invoke(read.app, ["a.md", *cli_args])
    assert result.exit_code == 0, result.output
    assert result.stdout == rendered + "\n"
    assert _mcp_read(kb.config.root, {"path": "a.md", **tool_args}) == rendered


def test_ac_10_unreadable_frontmatter_says_so(kb):
    bundle, rel, text = read.read_article("broken.md", [kb])

    rendered = read.render(bundle, rel, text)

    lines = rendered.split("\n")
    assert lines[0] == f"==> {kb.name}: broken.md <=="
    assert lines[1] == "standing: unreadable frontmatter"
    assert "\n".join(lines[2:]) == text.rstrip()
    result = runner.invoke(read.app, ["broken.md"])
    assert result.exit_code == 0, result.output
    assert result.stdout == rendered + "\n"
    assert _mcp_read(kb.config.root, {"path": "broken.md"}) == rendered


# -- AC-11 ------------------------------------------------------------------------


def _fields_page(superseded_by: str, *resources: str) -> str:
    listed = "".join(
        f"  - id: s{i}\n    resource: {value}\n" for i, value in enumerate(resources)
    )
    return (
        "---\ntype: concept\ntitle: A\n"
        f"superseded_by: {superseded_by}\nsources:\n{listed}---\n\n# A\n\nNo links.\n"
    )


def test_ac_11_path_fields_become_edges(tmp_path):
    root = tmp_path / "kb"
    make_bundle(
        root,
        {
            "a.md": _fields_page("./b.md", "./c.md", "../raw/paper.md"),
            "b.md": page("B", "Target of superseded_by."),
            "c.md": page("C", "Target of a source."),
        },
    )
    write(root, "raw/paper.md", "# Paper\n")
    wiki = (root / "wiki").resolve()

    built = graph.Graph.from_wiki(wiki, "kb", root)

    node = built.node("a.md")
    assert set(node.out) == {wiki / "b.md", wiki / "c.md"}
    assert root.resolve() / "raw" / "paper.md" not in node.out
    assert built.node("b.md").inbound == (wiki / "a.md",)
    assert built.node("c.md").inbound == (wiki / "a.md",)
    assert [n.rel.as_posix() for n, _ in built.neighbours("b.md", depth=1)] == ["a.md"]


# -- AC-12 ------------------------------------------------------------------------


def _orphan_wiki(tmp_path):
    root = tmp_path / "kb"
    make_bundle(
        root,
        {
            "a.md": page("A", "Names a successor.", superseded_by="./x.md"),
            "x.md": page("X", "Referenced only through a path field."),
            "y.md": (
                "---\ntype: concept\ntitle: Y\nsuperseded_by: ./z.md\n"
                "bad: [unclosed\n---\n\n# Y\n\nNot parseable.\n"
            ),
            "z.md": page("Z", "Named only by an unparseable page."),
        },
    )
    write(
        root,
        "wiki/index.md",
        '---\nokf_version: "0.3"\ntitle: KB\ndescription: Test.\n---\n\n# KB\n\n'
        "- [A](./a.md)\n- [Y](./y.md)\n",
    )
    return (root / "wiki").resolve()


def test_ac_12_a_field_reference_is_not_an_orphan(tmp_path):
    wiki = _orphan_wiki(tmp_path)

    issues = health.check_orphans(wiki)
    found = stats.compute_stats(wiki)

    assert issues == ["Orphan article: `z.md`"]
    assert found["orphan_articles"] == ["z.md"]


# -- AC-13 ------------------------------------------------------------------------


def _as_superseded(value: str) -> dict:
    return {"superseded_by": value}


def _as_source(value: str) -> dict:
    return {"sources": [{"id": "s", "resource": value}]}


@pytest.mark.parametrize("as_field", [_as_superseded, _as_source])
def test_ac_13_values_resolve_by_the_path_rules(tmp_path, as_field):
    root = tmp_path / "kb"
    write(root, "okf.toml", "")
    wiki = root / "wiki"
    for rel in ("a.md", "b.md", "my page.md"):
        write(wiki, rel, page(rel, "Body."))
    write(root, "outside.md", "# Outside\n")
    source = wiki / "a.md"

    def targets(value: str) -> list:
        found = links.path_field_targets(
            as_field(value),
            source,
            wiki,
            root,
            legacy=False,
        )
        return [link.target for link in found]

    assert targets("https://example.com/b.md") == []
    assert targets("./b.md#section") == [wiki / "b.md"]
    assert targets("./my%20page.md") == [wiki / "my page.md"]
    assert targets("../outside.md") == []


# -- AC-25 ------------------------------------------------------------------------


def _vintage(root, *, legacy: bool):
    up = "" if legacy else "../"
    make_bundle(
        root,
        {
            "papers/a.md": _fields_page(f"{up}concepts/b.md", f"{up}concepts/c.md"),
            "concepts/b.md": page("B", "Target of superseded_by."),
            "concepts/c.md": page("C", "Target of a source."),
        },
        version="0.2" if legacy else "0.3",
    )
    write(
        root,
        "wiki/index.md",
        f'---\nokf_version: "{"0.2" if legacy else "0.3"}"\n---\n\n# KB\n\n'
        "- [A](./papers/a.md)\n",
    )
    return (root / "wiki").resolve()


def test_ac_25_the_edges_do_not_depend_on_the_bundles_vintage(tmp_path):
    results = {}
    for name, legacy in (("old", True), ("new", False)):
        wiki = _vintage(tmp_path / name, legacy=legacy)
        cfg = config.load_from(tmp_path / name)
        assert article.is_legacy(article.bundle_version(cfg)) is legacy

        built = graph.Graph.from_wiki(wiki)

        results[name] = (
            {
                (n.rel.as_posix(), built.display(target))
                for n in built.nodes()
                for target in n.out
            },
            health.check_orphans(wiki),
        )

    expected_edges = {
        ("index.md", "papers/a.md"),
        ("papers/a.md", "concepts/b.md"),
        ("papers/a.md", "concepts/c.md"),
    }
    assert results["old"] == (expected_edges, [])
    assert results["new"] == (expected_edges, [])
