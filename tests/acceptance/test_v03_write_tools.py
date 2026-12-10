"""Acceptance tests AC-24 to AC-31, AC-38 and AC-41 of docs/design/okf-v0.3-write.md.

The tools that call the writers and readers: `index_gen` keeps the title a root
index holds, `okf` writes file-relative resources and actor ids, `provenance`
relinks a moved page, `health` resolves a resource by the bundle's version,
`doctor` reports versions, and every reader still opens a legacy bundle.
"""

# ruff: noqa: ANN202, S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100, S603, S607

from __future__ import annotations

import ast
import json
import re
import tomllib
from pathlib import Path
from unittest import mock

import anyio
import pytest
from conftest import OPUS, GitBundle, legacy_article, needs_git, source_file
from layout_support import require
from mcp import Client
from mcp.types import TextContent
from okf_kb.core import article, config, extras, frontmatter
from okf_kb.maintain import export, health, index_gen, okf, provenance
from okf_kb.query import doctor, graph, read, search, stats
from okf_kb.server import mcp_server
from typer.testing import CliRunner
from v03_write_support import legacy_bundle, snapshot, v03_bundle

runner = CliRunner()

SRC = Path(__file__).parents[2] / "src" / "okf_kb"
REPO_ROOT = Path(__file__).parents[2]


def _meta(path) -> dict:
    return frontmatter.load(path).frontmatter


# --------------------------------------------------------------------------
# AC-24: the root index owns title and description
# --------------------------------------------------------------------------


def test_ac_24_the_root_index_keeps_the_title_it_holds(bundle):
    v03_bundle(bundle)

    result = runner.invoke(index_gen.app, [])

    assert result.exit_code == 0, result.output
    meta = _meta(bundle.root / "wiki" / "index.md")
    assert meta["title"] == "Held KB"
    assert meta["description"] == "Held description."
    text = (bundle.root / "wiki" / "index.md").read_text(encoding="utf-8")
    assert "# Held KB" in text


SEED_OWNERS = {"maintain/index_gen.py", "core/config.py"}


def _config_seed_readers(root: Path = SRC) -> list[str]:
    found = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel in SEED_OWNERS:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Attribute)
                and node.attr in {"title", "description"}
            ):
                continue
            base = node.value
            via_name = isinstance(base, ast.Name) and base.id in {"cfg", "config"}
            via_attr = isinstance(base, ast.Attribute) and base.attr in {
                "cfg",
                "config",
            }
            if via_name or via_attr:
                found.append(f"{rel}:{node.lineno}")
    return found


def test_ac_24_only_index_gen_reads_the_config_seeds():
    require(SRC, *SEED_OWNERS)

    assert _config_seed_readers() == []


# --------------------------------------------------------------------------
# AC-25, AC-26: file-relative resources and actor ids
# --------------------------------------------------------------------------


@needs_git
def test_ac_25_resources_are_file_relative_and_affected_still_finds_pages(bundle):
    bundle.write("raw/papers/x.md", source_file("Paper X"))
    bundle.commit("add source")
    bundle.write("wiki/a.md", legacy_article(["raw/papers/x.md"], "Root page"))
    bundle.write("wiki/deep/er/b.md", legacy_article(["raw/papers/x.md"], "Deep page"))
    bundle.commit("add articles", OPUS)

    result = runner.invoke(provenance.app, ["migrate", "--write"])

    assert result.exit_code == 0, result.output
    top = _meta(bundle.root / "wiki" / "a.md")["sources"][0]["resource"]
    deep = _meta(bundle.root / "wiki" / "deep" / "er" / "b.md")["sources"][0]
    assert top == "../raw/papers/x.md"
    assert deep["resource"] == "../../../raw/papers/x.md"
    affected = runner.invoke(provenance.app, ["affected", "raw/papers/x.md", "--json"])
    assert affected.exit_code == 0, affected.output
    assert "a.md" in affected.output
    assert "deep/er/b.md" in affected.output


@needs_git
def test_ac_26_tooling_writes_actor_ids(bundle):
    bundle.write("raw/papers/x.md", source_file("Paper X"))
    bundle.commit("add source", OPUS)
    bundle.write("wiki/a.md", legacy_article(["raw/papers/x.md"]))
    bundle.commit("add article", OPUS)

    generated = okf.build_generated(Path("wiki/a.md"), bundle.root, "wiki")
    author = okf.source_author("raw/papers/x.md", bundle.root, "raw")

    assert generated is not None
    assert generated["by"] == "claude-code/claude-opus-4-6"
    assert author == "claude-code/claude-opus-4-6"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("claude", "process:claude"),
        ("claude-opus-x", "claude-code/claude-opus-x"),
        ("claude-code/claude-opus-x", "claude-code/claude-opus-x"),
        ("human:carel", "human:carel"),
        ("team:data", "team:data"),
        ("Carel van Niekerk", "Carel van Niekerk"),
    ],
)
def test_ac_26_as_actor_maps_known_forms_and_leaves_the_rest(value, expected):
    assert okf.as_actor(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("claude-code/claude-opus-x", True),
        ("process:claude", True),
        ("human:carel", True),
        ("claude", False),
        ("Carel van Niekerk", False),
        ("", False),
    ],
)
def test_ac_26_is_actor_is_the_single_definition_of_an_actor(value, expected):
    assert okf.is_actor(value) is expected


