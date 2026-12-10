"""Acceptance tests of docs/design/okf-v0.3-health.md that run ``kb-health``.

AC-1 to AC-4, AC-6, AC-8, AC-17, AC-20, AC-22, AC-23 and AC-28. Each starts from
a bundle that passes every existing check, plants defects, and reads the levels
from the report's Errors, Warnings and Info groups. Only errors set the exit
status.
"""

# ruff: noqa: ANN202, S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100

from __future__ import annotations

import importlib
import pathlib
from collections import Counter
from typing import Any

import pytest
from okf_kb.core import article as article_mod
from okf_kb.core import config
from v03_health_support import (
    LOG_V03,
    article,
    bundle,
    codes,
    groups,
    level_of,
    run_health,
    write,
)


def _conf():
    return importlib.import_module("okf_kb.maintain.conformance")


# --------------------------------------------------------------------------
# AC-1: only errors fail
# --------------------------------------------------------------------------


def test_ac_1_an_error_fails_and_warnings_and_info_do_not(tmp_path):
    root = bundle(tmp_path / "kb")
    write(root, "wiki/a.md", article("A", depth=0, extra="owner: ops\n"))
    write(root, "wiki/sub/b.md", article("B", depth=1, extra="status: archived\n"))
    write(
        root,
        "wiki/a.md",
        article("A", depth=0, extra="owner: ops\nstale_after: soon\n"),
    )

    failing, report = run_health(root)

    assert failing.exit_code == 1, failing.output
    found = groups(report)
    assert codes(found["Errors"]) == ["W101"]
    assert codes(found["Warnings"]) == ["W105"]
    assert codes(found["Info"]) == ["I-ext"]

    write(root, "wiki/a.md", article("A", depth=0, extra="owner: ops\n"))
    passing, report = run_health(root)

    assert passing.exit_code == 0, passing.output
    found = groups(report)
    assert found["Errors"] == []
    assert codes(found["Warnings"]) == ["W105"]
    assert codes(found["Info"]) == ["I-ext"]


# --------------------------------------------------------------------------
# AC-2: the existing checks stay errors
# --------------------------------------------------------------------------


EXISTING = {
    "OKF conformance": lambda r: write(
        r,
        "wiki/a.md",
        article("A", depth=0).replace("type: concept", 'type: ""'),
    ),
    "Directory indexes": lambda r: (r / "wiki" / "sub" / "index.md").unlink(),
    "Orphan Articles": lambda r: write(r, "wiki/orphan.md", article("O", depth=0)),
    "Broken Wiki Links": lambda r: write(
        r,
        "wiki/a.md",
        article("A", depth=0, body="See [m](./missing.md)."),
    ),
    "Broken Image References": lambda r: write(
        r,
        "wiki/a.md",
        article("A", depth=0, body="![i](./nope.png)"),
    ),
    "Missing Image Subdirectories": lambda r: write(
        r,
        "raw/papers/p.md",
        "# P\n\n![f](./f.png)\n",
    ),
    "Articles Missing Sources Section": lambda r: write(
        r,
        "wiki/a.md",
        article("A", depth=0).replace("## Sources", "## Refs"),
    ),
    "Stale Source Links": lambda r: write(
        r,
        "wiki/a.md",
        article("A", depth=0) + "- [Gone](../raw/gone.md)\n",
    ),
    "Missing source_files Frontmatter": lambda r: write(
        r,
        "wiki/a.md",
        "---\ntype: concept\ntitle: A\n---\n\n# A\n\nText.\n\n## Sources\n\n"
        "- [X paper](../raw/x.md)\n",
    ),
    "Stale source_files Entries": lambda r: write(
        r,
        "wiki/a.md",
        article("A", depth=0).replace(
            "    resource: ../raw/x.md",
            "    resource: ../raw/missing.md",
        ),
    ),
    "Sources Declared But Not Linked": lambda r: (
        write(r, "raw/y.md", "# Y\n"),
        write(
            r,
            "wiki/a.md",
            article("A", depth=0).replace(
                "    title: X paper\n",
                "    title: X paper\n  - id: y\n    resource: ../raw/y.md\n",
            ),
        ),
    ),
}


