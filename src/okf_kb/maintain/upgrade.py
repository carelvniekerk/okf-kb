"""Move a bundle from OKF v0.2 to v0.3.

The upgrade computes every change before it writes any, edits single
frontmatter lines instead of re-serialising blocks, and never touches a body, a
``verified`` record, ``generated.at``, ``date_updated`` or ``stale_after``.
``log.md`` is the one file whose body it rewrites. A failure while writing
restores every file and name it had touched, and the root index, which carries
the version, is written last.
"""

from __future__ import annotations

import difflib
import re
import subprocess
import tomllib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Annotated

import typer

from okf_kb.core import article, config, links
from okf_kb.core import frontmatter as fm
from okf_kb.maintain import index_gen, logbook, okf

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

_MOVED_KEYS = ("title", "description", "okf_version", "kb_format")


class UpgradeError(RuntimeError):
    """Raised when a bundle cannot be upgraded safely."""


@dataclass
class Plan:
    """Everything an upgrade would change.

    Attributes:
        edits: New text per file.
        renames: Index files to rename.
        toml: New ``okf.toml`` text.
        notes: Values left alone that a person should look at.
        seed: The existing root index with ``title`` and ``description`` added
            to its frontmatter, written first so that an interrupted run cannot
            lose them when ``okf.toml`` drops them. It is not counted as an edit.

    """

    edits: dict[Path, str] = field(default_factory=dict)
    renames: list[tuple[Path, Path]] = field(default_factory=list)
    toml: str = ""
    notes: list[str] = field(default_factory=list)
    seed: tuple[Path, str] | None = None


def drop_moved_keys(text: str) -> str:
    """Remove from ``[bundle]`` the keys that now live in the root index.

    Args:
        text: The current ``okf.toml``.

    Returns:
        The text without those keys, every other line unchanged.

    Raises:
        UpgradeError: If the result is not the old table minus those keys.

    """
    kept: list[str] = []
    table = ""
    moved = re.compile(rf"^\s*(?:{'|'.join(_MOVED_KEYS)})\s*=")
    for line in text.split("\n"):
        if header := re.match(r"^\s*\[\[?\s*([^\]]+?)\s*\]", line):
            table = header[1]
        elif table == "bundle" and moved.match(line):
            continue
        kept.append(line)
    updated = "\n".join(kept)

    wanted = tomllib.loads(text)
    for key in _MOVED_KEYS:
        wanted.get("bundle", {}).pop(key, None)
    try:
        matches = tomllib.loads(updated) == wanted
    except tomllib.TOMLDecodeError:
        matches = False
    if not matches:
        msg = "okf.toml cannot be edited line by line; move the keys by hand first"
        raise UpgradeError(msg)
    return updated


def _resource_fn(
    cfg: config.Config,
    page: Path,
    *,
    in_wiki: bool,
) -> Callable[[str], str]:
    """Return the path rewrite for one file: wiki pages only, raw files keep theirs."""
    if not in_wiki:
        return lambda value: value
    return lambda value: okf.relative_resource(value, page, cfg)


def _plan_page(cfg: config.Config, plan: Plan, page: Path) -> None:
    """Add one page or raw file to the plan.

    Raises:
        UpgradeError: For a wiki page whose frontmatter cannot be edited. A raw
            file that cannot be edited is noted and left alone.

    """
    rel = page.relative_to(cfg.root)
    in_wiki = page.is_relative_to(cfg.wiki)
    try:
        text = _read(page)
        updated = okf.rewrite_frontmatter(
            text,
            _resource_fn(cfg, page, in_wiki=in_wiki),
        )
        data = fm.parse(updated)[0]
    except (fm.FrontmatterError, okf.FrontmatterEditError) as exc:
        if not in_wiki:
            plan.notes.append(f"{rel}: left alone, {exc}")
            return
        msg = f"{rel}: {exc}"
        raise UpgradeError(msg) from exc
    if updated != text:
        plan.edits[page] = updated
    plan.notes.extend(
        f"{rel}: author is not an actor: {value}"
        for value in okf.non_actor_authors(data)
    )
    if not in_wiki:
        return
    for value in fm.source_resources(data):
        found = links.source_path(value, page, cfg.wiki, cfg.root, legacy=False)
        if found is not None and not links.exists(found):
            plan.notes.append(f"{rel}: source does not resolve: {value}")


def _plan_pages(cfg: config.Config, plan: Plan) -> None:
    handwritten = cfg.raw / "handwritten"
    pages = list(fm.iter_articles(cfg.wiki))
    sources = [
        p for p in sorted(cfg.raw.rglob("*.md")) if not p.is_relative_to(handwritten)
    ]
    for page in [*pages, *sources]:
        _plan_page(cfg, plan, page)