# --------------------------------------------------------------------------
# AC-27, AC-28: relink and the stale-source check
# --------------------------------------------------------------------------

PAGE = """\
---
type: concept
title: P
generated:
  by: claude-code/claude-opus-4-6
  at: "2026-04-01T12:00:00Z"
verified:
  - by: human:carel
    at: "2026-04-02T09:00:00Z"
sources:
  - id: x
    resource: ../raw/x.md
    title: X
---

# P

Body.

## Sources

- [X](../raw/x.md)
"""

STALE = "## Stale source_files Entries"


def _health_report(tmp_path, name: str = "out") -> str:
    out = tmp_path / name
    result = runner.invoke(health.app, ["--no-fail", "--output-dir", str(out)])
    assert result.exit_code == 0, result.output
    return next(out.glob("health-*.md")).read_text(encoding="utf-8")


def _stale_ok(report: str) -> bool:
    return f"{STALE} — OK" in report


@needs_git
def test_ac_27_relink_repairs_only_the_resource_line_of_a_moved_page(
    bundle,
    tmp_path,
):
    bundle.write("okf.toml", "")
    bundle.write("raw/x.md", source_file("X"))
    bundle.write("wiki/p.md", PAGE)
    bundle.commit("page")
    (bundle.root / "wiki" / "sub").mkdir()
    bundle.git("mv", "wiki/p.md", "wiki/sub/p.md")
    bundle.commit("move page")
    assert not _stale_ok(_health_report(tmp_path, "before"))
    before = snapshot(bundle.root)

    dry = runner.invoke(provenance.app, ["relink"])

    assert dry.exit_code == 0, dry.output
    assert "../../raw/x.md" in dry.output
    assert snapshot(bundle.root) == before

    done = runner.invoke(provenance.app, ["relink", "--write"])

    assert done.exit_code == 0, done.output
    old = before["wiki/sub/p.md"].decode().splitlines()
    new = snapshot(bundle.root)["wiki/sub/p.md"].decode().splitlines()
    assert len(old) == len(new)
    changed = [(a, b) for a, b in zip(old, new, strict=True) if a != b]
    assert changed == [("    resource: ../raw/x.md", "    resource: ../../raw/x.md")]
    assert _stale_ok(_health_report(tmp_path, "after"))


def _bare_bundle(  # noqa: PLR0913, PLR0917
    tmp_path,
    monkeypatch,
    name,
    index_name,
    version,
    resource,
):
    root = tmp_path / name
    (root / "wiki").mkdir(parents=True)
    (root / "raw").mkdir()
    (root / "okf.toml").write_text("", encoding="utf-8")
    (root / "raw" / "x.md").write_text(source_file("X"), encoding="utf-8")
    (root / "wiki" / index_name).write_text(
        f'---\nokf_version: "{version}"\n---\n\n# KB\n',
        encoding="utf-8",
    )
    page = PAGE.replace("resource: ../raw/x.md", f"resource: {resource}")
    (root / "wiki" / "p.md").write_text(page, encoding="utf-8")
    monkeypatch.chdir(root)
    return root


def test_ac_28_a_v03_bundle_reads_a_resource_from_the_page(tmp_path, monkeypatch):
    _bare_bundle(tmp_path, monkeypatch, "v03", "index.md", "0.3", "raw/x.md")

    report = _health_report(tmp_path, "r1")

    assert not _stale_ok(report)
    assert "p.md" in report


def test_ac_28_a_legacy_bundle_still_reads_it_from_the_root(tmp_path, monkeypatch):
    _bare_bundle(tmp_path, monkeypatch, "old", "INDEX.md", "0.2", "raw/x.md")

    assert _stale_ok(_health_report(tmp_path, "r2"))


def test_ac_28_a_scope_descriptor_with_spaces_is_not_a_path(tmp_path, monkeypatch):
    _bare_bundle(
        tmp_path,
        monkeypatch,
        "scope",
        "index.md",
        "0.3",
        "all queries in BigQuery project X",
    )

    assert _stale_ok(_health_report(tmp_path, "r3"))


# --------------------------------------------------------------------------
# AC-29, AC-30, AC-38: doctor
# --------------------------------------------------------------------------


def _min_version(installed: str):
    with mock.patch("importlib.metadata.version", return_value=installed):
        return runner.invoke(doctor.app, ["--min-version", "0.2.0"])


def test_ac_29_an_older_install_exits_1_and_relays_the_install_command():
    result = _min_version("0.1.0")

    assert result.exit_code == 1
    assert "0.1.0" in result.output
    assert extras.install_command() in result.output


