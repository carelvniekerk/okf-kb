"""Acceptance tests of docs/design/okf-v0.3-health.md for scope and boundaries.

AC-15, AC-16, AC-18, AC-19, AC-24, AC-25 and AC-27: which files count as the
bundle (§3.2 rule 4), the one place that lists them, the import contracts, and
what the skills say a clean report means.
"""

# ruff: noqa: ANN202, S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100, S603, S607

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from layout_support import require
from okf_kb.core import frontmatter
from okf_kb.maintain import export, index_gen
from okf_kb.query import graph
from typer.testing import CliRunner
from v03_health_support import bundle, codes, groups, run_health, write

REPO_ROOT = Path(__file__).parents[2]
SRC = REPO_ROOT / "src" / "okf_kb"
PLUGINS = REPO_ROOT / "plugins"
LINT_IMPORTS = Path(sys.executable).parent / "lint-imports"
CONTRACT = "The conformance rules take text and import no scanner or config"

runner = CliRunner()


# --------------------------------------------------------------------------
# AC-15, AC-25, AC-27: dot paths and reserved names
# --------------------------------------------------------------------------


@pytest.fixture
def dotted(tmp_path) -> Path:
    """Build a clean bundle under a dot directory, with a hidden file in its wiki."""
    root = bundle(tmp_path / ".dot" / "kb")
    write(
        root,
        "wiki/.obsidian/x.md",
        "OBSIDIAN-ONLY [a](../a.md) [m](./missing.md) ![i](./nope.png)\n",
    )
    return root


def test_ac_15_a_dot_path_inside_the_wiki_is_not_part_of_the_bundle(dotted):
    wiki = dotted / "wiki"

    articles = sorted(
        p.relative_to(wiki).as_posix() for p in frontmatter.iter_articles(wiki)
    )
    markdown = [p.relative_to(wiki).as_posix() for p in frontmatter.iter_markdown(wiki)]

    assert articles == ["a.md", "sub/b.md"]
    assert not any(".obsidian" in rel for rel in markdown)
    assert "index.md" in markdown


def test_ac_15_kb_health_reports_nothing_from_a_dot_path(dotted):
    result, report = run_health(dotted)

    assert result.exit_code == 0, result.output
    assert ".obsidian" not in report
    every = [c for lines in groups(report).values() for c in codes(lines)]
    assert every == []


@pytest.mark.parametrize("name", ["index.md", "INDEX.md"])
def test_ac_25_neither_index_spelling_is_an_article(name):
    assert frontmatter.is_article(Path("wiki") / name) is False
    assert frontmatter.is_article(Path("wiki") / "sub" / name) is False


def test_ac_27_the_graph_and_the_export_skip_a_dot_path(dotted, tmp_path):
    wiki = dotted / "wiki"
    out = tmp_path / "export.md"

    built = graph.Graph.from_wiki(wiki, bundle="kb")
    result = runner.invoke(
        export.app,
        ["consolidate", "--wiki-dir", str(wiki), "--output", str(out)],
    )

    inbound = built.node("a.md").inbound
    assert not any(".obsidian" in p.as_posix() for p in inbound)
    assert result.exit_code == 0, result.output
    exported = out.read_text(encoding="utf-8")
    assert "OBSIDIAN-ONLY" not in exported
    assert "# A" in exported
    assert "# B" in exported


# --------------------------------------------------------------------------
# AC-24: index_gen already skips dot and underscore directories
# --------------------------------------------------------------------------


def test_ac_24_no_index_lists_a_dot_or_underscore_directory(tmp_path):
    root = bundle(tmp_path / "kb")
    write(root, "wiki/.cache/hidden.md", "---\ntype: concept\ntitle: Hidden\n---\n")
    write(root, "wiki/_drafts/draft.md", "---\ntype: concept\ntitle: Draft\n---\n")

    rendered = index_gen.build_indexes(root / "wiki")

    wiki = root / "wiki"
    assert wiki / "index.md" in rendered
    assert wiki / "sub" / "index.md" in rendered
    for path, text in rendered.items():
        assert ".cache" not in path.parts
        assert "_drafts" not in path.parts
        for hidden in (".cache", "_drafts", "hidden.md", "draft.md"):
            assert hidden not in text


# --------------------------------------------------------------------------
# AC-16: one place lists a wiki's markdown
# --------------------------------------------------------------------------

#: (module or folder, enclosing function or None for all of it) that may glob *.md.
ALLOWED = {
    ("sources/ingest.py", None),
    ("sources/video", None),
    ("maintain/health.py", "check_image_subdirs"),
    ("maintain/health.py", "check_image_refs"),
    ("maintain/index_gen.py", "_build_node"),
    # Scans the raw zone, which has no dot-path rule (design AC-16 table).
    ("maintain/upgrade.py", "_plan_pages"),
}
#: The one module that lists a wiki's markdown.
EXEMPT = "core/frontmatter.py"


