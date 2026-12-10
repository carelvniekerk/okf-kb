"""Acceptance tests for the ``note`` tool and the ``export-note`` skill.

``note`` is the one writing tool on a server that reaches every declared bundle,
and it writes into them, so the refusals matter as much as the writes. Each
refusal is paired with a call that succeeds, because a server without the tool
also answers with an error and writes nothing.
"""

# ruff: noqa: ANN202, S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100, S603, S607

from __future__ import annotations

import ast
import datetime as dt
import importlib
import json
import os
import re
import subprocess
from pathlib import Path

import anyio
import pytest
import yaml
from layout_support import PACKAGE, STRUCTURE, require
from mcp import Client
from mcp.types import CallToolResult, TextContent
from okf_kb.core import config, frontmatter
from okf_kb.server import mcp_server

REPO = Path(__file__).parents[2]
PLUGINS = REPO / "plugins"
PLUGIN = PLUGINS / "kb-query"
PREFIX = "mcp__plugin_kb-query_okf-kb__"
READ_TOOLS = {"bundles", "search", "neighbours", "roots", "shortest_path", "read"}

ACCEPTS = "[bundle]\naccepts_notes = true\n"

NOTE = {
    "bundle": "work",
    "title": "Pin the MCP SDK",
    "description": "Why the SDK is pinned.",
    "body": "We pin the SDK because a minor release renamed a class.",
    "author": "claude-code/claude-sonnet-5-5",
    "source_type": "discussion",
    "tags": ["mcp"],
}


def _call(name: str, arguments: dict) -> CallToolResult:
    async def go() -> CallToolResult:
        async with Client(mcp_server.server) as client:
            return await client.call_tool(name, arguments)

    return anyio.run(go)


def _note(**changes: object) -> CallToolResult:
    return _call("note", NOTE | changes)


def _text(result: CallToolResult) -> str:
    return "".join(b.text for b in result.content if isinstance(b, TextContent))


def _written(result: CallToolResult) -> Path:
    assert not result.is_error, _text(result)
    return Path(result.structured_content["path"])


def _snapshot(*roots: Path) -> dict[str, bytes | None]:
    """Map every file and directory under the roots to its bytes."""
    return {
        str(path): path.read_bytes() if path.is_file() else None
        for root in roots
        for path in sorted(root.rglob("*"))
    }


def _bundle(root: Path, okf_toml: str) -> Path:
    (root / "wiki").mkdir(parents=True)
    (root / "okf.toml").write_text(okf_toml, encoding="utf-8")
    return root


@pytest.fixture
def scope(tmp_path, monkeypatch) -> Path:
    """Two bundles named by the user config, seen from outside any project."""
    main = _bundle(tmp_path / "alpha-kb", ACCEPTS + 'purpose = "Own notes."\n')
    work = _bundle(
        tmp_path / "beta-kb",
        ACCEPTS + 'purpose = "Client notes."\n[paths]\nraw = "sources"\n',
    )
    user_config = tmp_path / "xdg" / "okf-kb" / "config.toml"
    user_config.parent.mkdir(parents=True)
    user_config.write_text(
        f'[bundles]\nmain = "{main}"\nwork = "{work}"\n',
        encoding="utf-8",
    )
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv(config.ENV_ROOT, raising=False)
    # Under a pre-commit hook git exports these, and they would point the git
    # commands below at this repository's index.
    for name in [key for key in os.environ if key.startswith("GIT_")]:
        monkeypatch.delenv(name)
    monkeypatch.chdir(outside)
    return tmp_path


def _today() -> str:
    return dt.datetime.now().astimezone().date().isoformat()


def _files(*roots: Path) -> list[Path]:
    return sorted(p for root in roots for p in root.rglob("*") if p.is_file())


def _notes(scope: Path) -> list[Path]:
    """Every file in either bundle's notes folder."""
    return _files(
        scope / "alpha-kb" / "raw" / "notes",
        scope / "beta-kb" / "sources" / "notes",
    )


