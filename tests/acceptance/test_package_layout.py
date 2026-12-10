"""Acceptance tests of docs/design/package-layout.md: AC-1 to AC-9 and AC-11.

AC-10 is the run of the whole suite and has no test of its own. The import
contracts are tried on copies of the package that break them on purpose, each
after the unbroken copy has passed, so a lint run that fails for another reason
does not count as the contract biting.
"""

# ruff: noqa: ANN202, S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100, S603, S607

from __future__ import annotations

import importlib
import os
import re
import shutil
import subprocess
import sys
from importlib.metadata import entry_points
from pathlib import Path

import pytest
from layout_support import PACKAGE, REPO_ROOT, STRUCTURE

LINT_IMPORTS = Path(sys.executable).parent / "lint-imports"
PYPROJECT = REPO_ROOT / "pyproject.toml"
DOWNWARDS = "Packages depend downwards"
SERVER_WRITES = "The MCP server writes into a bundle only through the note writer"
VIDEO = "Nothing outside okf_kb.sources.video imports it"

COMMANDS = {
    f"kb-{name}"
    for name in (
        "upgrade",
        "log",
        "search",
        "stats",
        "export",
        "ingest",
        "health",
        "doctor",
        "graph",
        "read",
        "mcp",
        "index",
        "provenance",
        "video",
    )
}


def _copy(tmp_path: Path) -> Path:
    copy = tmp_path / "okf_kb"
    shutil.copytree(PACKAGE, copy, ignore=shutil.ignore_patterns("__pycache__"))
    return copy


def _append(path: Path, line: str) -> None:
    path.write_text(
        f"{path.read_text(encoding='utf-8')}\n{line}\n",
        encoding="utf-8",
    )


