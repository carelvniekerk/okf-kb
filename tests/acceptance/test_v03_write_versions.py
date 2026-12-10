"""Acceptance tests AC-1 to AC-13 of docs/design/okf-v0.3-write.md.

The bundle version decides what a writer may do: a legacy bundle is refused
before any file changes, a current one gets `index.md`, root metadata and the
OKF v0.3 log form. Modules the design adds (`logbook`, `upgrade`) are imported
inside the tests, so a missing module fails one test and not the whole file.
"""

# ruff: noqa: ANN202, S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100, S603, S607

from __future__ import annotations

import importlib
import os
import re
from pathlib import Path
from unittest import mock

import pytest
from conftest import GitBundle, needs_git
from okf_kb.core import article, config, frontmatter
from okf_kb.maintain import index_gen, provenance
from okf_kb.sources import ingest
from typer.testing import CliRunner
from v03_write_support import (
    OLD_LOG,
    ROOT_INDEX_V02,
    legacy_bundle,
    listing,
    snapshot,
    v03_bundle,
)

runner = CliRunner()


def _mod(name: str):
    return importlib.import_module(f"okf_kb.{name}")


def _root_meta(bundle: GitBundle) -> dict:
    return frontmatter.load(bundle.root / "wiki" / "index.md").frontmatter


def _in_order(original: list[str], updated: list[str]) -> bool:
    """Whether every line of ``original`` appears in ``updated``, in order."""
    cursor = iter(updated)
    return all(line in cursor for line in original)


# --------------------------------------------------------------------------
# AC-1 .. AC-4: the version decides who may write
# --------------------------------------------------------------------------

LEGACY_ROOTS = {
    "declared": ROOT_INDEX_V02,
    "undeclared": "---\ntitle: No version\n---\n\n# No version\n",
}


def _invocations(bundle: GitBundle) -> dict:
    doc = bundle.write("raw/papers/doc.docx", "not a real document")
    return {
        "kb-index": lambda: runner.invoke(index_gen.app, []),
        "kb-log add": lambda: runner.invoke(
            _mod("maintain.logbook").app,
            ["add", "--type", "compile", "--title", "T"],
        ),
        "migrate --write": lambda: runner.invoke(
            provenance.app,
            ["migrate", "--write"],
        ),
        "relink --write": lambda: runner.invoke(provenance.app, ["relink", "--write"]),
        "kb-ingest convert": lambda: runner.invoke(ingest.app, ["convert", str(doc)]),
    }


@needs_git
@pytest.mark.parametrize("root_kind", sorted(LEGACY_ROOTS))
@pytest.mark.parametrize(
    "command",
    [
        "kb-index",
        "kb-log add",
        "migrate --write",
        "relink --write",
        "kb-ingest convert",
    ],
)
def test_ac_1_a_legacy_bundle_is_refused_before_any_change(
    bundle,
    command,
    root_kind,
):
    legacy_bundle(bundle, commit=False)
    (bundle.root / "wiki" / "INDEX.md").write_text(
        LEGACY_ROOTS[root_kind],
        encoding="utf-8",
    )
    invoke = _invocations(bundle)[command]
    bundle.commit("legacy")
    before = snapshot(bundle.root)

    result = invoke()

    assert result.exit_code == 1, result.output
    assert "kb-upgrade --dry-run" in result.output
    assert snapshot(bundle.root) == before


def test_ac_2_a_bundle_without_a_root_index_takes_the_current_version(bundle):
    bundle.write("okf.toml", "")
    bundle.write("wiki/a.md", "---\ntype: concept\ntitle: A\n---\n\n# A\n")

    cfg = config.load(bundle.root)
    result = runner.invoke(index_gen.app, [])

    assert article.bundle_version(cfg) == "0.3"
    assert result.exit_code == 0, result.output
    assert "index.md" in listing(bundle.root / "wiki")


def test_ac_3_a_newer_declared_version_is_kept(bundle):
    v03_bundle(bundle, version="0.4")

    result = runner.invoke(index_gen.app, [])

    assert article.is_legacy("0.4") is False
    assert result.exit_code == 0, result.output
    assert _root_meta(bundle)["okf_version"] == "0.4"