# -- writing ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("bundle", "folder"),
    [("main", "alpha-kb/raw/notes"), ("work", "beta-kb/sources/notes")],
)
def test_ac_1_ac_10_a_note_lands_in_the_raw_notes_of_its_bundle(scope, bundle, folder):
    before = _today()
    result = _note(bundle=bundle)
    path = _written(result)

    assert path.parent == scope / folder
    assert path.name in {f"{day}-pin-the-mcp-sdk.md" for day in (before, _today())}
    assert _notes(scope) == [path]
    document = frontmatter.load(path)
    meta = document.frontmatter
    assert set(meta) == {
        "type",
        "title",
        "description",
        "author",
        "date_added",
        "source_type",
        "tags",
        "origin_id",
    }
    assert meta["type"] == "note"
    assert str(meta["date_added"]) == path.name[:10]
    for key in ("title", "description", "author", "source_type", "tags"):
        assert meta[key] == NOTE[key], key
    assert "# Pin the MCP SDK" in document.body
    assert str(NOTE["body"]) in document.body
    assert meta["origin_id"] == result.structured_content["origin_id"]
    assert meta["origin_id"].startswith("sha256:")


@pytest.mark.parametrize("bundle", ["nope", "path", "all", "../x"])
def test_ac_2_only_a_name_from_the_user_config_is_accepted(scope, bundle):
    name = str(scope / "beta-kb") if bundle == "path" else bundle
    before = _snapshot(scope)

    result = _note(bundle=name)

    assert result.is_error
    assert "main" in _text(result)
    assert "work" in _text(result)
    assert _snapshot(scope) == before
    assert _written(_note()).parent == scope / "beta-kb" / "sources" / "notes"


@pytest.mark.parametrize(
    "target",
    ["wiki", "outside", "other-bundle", "inside-the-bundle", "linked-raw"],
)
def test_ac_3_a_linked_notes_folder_is_refused(scope, target):
    work, main = scope / "beta-kb", scope / "alpha-kb"
    destination = {
        "wiki": work / "wiki",
        "outside": scope / "external",
        "other-bundle": main / "raw" / "notes",
        "inside-the-bundle": work / "output",
        "linked-raw": main / "wiki",
    }[target]
    destination.mkdir(parents=True, exist_ok=True)
    link = work / "sources" if target == "linked-raw" else work / "sources" / "notes"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(destination)
    roots = (main, work, scope / "external")
    before = _snapshot(*roots)

    refused = _note()

    assert refused.is_error
    assert _snapshot(*roots) == before
    link.unlink()
    assert _written(_note()).parent == work / "sources" / "notes"


def test_ac_4_a_call_adds_one_file_and_changes_none(scope):
    main, work = scope / "alpha-kb", scope / "beta-kb"
    for root, raw in ((main, "raw"), (work, "sources")):
        (root / raw / "notes").mkdir(parents=True)
        (root / raw / "notes" / "old.md").write_text("Old.\n", encoding="utf-8")
        (root / "wiki" / "index.md").write_text("# Index\n", encoding="utf-8")
        (root / "wiki" / "log.md").write_text("# Log\n", encoding="utf-8")
    before = _snapshot(main, work)

    path = _written(_note())
    after = _snapshot(main, work)

    assert set(after) - set(before) == {str(path)}
    assert path.parent == work / "sources" / "notes"
    assert {key: after.get(key, b"gone") for key in before} == before
    assert _note().is_error
    assert _note(bundle="nope").is_error
    assert _snapshot(main, work) == after


# -- duplicates -------------------------------------------------------------------


def test_ac_5_the_same_note_is_refused_naming_the_file(scope):
    first = _written(_note())

    again = _note()

    assert again.is_error
    assert first.name in _text(again)
    assert _notes(scope) == [first]


def test_ac_6_a_note_filed_in_a_subfolder_is_refused_naming_it(scope):
    first = _written(_note())
    filed = first.parent / "mcp" / "filed-note.md"
    filed.parent.mkdir()
    first.rename(filed)

    again = _note()

    assert again.is_error
    assert filed.name in _text(again)
    assert _notes(scope) == [filed]


@pytest.mark.usefixtures("scope")
def test_ac_7_a_taken_name_gets_a_suffix():
    rawnote = importlib.import_module("okf_kb.server.rawnote")

    def write(body: str):
        note = rawnote.Note(
            bundle="work",
            title="X",
            description="A note.",
            body=body,
            author="claude-code/claude-sonnet-5-5",
            source_type="technical",
        )
        return rawnote.write_note(note, dt.date(2026, 1, 2)).path

    first = write("One.")
    content = first.read_bytes()
    second = write("Two.")

    assert first.name == "2026-01-02-x.md"
    assert second.name == "2026-01-02-x-2.md"
    assert first.read_bytes() == content