def _lint(tmp_path: Path, config: Path = PYPROJECT) -> tuple[int, str]:
    result = subprocess.run(
        [str(LINT_IMPORTS), "--no-cache", "--config", str(config)],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode, result.stdout + result.stderr


def _assert_broken(output: str, contract: str) -> None:
    assert re.search(re.escape(contract) + r".*BROKEN", output), output


def test_ac_1_the_package_holds_only_the_five_subpackages():
    top = {
        p.name
        for p in PACKAGE.iterdir()
        if p.name != "__pycache__" and not p.name.startswith(".")
    }

    assert top == {"__init__.py", *STRUCTURE}
    for package, modules in STRUCTURE.items():
        held = {
            p.stem if p.suffix == ".py" else p.name
            for p in (PACKAGE / package).iterdir()
            if p.name not in {"__init__.py", "__pycache__"} and p.name[0] != "."
        }
        assert held == modules, package


def test_ac_2_every_command_resolves_inside_a_subpackage():
    scripts = {
        e.name: e
        for e in entry_points(group="console_scripts")
        if e.name.startswith("kb-")
    }

    assert set(scripts) == COMMANDS
    for name, script in scripts.items():
        assert script.module.split(".")[1] in STRUCTURE, name
        assert callable(script.load()), name


@pytest.mark.parametrize(
    "old",
    sorted(m for modules in STRUCTURE.values() for m in modules),
)
def test_ac_3_an_old_dotted_path_no_longer_imports(old):
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(f"okf_kb.{old}")


@pytest.mark.parametrize(
    "added",
    ["newthing.py", *(f"{package}/newthing.py" for package in STRUCTURE)],
)
def test_ac_4_a_module_that_no_layer_places_fails_the_lint(tmp_path, added):
    copy = _copy(tmp_path)
    code, output = _lint(tmp_path)
    assert code == 0, output

    (copy / added).write_text('"""Unplaced."""\n', encoding="utf-8")
    code, output = _lint(tmp_path)

    assert code != 0, output
    assert "newthing" in output


@pytest.mark.parametrize("importer", ["server/mcp_server.py", "server/rawnote.py"])
def test_ac_5_a_new_writer_is_forbidden_without_a_contract_edit(tmp_path, importer):
    copy = _copy(tmp_path)
    (copy / "maintain" / "newwriter.py").write_text(
        '"""A new writer."""\n',
        encoding="utf-8",
    )
    text = PYPROJECT.read_text(encoding="utf-8")
    assert text.count('"gitmeta"') == 1
    config = tmp_path / "pyproject.toml"
    config.write_text(
        text.replace('"gitmeta"', '"gitmeta | newwriter"'),
        encoding="utf-8",
    )
    code, output = _lint(tmp_path, config)
    assert code == 0, output

    _append(copy / importer, "import okf_kb.maintain.newwriter")
    code, output = _lint(tmp_path, config)

    assert code != 0, output
    _assert_broken(output, SERVER_WRITES)


@pytest.mark.parametrize(
    ("importer", "imported"),
    [
        ("query/graph.py", "okf_kb.maintain.okf"),
        ("query/graph.py", "okf_kb.server.rawnote"),
        ("query/graph.py", "okf_kb.sources.ingest"),
        ("core/config.py", "okf_kb.query.graph"),
    ],
)
def test_ac_6_an_upward_import_breaks_the_package_order(tmp_path, importer, imported):
    copy = _copy(tmp_path)
    code, output = _lint(tmp_path)
    assert code == 0, output

    _append(copy / importer, f"import {imported}")
    code, output = _lint(tmp_path)

    assert code != 0, output
    _assert_broken(output, DOWNWARDS)


@pytest.mark.parametrize(
    "importer",
    [
        "core/links.py",
        "query/graph.py",
        "maintain/export.py",
        "server/mcp_server.py",
        "sources/ingest.py",
    ],
)
def test_ac_7_only_the_video_package_imports_itself(tmp_path, importer):
    copy = _copy(tmp_path)
    code, output = _lint(tmp_path)
    assert code == 0, output

    _append(copy / importer, "import okf_kb.sources.video")
    code, output = _lint(tmp_path)

    assert code != 0, output
    _assert_broken(output, VIDEO)


def test_ac_8_a_source_checkout_is_still_recognised(monkeypatch, tmp_path):
    from okf_kb.core import extras  # noqa: PLC0415

    assert extras._is_source_checkout() is True

    installed = tmp_path / "site-packages" / "okf_kb" / "core" / "extras.py"
    monkeypatch.setattr(extras, "__file__", str(installed))

    assert extras._is_source_checkout() is False


# -- AC-9: a scan that names an absent file fails --------------------------------


@pytest.mark.parametrize(
    ("module", "constant", "bogus", "scan"),
    [
        (
            "test_v03_health_scope",
            "ALLOWED",
            {("query/gone.py", None)},
            "test_ac_16_only_frontmatter_globs_a_wiki_for_markdown",
        ),
        (
            "test_v03_health_scope",
            "EXEMPT",
            "core/gone.py",
            "test_ac_16_only_frontmatter_globs_a_wiki_for_markdown",
        ),
        (
            "test_v03_consumers_contracts",
            "STANDING_OWNER",
            "core/gone.py",
            "test_ac_17_only_article_reaches_trust_tier_and_freshness",
        ),
        (
            "test_v03_consumers_contracts",
            "OWNERS",
            {"core/gone.py"},
            "test_ac_23_key_names_live_in_frontmatter_and_article_only",
        ),
        (
            "test_v03_consumers_contracts",
            "GIT_STATUS_OWNER",
            "maintain/gone.py",
            "test_ac_23_key_names_live_in_frontmatter_and_article_only",
        ),
        (
            "test_v03_write_contracts",
            "INDEX_NAME_OWNERS",
            {"core/gone.py"},
            "test_the_legacy_index_name_stays_out_of_the_code",
        ),
        (
            "test_v03_write_tools",
            "SEED_OWNERS",
            {"maintain/gone.py"},
            "test_ac_24_only_index_gen_reads_the_config_seeds",
        ),
        (
            "test_note_export",
            "ALLOWED_IMPORTS",
            {"core.config", "core.frontmatter", "core.gone"},
            "test_ac_24_the_note_writer_imports_only_config_and_frontmatter",
        ),
    ],
)
def test_ac_9_a_scan_naming_an_absent_file_fails(
    monkeypatch,
    module,
    constant,
    bogus,
    scan,
):
    scans = importlib.import_module(module)
    held = getattr(scans, constant)
    monkeypatch.setattr(
        scans,
        constant,
        held | bogus if isinstance(held, set) else bogus,
    )

    with pytest.raises(AssertionError, match="gone"):
        getattr(scans, scan)()


def test_ac_9_the_reachability_scan_rejects_an_absent_module():
    boundaries = importlib.import_module("test_boundaries")

    with pytest.raises(AssertionError, match="no such module"):
        boundaries._reachable("query.gone")


# -- AC-11: an offence at a new path is reported ----------------------------------


def test_ac_11_an_indirect_import_of_the_index_generator_is_reached(tmp_path):
    boundaries = importlib.import_module("test_boundaries")
    copy = _copy(tmp_path)
    assert "maintain.index_gen" not in boundaries._reachable("query.graph", copy)

    _append(copy / "core" / "links.py", "from okf_kb.maintain import index_gen")

    assert "maintain.index_gen" in boundaries._reachable("query.graph", copy)


def test_ac_11_the_other_scans_report_offences_at_the_new_paths(tmp_path):
    copy = _copy(tmp_path)
    _append(
        copy / "query" / "stats.py",
        'def _offence(p, cfg):\n    return p.glob("*.md"), cfg.title, "INDEX.md"',
    )

    globs = importlib.import_module("test_v03_health_scope")._glob_offenders(copy)
    names = importlib.import_module("test_v03_write_contracts")
    seeds = importlib.import_module("test_v03_write_tools")._config_seed_readers(copy)

    assert [o.split(":")[0] for o in globs] == ["query/stats.py"]
    legacy = names._legacy_name_offenders(copy)
    assert [o.split(":")[0] for o in legacy] == ["query/stats.py"]
    assert [o.split(":")[0] for o in seeds] == ["query/stats.py"]


@pytest.mark.parametrize(
    "source",
    [
        "from okf_kb.core import article\nx = article.trust_tier(fm)\n",
        "from okf_kb.core.article import freshness\n",
    ],
)
def test_ac_11_the_standing_scan_sees_the_new_paths(source):
    consumers = importlib.import_module("test_v03_consumers_contracts")

    assert consumers._standing_violations(source)


@pytest.mark.parametrize(
    "source",
    [
        "from okf_kb.maintain import okf\n",
        "from okf_kb.maintain.okf import migrate\n",
        "import okf_kb.maintain.okf\n",
        "from ..maintain import okf\n",
    ],
)
def test_ac_11_the_note_writer_scan_sees_the_new_paths(source):
    note = importlib.import_module("test_note_export")

    assert note._okf_imports(source) - note.ALLOWED_IMPORTS