def _plan_log(cfg: config.Config, plan: Plan) -> None:
    log = cfg.wiki / "log.md"
    if not log.is_file():
        return
    text = _read(log)
    crlf = "\r\n" in text
    try:
        converted = logbook.convert(text.replace("\r\n", "\n"))
    except ValueError as exc:
        msg = f"{log.relative_to(cfg.root)}: {exc}"
        raise UpgradeError(msg) from exc
    if crlf:
        converted = converted.replace("\n", "\r\n")
    if converted != text:
        plan.edits[log] = converted


def _plan_renames(cfg: config.Config, plan: Plan) -> None:
    for directory in [cfg.wiki, *sorted(p for p in cfg.wiki.rglob("*") if p.is_dir())]:
        index = article.find_index(directory)
        if index is not None and index.name == article.LEGACY_INDEX_FILENAME:
            plan.renames.append((index, directory / article.INDEX_FILENAME))


def _plan_seed(cfg: config.Config, plan: Plan) -> None:
    """Carry the bundle's title and description into the root index.

    ``okf.toml`` loses them before the new root index is written, so an
    interruption between the two would send a retry back to the defaults. The
    existing root index keeps its version, so the bundle still reads as old.
    """
    root = article.find_index(cfg.wiki)
    if root is None:
        return
    try:
        data, body = fm.parse(_read(root))
    except fm.FrontmatterError:
        return
    added = index_gen.seed_metadata(cfg)
    missing = {k: v for k, v in added.items() if fm.is_blank(data.get(k))}
    if missing:
        plan.seed = (root, fm.dumps({**data, **missing}, body))


def build_plan(cfg: config.Config) -> Plan:
    """Compute every change without writing.

    Args:
        cfg: The bundle's configuration.

    Returns:
        The plan, with a note for each value left alone that a person should look
        at.

    Raises:
        UpgradeError: Naming the first file that cannot be upgraded safely.

    """
    plan = Plan()
    _plan_pages(cfg, plan)
    _plan_log(cfg, plan)
    _plan_renames(cfg, plan)
    _plan_seed(cfg, plan)
    toml = cfg.root / config.CONFIG_FILENAME
    plan.toml = drop_moved_keys(_read(toml))
    return plan


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run git, reporting a missing executable as a failed run and not a crash."""
    try:
        return subprocess.run(  # noqa: S603
            ["git", *args],  # noqa: S607
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as exc:
        return subprocess.CompletedProcess(["git", *args], 127, "", str(exc))


def require_clean_tree(root: Path) -> None:
    """Refuse to run where the changes could not be undone.

    Args:
        root: The bundle root.

    Raises:
        UpgradeError: Outside git, or with uncommitted changes.

    """
    status = _git(root, "status", "--porcelain", "--", ".")
    if status.returncode != 0:
        msg = (
            f"{root} is not in a git repository, or git is not installed, "
            "so the upgrade has no undo"
        )
        raise UpgradeError(msg)
    if status.stdout.strip():
        msg = "commit or stash your changes first:\n" + status.stdout.rstrip()
        raise UpgradeError(msg)


def _move(root: Path, source: Path, target: Path) -> None:
    if _git(root, "mv", str(source), str(target)).returncode != 0:
        source.rename(target)


def _rename(root: Path, old: Path, new: Path) -> None:
    """Change the case of a file name so that git and the filesystem both see it.

    The name goes through a parked one, because on a case-insensitive volume a
    direct move of ``INDEX.md`` to ``index.md`` can be skipped without an error.
    A move that fails half way puts the parked file back.
    """
    parked = old.with_name(old.name + ".upgrade")
    _move(root, old, parked)
    try:
        _move(root, parked, new)
    except OSError:
        _move(root, parked, old)
        raise


def _read(path: Path) -> str:
    """Read a file without translating its line endings."""
    return path.read_text(encoding="utf-8", newline="")


def _put(path: Path, text: str) -> None:
    """Write a file without translating its line endings."""
    path.write_text(text, encoding="utf-8", newline="")


@dataclass(frozen=True)
class _Wrote:
    """A file's text before it was written, or ``None`` if it did not exist."""

    path: Path
    original: str | None


@dataclass(frozen=True)
class _Renamed:
    """A completed rename."""

    old: Path
    new: Path