@pytest.mark.parametrize(
    ("written", "expected"),
    [("0.3", "0.3"), ("0.4", "0.4"), ("1.0", "1.0")],
)
def test_ac_42_an_unquoted_version_is_read_as_its_string_form(
    bundle,
    written,
    expected,
):
    bundle.write("okf.toml", "")
    bundle.write(
        "wiki/index.md",
        f"---\nokf_version: {written}\n---\n\n# KB\n",
    )

    cfg = config.load(bundle.root)

    assert article.bundle_version(cfg) == expected
    assert article.is_legacy(article.bundle_version(cfg)) is False


def test_ac_42_an_unquoted_old_version_is_still_legacy(bundle):
    bundle.write("okf.toml", "")
    bundle.write("wiki/index.md", "---\nokf_version: 0.2\n---\n\n# KB\n")

    cfg = config.load(bundle.root)

    assert article.bundle_version(cfg) == "0.2"
    assert article.is_legacy(article.bundle_version(cfg)) is True


@pytest.mark.parametrize("version", ["abc", "0.x", "", "1.2.3a", "0.2", "0.1", "0"])
def test_ac_4_an_unreadable_or_old_version_is_legacy(version):
    assert article.is_legacy(version) is True


def test_ac_4_the_current_version_is_not_legacy():
    assert article.is_legacy("0.3") is False
    assert article.is_legacy("1.0") is False


# --------------------------------------------------------------------------
# AC-5 .. AC-9: index.md, root metadata, find_index
# --------------------------------------------------------------------------


def test_ac_5_kb_index_writes_index_md_and_root_metadata(bundle):
    bundle.write(
        "okf.toml",
        '[bundle]\ntitle = "Seed title"\ndescription = "Seed description."\n',
    )
    bundle.write("wiki/a.md", "---\ntype: concept\ntitle: A\n---\n\n# A\n")
    bundle.write("wiki/sub/b.md", "---\ntype: concept\ntitle: B\n---\n\n# B\n")

    result = runner.invoke(index_gen.app, [])

    assert result.exit_code == 0, result.output
    for directory in (bundle.root / "wiki", bundle.root / "wiki" / "sub"):
        names = listing(directory)
        assert "index.md" in names
        assert "INDEX.md" not in names
    meta = _root_meta(bundle)
    assert meta["okf_version"] == "0.3"
    assert meta["kb_format"] == "2.0"
    assert meta["title"] == "Seed title"
    assert meta["description"] == "Seed description."


def test_ac_6_root_frontmatter_keys_survive_regeneration(bundle):
    v03_bundle(bundle)
    bundle.write(
        "wiki/index.md",
        '---\nokf_version: "0.3"\nlicense: CC-BY-4.0\nx-acme-owner: ops\n---\n\n# KB\n',
    )

    result = runner.invoke(index_gen.app, [])

    assert result.exit_code == 0, result.output
    meta = _root_meta(bundle)
    assert meta["license"] == "CC-BY-4.0"
    assert meta["x-acme-owner"] == "ops"


def test_ac_7_subdirectory_indexes_have_no_frontmatter(bundle):
    v03_bundle(bundle)

    result = runner.invoke(index_gen.app, [])

    assert result.exit_code == 0, result.output
    sub = bundle.root / "wiki" / "sub"
    assert "index.md" in listing(sub)
    text = (sub / "index.md").read_text(encoding="utf-8")
    assert not text.startswith("---")


def test_ac_8_find_index_reads_the_listing_not_the_volume(tmp_path):
    with mock.patch.object(os, "listdir", return_value=["INDEX.md", "a.md"]):
        assert article.find_index(tmp_path) == tmp_path / "INDEX.md"
    with mock.patch.object(os, "listdir", return_value=["index.md", "a.md"]):
        assert article.find_index(tmp_path) == tmp_path / "index.md"
    with mock.patch.object(os, "listdir", return_value=["INDEX.md", "index.md"]):
        assert article.find_index(tmp_path) == tmp_path / "index.md"
    with mock.patch.object(os, "listdir", return_value=["a.md"]):
        assert article.find_index(tmp_path) is None


def test_ac_8_find_index_keeps_the_spelling_on_disk(tmp_path):
    (tmp_path / "INDEX.md").write_text("# x\n", encoding="utf-8")

    found = article.find_index(tmp_path)

    assert found is not None
    assert found.name == "INDEX.md"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("index.md", True),
        ("INDEX.md", True),
        ("Index.md", False),
        ("a.md", False),
        ("log.md", False),
    ],
)
def test_ac_8_is_index_filename_accepts_both_spellings(name, expected):
    assert article.is_index_filename(name) is expected