# -- field validation -------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("author", "human:carel"),
        ("author", "human:carel/x"),
        ("body", "  \n"),
        ("description", " "),
        ("title", "!!! ..."),
        ("title", "日本語"),
        ("title", "Two\nlines"),
        ("description", "Two\nlines"),
        ("tags", ["two\nlines"]),
    ],
)
def test_ac_8_an_invalid_field_is_refused(scope, field, value):
    before = _snapshot(scope)

    result = _note(**{field: value})

    assert result.is_error
    assert _snapshot(scope) == before
    path = _written(_note())
    assert _notes(scope) == [path]


def test_ac_9_an_unreadable_note_is_reported_not_fatal(scope):
    broken = scope / "beta-kb" / "sources" / "notes" / "broken.md"
    broken.parent.mkdir(parents=True)
    broken.write_text("---\ntitle: [unclosed\n---\n", encoding="utf-8")

    result = _note()

    path = _written(result)
    assert path.parent == broken.parent
    assert path != broken
    assert any(broken.name in w for w in result.structured_content["warnings"])


# -- which bundles take notes -----------------------------------------------------


@pytest.mark.parametrize("setting", ["", "accepts_notes = false\n"])
def test_ac_18_a_bundle_that_has_not_opted_in_is_refused(scope, setting):
    okf_toml = scope / "alpha-kb" / "okf.toml"
    okf_toml.write_text(f"[bundle]\n{setting}", encoding="utf-8")
    before = _snapshot(scope)

    result = _note(bundle="main")

    assert result.is_error
    assert str(okf_toml) in _text(result)
    assert "accepts_notes" in _text(result)
    assert _snapshot(scope) == before
    okf_toml.write_text(ACCEPTS, encoding="utf-8")
    _written(_note(bundle="main"))