@dataclass
class _Undo:
    """What a run has done so far, so that it can be taken back."""

    root: Path
    steps: list[_Wrote | _Renamed] = field(default_factory=list)

    def remember(self, path: Path) -> None:
        """Record a file's text before it is written, or that it did not exist."""
        self.steps.append(_Wrote(path, _read(path) if path.is_file() else None))

    def renamed(self, old: Path, new: Path) -> None:
        """Record a completed rename."""
        self.steps.append(_Renamed(old, new))

    def rollback(self) -> list[Path]:
        """Replay the steps backwards.

        Returns:
            The paths that could not be restored.

        """
        failed: list[Path] = []
        for step in reversed(self.steps):
            try:
                if isinstance(step, _Renamed):
                    _rename(self.root, step.new, step.old)
                elif step.original is None:
                    step.path.unlink(missing_ok=True)
                else:
                    _put(step.path, step.original)
            except OSError:
                failed.append(step.old if isinstance(step, _Renamed) else step.path)
        return failed


def _write(undo: _Undo, path: Path, text: str) -> None:
    undo.remember(path)
    _put(path, text)


def _write_all(cfg: config.Config, plan: Plan, undo: _Undo) -> None:
    compiled = index_gen.read_compiled(cfg.wiki)
    if plan.seed is not None:
        _write(undo, *plan.seed)
    for path, text in plan.edits.items():
        _write(undo, path, text)
    for old, new in plan.renames:
        _rename(cfg.root, old, new)
        undo.renamed(old, new)

    rendered = index_gen.build_indexes(cfg.wiki, compiled, cfg=cfg)
    root_index = cfg.wiki / article.INDEX_FILENAME
    root_text = rendered.pop(root_index)
    for path, text in sorted(rendered.items()):
        if not path.is_file() or _read(path) != text:
            undo.remember(path)
    index_gen.write_indexes(rendered)
    _write(undo, cfg.root / config.CONFIG_FILENAME, plan.toml)
    undo.remember(root_index)
    index_gen.write_indexes({root_index: root_text})


def apply(cfg: config.Config, plan: Plan) -> None:
    """Write a plan, or leave the bundle as it was.

    Args:
        cfg: The bundle's configuration.
        plan: What :func:`build_plan` computed.

    Raises:
        UpgradeError: If a write or rename fails. Every file and name has then
            been restored, or the message lists those that could not be.

    """
    undo = _Undo(cfg.root)
    try:
        _write_all(cfg, plan, undo)
    except Exception as exc:
        failed = undo.rollback()
        if failed:
            names = ", ".join(p.relative_to(cfg.root).as_posix() for p in failed)
            msg = f"{exc}. These files could not be restored: {names}"
        else:
            msg = f"{exc}. Nothing changed: every file is as it was."
        raise UpgradeError(msg) from exc


def _report(cfg: config.Config, plan: Plan, *, dry_run: bool) -> None:
    """Print what the plan changes: a diff per file in a dry run, else a line."""
    for path, text in plan.edits.items():
        rel = path.relative_to(cfg.root).as_posix()
        if dry_run:
            diff = difflib.unified_diff(
                _read(path).splitlines(),
                text.splitlines(),
                rel,
                rel,
                n=0,
                lineterm="",
            )
            typer.echo("\n".join(diff))
        else:
            typer.echo(f"edit    {rel}")
    for old, new in plan.renames:
        typer.echo(f"rename  {old.relative_to(cfg.root)} -> {new.name}")
    if plan.seed is not None:
        typer.echo(f"seed    {plan.seed[0].relative_to(cfg.root)}: title, description")
    for note in plan.notes:
        typer.echo(f"note    {note}")
    typer.echo(f"{len(plan.edits)} file(s) to edit, {len(plan.renames)} to rename.")


app = typer.Typer(help="Upgrade a bundle to OKF v0.3.")


@app.command()
def main(
    dry_run: Annotated[  # noqa: FBT002
        bool,
        typer.Option("--dry-run", help="Print the changes and write nothing."),
    ] = False,
) -> None:
    """Upgrade the enclosing bundle from OKF v0.2 to v0.3.

    Raises:
        Exit: With status 1 when the bundle cannot be upgraded safely.

    """
    cfg = config.load()
    version = article.bundle_version(cfg)
    if not article.is_legacy(version):
        typer.echo(f"Already OKF {version}. Nothing to do.")
        return
    try:
        if not dry_run:
            require_clean_tree(cfg.root)
        plan = build_plan(cfg)
    except UpgradeError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc

    _report(cfg, plan, dry_run=dry_run)
    if not dry_run:
        try:
            apply(cfg, plan)
        except UpgradeError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
        typer.echo("Upgraded. Review `git diff HEAD`, then run `kb-health`.")
