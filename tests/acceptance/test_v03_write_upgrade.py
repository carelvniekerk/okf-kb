"""Acceptance tests AC-14 to AC-23, AC-36 and AC-37 of docs/design/okf-v0.3-write.md.

`kb-upgrade` moves a v0.2 bundle to v0.3. The cases that matter most are the
ones where it must not leave a half-upgraded bundle: a failed write or rename,
a failed rollback, and a hard stop before the root index. Those use the
fault-injection seams in `v03_write_support`.
"""

# ruff: noqa: ANN202, S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100, S603, S607

from __future__ import annotations

import importlib
import re
import shutil
import tomllib

import pytest
from conftest import GitBundle, needs_git
from okf_kb.core import article, config, frontmatter
from okf_kb.maintain import okf
from typer.testing import CliRunner
from v03_write_support import (
    ALPHA,
    Kill,
    legacy_bundle,
    listing,
    patch_renames,
    patch_writes,
    snapshot,
)

runner = CliRunner()

pytestmark = needs_git


def _upgrade(*args: str):
    app = importlib.import_module("okf_kb.maintain.upgrade").app
    return runner.invoke(app, list(args))


def _make(tmp_path, monkeypatch, name: str) -> GitBundle:
    root = tmp_path / name
    root.mkdir()
    monkeypatch.chdir(root)
    return legacy_bundle(GitBundle(root))


def _meta(path) -> dict:
    return frontmatter.load(path).frontmatter


def _settle(bundle: GitBundle) -> None:
    """Commit whatever a failed run left, so the next run's tree is clean."""
    bundle.git("add", "-A")
    bundle.git("commit", "-q", "--allow-empty", "-m", "settle")


# --------------------------------------------------------------------------
# AC-14, AC-15: dry run, and the guards on a real run
# --------------------------------------------------------------------------


def test_ac_14_dry_run_prints_a_diff_and_writes_nothing(bundle):
    legacy_bundle(bundle)
    before = snapshot(bundle.root)

    result = _upgrade("--dry-run")

    assert result.exit_code == 0, result.output
    assert "@@" in result.output
    assert "wiki/a.md" in result.output
    assert "4 file(s) to edit, 2 to rename" in result.output
    assert snapshot(bundle.root) == before


def test_ac_15_outside_git_the_upgrade_has_no_undo_and_refuses(bundle):
    legacy_bundle(bundle)
    shutil.rmtree(bundle.root / ".git")
    before = snapshot(bundle.root)

    result = _upgrade()

    assert result.exit_code == 1
    assert "git" in result.output.lower()
    assert snapshot(bundle.root) == before


def test_ac_15_uncommitted_changes_block_a_real_run(bundle):
    legacy_bundle(bundle)
    (bundle.root / "wiki" / "a.md").write_text(ALPHA + "\nedited\n", encoding="utf-8")
    before = snapshot(bundle.root)

    result = _upgrade()

    assert result.exit_code == 1
    assert re.search(r"commit|stash|uncommitted", result.output, re.IGNORECASE)
    assert snapshot(bundle.root) == before


# --------------------------------------------------------------------------
# AC-16, AC-17, AC-18: what an upgrade changes, and what it leaves alone
# --------------------------------------------------------------------------

KEPT_PREFIXES = ("stale_after:", "date_updated:", "  at:", "    at:", "verified:")


def test_ac_16_upgrade_rewrites_the_bundle_to_v03(bundle):
    legacy_bundle(bundle)
    wiki = bundle.root / "wiki"
    alpha_before = (wiki / "a.md").read_text(encoding="utf-8")

    result = _upgrade()

    assert result.exit_code == 0, result.output
    for directory in (wiki, wiki / "sub"):
        names = listing(directory)
        assert "index.md" in names
        assert "INDEX.md" not in names
    root_meta = _meta(wiki / "index.md")
    assert root_meta["okf_version"] == "0.3"
    assert root_meta["kb_format"] == "2.0"
    assert root_meta["title"] == "Legacy KB"
    assert root_meta["description"] == "A legacy bundle."

    toml_text = (bundle.root / "okf.toml").read_text(encoding="utf-8")
    table = tomllib.loads(toml_text).get("bundle", {})
    for key in ("title", "description", "okf_version", "kb_format"):
        assert key not in table
    assert "# keep this comment" in toml_text

    alpha = _meta(wiki / "a.md")
    beta = _meta(wiki / "sub" / "b.md")
    assert alpha["sources"][0]["resource"] == "../raw/papers/my%20x.md"
    assert beta["sources"][0]["resource"] == "../../raw/papers/my%20x.md"
    assert alpha["sources"][0]["author"] == "process:claude"
    assert alpha["generated"]["by"] == "claude-code/claude-opus-4-6"
    assert beta["generated"]["by"] == "process:claude"

    log = (wiki / "log.md").read_text(encoding="utf-8")
    assert re.search(r"^## \[", log, re.MULTILINE) is None
    assert "## 2026-04-02" in log
    assert "Ingested one paper." in log

    alpha_after = (wiki / "a.md").read_text(encoding="utf-8")
    for prefix in KEPT_PREFIXES:
        before_lines = [x for x in alpha_before.splitlines() if x.startswith(prefix)]
        after_lines = [x for x in alpha_after.splitlines() if x.startswith(prefix)]
        assert after_lines == before_lines, prefix
    assert frontmatter.parse(alpha_after)[1] == frontmatter.parse(alpha_before)[1]


