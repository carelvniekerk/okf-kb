"""The package layout of docs/design/package-layout.md, shared by the scans.

A scan that names a file by path stops seeing it when the file moves, and then
passes while checking nothing. ``require`` turns that into a failure.
"""

# ruff: noqa: S101

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).parents[2]
PACKAGE = REPO_ROOT / "src" / "okf_kb"

STRUCTURE = {
    "core": {"config", "frontmatter", "article", "links", "extras"},
    "query": {"graph", "search", "read", "stats", "doctor"},
    "maintain": {
        "okf",
        "logbook",
        "gitmeta",
        "index_gen",
        "provenance",
        "export",
        "conformance",
        "health",
        "upgrade",
    },
    "sources": {"ingest", "video"},
    "server": {"mcp_server", "rawnote"},
}


def require(root: Path, *relpaths: str) -> None:
    """Fail when a path that a scan names does not exist under the package."""
    missing = sorted(r for r in relpaths if not (root / r).exists())
    assert not missing, f"a scan names paths that do not exist: {missing}"
