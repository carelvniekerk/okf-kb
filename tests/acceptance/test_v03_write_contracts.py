"""Acceptance tests AC-32 to AC-35, AC-39 and AC-40 of docs/design/okf-v0.3-write.md.

The skills, templates and documents are prose, so their contract is their text.
Two source-level rules from the design's boundary checks live here too, because
import-linter cannot express them: the legacy index name stays out of the code,
and no command that writes accepts `--kb`.

These tests sit under `tests/acceptance/` and not in `tests/test_skills.py`, so
that the lock covers them. They copy the `WRITERS` set from that file.
"""

# ruff: noqa: ANN202, S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100, S603, S607

from __future__ import annotations

import ast
import fnmatch
import importlib
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import typer
import yaml
from layout_support import require

REPO_ROOT = Path(__file__).parents[2]
PLUGINS = REPO_ROOT / "plugins"
SRC = REPO_ROOT / "src" / "okf_kb"
LINT_IMPORTS = Path(sys.executable).parent / "lint-imports"

#: Copied from tests/test_skills.py: the skills that write into a bundle.
WRITERS = {
    "kb/adopt",
    "kb/compile",
    "kb/verify",
    "kb-ingest/ingest",
    "kb-ingest/transcribe",
    "kb-video/video",
    "kb-capture/capture",
    "kb-capture/meeting",
    "kb-capture/update-brief",
}

#: The skills that write a log entry, which now go through `kb-log add`.
LOG_WRITERS = {
    "kb/adopt",
    "kb/init",
    "kb/compile",
    "kb/verify",
    "kb-ingest/ingest",
    "kb-capture/capture",
}

SPEC_LINK = "open-knowledge-format/open-knowledge-format"
SPEC_COMMIT = "527e81a"


def _skill(skill_id: str) -> tuple[dict, str]:
    plugin, name = skill_id.split("/")
    path = PLUGINS / plugin / "skills" / name / "SKILL.md"
    _, front, body = path.read_text(encoding="utf-8").split("---", 2)
    return yaml.safe_load(front), body


def _grants(meta: dict) -> list[str]:
    return re.findall(r"\S+\([^)]*\)|\S+", meta.get("allowed-tools", ""))


def _grants_command(meta: dict, command: str) -> bool:
    for grant in _grants(meta):
        if not (grant.startswith("Bash(") and grant.endswith(")")):
            continue
        if fnmatch.fnmatchcase(command, grant[5:-1]):
            return True
    return False


# --------------------------------------------------------------------------
# AC-32: the import contracts
# --------------------------------------------------------------------------


def _contracts() -> dict[str, dict]:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return {c["name"]: c for c in data["tool"]["importlinter"]["contracts"]}


def test_ac_32_the_contracts_place_upgrade_and_logbook():
    contracts = _contracts()

    layers = contracts["maintain is layered"]["layers"]
    second = next(layer for layer in layers if "upgrade" in layer)
    fourth = next(layer for layer in layers if "logbook" in layer)
    assert "health" in second
    assert "okf" in fourth
    forbidden = contracts[
        "The MCP server writes into a bundle only through the note writer"
    ]
    assert "okf_kb.maintain" in forbidden["forbidden_modules"]
    video = contracts["Nothing outside okf_kb.sources.video imports it"]
    assert "okf_kb.maintain" in video["source_modules"]