def test_ac_9_require_okf_compares_with_the_written_version(bundle):
    v03_bundle(bundle)

    ok = runner.invoke(index_gen.app, ["--require-okf", "0.3"])
    too_new = runner.invoke(index_gen.app, ["--require-okf", "0.4"])

    assert ok.exit_code == 0, ok.output
    assert too_new.exit_code == 1
    assert article.OKF_VERSION in too_new.output


def test_ac_9_require_okf_compares_the_build_not_the_bundle(bundle):
    v03_bundle(bundle, version="0.4")

    result = runner.invoke(index_gen.app, ["--require-okf", "0.4"])

    assert result.exit_code == 1
    assert article.OKF_VERSION in result.output


# --------------------------------------------------------------------------
# AC-10 .. AC-12: kb-log add
# --------------------------------------------------------------------------


def _add(*extra: str):
    return runner.invoke(_mod("maintain.logbook").app, ["add", *extra])


def test_ac_10_log_entries_go_under_their_date_newest_first(bundle):
    v03_bundle(bundle)
    log = bundle.root / "wiki" / "log.md"
    original = log.read_text(encoding="utf-8").splitlines()

    first = _add("--type", "compile", "--title", "First entry", "--date", "2026-12-05")
    after_first = log.read_text(encoding="utf-8").splitlines()
    second = _add(
        "--type",
        "compile",
        "--title",
        "Second entry",
        "--date",
        "2026-12-05",
    )
    after_second = log.read_text(encoding="utf-8").splitlines()

    assert first.exit_code == 0, first.output
    assert second.exit_code == 0, second.output
    assert after_first.index("## 2026-12-05") < after_first.index("## 2026-11-30")
    assert _in_order(original, after_first)
    assert _in_order(original, after_second)
    assert after_second.count("## 2026-12-05") == 1
    titles = [i for i, line in enumerate(after_second) if "entry" in line.lower()]
    assert "Second entry" in after_second[titles[0]]
    assert "First entry" in after_second[titles[1]]


def test_ac_11_a_bad_type_or_date_is_a_parameter_error(bundle):
    v03_bundle(bundle)
    log = bundle.root / "wiki" / "log.md"
    before = log.read_bytes()

    bad_type = _add("--type", "nonsense", "--title", "T")
    bad_date = _add("--type", "compile", "--title", "T", "--date", "01.12.2026")

    assert bad_type.exit_code == 2
    assert bad_date.exit_code == 2
    assert log.read_bytes() == before


def test_ac_12_an_old_form_log_is_refused(bundle):
    v03_bundle(bundle)
    log = bundle.root / "wiki" / "log.md"
    log.write_text(OLD_LOG, encoding="utf-8")
    bundle.commit("old log")
    before = log.read_bytes()

    result = _add("--type", "compile", "--title", "T")

    assert result.exit_code == 1
    assert "kb-upgrade" in result.output
    assert log.read_bytes() == before


# --------------------------------------------------------------------------
# AC-13: logbook.convert
# --------------------------------------------------------------------------


def test_ac_13_convert_groups_entries_by_date_and_is_idempotent():
    logbook = _mod("maintain.logbook")

    converted = logbook.convert(OLD_LOG)

    lines = converted.splitlines()
    assert lines.count("## 2026-04-02") == 1
    assert lines.count("## 2026-04-01") == 1
    assert lines.index("## 2026-04-02") < lines.index("## 2026-04-01")
    assert re.search(r"^## \[", converted, re.MULTILINE) is None
    first, second = lines.index("## 2026-04-02"), lines.index("## 2026-04-01")
    assert first < lines.index("## 2026-04-01")
    after_new = "\n".join(lines[first:second])
    after_old = "\n".join(lines[second:])
    assert "First entry" in after_old
    assert "Second entry" in after_new
    assert "Third entry" in after_new
    for fragment in (
        "First entry",
        "Ingested one paper.",
        "Second entry",
        "Compiled alpha.",
        "Third entry",
        "Verified alpha.",
    ):
        assert fragment in converted
    assert logbook.convert(converted) == converted


def test_ac_13_convert_names_the_line_of_an_unknown_heading():
    logbook = _mod("maintain.logbook")
    text = "# Log\n\n## [2026-01-01] 📥 ingest | One\n\nbody\n\n## Miscellany\n\nx\n"

    with pytest.raises(ValueError, match=r"\b7\b"):
        logbook.convert(text)


# Keep the unused-import linter honest about the shared fixtures.
_ = Path