def test_ac_17_a_second_run_has_nothing_to_do(bundle):
    legacy_bundle(bundle)
    assert _upgrade().exit_code == 0

    result = _upgrade()

    assert result.exit_code == 0, result.output
    assert "Already OKF 0.3. Nothing to do." in result.output


def test_ac_18_raw_files_change_only_their_author_line(bundle):
    legacy_bundle(bundle)
    before = snapshot(bundle.root)

    result = _upgrade()

    assert result.exit_code == 0, result.output
    after = snapshot(bundle.root)
    hand = "raw/handwritten/h.md"
    assert after[hand] == before[hand]
    raw_x = "raw/papers/my x.md"
    old = before[raw_x].decode().splitlines()
    new = after[raw_x].decode().splitlines()
    assert len(old) == len(new)
    changed = [(a, b) for a, b in zip(old, new, strict=True) if a != b]
    assert changed == [("author: claude", "author: process:claude")]


# --------------------------------------------------------------------------
# AC-19, AC-20, AC-23: what the upgrade will not guess
# --------------------------------------------------------------------------


def test_ac_19_a_wiki_page_that_cannot_be_edited_stops_the_run(bundle):
    legacy_bundle(bundle, commit=False)
    bundle.write(
        "wiki/flow.md",
        "---\ntype: concept\ntitle: Flow\n"
        "sources: [{id: x, resource: raw/papers/my x.md}]\n---\n\n# Flow\n",
    )
    bundle.commit("flow page")
    before = snapshot(bundle.root)

    result = _upgrade()

    assert result.exit_code == 1
    assert "wiki/flow.md" in result.output
    assert snapshot(bundle.root) == before


def test_ac_19_a_raw_file_with_flow_style_sources_is_noted_and_left_alone(bundle):
    legacy_bundle(bundle, commit=False)
    bundle.write(
        "raw/flow.md",
        "---\ntitle: Flow\n"
        "sources: [{id: x, resource: r.md, author: claude}]\n---\n\nbody\n",
    )
    bundle.commit("flow raw file")
    before = snapshot(bundle.root)["raw/flow.md"]

    result = _upgrade()

    assert result.exit_code == 0, result.output
    assert re.search(r"^note\s.*raw/flow\.md", result.output, re.MULTILINE)
    assert snapshot(bundle.root)["raw/flow.md"] == before


def test_ac_19_a_raw_file_that_cannot_be_read_is_noted_and_left_alone(bundle):
    legacy_bundle(bundle, commit=False)
    bundle.write("raw/bad.md", "---\nauthor: [unclosed\n---\n\nbody\n")
    bundle.commit("bad raw file")
    before = snapshot(bundle.root)["raw/bad.md"]

    result = _upgrade()

    assert result.exit_code == 0, result.output
    assert re.search(r"^note\s.*raw/bad\.md", result.output, re.MULTILINE)
    assert snapshot(bundle.root)["raw/bad.md"] == before


@pytest.mark.parametrize("dry_run", [True, False])
def test_ac_20_an_author_that_is_not_an_actor_is_reported_not_changed(
    bundle,
    dry_run,
):
    legacy_bundle(bundle, commit=False)
    bundle.write(
        "wiki/a.md",
        ALPHA.replace("author: claude", "author: Carel van Niekerk"),
    )
    bundle.commit("person as author")

    result = _upgrade(*(["--dry-run"] if dry_run else []))

    assert result.exit_code == 0, result.output
    assert re.search(
        r"^note\s.*wiki/a\.md.*Carel van Niekerk",
        result.output,
        re.MULTILINE,
    )
    if not dry_run:
        alpha = _meta(bundle.root / "wiki" / "a.md")
        assert alpha["sources"][0]["author"] == "Carel van Niekerk"


def test_ac_23_a_source_that_does_not_resolve_is_noted_and_kept(bundle):
    legacy_bundle(bundle, commit=False)
    gone = ALPHA.replace(
        "    author: claude\n---",
        "    author: claude\n  - id: gone\n    resource: raw/missing.md\n---",
    )
    bundle.write("wiki/a.md", gone)
    bundle.commit("dangling source")

    result = _upgrade()

    assert result.exit_code == 0, result.output
    assert re.search(r"^note\s.*raw/missing\.md", result.output, re.MULTILINE)
    alpha = _meta(bundle.root / "wiki" / "a.md")
    assert alpha["sources"][1]["resource"] == "raw/missing.md"


# --------------------------------------------------------------------------
# AC-21, AC-36, AC-37: all or nothing
# --------------------------------------------------------------------------