@pytest.mark.parametrize("section", sorted(EXISTING))
def test_ac_2_an_existing_check_still_fails_the_run_as_an_error(tmp_path, section):
    root = bundle(tmp_path / "kb")
    EXISTING[section](root)

    result, report = run_health(root)

    assert result.exit_code == 1, result.output
    assert section in codes(groups(report)["Errors"])


# --------------------------------------------------------------------------
# AC-3, AC-4: staleness is info; an unreadable date and a duplicate key are
# errors in a 0.3 bundle and warnings in a legacy one
# --------------------------------------------------------------------------


@pytest.mark.parametrize(("legacy", "level"), [(False, "Errors"), (True, "Warnings")])
def test_ac_3_a_stale_page_is_info_and_an_unreadable_date_follows_the_version(
    tmp_path,
    legacy,
    level,
):
    root = bundle(tmp_path / "kb", legacy=legacy)
    write(
        root,
        "wiki/a.md",
        article("A", depth=0, legacy=legacy, extra='stale_after: "2026-06-01"\n'),
    )
    write(
        root,
        "wiki/sub/b.md",
        article("B", depth=1, legacy=legacy, extra="stale_after: soon\n"),
    )

    _, report = run_health(root, fail=False)

    assert level_of(report, "I-stale") == "Info"
    assert level_of(report, "W101") == level
    stale = [x for x in groups(report)["Info"] if x.startswith("- `I-stale`")]
    bad = [x for x in groups(report)[level] if x.startswith("- `W101`")]
    assert len(stale) == 1
    assert "a.md" in stale[0]
    assert "b.md" in bad[0]


@pytest.mark.parametrize(("legacy", "level"), [(False, "Errors"), (True, "Warnings")])
def test_ac_4_a_duplicate_key_follows_the_version(tmp_path, legacy, level):
    root = bundle(tmp_path / "kb", legacy=legacy)
    write(
        root,
        "wiki/a.md",
        article("A", depth=0, legacy=legacy, extra="type: concept\n"),
    )

    _, report = run_health(root, fail=False)

    lines = groups(report)[level]
    duplicate = [line for line in lines if line.startswith("- `E007`")]
    assert len(duplicate) == 1
    assert "type" in duplicate[0]


# --------------------------------------------------------------------------
# AC-6, AC-8: the reserved files
# --------------------------------------------------------------------------


def test_ac_6_frontmatter_in_a_sub_index_or_the_log_is_an_error(tmp_path):
    root = bundle(tmp_path / "kb")
    write(root, "wiki/sub/index.md", "---\ntitle: Sub\n---\n\n# Sub\n\n- [B](./b.md)\n")
    write(root, "wiki/log.md", "---\ntitle: Log\n---\n\n" + LOG_V03)

    result, report = run_health(root)

    assert result.exit_code == 1, result.output
    errors = codes(groups(report)["Errors"])
    assert "E004" in errors
    assert "E006" in errors


def test_ac_8_a_legacy_bundle_gets_no_log_or_index_finding(tmp_path):
    root = bundle(tmp_path / "kb", legacy=True)
    write(root, "wiki/sub/INDEX.md", "---\ntitle: Sub\n---\n\n# Sub\n\n- [B](./b.md)\n")
    log = root / "wiki" / "log.md"
    log.write_text("---\ntitle: Log\n---\n\n" + log.read_text(encoding="utf-8"))

    result, report = run_health(root)

    assert result.exit_code == 0, result.output
    every = [c for lines in groups(report).values() for c in codes(lines)]
    for code in ("E004", "E005", "E006", "W118", "W117"):
        assert code not in every


# --------------------------------------------------------------------------
# AC-17: three planted defects, three findings
# --------------------------------------------------------------------------


def test_ac_17_three_planted_defects_give_exactly_three_findings(tmp_path):
    root = bundle(tmp_path / "kb")
    write(root, "wiki/a.md", article("A", depth=0, extra="title: A\n"))
    write(root, "wiki/sub/b.md", article("B", depth=1, extra="stale_after: soon\n"))
    write(root, "wiki/log.md", LOG_V03 + "\n## Notes\n\n* **Update**: misc\n")

    result, report = run_health(root)

    assert result.exit_code == 1, result.output
    found = groups(report)
    assert sorted(codes(found["Errors"])) == ["E005", "E007", "W101"]
    assert found["Warnings"] == []
    assert found["Info"] == []


