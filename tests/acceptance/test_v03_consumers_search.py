"""Acceptance tests of docs/design/okf-v0.3-consumers.md, decision D2: search.

AC-5 to AC-9, AC-18, AC-19, AC-21, AC-22 and AC-24. A hidden (non-current) hit
names its replacement in ``superseded_by``, and search follows the field.

Choices the design leaves open, fixed here:

* ``replaces`` and ``superseded_by`` hold wiki-relative POSIX paths, the same form
  as a result's ``rel``, because that is what an agent passes to ``read``.
* Every matching article has a one-word title and a 12-word body, so the ranking
  among them is decided by how often each says the query term and by nothing else.
  Each test asserts the ranking it relies on from an ``include_deprecated`` run.
"""

# ruff: noqa: ANN202, S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from okf_kb.query import search
from typer.testing import CliRunner
from v03_consumers_support import (
    QUERY,
    make_bundle,
    mentions,
    neutral,
    page,
    rels,
    write,
)

runner = CliRunner()


def _deprecated(title: str, count: int, target: str, **kw: Any) -> str:  # noqa: ANN401
    return page(
        title,
        mentions(count),
        status="deprecated",
        superseded_by=target,
        **kw,
    )


def _current(title: str, count: int = 0, **kw: Any) -> str:  # noqa: ANN401
    return page(title, mentions(count) if count else "No mention here at all.", **kw)


def _run(bundles, **kw: Any):  # noqa: ANN401
    return search.search(QUERY, bundles, **kw)


# -- AC-5 and AC-6 ----------------------------------------------------------------


def _pair(tmp_path):
    return make_bundle(
        tmp_path / "kb",
        {
            "old.md": _deprecated("Old", 10, "./new.md"),
            "new.md": _current("New"),
            "f0.md": _current("Fone", 3),
            "f1.md": _current("Ftwo", 2),
            "f2.md": _current("Fthree", 1),
            "f3.md": _current("Ffour", 1),
            **neutral(6),
        },
    )


def test_ac_5_a_hidden_hit_is_replaced_by_its_successor(tmp_path):
    bundle = _pair(tmp_path)
    reference = _run([bundle], top_k=3, include_deprecated=True)
    assert rels(reference)[0] == "old.md"

    results = _run([bundle], top_k=3)

    assert len(results) == 3
    assert "old.md" not in rels(results)
    assert rels(results).count("new.md") == 1
    new = next(r for r in results if r["rel"] == "new.md")
    assert new["replaces"] == ["old.md"]


def test_ac_6_include_deprecated_keeps_the_hit_and_injects_nothing(tmp_path):
    bundle = _pair(tmp_path)

    results = _run([bundle], top_k=10, include_deprecated=True)

    old = next(r for r in results if r["rel"] == "old.md")
    assert old["superseded_by"] == "new.md"
    assert "new.md" not in rels(results)


def test_ac_6_a_matching_replacement_keeps_its_own_hit(tmp_path):
    bundle = make_bundle(
        tmp_path / "kb",
        {
            "old.md": _deprecated("Old", 10, "./new.md"),
            "new.md": _current("New", 6),
            "f0.md": _current("Fone", 2),
            **neutral(6),
        },
    )
    reference = _run([bundle], top_k=10, include_deprecated=True)
    assert set(rels(reference)) == {"old.md", "new.md", "f0.md"}

    new = next(r for r in reference if r["rel"] == "new.md")

    assert not new.get("replaces")
    assert (
        next(r for r in reference if r["rel"] == "old.md")["superseded_by"] == "new.md"
    )


# -- AC-7 -------------------------------------------------------------------------


def _loop_files() -> dict[str, str]:
    return {
        "a.md": _deprecated("Alpha", 8, "./b.md"),
        "b.md": _deprecated("Beta", 6, "./a.md"),
    }


@pytest.mark.parametrize(
    "files",
    [
        pytest.param(_loop_files(), id="cycle"),
        pytest.param(
            {"a.md": _deprecated("Alpha", 8, "./gone.md")},
            id="missing-file",
        ),
        pytest.param(
            {"a.md": _deprecated("Alpha", 8, "https://example.com/new.md")},
            id="url",
        ),
        pytest.param(
            {"a.md": _deprecated("Alpha", 8, "../outside.md")},
            id="outside-the-wiki",
        ),
    ],
)
def test_ac_7_a_chain_that_ends_nowhere_gives_no_replacement(tmp_path, files):
    root = tmp_path / "kb"
    write(root, "outside.md", _current("Outside", 4))
    bundle = make_bundle(
        root,
        {
            **files,
            # A working chain beside the broken one. It shows that following is
            # active, so an empty replacement list cannot come from a no-op.
            "g.md": _deprecated("Good", 7, "./h.md"),
            "h.md": _current("Heir"),
            "f0.md": _current("Fone", 3),
            "f1.md": _current("Ftwo", 2),
            **neutral(6),
        },
    )
    reference = _run([bundle], top_k=10, include_deprecated=True)
    assert {"a.md", "g.md", "f0.md", "f1.md"} <= set(rels(reference))

    results = _run([bundle], top_k=10)

    assert sorted(rels(results)) == ["f0.md", "f1.md", "h.md"]


