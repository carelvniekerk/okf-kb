"""Tests for the shared markdown link scanner.

These cases moved here with the code: they pin down the parsing rules that
``kb-health`` and ``kb-stats`` both depend on and that their three separate
regexes used to repeat. The one distinction worth protecting is that
``targets`` keeps non-markdown targets and ``internal_targets`` drops them,
because the broken-link check needs the first and link density the second.
"""

# ruff: noqa: S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100

from __future__ import annotations

import pytest

from okf_kb.core import links


def test_anchor_is_stripped_from_the_target():
    assert links.targets("[x](./a.md#section)") == ["./a.md"]


def test_a_pure_anchor_link_is_not_a_target():
    assert links.targets("[x](#section)") == []


def test_http_targets_are_skipped():
    text = "[a](https://example.com/a.md) [b](http://example.com) [c](./c.md)"
    assert links.targets(text) == ["./c.md"]


def test_non_markdown_targets_are_kept_by_targets_only():
    text = "![img](../raw/images/a/fig.png) [pdf](./paper.pdf) [md](./b.md)"
    assert links.targets(text) == ["../raw/images/a/fig.png", "./paper.pdf", "./b.md"]
    assert links.internal_targets(text) == ["./b.md"]


def test_duplicates_are_kept_in_document_order():
    text = "[b](./b.md) [a](./a.md) [b again](./b.md)"
    assert links.internal_targets(text) == ["./b.md", "./a.md", "./b.md"]


def test_whitespace_terminates_the_target():
    # A title after the target is not part of it.
    assert links.targets('[x](./a.md "A title")') == ["./a.md"]
    assert links.targets("[x](./a.md)") == ["./a.md"]


def test_resolve_decodes_percent_encoding(tmp_path):
    source = tmp_path / "wiki" / "a.md"
    resolved = links.resolve("./with%20space.md", source, tmp_path / "wiki")
    assert resolved == (tmp_path / "wiki" / "with space.md").resolve()


def test_resolve_is_relative_to_the_source_directory(tmp_path):
    source = tmp_path / "wiki" / "sub" / "a.md"
    wiki = tmp_path / "wiki"
    assert links.resolve("../b.md", source, wiki) == wiki / "b.md"


def test_outgoing_resolves_and_keeps_the_raw_target(tmp_path):
    wiki = tmp_path / "wiki"
    (wiki / "sub").mkdir(parents=True)
    source = wiki / "sub" / "a.md"
    source.write_text(
        "[b](../b.md) [img](./fig.png) [ext](https://x.org/c.md)\n",
        encoding="utf-8",
    )

    found = links.outgoing(source, wiki)

    assert len(found) == 1
    assert found[0].raw == "../b.md"
    assert found[0].target == (wiki / "b.md").resolve()


def test_reference_links_count_and_code_does_not():
    text = (
        "[a][one] `[no](./no.md)`\n\n```\n[no](./no2.md)\n```\n"
        "[one]: ./yes.md\n[^fn]: ./footnote.md\n"
        "[`code` label](./also.md)\n[m](mailto:a@b.c)\n"
    )
    assert links.targets(text) == ["./also.md", "./yes.md"]


def test_a_leading_slash_means_the_bundle_root(tmp_path):
    wiki = tmp_path / "wiki"
    assert links.resolve("/a/b.md", wiki / "c" / "d.md", wiki) == wiki / "a" / "b.md"


def test_existence_is_case_exact(tmp_path):
    (tmp_path / "Note.md").write_text("x", encoding="utf-8")
    assert links.exists(tmp_path / "Note.md")
    assert not links.exists(tmp_path / "note.md")


def test_source_paths_resolve_from_the_file_then_the_legacy_root(tmp_path):
    wiki = tmp_path / "wiki"
    (tmp_path / "raw").mkdir()
    (tmp_path / "raw" / "a b.md").write_text("x", encoding="utf-8")
    page = wiki / "sub" / "p.md"
    page.parent.mkdir(parents=True)
    page.write_text("x", encoding="utf-8")

    new = links.canonical_source(
        "../../raw/a%20b.md",
        page,
        wiki,
        tmp_path,
        legacy=False,
    )
    old = links.canonical_source("raw/a b.md", page, wiki, tmp_path, legacy=True)
    strict = links.source_path("raw/a b.md", page, wiki, tmp_path, legacy=False)

    assert new == old == "raw/a b.md"
    assert strict is not None
    assert not links.exists(strict)
    assert (
        links.source_path("https://x.org/a", page, wiki, tmp_path, legacy=False) is None
    )


def test_an_indented_block_is_not_a_fence():
    assert links.targets("    ```\n[x](./a.md)\n") == ["./a.md"]


def test_a_bibliography_line_is_not_a_reference_definition():
    assert links.targets("[1]: Vaswani et al., 2017\n") == []
    text = '[a]: ./a.md "Title"\n[b]: ./b.md\n'
    assert links.targets(text) == ["./a.md", "./b.md"]


def test_a_linked_badge_yields_the_image_and_the_link():
    assert links.targets("[![alt](i.png)](./a.md)\n") == ["i.png", "./a.md"]


def test_a_legacy_source_with_an_anchor_still_resolves(tmp_path):
    (tmp_path / "raw").mkdir()
    (tmp_path / "raw" / "a.md").write_text("x", encoding="utf-8")
    page = tmp_path / "wiki" / "sub" / "p.md"

    found = links.source_path(
        "raw/a.md#page=2",
        page,
        tmp_path / "wiki",
        tmp_path,
        legacy=True,
    )

    assert found == tmp_path / "raw" / "a.md"


def _needs_case_insensitive_volume(tmp_path) -> None:
    (tmp_path / "Proj").mkdir()
    if not (tmp_path / "proj").exists():
        pytest.skip("the volume is case-sensitive, so a wrong-case path cannot exist")


def test_exists_checks_only_below_the_root_it_is_given(tmp_path):
    _needs_case_insensitive_volume(tmp_path)
    wiki = tmp_path / "proj" / "wiki"
    (tmp_path / "Proj" / "wiki").mkdir()
    (tmp_path / "Proj" / "wiki" / "a.md").write_text("x", encoding="utf-8")

    assert links.exists(wiki / "a.md", wiki)
    assert not links.exists(wiki / "A.md", wiki)
    assert not links.exists(wiki / "a.md")
