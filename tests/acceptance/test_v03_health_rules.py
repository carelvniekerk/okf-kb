"""Acceptance tests of docs/design/okf-v0.3-health.md for the conformance rules.

AC-5, AC-7, AC-9 to AC-14, AC-21, AC-26 and AC-29. Each calls a rule entry point
of ``okf_kb.maintain.conformance`` with text, so no file needs to exist. Levels are
those of a 0.3 bundle unless a test says otherwise.
"""

# ruff: noqa: ANN202, S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100

from __future__ import annotations

import importlib
from pathlib import Path

import pytest
from okf_kb.core import article
from okf_kb.core import frontmatter as fm

WIKI = Path("/kb/wiki")
PAGE = WIKI / "a.md"


def _conf():
    return importlib.import_module("okf_kb.maintain.conformance")


def _page(block: str, body: str = "Text.") -> str:
    return f"---\ntype: concept\n{block}\n---\n\n# A\n\n{body}\n"


def _concept(block: str, body: str = "Text.", *, legacy: bool = False) -> list:
    return _conf().check_concept(PAGE, _page(block, body), WIKI, legacy=legacy)


def _codes(findings) -> list[str]:
    return [f.code for f in findings]


def _only(findings, code):
    found = [f for f in findings if f.code == code]
    assert len(found) == 1, (code, findings)
    return found[0]


# --------------------------------------------------------------------------
# AC-5: timestamps
# --------------------------------------------------------------------------

TIMESTAMP_BLOCKS = {
    "generated.at": "generated:\n  by: process:x\n  at: {v}",
    "verified[].at": "verified:\n  - by: process:x\n    at: {v}",
    "stale_after": "stale_after: {v}",
    "sources[].last_modified": (
        "sources:\n  - id: s\n    resource: ../raw/x.md\n    last_modified: {v}"
    ),
    "usage_window.from": 'usage_window:\n  from: {v}\n  to: "2026-06-30"',
    "usage_window.to": 'usage_window:\n  from: "2026-06-01"\n  to: {v}',
}

TIMESTAMP_VALUES = {
    "impossible date": ("2026-13-40", True),
    "date-time without offset": ("2026-06-30T14:00:00", True),
    "quoted date-time without offset": ('"2026-06-30T14:00:00"', True),
    "valid date": ("2026-06-30", False),
    "valid quoted date": ('"2026-06-30"', False),
    "valid date-time": ('"2026-06-30T14:00:00Z"', False),
}


@pytest.mark.parametrize("value", sorted(TIMESTAMP_VALUES))
@pytest.mark.parametrize("key", sorted(TIMESTAMP_BLOCKS))
def test_ac_5_only_an_unreadable_timestamp_gives_w101(key, value):
    written, bad = TIMESTAMP_VALUES[value]

    findings = _concept(TIMESTAMP_BLOCKS[key].format(v=written))

    assert ("W101" in _codes(findings)) is bad
    if bad:
        assert _only(findings, "W101").level == _conf().Level.ERROR


# --------------------------------------------------------------------------
# AC-7, AC-9: the reserved files
# --------------------------------------------------------------------------


def test_ac_7_a_heading_out_of_form_and_a_date_out_of_order_are_errors():
    text = (
        "# Log\n\n## 2026-12-01\n\n* **Update**: a\n\n"
        "## [2026-11-30]\n\n* **Update**: b\n\n"
        "## 2026-12-02\n\n* **Update**: c\n"
    )

    findings = _conf().check_log(WIKI / "log.md", text, legacy=False)

    heading = _only(findings, "E005")
    order = _only(findings, "W118")
    assert "[2026-11-30]" in heading.message
    assert heading.level == _conf().Level.ERROR
    assert order.level == _conf().Level.ERROR


@pytest.mark.parametrize(("written", "flagged"), [("0.3", True), ('"0.3"', False)])
def test_ac_9_an_unquoted_root_version_gives_w117(written, flagged):
    text = f"---\nokf_version: {written}\n---\n\n# KB\n"

    findings = _conf().check_index(WIKI / "index.md", text, WIKI, legacy=False)

    assert ("W117" in _codes(findings)) is flagged


# --------------------------------------------------------------------------
# AC-10: actors
# --------------------------------------------------------------------------

ACTOR_BLOCKS = {
    "generated.by": 'generated:\n  by: {v}\n  at: "2026-04-01T12:00:00Z"',
    "sources[].author": (
        "sources:\n  - id: s\n    resource: ../raw/x.md\n    author: {v}"
    ),
    "verified[].by": 'verified:\n  - by: {v}\n    at: "2026-04-01T12:00:00Z"',
}


@pytest.mark.parametrize(
    "value",
    ["Carel", "claude-code/opus", "human:carel", "process:x"],
)
@pytest.mark.parametrize("field", sorted(ACTOR_BLOCKS))
def test_ac_10_only_a_value_that_is_not_an_actor_gives_w103(field, value):
    findings = _concept(ACTOR_BLOCKS[field].format(v=value))

    assert ("W103" in _codes(findings)) is (value == "Carel")


