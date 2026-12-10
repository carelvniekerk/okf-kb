"""Shared builders for the acceptance tests of docs/design/okf-v0.3-health.md.

Two bundles are built by hand, one declaring OKF 0.3 and one declaring 0.2, so
that every existing ``kb-health`` check passes on them before a test plants its
defect. The report helpers read the three groups the design adds (Errors,
Warnings and Info): each is a ``## <Group> — N`` heading followed by one
``- `CODE` ...`` line per finding.
"""

# ruff: noqa: ANN202, S101, D100, D101, D102, D103, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from okf_kb.maintain import health
from typer.testing import CliRunner

if TYPE_CHECKING:
    from pathlib import Path

runner = CliRunner()

GROUPS = ("Errors", "Warnings", "Info")

ARTICLE = """\
---
type: concept
title: {title}
description: {title} page.
generated:
  by: claude-code/claude-opus-4-6
  at: "2026-04-01T12:00:00Z"
sources:
  - id: x-paper
    resource: {resource}
    title: X paper
{extra}---

# {title}

{body}

## Sources

- [X paper]({link})
"""

LOG_V03 = """\
# Log

## 2026-11-30

* **Update**: second

## 2026-11-15

* **Creation**: first
"""

LOG_V02 = """\
# Log

## [2026-04-01] 📥 ingest | First

Ingested.

## [2026-04-02] 📚 compile | Second

Compiled.
"""


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def article(
    title: str,
    *,
    depth: int,
    legacy: bool = False,
    extra: str = "",
    body: str = "Text.",
) -> str:
    """Render an article that passes every existing check at ``depth`` below wiki."""
    link = "../" * (depth + 1) + "raw/x.md"
    resource = "raw/x.md" if legacy else link
    return ARTICLE.format(
        title=title,
        resource=resource,
        link=link,
        extra=extra,
        body=body,
    )


def bundle(root: Path, *, legacy: bool = False) -> Path:
    """Write a two-article bundle that every existing check accepts.

    Returns:
        The bundle root, which holds ``okf.toml``.

    """
    write(root, "okf.toml", "")
    write(root, "raw/x.md", "# X paper\n\nRaw body.\n")
    if legacy:
        write(
            root,
            "wiki/INDEX.md",
            '---\nokf_version: "0.2"\n---\n\n# KB\n\n'
            "- [A](./a.md)\n- [Sub](./sub/INDEX.md)\n- [Log](./log.md)\n",
        )
        write(root, "wiki/sub/INDEX.md", "# Sub\n\n- [B](./b.md)\n")
        write(root, "wiki/log.md", LOG_V02)
    else:
        write(
            root,
            "wiki/index.md",
            '---\nokf_version: "0.3"\ntitle: KB\ndescription: A test bundle.\n'
            "---\n\n# KB\n\n- [A](./a.md)\n- [Sub](./sub/index.md)\n"
            "- [Log](./log.md)\n",
        )
        write(root, "wiki/sub/index.md", "# Sub\n\n- [B](./b.md)\n")
        write(root, "wiki/log.md", LOG_V03)
    write(root, "wiki/a.md", article("A", depth=0, legacy=legacy))
    write(root, "wiki/sub/b.md", article("B", depth=1, legacy=legacy))
    return root


def run_health(root: Path, *, fail: bool = True):
    """Run ``kb-health`` from ``root`` and return the result and the report text."""
    out = root / "output"
    args = ["--output-dir", str(out)]
    if not fail:
        args.append("--no-fail")
    import os  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    here = Path.cwd()
    os.chdir(root)
    try:
        result = runner.invoke(health.app, args)
    finally:
        os.chdir(here)
    reports = sorted(out.glob("health-*.md"))
    text = reports[-1].read_text(encoding="utf-8") if reports else ""
    return result, text


_HEADING = re.compile(r"^## (Errors|Warnings|Info) — (\d+)\s*$")


def groups(report: str) -> dict[str, list[str]]:
    """Return the finding lines under each of the three groups.

    Raises:
        AssertionError: If a group heading is missing, or its count differs
            from the number of lines under it.

    """
    found: dict[str, list[str]] = {}
    counts: dict[str, int] = {}
    current: str | None = None
    for line in report.splitlines():
        heading = _HEADING.match(line)
        if heading:
            current = heading[1]
            counts[current] = int(heading[2])
            found[current] = []
        elif line.startswith("## "):
            current = None
        elif current is not None and line.startswith("- "):
            found[current].append(line)
    for name in GROUPS:
        assert name in found, f"no `## {name} — N` heading in the report"
        assert counts[name] == len(found[name]), (name, counts[name], found[name])
    return found


def codes(lines: list[str]) -> list[str]:
    """Return the code at the start of each finding line, in order."""
    return [m[1] for line in lines if (m := re.match(r"^- `([^`]+)`", line))]


def level_of(report: str, code: str) -> str | None:
    """Return the group a code appears under, or ``None``."""
    for name, lines in groups(report).items():
        if code in codes(lines):
            return name
    return None
