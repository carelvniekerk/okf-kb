"""Shared builders for the acceptance tests of docs/design/okf-v0.3-write.md.

The fault-injection helpers pin the seams the design leaves to the
implementation: file writes go through ``pathlib.Path.write_text``, and renames
go through ``git mv`` with ``Path.rename`` as the fallback (design F6 and D4).
A test fails loudly when a seam is never used, so a different mechanism cannot
pass the fault criteria by accident.
"""

# ruff: noqa: ANN202, S101, D100, D101, D102, D103, D107, ANN001, ANN201, PLR2004, SLF001, INP001, RUF100, S603, S607, ANN002, ANN003, ARG001

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

    from conftest import GitBundle

OKF_TOML_V02 = (
    "# keep this comment\n"
    "[bundle]\n"
    'title = "Legacy KB"\n'
    'description = "A legacy bundle."\n'
    'okf_version = "0.2"\n'
    'kb_format = "1.0"\n'
)

ROOT_INDEX_V02 = """\
---
okf_version: "0.2"
kb_format: "1.0"
---

# Legacy KB

## Notes

- 📄 [Alpha](./a.md) — alpha
- 📄 [Beta](./sub/b.md)

## 📜 Operations

- [Operations Log](./log.md)
"""

OLD_LOG = """\
# 📜 Operations Log

Entries use `## [YYYY-MM-DD] emoji type | Title`, oldest first.

---

## [2026-04-01] 📥 ingest | First entry

Ingested one paper.

## [2026-04-02] 📚 compile | Second entry

Compiled alpha.

## [2026-04-02] ✅ verify | Third entry

Verified alpha.
"""

ALPHA = """\
---
type: concept
title: Alpha
description: Alpha page.
generated:
  by: claude-opus-4-6
  at: "2026-04-01T12:00:00Z"
verified:
  - by: human:carel
    at: "2026-04-02T09:00:00Z"
stale_after: "2027-01-01"
date_updated: 2026-04-03
sources:
  - id: x
    resource: raw/papers/my x.md
    title: X paper
    author: claude
---

# Alpha

Alpha body.[^x]

[^x]: X paper

## Sources

- [X paper](../raw/papers/my%20x.md)
"""

BETA = """\
---
type: concept
title: Beta
description: Beta page.
generated:
  by: claude
  at: "2026-04-01T12:00:00Z"
sources:
  - id: x
    resource: raw/papers/my x.md
    title: X paper
---

# Beta

Beta body.

## Sources

- [X paper](../../raw/papers/my%20x.md)
"""

RAW_X = "---\ntitle: X paper\nauthor: claude\n---\n\n# X paper\n\nRaw body.\n"
RAW_HAND = "---\ntitle: Hand\nauthor: claude\n---\n\n# Hand\n\nWritten by a person.\n"


def snapshot(root: Path) -> dict[str, bytes]:
    """Map every file below ``root``, except ``.git``, to its bytes.

    The keys come from ``os.walk``, so they carry the spelling on disk and a
    skipped case-only rename shows up as a different key.
    """
    found: dict[str, bytes] = {}
    for current, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in files:
            path = Path(current) / name
            found[path.relative_to(root).as_posix()] = path.read_bytes()
    return found


def listing(directory: Path) -> set[str]:
    """Return the entry names of a directory as the filesystem spells them."""
    return {entry.name for entry in Path(directory).iterdir()}


def write_fillers(bundle: GitBundle) -> None:
    """Add articles with distinct terms, so BM25 gives a query a positive score."""
    for name, term in (("f1", "delta"), ("f2", "epsilon"), ("f3", "zeta")):
        bundle.write(
            f"wiki/{name}.md",
            f"---\ntype: concept\ntitle: Filler {term}\n---\n\n# Filler\n\n{term}.\n",
        )