def test_ac_19_a_project_file_cannot_redirect_a_note(scope, monkeypatch):
    other = _bundle(scope / "other-kb", ACCEPTS)
    project = scope / "project"
    project.mkdir()
    (project / ".okf-kb.toml").write_text(
        f'[paths]\nwork = "{other}"\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(project)

    listed = _call("bundles", {"kb": ["all"]})
    before = _snapshot(other)
    path = _written(_note())

    assert not listed.is_error, _text(listed)
    entries = {b["path"]: b for b in listed.structured_content["bundles"]}
    assert entries[str(other)]["name"] == "work"
    assert entries[str(other)]["accepts_notes"] is False
    assert entries[str(scope / "alpha-kb")]["accepts_notes"] is True
    assert path.parent == scope / "beta-kb" / "sources" / "notes"
    assert _snapshot(other) == before


@pytest.mark.parametrize("known_by", ["project", "walk-up"])
def test_ac_20_a_name_the_user_config_lacks_is_refused(scope, monkeypatch, known_by):
    other = _bundle(scope / "other-kb", ACCEPTS)
    if known_by == "project":
        project = scope / "project"
        project.mkdir()
        (project / ".okf-kb.toml").write_text(
            f'[paths]\nside = "{other}"\n',
            encoding="utf-8",
        )
        monkeypatch.chdir(project)
        name = "side"
    else:
        monkeypatch.chdir(other)
        name = other.name
    before = _snapshot(scope)

    result = _note(bundle=name)

    assert result.is_error
    assert _snapshot(scope) == before
    _written(_note())


def test_ac_21_a_non_boolean_opt_in_is_refused(scope):
    okf_toml = scope / "beta-kb" / "okf.toml"
    okf_toml.write_text('[bundle]\naccepts_notes = "yes"\n', encoding="utf-8")
    before = _snapshot(scope)

    result = _note()

    assert result.is_error
    assert "accepts_notes" in _text(result)
    assert _snapshot(scope) == before
    _written(_note(bundle="main"))


def test_ac_22_the_note_is_left_uncommitted(scope):
    work = scope / "beta-kb"

    def git(*args: str) -> str:
        done = subprocess.run(
            ["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *args],
            cwd=work,
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.strip()

    git("init", "-q")
    git("add", "okf.toml")
    git("-c", "commit.gpgsign=false", "commit", "-q", "-m", "init")
    head = git("rev-parse", "HEAD")

    path = _written(_note())

    assert git("rev-parse", "HEAD") == head
    assert git("status", "--porcelain", "--untracked-files=all") == (
        f"?? sources/notes/{path.name}"
    )


# -- the server and the plugins ---------------------------------------------------


def test_ac_11_bundles_reports_each_purpose_and_opt_in(scope):
    (scope / "alpha-kb" / "okf.toml").write_text(
        '[bundle]\npurpose = "Own notes."\n',
        encoding="utf-8",
    )

    result = _call("bundles", {"kb": ["all"]})

    assert not result.is_error, _text(result)
    found = {
        b["name"]: (b["purpose"], b["accepts_notes"])
        for b in result.structured_content["bundles"]
    }
    assert found == {
        "main": ("Own notes.", False),
        "work": ("Client notes.", True),
    }


def test_ac_26_a_malformed_user_config_is_reported_inside_a_bundle(scope, monkeypatch):
    monkeypatch.chdir(scope / "alpha-kb")
    user_config = scope / "xdg" / "okf-kb" / "config.toml"
    assert not _call("bundles", {}).is_error
    user_config.write_text("[bundles\n", encoding="utf-8")

    result = _call("bundles", {})

    assert result.is_error
    assert str(user_config) in _text(result)


def test_ac_12_ac_17_the_one_server_lists_note_as_a_writing_tool():
    async def go():
        async with Client(mcp_server.server) as client:
            return (await client.list_tools()).tools

    tools = {t.name: t.annotations for t in anyio.run(go)}
    declared = json.loads((PLUGIN / ".mcp.json").read_text(encoding="utf-8"))

    assert set(tools) == READ_TOOLS | {"note"}
    assert tools["note"].read_only_hint is False
    assert tools["note"].destructive_hint is False
    for name in READ_TOOLS:
        assert tools[name].read_only_hint is True, name
    assert set(declared["mcpServers"]) == {"okf-kb"}


def test_ac_16_the_export_skill_is_model_invocable_and_grants_no_write():
    path = PLUGIN / "skills" / "export-note" / "SKILL.md"

    meta = yaml.safe_load(path.read_text(encoding="utf-8").split("---", 2)[1])

    assert meta.get("disable-model-invocation", False) is False
    assert set(meta["allowed-tools"].split()) == {
        f"{PREFIX}bundles",
        f"{PREFIX}search",
    }


def test_ac_23_compile_lists_untracked_notes_one_by_one():
    skill = PLUGINS / "kb" / "skills" / "compile" / "SKILL.md"

    commands = [
        line
        for line in skill.read_text(encoding="utf-8").splitlines()
        if "git status" in line and "-- <raw>" in line
    ]

    assert commands
    assert all("--untracked-files=all" in line for line in commands)


ALLOWED_IMPORTS = {"core.config", "core.frontmatter"}


def _okf_imports(source: str) -> set[str]:
    """Return what a module of ``okf_kb/server/`` imports from okf_kb."""
    packages = {"okf_kb", *(f"okf_kb.{name}" for name in STRUCTURE)}
    imported: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = ["okf_kb", "server"][: 3 - node.level] if node.level else []
            module = ".".join([*base, *filter(None, [node.module])])
            names = (
                [f"{module}.{alias.name}" for alias in node.names]
                if module in packages
                else [module]
            )
        else:
            continue
        imported |= {
            n.removeprefix("okf_kb.") for n in names if n.startswith("okf_kb.")
        }
    return imported


def test_ac_24_the_note_writer_imports_only_config_and_frontmatter():
    require(PACKAGE, *(f"{name.replace('.', '/')}.py" for name in ALLOWED_IMPORTS))
    source = PACKAGE / "server" / "rawnote.py"

    imported = _okf_imports(source.read_text(encoding="utf-8"))

    assert imported
    assert imported <= ALLOWED_IMPORTS


def test_ac_25_no_skill_stages_the_whole_raw_zone():
    commands = [
        (str(path.relative_to(REPO)), match.group(1).split())
        for path in sorted(PLUGINS.glob("*/skills/**/*.md"))
        for match in re.finditer(r"git add ([^`\n&;|#]*)", path.read_text("utf-8"))
    ]

    assert commands
    assert [
        (path, args)
        for path, args in commands
        if any(re.sub(r"(/(\.|\*(\.md)?)?)+$", "", a) in {"<raw>", "raw"} for a in args)
    ] == []
