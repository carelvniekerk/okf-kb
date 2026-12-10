"""Acceptance tests AC-14 to AC-17 and AC-23 of docs/design/okf-v0.3-consumers.md.

These are the contracts that hold the design in place without running a bundle:
the import layers, the skill and template wording, the MCP tool descriptions, and
two AST scans that keep the trust, status and path-field rules in one module each.

The scans are only worth having if they can fail, so each is run against a source
snippet that breaks it before it is run against the package. AC-14 passes on the
code as it stands today and guards the implementation against a bad import.
"""

# ruff: noqa: ANN202, S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100, S603, S607

from __future__ import annotations

import ast
import re
import shutil
import subprocess
import sys
from pathlib import Path

import anyio
import pytest
from layout_support import require
from mcp import Client
from okf_kb.core import frontmatter

REPO_ROOT = Path(__file__).parents[2]
PACKAGE = REPO_ROOT / "src" / "okf_kb"
# The venv script when it exists, else whatever is on PATH, so a run outside the
# project venv fails on the contracts and not on a missing file.
LINT_IMPORTS = Path(sys.executable).parent / "lint-imports"
if not LINT_IMPORTS.exists():
    LINT_IMPORTS = Path(shutil.which("lint-imports") or LINT_IMPORTS)
MODULES = sorted(PACKAGE.rglob("*.py"))

COMPILE_SKILL = REPO_ROOT / "plugins" / "kb" / "skills" / "compile" / "SKILL.md"
INIT_TEMPLATE = (
    REPO_ROOT / "plugins" / "kb" / "skills" / "init" / "templates" / "CLAUDE.md"
)
WIKI_SKILL = REPO_ROOT / "plugins" / "kb-query" / "skills" / "wiki" / "SKILL.md"


def _flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


# -- AC-14 ------------------------------------------------------------------------


def test_ac_14_the_import_contracts_hold():
    result = subprocess.run(
        [str(LINT_IMPORTS)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr


# -- AC-15 ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [COMPILE_SKILL, INIT_TEMPLATE],
    ids=lambda p: p.parent.name,
)
def test_ac_15_stale_after_is_not_invented(path):
    text = _flat(path)

    assert "Omit `stale_after` when no review date is known" in text
    sentences = re.split(r"(?<=[.!?])\s", text)
    assert any(
        "revisit" in s and "substantial rewrite" in s and "`stale_after`" in s
        for s in sentences
    ), "no sentence tells the agent to revisit an existing date on a rewrite"
    assert "wherever content is pinned to something that moves" not in text


# -- AC-16 ------------------------------------------------------------------------


def _descriptions() -> dict[str, str]:
    from okf_kb.server import mcp_server  # noqa: PLC0415

    async def go():
        async with Client(mcp_server.server) as client:
            return (await client.list_tools()).tools

    return {t.name: t.description or "" for t in anyio.run(go)}


def test_ac_16_the_tools_describe_the_new_result_keys():
    described = _descriptions()

    for word in ("tier", "freshness", "replaces", "superseded_by"):
        assert re.search(rf"`?\b{word}\b`?", described["search"]), word
    assert re.search(r"standing line", described["read"], re.IGNORECASE)


def test_ac_16_the_wiki_skill_mentions_them():
    body = WIKI_SKILL.read_text(encoding="utf-8").split("---", 2)[2]

    for word in ("tier", "freshness", "replaces", "superseded_by", "standing"):
        assert re.search(rf"\b{word}\b", body), word


# -- AC-17 ------------------------------------------------------------------------

GUARDED = {"trust_tier", "freshness"}
STANDING_OWNER = "core/article.py"


def _standing_violations(source: str) -> list[str]:
    """List the ways a module reaches the two functions that ``standing`` wraps."""
    found: list[str] = []
    tree = ast.parse(source)
    # `article` is the module only where an import binds it, because index_gen
    # and graph also use `article` as the name of an Article instance.
    module_aliases = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and (node.module or "") == "okf_kb.core"
        for alias in node.names
        if alias.name == "article"
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = (node.module or "").split(".")[-1]
            found.extend(
                f"imports {alias.name}"
                for alias in node.names
                if module == "article" and alias.name in GUARDED
            )
        elif isinstance(node, ast.Name) and node.id in GUARDED:
            found.append(f"uses the bare name {node.id}")
        elif (
            isinstance(node, ast.Attribute)
            and node.attr in GUARDED
            and isinstance(node.value, ast.Name)
            and node.value.id in module_aliases
        ):
            found.append(f"calls article.{node.attr}")
    return found


@pytest.mark.parametrize(
    "source",
    [
        "from okf_kb.core.article import trust_tier\n",
        "from okf_kb.core import article\nx = article.freshness(fm)\n",
        "from okf_kb.core.article import freshness as f\n",
        "y = trust_tier(fm)\n",
    ],
)
def test_ac_17_the_scan_detects_each_way_in(source):
    assert _standing_violations(source)


def test_ac_17_a_local_named_article_is_not_the_module():
    source = "def f(article):\n    return article.freshness\n"

    assert _standing_violations(source) == []


def test_ac_17_only_article_reaches_trust_tier_and_freshness():
    require(PACKAGE, STANDING_OWNER)
    others = [p for p in MODULES if p != PACKAGE / STANDING_OWNER]
    assert len(others) > 20

    found = {
        p.relative_to(PACKAGE).as_posix(): v
        for p in others
        if (v := _standing_violations(p.read_text(encoding="utf-8")))
    }

    assert found == {}


def test_ac_17_article_defines_what_the_others_call():
    tree = ast.parse((PACKAGE / "core/article.py").read_text(encoding="utf-8"))
    defined = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}

    assert {"standing", "read_status"} <= defined


