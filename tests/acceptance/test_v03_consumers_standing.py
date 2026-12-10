"""Acceptance tests AC-1 to AC-4 and AC-20 of docs/design/okf-v0.3-consumers.md.

One function, ``article.standing``, decides trust tier, status and freshness. These
tests pin its result against §5.3 to §5.5, then check that the consumers show what
it returns: ``kb-health`` (tier counts and the ``I-stale`` and ``W101`` findings),
``kb-search --json-output``, ``kb-graph node`` and ``kb-index``.

The clock is never the variable: every ``stale_after`` is either in 2020 or in 2099.
"""

# ruff: noqa: ANN202, S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import re

import pytest
from okf_kb.core import article, frontmatter
from okf_kb.maintain import index_gen
from okf_kb.query import graph, search
from typer.testing import CliRunner
from v03_consumers_support import FUTURE, PAST, page, write
from v03_health_support import article as health_article
from v03_health_support import bundle as health_bundle
from v03_health_support import codes, groups, run_health

runner = CliRunner()

NOW = dt.datetime(2026, 12, 1, 12, tzinfo=dt.UTC)
TIERS = ("unverified", "machine-confirmed", "human-reviewed")
GENERATED = {"by": "claude-code/claude-opus-4-6", "at": "2026-04-01T12:00:00Z"}


def _human(at: str) -> list[dict]:
    return [{"by": "human:carel", "at": at}]


# -- AC-1 -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        pytest.param(
            {"generated": GENERATED, "verified": _human("2026-04-02T09:00:00Z")},
            ("human-reviewed", "stable", "unset"),
            id="current-human-verification",
        ),
        pytest.param(
            {"generated": GENERATED, "verified": _human("2026-03-01T09:00:00Z")},
            ("unverified", "stable", "unset"),
            id="verification-older-than-generated",
        ),
        pytest.param(
            {"generated": GENERATED},
            ("unverified", "stable", "unset"),
            id="no-verified",
        ),
        pytest.param(
            {"stale_after": "2027-01-01T00:00:00Z", "status": "draft"},
            ("unverified", "draft", "fresh"),
            id="fresh-draft",
        ),
        pytest.param(
            {"stale_after": "2026-06-01T00:00:00Z", "status": "deprecated"},
            ("unverified", "deprecated", "stale"),
            id="stale-deprecated",
        ),
        pytest.param(
            {"stale_after": "soon"},
            ("unverified", "stable", "malformed"),
            id="malformed-stale-after",
        ),
    ],
)
def test_ac_1_standing_follows_the_spec(data, expected):
    standing = article.standing(data, now=NOW)

    assert (standing.tier, standing.status, standing.freshness) == expected


def test_ac_1_standing_is_a_frozen_value():
    standing = article.standing({}, now=NOW)

    assert dataclasses.is_dataclass(standing)
    with pytest.raises(dataclasses.FrozenInstanceError):
        standing.tier = "human-reviewed"  # ty: ignore[invalid-assignment]


def test_ac_1_article_properties_wrap_standing(tmp_path):
    for data in (
        {"generated": GENERATED, "verified": _human("2026-04-02T09:00:00Z")},
        {"stale_after": PAST, "status": "draft"},
        {"stale_after": FUTURE},
    ):
        item = article.Article(path=tmp_path / "a.md", rel="a.md", frontmatter=data)
        standing = article.standing(data)

        assert (item.tier, item.status, item.freshness) == (
            standing.tier,
            standing.status,
            standing.freshness,
        )


# -- AC-2 -------------------------------------------------------------------------


def _extra(*, verified_by: str | None, stale_after: str | None) -> str:
    out = ""
    if verified_by:
        out += f'verified:\n  - by: {verified_by}\n    at: "2026-04-02T09:00:00Z"\n'
    if stale_after:
        out += f"stale_after: {stale_after}\n"
    return out


def _tier_counts(report: str) -> dict[str, int]:
    found = {
        m[1]: int(m[2])
        for m in re.finditer(
            r"^- (unverified|machine-confirmed|human-reviewed): (\d+)$",
            report,
            re.MULTILINE,
        )
    }
    assert set(found) == {"unverified", "machine-confirmed", "human-reviewed"}
    return found


def _count(report: str, code: str) -> int:
    return sum(codes(lines).count(code) for lines in groups(report).values())


def test_ac_2_every_consumer_agrees_with_standing(tmp_path):
    root = health_bundle(tmp_path / "kb")
    wiki = root / "wiki"
    needle = "tiling tiling tiling"
    write(
        wiki,
        "human.md",
        health_article(
            "Human",
            depth=0,
            body=needle,
            extra=_extra(verified_by="human:carel", stale_after=FUTURE),
        ),
    )
    write(
        wiki,
        "machine.md",
        health_article(
            "Machine",
            depth=0,
            body=needle,
            extra=_extra(
                verified_by="claude-code/claude-opus-4-6",
                stale_after=PAST,
            ),
        ),
    )
    write(
        wiki,
        "broken.md",
        health_article(
            "Broken",
            depth=0,
            body=needle,
            extra=_extra(verified_by=None, stale_after="soon"),
        ),
    )
    for i in range(6):
        write(wiki, f"filler{i}.md", health_article(f"Filler {i}", depth=0))

    expected = [
        article.standing(frontmatter.load(path).frontmatter)
        for path in frontmatter.iter_articles(wiki)
    ]
    tiers = {t: sum(s.tier == t for s in expected) for t in TIERS}
    assert tiers["human-reviewed"] == 1
    assert tiers["machine-confirmed"] == 1
    assert [s.freshness for s in expected].count("stale") == 1
    assert [s.freshness for s in expected].count("malformed") == 1

    _, report = run_health(root, fail=False)

    assert _tier_counts(report) == tiers
    assert _count(report, "I-stale") == 1
    assert _count(report, "W101") == 1

    result = runner.invoke(
        search.app,
        ["tiling", "--wiki-dir", str(wiki), "--json-output", "--top-k", "20"],
    )
    assert result.exit_code == 0, result.output
    hits = json.loads(result.stdout)
    assert {h["rel"] for h in hits} == {"human.md", "machine.md", "broken.md"}
    for hit in hits:
        standing = article.standing(frontmatter.load(wiki / hit["rel"]).frontmatter)
        assert (hit["tier"], hit["freshness"], hit["status"]) == (
            standing.tier,
            standing.freshness,
            standing.status,
        )