def _clean_run_counts(tmp_path, monkeypatch) -> tuple[int, int]:
    """Run a fault-free upgrade and count its writes and `git mv` calls."""
    root = _make(tmp_path, monkeypatch, "count").root
    with pytest.MonkeyPatch.context() as mp:
        writes = patch_writes(mp, root)
        renames = patch_renames(mp)
        result = _upgrade()
    assert result.exit_code == 0, result.output
    return writes["count"], renames["mv"]


def _assert_untouched_and_retryable(bundle, before, result) -> None:
    assert result.exit_code == 1, result.output
    assert re.search(
        r"nothing.*changed|changed.*nothing",
        result.output,
        re.IGNORECASE | re.DOTALL,
    )
    assert snapshot(bundle.root) == before
    _settle(bundle)
    retry = _upgrade()
    assert retry.exit_code == 0, retry.output
    cfg = config.load(bundle.root)
    assert not article.is_legacy(article.bundle_version(cfg))


def test_ac_21_a_failed_write_leaves_every_file_as_it_was(tmp_path, monkeypatch):
    writes, _ = _clean_run_counts(tmp_path, monkeypatch)
    assert writes >= 6, "the upgrade must write through Path.write_text"

    for n in range(1, writes + 1):
        bundle = _make(tmp_path, monkeypatch, f"w{n}")
        before = snapshot(bundle.root)
        with pytest.MonkeyPatch.context() as mp:
            patch_writes(mp, bundle.root, fail_at=n)
            result = _upgrade()
        _assert_untouched_and_retryable(bundle, before, result)


def test_ac_21_a_failed_rename_leaves_every_name_as_it_was(tmp_path, monkeypatch):
    _, renames = _clean_run_counts(tmp_path, monkeypatch)
    assert renames >= 2, "the upgrade must rename through git mv"

    for n in range(1, renames + 1):
        bundle = _make(tmp_path, monkeypatch, f"r{n}")
        before = snapshot(bundle.root)
        with pytest.MonkeyPatch.context() as mp:
            patch_renames(mp, fail_at=n)
            result = _upgrade()
        _assert_untouched_and_retryable(bundle, before, result)


def test_ac_36_a_file_that_cannot_be_restored_is_named(tmp_path, monkeypatch):
    writes, _ = _clean_run_counts(tmp_path, monkeypatch)
    bundle = _make(tmp_path, monkeypatch, "norollback")
    with pytest.MonkeyPatch.context() as mp:
        patch_writes(
            mp,
            bundle.root,
            fail_at=writes,
            block_after=lambda rel: rel == "wiki/a.md",
        )
        result = _upgrade()

    assert result.exit_code == 1
    lines = result.output.splitlines()
    start = next(i for i, line in enumerate(lines) if "restor" in line.lower())
    failure = "\n".join(lines[start:])
    assert "wiki/a.md" in failure
    assert "wiki/sub/b.md" not in failure


def test_ac_37_a_stop_before_the_root_index_leaves_a_bundle_that_can_finish(
    tmp_path,
    monkeypatch,
):
    bundle = _make(tmp_path, monkeypatch, "killed")
    with pytest.MonkeyPatch.context() as mp:
        patch_writes(
            mp,
            bundle.root,
            kill_when=lambda rel, text: (
                rel == "wiki/index.md" and 'okf_version: "0.3"' in text
            ),
        )
        with pytest.raises(Kill):
            _upgrade()

    cfg = config.load(bundle.root)
    assert article.is_legacy(article.bundle_version(cfg))
    assert "index.md" in listing(bundle.root / "wiki")
    assert "INDEX.md" not in listing(bundle.root / "wiki")
    table = tomllib.loads((bundle.root / "okf.toml").read_text(encoding="utf-8"))
    assert "okf_version" not in table.get("bundle", {})
    _settle(bundle)
    retry = _upgrade()
    assert retry.exit_code == 0, retry.output
    assert "INDEX.md" not in listing(bundle.root / "wiki")
    assert not article.is_legacy(article.bundle_version(config.load(bundle.root)))
    alpha = _meta(bundle.root / "wiki" / "a.md")
    assert alpha["sources"][0]["resource"] == "../raw/papers/my%20x.md"
    assert alpha["generated"]["by"] == "claude-code/claude-opus-4-6"


# --------------------------------------------------------------------------
# AC-22: single-line edits
# --------------------------------------------------------------------------

SPACED = """\
---
type:    concept
# a comment line that must survive
title: A
generated:
  by:   claude
  at: "2026-04-01T12:00:00Z"
sources:
  - id: s   # inline comment on an unedited line
    resource: raw/x.md
    author:  claude
---

Body  with   spacing.
"""


def test_ac_22_only_the_edited_lines_change():
    updated = okf.rewrite_frontmatter(SPACED, lambda value: "../" + value)

    old = SPACED.splitlines()
    new = updated.splitlines()
    assert len(old) == len(new)
    changed = [a.strip() for a, b in zip(old, new, strict=True) if a != b]
    assert changed == ["by:   claude", "resource: raw/x.md", "author:  claude"]
    data = frontmatter.parse(updated)[0]
    assert data["generated"]["by"] == "process:claude"
    assert data["sources"][0]["resource"] == "../raw/x.md"
    assert data["sources"][0]["author"] == "process:claude"