# -- AC-8 -------------------------------------------------------------------------


def test_ac_8_a_chain_is_followed_to_the_first_current_article(tmp_path):
    bundle = make_bundle(
        tmp_path / "kb",
        {
            "a.md": _deprecated("Alpha", 4, "./b.md"),
            "b.md": page(
                "Beta",
                "No mention here at all.",
                status="deprecated",
                superseded_by="./c.md",
            ),
            "c.md": _current("Gamma"),
            "f0.md": _current("Fone", 8),
            "f1.md": _current("Ftwo", 1),
            **neutral(6),
        },
    )
    reference = _run([bundle], top_k=3, include_deprecated=True)
    assert rels(reference) == ["f0.md", "a.md", "f1.md"]

    results = _run([bundle], top_k=3)

    assert rels(results) == ["f0.md", "c.md", "f1.md"]
    assert results[1]["score"] == reference[1]["score"]
    assert results[1]["replaces"] == ["a.md"]


# -- AC-9 -------------------------------------------------------------------------


def _bundle_with_pair(root: Path, successor_title: str | None):
    files = {
        "old.md": _deprecated("Old", 10, "./new.md"),
        **neutral(5),
    }
    if successor_title:
        files["new.md"] = _current(successor_title)
    return make_bundle(root, files)


def test_ac_9_each_bundle_resolves_its_own_replacement(tmp_path):
    first = _bundle_with_pair(tmp_path / "a", "Newa")
    second = _bundle_with_pair(tmp_path / "b", "Newb")

    results = _run([first, second], top_k=5)

    assert len(results) == 2
    by_bundle = {r["bundle"]: r for r in results}
    assert set(by_bundle) == {"a", "b"}
    for bundle, title in ((first, "Newa"), (second, "Newb")):
        hit = by_bundle[bundle.name]
        assert hit["rel"] == "new.md"
        assert hit["title"] == title
        assert hit["replaces"] == ["old.md"]
        assert Path(hit["path"]).resolve() == (bundle.config.wiki / "new.md").resolve()


def test_ac_9_a_replacement_missing_from_its_own_bundle_is_not_borrowed(tmp_path):
    has_it = _bundle_with_pair(tmp_path / "a", "Newa")
    lacks_it = _bundle_with_pair(tmp_path / "b", None)

    results = _run([has_it, lacks_it], top_k=5)

    assert [(r["bundle"], r["rel"]) for r in results] == [("a", "new.md")]
    assert results[0]["replaces"] == ["old.md"]


# -- AC-18 ------------------------------------------------------------------------


def test_ac_18_a_replacement_must_pass_the_filters_itself(tmp_path):
    bundle = make_bundle(
        tmp_path / "kb",
        {
            "old.md": _deprecated("Old", 10, "./new.md", tags=["a"]),
            "new.md": _current("New", type_="paper-summary", tags=["b"]),
            **neutral(6, tags=["a"]),
        },
    )
    for filters in ({"filter_type": "concept"}, {"filter_tag": "a"}):
        matched = _run([bundle], top_k=5, include_deprecated=True, **filters)
        assert rels(matched) == ["old.md"], filters

        assert "new.md" not in rels(_run([bundle], top_k=5, **filters)), filters

    unfiltered = _run([bundle], top_k=5)
    assert rels(unfiltered) == ["new.md"]
    assert unfiltered[0]["replaces"] == ["old.md"]


# -- AC-19 and AC-22 --------------------------------------------------------------


def _shared_successor(tmp_path, *, own: int, first: int, second: int):
    return make_bundle(
        tmp_path / "kb",
        {
            "r.md": page("Repl", mentions(own)),
            "d1.md": _deprecated("Done", first, "./r.md"),
            "d2.md": _deprecated("Dtwo", second, "./r.md"),
            **neutral(6),
        },
    )