def test_ac_17_search_reads_status_through_article():
    tree = ast.parse((PACKAGE / "query/search.py").read_text(encoding="utf-8"))
    parse = next(
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name == "parse_frontmatter"
    )

    calls = [
        n
        for n in ast.walk(parse)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "read_status"
        and isinstance(n.func.value, ast.Name)
        and n.func.value.id == "article"
    ]
    assert calls


# -- AC-23 ------------------------------------------------------------------------

KEY_LITERALS = {"superseded_by", "computation", "executor", "attester", "status"}
OWNERS = {"core/frontmatter.py", "core/article.py"}
GIT_STATUS_OWNER = "maintain/upgrade.py"


def _is_git_argument(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    """Whether a constant is an argument of ``upgrade._git(...)``."""
    call = parents.get(node)
    return (
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == "_git"
    )


def _key_literals(path: Path, source: str) -> list[tuple[int, str, bool]]:
    """Find the key literals outside docstrings: (line, value, allow-listed)."""
    tree = ast.parse(source)
    parents = {c: p for p in ast.walk(tree) for c in ast.iter_child_nodes(p)}
    docstrings = {
        id(n.body[0].value)
        for n in ast.walk(tree)
        if isinstance(
            n,
            ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
        )
        and n.body
        and isinstance(n.body[0], ast.Expr)
        and isinstance(n.body[0].value, ast.Constant)
    }
    return [
        (
            n.lineno,
            n.value,
            # The one allow-list entry: git's own `status` subcommand, which is
            # no frontmatter key.
            path.as_posix().endswith(GIT_STATUS_OWNER) and _is_git_argument(n, parents),
        )
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant)
        and isinstance(n.value, str)
        and n.value in KEY_LITERALS
        and id(n) not in docstrings
    ]


def test_ac_23_the_scan_ignores_docstrings_and_catches_the_rest():
    snippet = (
        '"""Mentions status in the module docstring."""\n'
        "def f(d):\n"
        '    """Says superseded_by here."""\n'
        '    return d["status"], f"{d[\'executor\']}"\n'
    )

    found = _key_literals(Path("x.py"), snippet)

    assert [value for _, value, _ in found] == ["status", "executor"]


def test_ac_23_key_names_live_in_frontmatter_and_article_only():
    offenders = {}
    allowed = 0
    require(PACKAGE, *OWNERS, GIT_STATUS_OWNER)
    for path in MODULES:
        if path.relative_to(PACKAGE).as_posix() in OWNERS:
            continue
        for line, value, allow in _key_literals(path, path.read_text(encoding="utf-8")):
            if allow:
                allowed += 1
            else:
                offenders.setdefault(path.relative_to(PACKAGE).as_posix(), []).append(
                    f"{line}: {value!r}",
                )

    assert offenders == {}
    assert allowed == 1, "the upgrade.py allow-list entry no longer exists"


def test_ac_23_search_builds_its_key_from_the_frontmatter_constant():
    assert frontmatter.SUPERSEDED_BY == "superseded_by"
    assert frontmatter.STATUS == "status"
    tree = ast.parse((PACKAGE / "query/search.py").read_text(encoding="utf-8"))

    assert any(
        isinstance(n, ast.Attribute)
        and n.attr == "SUPERSEDED_BY"
        and isinstance(n.value, ast.Name)
        and n.value.id == "frontmatter"
        for n in ast.walk(tree)
    )
