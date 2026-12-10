"""Tests for trust tiers (OKF §5.3) and freshness (§5.5)."""

# ruff: noqa: S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100

from __future__ import annotations

import datetime as dt

import pytest

from okf_kb.core import article
from okf_kb.core import frontmatter as fm

NOW = dt.datetime(2026, 11, 28, 12, 0, tzinfo=dt.UTC)


def _meta(block: str) -> dict:
    return fm.parse(f"---\n{block}\n---\n")[0]


@pytest.mark.parametrize(
    ("block", "tier"),
    [
        ("type: a", "unverified"),
        ("verified: human:carel", "unverified"),
        ("verified: {by: human:carel}", "unverified"),
        ("verified: {by: 'human:', at: 2026-01-02}", "unverified"),
        ("verified: {by: human:carel, at: 2026-01-02}", "human-reviewed"),
        ("verified: [{by: process:x, at: 2026-01-02}]", "machine-confirmed"),
        ("verified: [{by: team:x, at: 2026-01-02}]", "machine-confirmed"),
        (
            (
                "generated: {by: a/b, at: 2026-01-03}\n"
                "verified: [{by: human:carel, at: 2026-01-02}]"
            ),
            "unverified",
        ),
        (
            (
                "generated: {at: 2026-01-02T10:00:00Z}\n"
                "verified: [{by: human:carel, at: 2026-01-02T10:00:00Z}]"
            ),
            "human-reviewed",
        ),
        (
            (
                "generated: {at: not-a-date}\n"
                "verified: [{by: human:carel, at: 2026-01-02}]"
            ),
            "unverified",
        ),
        (
            "verified: [{by: human:carel, at: '2026-01-02T10:00:00'}]",
            "unverified",
        ),
    ],
)
def test_trust_counts_only_current_complete_events(block, tier):
    assert article.trust_tier(_meta(block)) == tier


@pytest.mark.parametrize(
    ("block", "state"),
    [
        ("type: a", "unset"),
        ("stale_after: ''", "unset"),
        ("stale_after: 2999-01-01", "fresh"),
        ("stale_after: 2026-11-28", "stale"),
        ("stale_after: 2026-11-28T12:00:00Z", "stale"),
        ("stale_after: 2026-11-28T13:00:00Z", "fresh"),
        ("stale_after: soon", "malformed"),
        ("stale_after: 2026-13-40", "malformed"),
    ],
)
def test_freshness(block, state):
    assert article.freshness(_meta(block), NOW) == state


@pytest.mark.parametrize(
    "block",
    [
        "generated: 2026-08-01\nverified: [{by: human:a, at: 2026-01-02}]",
        "verified: [{by: 'human: ', at: 2026-01-02}]",
        "verified: [{by: [human:carel], at: 2026-01-02}]",
    ],
)
def test_malformed_provenance_never_counts_as_a_check(block):
    assert article.trust_tier(_meta(block)) == "unverified"