def legacy_bundle(bundle: GitBundle, *, commit: bool = True) -> GitBundle:
    """Fill a git bundle with the v0.2 shapes and commit them."""
    bundle.write("okf.toml", OKF_TOML_V02)
    bundle.write("wiki/INDEX.md", ROOT_INDEX_V02)
    bundle.write("wiki/sub/INDEX.md", "# Sub\n\n- [Beta](./b.md)\n")
    bundle.write("wiki/a.md", ALPHA)
    bundle.write("wiki/sub/b.md", BETA)
    bundle.write("wiki/log.md", OLD_LOG)
    bundle.write("raw/papers/my x.md", RAW_X)
    bundle.write("raw/handwritten/h.md", RAW_HAND)
    write_fillers(bundle)
    if commit:
        bundle.commit("legacy bundle")
    return bundle


def v03_bundle(bundle: GitBundle, *, version: str = "0.3") -> GitBundle:
    """Fill a git bundle whose root index declares ``version``, and commit."""
    bundle.write("okf.toml", "")
    bundle.write(
        "wiki/index.md",
        f'---\nokf_version: "{version}"\ntitle: Held KB\n'
        "description: Held description.\n---\n\n# Held KB\n",
    )
    bundle.write("wiki/a.md", "---\ntype: concept\ntitle: Alpha\n---\n\n# Alpha\n")
    bundle.write("wiki/sub/b.md", "---\ntype: concept\ntitle: Beta\n---\n\n# Beta\n")
    bundle.write(
        "wiki/log.md",
        "# Log\n\n## 2026-11-30\n\n* **Update**: older\n\n## 2026-11-15\n\n"
        "* **Creation**: oldest\n",
    )
    write_fillers(bundle)
    bundle.commit("v0.3 bundle")
    return bundle


class Kill(BaseException):
    """Stands for a hard stop that no `except Exception` can intercept."""


def patch_writes(
    monkeypatch,
    root: Path,
    *,
    fail_at: int | None = None,
    block_after: Callable[[str], bool] | None = None,
    kill_when: Callable[[str, str], bool] | None = None,
) -> dict:
    """Count writes below ``root`` and optionally make one of them fail.

    Args:
        monkeypatch: The pytest fixture.
        root: The bundle root. Writes outside it and under ``.git`` pass.
        fail_at: 1-based number of the write that raises ``OSError``.
        block_after: After the fault, writes to the paths it accepts also raise,
            which stands for a rollback that fails for those files.
        kill_when: Raises ``Kill`` on the write it accepts, given the relative
            path and the text.

    Returns:
        A state mapping with ``count`` and ``failed``.

    """
    real = Path.write_text
    resolved = root.resolve()
    state: dict[str, Any] = {"count": 0, "failed": False, "paths": []}

    def fake(self, data, *args, **kwargs):
        try:
            rel = self.resolve().relative_to(resolved).as_posix()
        except ValueError:
            return real(self, data, *args, **kwargs)
        if rel.startswith(".git/"):
            return real(self, data, *args, **kwargs)
        if kill_when is not None and kill_when(rel, data):
            raise Kill
        if state["failed"]:
            if block_after is not None and block_after(rel):
                msg = f"rollback fault on {rel}"
                raise OSError(msg)
            return real(self, data, *args, **kwargs)
        state["count"] += 1
        state["paths"].append(rel)
        if state["count"] == fail_at:
            state["failed"] = True
            msg = f"write fault on {rel}"
            raise OSError(msg)
        return real(self, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fake)
    return state


def patch_renames(monkeypatch, *, fail_at: int | None = None) -> dict:
    """Count ``git mv`` calls and make the ``fail_at``-th one fail completely.

    The failing call returns a non-zero status and the ``Path.rename`` fallback
    that follows it raises, so that one rename cannot succeed by either route.
    """
    real_run = subprocess.run
    real_rename = Path.rename
    state: dict[str, Any] = {"mv": 0, "armed": False}

    def run(cmd, *args, **kwargs):
        if isinstance(cmd, (list, tuple)) and list(cmd[:2]) == ["git", "mv"]:
            state["mv"] += 1
            if state["mv"] == fail_at:
                state["armed"] = True
                if kwargs.get("check"):
                    raise subprocess.CalledProcessError(1, cmd)
                return subprocess.CompletedProcess(cmd, 1, "", "rename fault")
        return real_run(cmd, *args, **kwargs)

    def rename(self, target):
        if state["armed"]:
            state["armed"] = False
            msg = "rename fault"
            raise OSError(msg)
        return real_rename(self, target)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(Path, "rename", rename)
    return state