@pytest.mark.parametrize("installed", ["0.2.0", "0.3.1"])
def test_ac_38_a_sufficient_install_exits_0(installed):
    assert _min_version(installed).exit_code == 0


def test_ac_38_the_package_version_meets_the_skills_floor():
    """The package version is at least the floor the writing skills require.

    Every writing skill runs ``kb-doctor --min-version 0.2.0``, so a release
    below it would fail its own skills. A later release must not break this.
    """
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    assert article.at_least(data["project"]["version"], "0.2.0")


@pytest.mark.parametrize(("legacy", "version"), [(False, "0.3"), (True, "0.2")])
def test_ac_30_doctor_paths_reports_the_okf_version(bundle, legacy, version):
    if legacy:
        legacy_bundle(bundle)
    else:
        v03_bundle(bundle)

    as_json = runner.invoke(doctor.app, ["paths", "--json-output"])
    plain = runner.invoke(doctor.app, ["paths"])

    assert as_json.exit_code == 0, as_json.output
    assert json.loads(as_json.output)["okf_version"] == version
    assert plain.exit_code == 0, plain.output
    assert re.search(
        rf"^okf_version\s+{re.escape(version)}$",
        plain.output,
        re.MULTILINE,
    )


# --------------------------------------------------------------------------
# AC-31, AC-41: readers open a legacy bundle, and say it is old
# --------------------------------------------------------------------------


def _lines_naming(text: str, word: str) -> int:
    return sum(1 for line in text.splitlines() if word in line)


@pytest.fixture
def scoped(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv(config.ENV_ROOT, raising=False)


def _call(name: str, arguments: dict | None = None) -> dict:
    async def go():
        async with Client(mcp_server.server) as client:
            return await client.call_tool(name, arguments or {})

    result = anyio.run(go)
    text = "".join(b.text for b in result.content if isinstance(b, TextContent))
    return json.loads(text)


@pytest.mark.usefixtures("scoped")
def test_ac_31_the_commands_warn_on_stderr_and_keep_stdout(bundle):
    legacy_bundle(bundle)

    found = runner.invoke(search.app, ["alpha", "--json-output"])
    page = runner.invoke(read.app, ["a.md"])

    assert found.exit_code == 0, found.output
    assert _lines_naming(found.stderr, "kb-upgrade") == 1
    assert "kb-upgrade" not in found.stdout
    assert json.loads(found.stdout)
    assert page.exit_code == 0, page.output
    assert _lines_naming(page.stderr, "kb-upgrade") == 1
    assert page.stdout.startswith("==> ")
    assert "kb-upgrade" not in page.stdout


@pytest.mark.usefixtures("scoped")
def test_ac_31_a_current_bundle_draws_no_warning(bundle):
    v03_bundle(bundle)

    found = runner.invoke(search.app, ["alpha", "--json-output"])

    assert found.exit_code == 0, found.output
    assert "kb-upgrade" not in found.stderr


@pytest.mark.usefixtures("scoped")
def test_ac_31_the_mcp_tools_report_the_version(bundle):
    legacy_bundle(bundle)

    listed = _call("bundles")["bundles"][0]
    found = _call("search", {"query": "alpha"})

    assert listed["okf_version"] == "0.2"
    assert listed["needs_upgrade"] is True
    assert any("kb-upgrade" in w for w in found["warnings"])


@pytest.mark.usefixtures("scoped")
def test_ac_31_the_mcp_search_has_no_warnings_key_for_a_current_bundle(bundle):
    v03_bundle(bundle)

    listed = _call("bundles")["bundles"][0]
    found = _call("search", {"query": "alpha"})

    assert listed["okf_version"] == "0.3"
    assert listed["needs_upgrade"] is False
    assert "warnings" not in found


@pytest.mark.usefixtures("scoped")
def test_ac_41_every_reader_still_opens_a_legacy_bundle(bundle, tmp_path):
    legacy_bundle(bundle)
    out = tmp_path / "exported.md"
    report_dir = tmp_path / "report"

    roots = runner.invoke(graph.app, ["roots", "--json-output"])
    node = runner.invoke(graph.app, ["node", "a.md", "--json-output"])
    exported = runner.invoke(export.app, ["consolidate", "--output", str(out)])
    found = runner.invoke(search.app, ["alpha"])
    page = runner.invoke(read.app, ["a.md"])
    counted = runner.invoke(stats.app, ["--json-output"])
    healthy = runner.invoke(
        health.app,
        ["--no-fail", "--output-dir", str(report_dir)],
    )

    for result in (roots, node, exported, found, page, counted, healthy):
        assert result.exit_code == 0, result.output
    assert "a.md" in roots.output
    assert "INDEX.md" in node.output
    assert "Legacy KB" in out.read_text(encoding="utf-8")
    report = next(report_dir.glob("health-*.md")).read_text(encoding="utf-8")
    assert "## Directory indexes — OK" in report


# Keep the unused-import linter honest about names used only in annotations.
_ = (GitBundle,)