def test_ac_32_the_import_linter_passes():
    result = subprocess.run(
        [str(LINT_IMPORTS)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr


# --------------------------------------------------------------------------
# Boundary rules that import-linter cannot express
# --------------------------------------------------------------------------


def _docstring_nodes(tree: ast.AST) -> set[int]:
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(
            node,
            (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
        ):
            first = node.body[0] if node.body else None
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                found.add(id(first.value))
    return found


INDEX_NAME_OWNERS = {"core/article.py", "core/frontmatter.py"}


def _legacy_name_offenders(root: Path) -> list[str]:
    offenders = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel in INDEX_NAME_OWNERS:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docs = _docstring_nodes(tree)
        offenders.extend(
            f"{rel}:{node.lineno}"
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and "INDEX.md" in node.value
            and id(node) not in docs
        )
    return offenders


def test_the_legacy_index_name_stays_out_of_the_code():
    require(SRC, *INDEX_NAME_OWNERS)

    assert _legacy_name_offenders(SRC) == []


def _option_names(command) -> set[str]:
    names = {opt for param in command.params for opt in getattr(param, "opts", [])}
    for sub in getattr(command, "commands", {}).values():
        names |= _option_names(sub)
    return names


@pytest.mark.parametrize(
    "module",
    [
        "maintain.index_gen",
        "maintain.logbook",
        "maintain.upgrade",
        "maintain.provenance",
        "sources.ingest",
        "maintain.health",
        "maintain.export",
    ],
)
def test_no_writing_command_accepts_kb(module):
    app = importlib.import_module(f"okf_kb.{module}").app

    assert "--kb" not in _option_names(typer.main.get_command(app))


def test_kb_video_does_not_accept_kb():
    tree = ast.parse((SRC / "sources" / "video" / "cli.py").read_text(encoding="utf-8"))
    flags = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and node.value == "--kb"
    ]

    assert flags == []


# --------------------------------------------------------------------------
# AC-33: the writing skills check the install and log through kb-log
# --------------------------------------------------------------------------


@pytest.mark.parametrize("skill_id", sorted(WRITERS))
def test_ac_33_a_writing_skill_checks_the_installed_version(skill_id):
    meta, body = _skill(skill_id)

    assert "kb-doctor --min-version 0.2.0" in body
    assert _grants_command(meta, "kb-doctor --min-version 0.2.0")
    start = body.index("kb-doctor --min-version 0.2.0")
    window = body[start : start + 900]
    assert "non-zero" in window
    assert re.search(r"\bstop\b", window, re.IGNORECASE)
    assert re.search(r"older|out of date|outdated", window)
    assert "README" in window
    assert "reinstall" in window
    assert not re.search(r'uv tool install "', body)
    assert not re.search(r"^\s*(?:\$ )?pip install ", body, re.MULTILINE)


@pytest.mark.parametrize("skill_id", sorted(LOG_WRITERS))
def test_ac_33_a_skill_that_logs_uses_kb_log_add(skill_id):
    meta, body = _skill(skill_id)

    assert "kb-log add" in body
    assert "Bash(kb-log add *)" in _grants(meta)


def test_ac_33_the_capture_references_log_through_kb_log_add():
    refs = PLUGINS / "kb-capture" / "skills" / "capture" / "references"

    assert "kb-log add" in (refs / "meeting.md").read_text(encoding="utf-8")
    assert "kb-log add" in (refs / "note.md").read_text(encoding="utf-8")
    assert "kb-log add" not in (refs / "brief.md").read_text(encoding="utf-8")


def _plugin_texts() -> list[Path]:
    suffixes = {".md", ".yml", ".yaml", ".json", ".toml", ".py"}
    return [
        p
        for p in sorted(PLUGINS.rglob("*"))
        if p.is_file() and p.suffix in suffixes and "evals" not in p.parts
    ]


def test_ac_33_no_plugin_text_holds_the_old_log_heading_template():
    offenders = [
        p.relative_to(REPO_ROOT).as_posix()
        for p in _plugin_texts()
        if "## [" in p.read_text(encoding="utf-8")
    ]

    assert offenders == []


def test_ac_33_only_the_adopt_upgrade_instructions_name_the_legacy_index():
    allowed = PLUGINS / "kb" / "skills" / "adopt" / "SKILL.md"
    offenders = [
        p.relative_to(REPO_ROOT).as_posix()
        for p in _plugin_texts()
        if p != allowed and "INDEX.md" in p.read_text(encoding="utf-8")
    ]

    assert offenders == []


# --------------------------------------------------------------------------
# AC-34: the init templates
# --------------------------------------------------------------------------

TEMPLATES = PLUGINS / "kb" / "skills" / "init" / "templates"


def test_ac_34_the_okf_toml_template_has_no_version_keys():
    text = (TEMPLATES / "okf.toml").read_text(encoding="utf-8")

    assert "okf_version" not in text
    assert "kb_format" not in text
    tomllib.loads(text)


def test_ac_34_the_pre_commit_template_requires_the_current_okf_in_both_branches():
    text = (TEMPLATES / "pre-commit-config.yaml").read_text(encoding="utf-8")
    entry = next(
        line for line in text.splitlines() if "kb-index" in line and "entry:" in line
    )

    calls = re.findall(r"kb-index[^;']*", entry)

    assert len(calls) >= 2
    assert all("--require-okf 0.3" in call for call in calls), calls
    assert "non-zero" in text
    assert "outdated" in text


@pytest.mark.parametrize("name", ["settings.json", "vscode-tasks.json"])
def test_ac_34_a_template_with_placeholders_still_parses_when_they_are_empty(name):
    text = (TEMPLATES / name).read_text(encoding="utf-8")

    json.loads(re.sub(r"\{\{[A-Z_]+\}\}", "", text))


# --------------------------------------------------------------------------
# AC-35: the adopt skill
# --------------------------------------------------------------------------


def test_ac_35_adopt_handles_the_index_and_the_upgrade_in_order():
    _, body = _skill("kb/adopt")

    unversioned = re.search(
        r"unversioned[^\n]*INDEX\.md|INDEX\.md[^\n]*unversioned",
        body,
    )
    assert unversioned is not None, "adopt must handle an unversioned INDEX.md"
    assert unversioned.start() < body.index("kb-provenance migrate --write")
    assert re.search(r"okf_version[^\n]*0\.2|0\.2[^\n]*okf_version", body)
    dry = body.index("kb-upgrade --dry-run")
    plain = re.search(r"^\s*(?:\$ )?kb-upgrade\s*$", body, re.MULTILINE)
    assert plain is not None
    assert dry < plain.start()
    assert re.search(r"\bask\b", body[dry : plain.start()], re.IGNORECASE)
    assert re.search(
        r"(only|one)[^.\n]*body[^.\n]*log\.md|log\.md[^.\n]*(only|one)[^.\n]*body",
        body,
    )


# --------------------------------------------------------------------------
# AC-39, AC-40: the documents
# --------------------------------------------------------------------------

DOCUMENTS = {
    "CLAUDE.md": REPO_ROOT / "CLAUDE.md",
    "README.md": REPO_ROOT / "README.md",
    "template CLAUDE.md": TEMPLATES / "CLAUDE.md",
}


@pytest.mark.parametrize("name", sorted(DOCUMENTS))
def test_ac_39_the_documents_point_at_the_current_specification(name):
    text = DOCUMENTS[name].read_text(encoding="utf-8")

    assert SPEC_LINK in text
    assert "GoogleCloudPlatform/knowledge-catalog" not in text
    assert "GoogleCloudPlatform/open-knowledge-format" not in text
    assert SPEC_COMMIT in text


def _divergence_rows(text: str) -> list[str]:
    """Return the table rows under the heading that names divergences."""
    rows: list[str] = []
    inside = False
    for line in text.splitlines():
        if line.startswith("#"):
            inside = "ivergen" in line
        elif inside and line.startswith("|"):
            rows.append(line)
    return rows


@pytest.mark.parametrize("name", ["CLAUDE.md", "template CLAUDE.md"])
def test_ac_40_the_divergence_table_records_reading_raw_and_drops_old_rows(name):
    rows = _divergence_rows(DOCUMENTS[name].read_text(encoding="utf-8"))

    assert any("raw/" in r and "§6" in r and "§11.2" in r for r in rows), rows
    for row in rows:
        lowered = row.lower()
        assert "oldest-first" not in lowered
        assert "oldest first" not in lowered
        assert "INDEX.md" not in row
        if "§6" not in row:
            assert not re.search(r"repo(sitory)?-(root-)?relative", lowered), row
            assert not ("relative" in lowered and "resource" in lowered), row