# --------------------------------------------------------------------------
# AC-20: the new checks read each article once
# --------------------------------------------------------------------------


#: Reads of one article by the checks that stay outside conformance.py. On commit
#: c8b321b, before Stage C, the same 200-page bundle gave 14 reads per page; one of
#: them was check_staleness, whose read now belongs to conformance.check_wiki.
EXISTING_READS_PER_PAGE = 13


def _count_reads(monkeypatch) -> Counter:
    counter: Counter = Counter()
    real = pathlib.Path.open

    def counting(self: pathlib.Path, *args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
        mode = args[0] if args else kwargs.get("mode", "r")
        if "r" in mode and "+" not in mode:
            counter[self.resolve()] += 1
        return real(self, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "open", counting)
    return counter


def test_ac_20_the_new_checks_read_each_article_once(tmp_path):
    root = bundle(tmp_path / "kb")
    names = [f"p{n:03d}" for n in range(198)]
    for name in names:
        write(root, f"wiki/{name}.md", article(name.upper(), depth=0))
    listing = "".join(f"- [{n}](./{n}.md)\n" for n in names)
    index = root / "wiki" / "index.md"
    index.write_text(index.read_text(encoding="utf-8") + listing, encoding="utf-8")
    pages = [root / "wiki" / f"{n}.md" for n in names]
    pages += [root / "wiki" / "a.md", root / "wiki" / "sub" / "b.md"]
    conformance = _conf()

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(conformance, "check_wiki", lambda *_a, **_k: [])
        baseline = _count_reads(mp)
        run_health(root)
    with pytest.MonkeyPatch.context() as mp:
        full = _count_reads(mp)
        run_health(root)

    assert len(pages) == 200
    for page in pages:
        key = page.resolve()
        assert baseline[key] == EXISTING_READS_PER_PAGE, (page.name, baseline[key])
        assert full[key] - baseline[key] == 1, (page.name, full[key], baseline[key])


# --------------------------------------------------------------------------
# AC-22: a new rule is one function and one tuple entry
# --------------------------------------------------------------------------


def test_ac_22_an_appended_rule_reaches_the_report_unchanged(tmp_path, monkeypatch):
    conformance = _conf()

    def dummy(ctx):
        return [
            conformance.Finding(
                level=conformance.Level.WARNING,
                code="X-DUMMY",
                path=ctx.path,
                line=None,
                message="a rule added in the test",
            ),
        ]

    monkeypatch.setattr(conformance, "RULES", (*conformance.RULES, dummy))
    root = bundle(tmp_path / "kb")

    _, report = run_health(root, fail=False)

    assert level_of(report, "X-DUMMY") == "Warnings"


# --------------------------------------------------------------------------
# AC-23, AC-28: legacy warnings, and an unquoted version
# --------------------------------------------------------------------------


def test_ac_23_a_legacy_bundle_with_v03_faults_only_warns(tmp_path):
    root = bundle(tmp_path / "kb", legacy=True)
    write(
        root,
        "wiki/a.md",
        article("A", depth=0, legacy=True).replace(
            "by: claude-code/claude-opus-4-6",
            "by: Carel",
        ),
    )
    write(
        root,
        "wiki/sub/b.md",
        article("B", depth=1, legacy=True, extra="stale_after: soon\ntitle: B\n"),
    )
    index = root / "wiki" / "INDEX.md"
    index.write_text(
        index.read_text(encoding="utf-8").replace('"0.2"', "0.2"),
        encoding="utf-8",
    )

    result, report = run_health(root)

    assert result.exit_code == 0, result.output
    found = groups(report)
    assert found["Errors"] == []
    assert found["Info"] == []
    assert sorted(codes(found["Warnings"])) == ["E007", "W101", "W103", "W117"]


def test_ac_28_an_unquoted_current_version_is_current_and_an_error(tmp_path):
    root = bundle(tmp_path / "kb")
    index = root / "wiki" / "index.md"
    index.write_text(
        index.read_text(encoding="utf-8").replace('"0.3"', "0.3"),
        encoding="utf-8",
    )
    cfg = config.load(root)

    result, report = run_health(root)

    assert article_mod.bundle_version(cfg) == "0.3"
    assert article_mod.is_legacy(article_mod.bundle_version(cfg)) is False
    assert result.exit_code == 1
    assert level_of(report, "W117") == "Errors"