# -- AC-3 -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "raw"),
    [
        pytest.param({"status": 1}, "1", id="integer"),
        pytest.param({"status": ""}, "stable", id="empty"),
        pytest.param({"status": None}, "stable", id="null"),
        pytest.param({"status": " stable "}, "stable", id="padded"),
        pytest.param({"status": "Deprecated"}, "Deprecated", id="case-kept"),
        pytest.param({}, "stable", id="absent"),
        pytest.param({"status": "draft"}, "draft", id="draft"),
    ],
)
def test_ac_3_status_is_the_raw_value_as_a_string(tmp_path, data, raw):
    item = article.Article(path=tmp_path / "a.md", rel="a.md", frontmatter=data)

    assert item.status == raw
    assert article.read_status(data) == raw
    assert article.standing(data).status == raw


def test_ac_3_only_stable_and_draft_are_current():
    assert frozenset({"stable", "draft"}) == article.CURRENT_STATUSES
    assert "1" not in article.CURRENT_STATUSES
    assert "Deprecated" not in article.CURRENT_STATUSES


def test_ac_3_a_yaml_integer_status_survives_parsing():
    data, _ = frontmatter.parse("---\nstatus: 1\n---\n\nBody\n")

    assert article.read_status(data) == "1"


# -- AC-4 -------------------------------------------------------------------------

#: What a result carried before Stage D, with the type of each value.
EARLIER_KEYS = {
    "path": str,
    "bundle": str,
    "rel": str,
    "title": str,
    "description": (str, type(None)),
    "score": float,
    "snippet": str,
    "tags": list,
    "type": str,
    "date_added": (str, type(None)),
    "sources": int,
    "status": str,
}


def test_ac_4_json_results_keep_their_keys_and_add_two(tmp_path):
    wiki = tmp_path / "kb" / "wiki"
    write(tmp_path / "kb", "okf.toml", "")
    write(
        wiki,
        "alpha.md",
        page("Alpha", "tiling tiling tiling notes.", tags=["gpu"]),
    )
    for i in range(5):
        write(wiki, f"n{i}.md", page(f"Neutral {i}", f"Unrelated text {i}."))

    result = runner.invoke(
        search.app,
        ["tiling", "--wiki-dir", str(wiki), "--json-output"],
    )

    assert result.exit_code == 0, result.output
    hits = json.loads(result.stdout)
    assert [h["rel"] for h in hits] == ["alpha.md"]
    hit = hits[0]
    for key, kind in EARLIER_KEYS.items():
        assert key in hit, key
        assert isinstance(hit[key], kind), (key, hit[key])
    assert hit["status"] == "stable"
    assert hit["tags"] == ["gpu"]
    assert isinstance(hit["tier"], str)
    assert isinstance(hit["freshness"], str)
    assert (hit["tier"], hit["freshness"]) == ("unverified", "unset")


# -- AC-20 ------------------------------------------------------------------------


def test_ac_20_status_one_is_shown_by_graph_and_index(tmp_path, monkeypatch):
    root = tmp_path / "kb"
    write(root, "okf.toml", "")
    write(
        root,
        "wiki/index.md",
        '---\nokf_version: "0.3"\ntitle: KB\ndescription: Test.\n---\n\n# KB\n',
    )
    write(
        root,
        "wiki/one.md",
        "---\ntype: concept\ntitle: One\ndescription: Odd status.\nstatus: 1\n---\n\n"
        "# One\n\nBody.\n",
    )
    monkeypatch.chdir(root)

    plain = runner.invoke(graph.app, ["node", "one.md"])
    as_json = runner.invoke(graph.app, ["node", "one.md", "--json-output"])
    built = runner.invoke(index_gen.app, ["--wiki-dir", str(root / "wiki")])

    assert plain.exit_code == 0, plain.output
    assert "status: 1 " in plain.stdout
    assert as_json.exit_code == 0, as_json.output
    assert json.loads(as_json.stdout)["status"] == "1"
    assert built.exit_code == 0, built.output
    index = (root / "wiki" / "index.md").read_text(encoding="utf-8")
    assert "![status](https://img.shields.io/badge/status-1-" in index


def test_ac_3_an_integer_status_is_not_current_in_search(tmp_path):
    wiki = tmp_path / "kb" / "wiki"
    write(tmp_path / "kb", "okf.toml", "")
    write(wiki, "odd.md", page("Odd", "tiling tiling tiling.", status="1"))
    for i in range(5):
        write(wiki, f"n{i}.md", page(f"Neutral {i}", f"Unrelated text {i}."))

    result = runner.invoke(
        search.app,
        ["tiling", "--wiki-dir", str(wiki), "--json-output"],
    )
    shown = runner.invoke(
        search.app,
        ["tiling", "--wiki-dir", str(wiki), "--json-output", "--include-deprecated"],
    )

    assert json.loads(result.stdout) == []
    assert [h["status"] for h in json.loads(shown.stdout)] == ["1"]