def test_ac_19_the_replacements_own_hit_ranks_above_both_hidden_hits(tmp_path):
    bundle = _shared_successor(tmp_path, own=10, first=6, second=4)
    reference = _run([bundle], top_k=5, include_deprecated=True)
    assert rels(reference) == ["r.md", "d1.md", "d2.md"]

    results = _run([bundle], top_k=5)

    assert rels(results) == ["r.md"]
    assert results[0]["score"] == reference[0]["score"]
    assert sorted(results[0]["replaces"]) == ["d1.md", "d2.md"]


def test_ac_22_two_hidden_hits_rank_above_the_replacements_own_hit(tmp_path):
    bundle = _shared_successor(tmp_path, own=2, first=10, second=8)
    reference = _run([bundle], top_k=5, include_deprecated=True)
    assert rels(reference) == ["d1.md", "d2.md", "r.md"]
    assert reference[0]["score"] > reference[2]["score"]

    results = _run([bundle], top_k=5)

    assert rels(results) == ["r.md"]
    assert results[0]["score"] == reference[0]["score"]
    assert sorted(results[0]["replaces"]) == ["d1.md", "d2.md"]


def test_ac_22_the_walk_goes_on_until_top_k_results_are_held(tmp_path):
    bundle = make_bundle(
        tmp_path / "kb",
        {
            "r.md": page("Repl", mentions(2)),
            "d1.md": _deprecated("Done", 10, "./r.md"),
            "d2.md": _deprecated("Dtwo", 8, "./r.md"),
            "f0.md": _current("Fone", 5),
            **neutral(6),
        },
    )
    reference = _run([bundle], top_k=5, include_deprecated=True)
    assert rels(reference) == ["d1.md", "d2.md", "f0.md", "r.md"]

    results = _run([bundle], top_k=2)

    assert rels(results) == ["r.md", "f0.md"]
    assert results[0]["score"] == reference[0]["score"]
    assert sorted(results[0]["replaces"]) == ["d1.md", "d2.md"]
    assert results[1]["score"] == reference[2]["score"]


# -- AC-21 ------------------------------------------------------------------------


def test_ac_21_title_ranking_follows_replacements_too(tmp_path):
    bundle = make_bundle(
        tmp_path / "kb",
        {
            "old.md": page(
                "Tiling",
                "Unrelated body text.",
                status="deprecated",
                superseded_by="./new.md",
            ),
            "new.md": _current("Successor"),
            **neutral(6),
        },
    )
    reference = _run(
        [bundle],
        top_k=5,
        include_deprecated=True,
        fields=search.Field.TITLE,
    )
    assert rels(reference) == ["old.md"]

    results = _run([bundle], top_k=5, fields=search.Field.TITLE)

    assert rels(results) == ["new.md"]
    assert results[0]["replaces"] == ["old.md"]


# -- AC-24 ------------------------------------------------------------------------

_TERMINAL = {
    "FORCE_COLOR": "1",
    "TERM": "xterm-256color",
    "COLUMNS": "300",
    "NO_COLOR": None,
}


def _panels(output: str) -> dict[str, str]:
    """Split rich output into panels, keyed by the article file in each title."""
    chunks: list[list[str]] = []
    for line in output.splitlines():
        if "╭" in line:
            chunks.append([])
        if chunks:
            chunks[-1].append(line)
    found = {}
    for chunk in chunks:
        title = re.search(r"/(\w+\.md)", chunk[0])
        assert title, chunk[0]
        found[title[1]] = "\n".join(chunk)
    return found


def _coloured(code: int, text: str) -> re.Pattern[str]:
    """Match ``text`` right after an SGR sequence that sets foreground ``code``."""
    return re.compile(rf"\x1b\[(?:\d+;)*{code}(?:;\d+)*m{re.escape(text)}")


def test_ac_24_panels_badge_only_what_needs_one(tmp_path):
    bundle = make_bundle(
        tmp_path / "kb",
        {
            "dep.md": page("Dep", mentions(6), status="deprecated"),
            "arch.md": page("Arch", mentions(5), status="archived"),
            "ok.md": page("Okay", mentions(4)),
            **neutral(6),
        },
    )

    result = runner.invoke(
        search.app,
        [QUERY, "--wiki-dir", str(bundle.config.wiki), "--include-deprecated"],
        env=_TERMINAL,
    )

    assert result.exit_code == 0, result.output
    panels = _panels(result.stdout)
    assert set(panels) == {"dep.md", "arch.md", "ok.md"}
    assert _coloured(31, "deprecated").search(panels["dep.md"]), panels["dep.md"]
    assert _coloured(33, "status: archived").search(panels["arch.md"]), panels[
        "arch.md"
    ]
    assert "deprecated" not in panels["arch.md"]
    assert "status:" not in panels["ok.md"]
    assert "deprecated" not in panels["ok.md"]