# --------------------------------------------------------------------------
# AC-11: status and superseded_by
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("block", "expected"),
    [
        ("status: archived", {"W105"}),
        ("status: deprecated\nsuperseded_by: ./b.md", set()),
        ("status: deprecated", set()),
        ("status: stable\nsuperseded_by: ./b.md", {"W123"}),
    ],
)
def test_ac_11_status_and_superseded_by(block, expected):
    found = set(_codes(_concept(block))) & {"W105", "W123"}

    assert found == expected


# --------------------------------------------------------------------------
# AC-12, AC-26: incomplete entries warn and do not count
# --------------------------------------------------------------------------

INCOMPLETE = {
    "W104": "verified:\n  - by: human:carel",
    "W104 without by": 'verified:\n  - at: "2026-04-01T12:00:00Z"',
    "W102": 'generated:\n  at: "2026-04-01T12:00:00Z"',
    "W106": "sources:\n  - title: Only a title",
}


@pytest.mark.parametrize("code", sorted(INCOMPLETE))
def test_ac_12_an_entry_missing_its_required_key_warns(code):
    finding = _only(_concept(INCOMPLETE[code]), code.split()[0])

    assert finding.level == _conf().Level.WARNING


def test_ac_26_a_verified_entry_without_at_does_not_count():
    data, _ = fm.parse(_page(INCOMPLETE["W104"]))

    assert article.trust_tier(data) == article.TIER_UNVERIFIED


def test_ac_26_a_complete_verified_entry_counts_and_raises_no_w104():
    block = 'verified:\n  - by: human:carel\n    at: "2026-04-01T12:00:00Z"'
    data, _ = fm.parse(_page(block))

    assert article.trust_tier(data) == article.TIER_HUMAN
    assert "W104" not in _codes(_concept(block))


# --------------------------------------------------------------------------
# AC-13, AC-14: footnotes and extension keys
# --------------------------------------------------------------------------


def test_ac_13_only_a_hyphenated_label_without_a_source_warns():
    block = "sources:\n  - id: ga4-schema\n    resource: ../raw/x.md"
    body = (
        "Claim.[^ga4-schema] Other.[^other-label] Numbered.[^1]\n\n"
        "[^ga4-schema]: GA4 schema\n[^other-label]: Other\n[^1]: One\n"
    )

    findings = [f for f in _concept(block, body) if f.code == "W108"]

    assert {f.message.count("other-label") > 0 for f in findings} == {True}
    assert findings
    assert findings[0].level == _conf().Level.WARNING


def test_ac_14_only_an_unknown_unprefixed_key_is_info():
    block = 'kb_format: "2.0"\nx-acme-owner: ops\nowner: ops'

    findings = [f for f in _concept(block) if f.code == "I-ext"]

    assert len(findings) == 1
    message = findings[0].message
    assert "owner" in message
    assert findings[0].level == _conf().Level.INFO


# --------------------------------------------------------------------------
# AC-21: superseded verification events
# --------------------------------------------------------------------------


def test_ac_21_a_verification_older_than_the_content_is_info():
    block = (
        'generated:\n  by: process:x\n  at: "2026-04-02T12:00:00Z"\n'
        'verified:\n  - by: human:carel\n    at: "2026-04-01T12:00:00Z"'
    )

    finding = _only(_concept(block), "I-superseded")

    assert finding.level == _conf().Level.INFO
    assert str(finding.path).endswith("a.md")
    data, _ = fm.parse(_page(block))
    assert article.trust_tier(data) == article.TIER_UNVERIFIED


def test_ac_21_a_verification_after_the_content_is_not_superseded():
    block = (
        'generated:\n  by: process:x\n  at: "2026-04-01T12:00:00Z"\n'
        'verified:\n  - by: human:carel\n    at: "2026-04-02T12:00:00Z"'
    )
    data, _ = fm.parse(_page(block))

    assert "I-superseded" not in _codes(_concept(block))
    assert article.trust_tier(data) == article.TIER_HUMAN


# --------------------------------------------------------------------------
# AC-29: malformed input never raises
# --------------------------------------------------------------------------


def test_ac_29_frontmatter_that_does_not_parse_gives_one_e002():
    text = "---\ntype: [unclosed\n---\n\n# A\n"

    findings = _conf().check_concept(PAGE, text, WIKI, legacy=False)

    assert _codes(findings) == ["E002"]


@pytest.mark.parametrize(
    ("block", "code"),
    [('generated: "text"', "W102"), ('verified: "x"', "W104")],
)
def test_ac_29_a_field_of_the_wrong_shape_is_reported_by_its_rule(block, code):
    findings = _concept(block)

    assert code in _codes(findings)
