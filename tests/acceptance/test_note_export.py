"""Acceptance tests for the ``note`` tool and the ``export-note`` skill.

``note`` is the one writing tool on a server that reaches every declared bundle,
so the refusals matter as much as the writes. Each refusal is paired with a call
that succeeds once the offending input is gone, because a server without the
tool also answers with an error and writes nothing.
"""

# ruff: noqa: ANN202, S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100

from __future__ import annotations

import datetime as dt
import importlib
import json
from pathlib import Path

import anyio
import pytest
import yaml
from mcp import Client
from mcp.types import CallToolResult, TextContent

from okf_kb import config, frontmatter, mcp_server

PLUGIN = Path(__file__).parents[2] / "plugins" / "kb-query"
PREFIX = "mcp__plugin_kb-query_okf-kb__"
READ_TOOLS = {"bundles", "search", "neighbours", "roots", "shortest_path", "read"}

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


def _bundle(root: Path, okf_toml: str = "") -> Path:
    (root / "wiki").mkdir(parents=True)
    (root / "okf.toml").write_text(okf_toml, encoding="utf-8")
    return root


@pytest.fixture
def scope(tmp_path, monkeypatch) -> Path:
    """Two bundles named by the user config, seen from outside any project."""
    main = _bundle(tmp_path / "alpha-kb", '[bundle]\npurpose = "Own notes."\n')
    work = _bundle(
        tmp_path / "beta-kb",
        '[bundle]\npurpose = "Employer and client notes."\n[paths]\nraw = "sources"\n',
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
    monkeypatch.chdir(outside)
    return tmp_path


def _today() -> str:
    return dt.datetime.now().astimezone().date().isoformat()


def _outbox(scope: Path, bundle: str = "work") -> Path:
    return scope / "home" / "wiki-outbox" / bundle


def _outbox_files(scope: Path) -> list[Path]:
    root = scope / "home" / "wiki-outbox"
    return sorted(p for p in root.rglob("*") if p.is_file())


# -- writing ----------------------------------------------------------------------


@pytest.mark.parametrize("bundle", ["main", "work"])
def test_ac_1_ac_10_a_note_lands_in_the_outbox_of_its_bundle(scope, bundle):
    before = _today()
    result = _note(bundle=bundle)
    path = _written(result)

    assert path.parent == _outbox(scope, bundle)
    assert path.name in {f"{day}-pin-the-mcp-sdk.md" for day in (before, _today())}
    assert _outbox_files(scope) == [path]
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
def test_ac_2_only_a_declared_bundle_name_is_accepted(scope, bundle):
    name = str(scope / "beta-kb") if bundle == "path" else bundle

    before = _snapshot(scope)

    result = _note(bundle=name)

    assert result.is_error
    assert "main" in _text(result)
    assert "work" in _text(result)
    assert _snapshot(scope) == before


@pytest.mark.parametrize(
    "target",
    ["declared-raw", "undeclared", "linked-zone", "linked-root"],
)
def test_ac_3_an_outbox_linked_into_a_knowledge_base_is_refused(scope, target):
    external = scope / "external"
    external.mkdir()
    if target in {"declared-raw", "linked-root"}:
        destination = scope / "beta-kb" / "sources"
        destination.mkdir()
    elif target == "undeclared":
        destination = _bundle(scope / "other-kb") / "wiki"
    else:
        destination = external
        (scope / "alpha-kb" / "raw").symlink_to(external)
    roots = [*sorted(scope.glob("*-kb")), external]
    link = _outbox(scope).parent if target == "linked-root" else _outbox(scope)
    link.parent.mkdir(parents=True)
    link.symlink_to(destination)
    before = _snapshot(*roots)

    refused = _note()

    assert refused.is_error
    assert _snapshot(*roots) == before
    link.unlink()
    _written(_note())


def test_ac_4_no_call_changes_a_declared_bundle(scope):
    roots = (scope / "alpha-kb", scope / "beta-kb")
    before = _snapshot(*roots)

    _written(_note())
    assert _note().is_error
    assert _note(bundle="nope").is_error

    assert _snapshot(*roots) == before


# -- duplicates -------------------------------------------------------------------


def test_ac_5_the_same_note_is_refused_naming_the_file(scope):
    first = _written(_note())

    again = _note()

    assert again.is_error
    assert first.name in _text(again)
    assert _outbox_files(scope) == [first]


def test_ac_6_an_imported_note_is_refused_naming_it(scope):
    first = _written(_note())
    imported = scope / "beta-kb" / "sources" / "notes" / "imported-note.md"
    imported.parent.mkdir(parents=True)
    first.rename(imported)

    again = _note()

    assert again.is_error
    assert imported.name in _text(again)
    assert _outbox_files(scope) == []


@pytest.mark.usefixtures("scope")
def test_ac_7_a_taken_name_gets_a_suffix():
    outbox = importlib.import_module("okf_kb.outbox")

    def write(body: str):
        note = outbox.Note(
            bundle="work",
            title="X",
            description="A note.",
            body=body,
            author="claude-code/claude-sonnet-5-5",
            source_type="technical",
        )
        return outbox.write_note(note, dt.date(2026, 1, 2)).path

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
    ],
)
def test_ac_8_an_invalid_field_is_refused(scope, field, value):
    result = _note(**{field: value})

    assert result.is_error
    assert _outbox_files(scope) == []
    _written(_note())


def test_ac_9_an_unreadable_note_is_reported_not_fatal(scope):
    broken = _outbox(scope) / "broken.md"
    broken.parent.mkdir(parents=True)
    broken.write_text("---\ntitle: [unclosed\n---\n", encoding="utf-8")

    result = _note()

    path = _written(result)
    assert path != broken
    assert any(broken.name in w for w in result.structured_content["warnings"])


# -- the server and the plugin ----------------------------------------------------


@pytest.mark.usefixtures("scope")
def test_ac_11_bundles_reports_each_purpose():
    result = _call("bundles", {"kb": ["all"]})

    assert not result.is_error, _text(result)
    found = {b["name"]: b["purpose"] for b in result.structured_content["bundles"]}
    assert found == {"main": "Own notes.", "work": "Employer and client notes."}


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