def _md_globs(path: Path) -> list[tuple[str | None, int]]:
    """Return (enclosing function, line) for each ``.glob``/``.rglob`` of ``*.md``."""
    found: list[tuple[str | None, int]] = []

    def visit(node: ast.AST, function: str | None) -> None:
        for child in ast.iter_child_nodes(node):
            name = function
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = function or child.name
            if (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr in {"glob", "rglob"}
                and child.args
                and isinstance(child.args[0], ast.Constant)
                and str(child.args[0].value).endswith(".md")
            ):
                found.append((function, child.lineno))
            visit(child, name)

    visit(ast.parse(path.read_text(encoding="utf-8")), None)
    return found


def _glob_offenders(root: Path) -> list[str]:
    offenders = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel == EXEMPT:
            continue
        owner = "sources/video" if rel.startswith("sources/video/") else rel
        for function, line in _md_globs(path):
            if (owner, None) in ALLOWED or (owner, function) in ALLOWED:
                continue
            offenders.append(f"{rel}:{line} in {function}")
    return offenders


def test_ac_16_only_frontmatter_globs_a_wiki_for_markdown():
    require(SRC, EXEMPT, *(owner for owner, _ in ALLOWED))

    assert _glob_offenders(SRC) == []


# --------------------------------------------------------------------------
# AC-19: the import contracts
# --------------------------------------------------------------------------


def _lint(cwd: Path, *args: str, pythonpath: Path | None = None):
    env = dict(os.environ)
    if pythonpath is not None:
        env["PYTHONPATH"] = str(pythonpath)
    return subprocess.run(
        [str(LINT_IMPORTS), *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_ac_19_conformance_sits_in_layer_three_and_its_contract_is_named():
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    contracts = {c["name"]: c for c in data["tool"]["importlinter"]["contracts"]}

    order = contracts["Packages depend downwards"]["layers"]
    assert order.index("maintain") < order.index("query")
    layers = contracts["maintain is layered"]["layers"]
    assert any("conformance" in entry for entry in layers)
    assert contracts[CONTRACT]["source_modules"] == ["okf_kb.maintain.conformance"]
    assert "okf_kb.core.config" in contracts[CONTRACT]["forbidden_modules"]
    boundaries = REPO_ROOT / "tests" / "acceptance" / "test_boundaries.py"
    assert CONTRACT in boundaries.read_text(encoding="utf-8")
    result = _lint(REPO_ROOT)
    assert result.returncode == 0, result.stdout + result.stderr


def test_ac_19_importing_config_from_conformance_breaks_the_contract(tmp_path):
    copy = tmp_path / "okf_kb"
    shutil.copytree(
        SRC,
        copy,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    module = copy / "maintain" / "conformance.py"
    module.write_text(
        module.read_text(encoding="utf-8")
        + "\nimport okf_kb.core.config  # noqa: F401\n",
        encoding="utf-8",
    )

    result = _lint(
        tmp_path,
        "--config",
        str(REPO_ROOT / "pyproject.toml"),
        pythonpath=tmp_path,
    )
    output = result.stdout + result.stderr

    assert result.returncode != 0
    assert re.search(re.escape(CONTRACT) + r".*BROKEN", output)


# --------------------------------------------------------------------------
# AC-18: what clean means
# --------------------------------------------------------------------------

CLEAN_TEXTS = {
    "kb/health": PLUGINS / "kb" / "skills" / "health" / "SKILL.md",
    "kb/compile": PLUGINS / "kb" / "skills" / "compile" / "SKILL.md",
    "kb/init": PLUGINS / "kb" / "skills" / "init" / "SKILL.md",
    "kb/adopt": PLUGINS / "kb" / "skills" / "adopt" / "SKILL.md",
    "kb/verify": PLUGINS / "kb" / "skills" / "verify" / "SKILL.md",
    "template CLAUDE.md": PLUGINS
    / "kb"
    / "skills"
    / "init"
    / "templates"
    / "CLAUDE.md",
    "template pre-commit": (
        PLUGINS / "kb" / "skills" / "init" / "templates" / "pre-commit-config.yaml"
    ),
}


@pytest.mark.parametrize("name", sorted(CLEAN_TEXTS))
def test_ac_18_clean_means_no_findings_of_level_error(name):
    text = CLEAN_TEXTS[name].read_text(encoding="utf-8")

    phrase = r"no[\s#>]+findings[\s#>]+of[\s#>]+level[\s#>]+`?error`?"
    assert re.search(phrase, text, re.IGNORECASE), name
    assert "anything `kb-health` reports" not in text
    assert not re.search(r"exits non-zero on issues\s*[.;)]", text), name
