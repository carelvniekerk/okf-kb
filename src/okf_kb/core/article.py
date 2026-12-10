"""The article model shared by the index generator and the read-side commands.

An article is a markdown file with OKF frontmatter. The index generator renders
it, and the graph and search commands read it, so the model lives here, below
all three, and none of them has to import another's module for it.
"""

from __future__ import annotations

import datetime as dt
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

from okf_kb.core import config
from okf_kb.core import frontmatter as fm

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

#: The generated index filename, and one of the OKF reserved names.
INDEX_FILENAME = "index.md"
LEGACY_INDEX_FILENAME = "INDEX.md"

#: Emoji prefixing an article entry when its title carries none of its own.
DEFAULT_ARTICLE_EMOJI = "📄"

#: OKF §5.2 trust tiers, in increasing order of assurance.
TIER_UNVERIFIED = "unverified"
TIER_MACHINE = "machine-confirmed"
TIER_HUMAN = "human-reviewed"

#: Freshness of an article against its ``stale_after`` (OKF §5.5).
FRESH_UNSET = "unset"
FRESH_CURRENT = "fresh"
FRESH_STALE = "stale"
FRESH_MALFORMED = "malformed"

#: Statuses that count as current. Anything else, unknown values included, does not.
CURRENT_STATUSES: frozenset[str] = frozenset({"draft", "stable"})

#: The lifecycle status that needs no badge, being the assumed default.
DEFAULT_STATUS = "stable"

#: The OKF actor prefix that marks a human sign-off (§7).
_HUMAN_ACTOR_PREFIX = "human:"


#: The OKF version this package writes.
OKF_VERSION = "0.3"
KB_FORMAT = "2.0"


def find_index(directory: Path) -> Path | None:
    """Find a directory's index file by its exact name.

    ``Path.is_file`` cannot tell ``index.md`` from ``INDEX.md`` on a
    case-insensitive volume, so the directory listing decides.

    Args:
        directory: The directory to look in.

    Returns:
        ``index.md``, else the pre-0.3 ``INDEX.md``, else ``None``.

    """
    try:
        # A listing and not Path.iterdir, so that a test can fake the names that
        # a case-insensitive volume would hide.
        names = set(os.listdir(directory))  # noqa: PTH208
    except FileNotFoundError:
        return None
    for name in (INDEX_FILENAME, LEGACY_INDEX_FILENAME):
        if name in names:
            return directory / name
    return None


def is_index_filename(name: str) -> bool:
    """Whether a file name is an index file in either spelling.

    Args:
        name: A file name, without its directory.

    Returns:
        ``True`` for ``index.md`` and for the pre-0.3 ``INDEX.md``.

    """
    return name in (INDEX_FILENAME, LEGACY_INDEX_FILENAME)


def root_metadata(wiki: Path) -> fm.Frontmatter:
    """Read the bundle metadata from the root index (OKF §8.1).

    Returns:
        The root index's frontmatter, empty when it is absent or unreadable.

    """
    index = find_index(wiki)
    if index is None:
        return {}
    try:
        return fm.load(index).frontmatter
    except fm.FrontmatterError:
        return {}


def is_legacy(version: str) -> bool:
    """Whether a declared version predates OKF v0.3.

    An unreadable version counts as legacy. A newer one does not, because §12
    tells consumers not to refuse versions they do not know.
    """
    try:
        parts = tuple(int(part) for part in version.split("."))
    except ValueError:
        return True
    return parts < (0, 3)


def bundle_version(cfg: config.Config) -> str:
    """Return the OKF version a bundle is written in.

    The root index decides. A bundle that has none yet takes ``okf.toml``'s
    value, which defaults to the current version.
    """
    if find_index(cfg.wiki) is None:
        return cfg.okf_version
    return str(root_metadata(cfg.wiki).get("okf_version") or "0.2")


def legacy_warning(cfg: config.Config) -> str | None:
    """Say, in one line, that a bundle is older than this okf-kb writes.

    Args:
        cfg: The bundle's configuration.

    Returns:
        A warning that names ``kb-upgrade``, or ``None`` for a current bundle.

    """
    version = bundle_version(cfg)
    if not is_legacy(version):
        return None
    return (
        f"warning: {cfg.root} is an OKF {version} bundle, read as it is. "
        f"Run `kb-upgrade --dry-run` to move it to {OKF_VERSION}."
    )


def legacy_warnings(bundles: Sequence[config.Bundle]) -> list[str]:
    """Collect the :func:`legacy_warning` of every legacy bundle in scope.

    Args:
        bundles: The bundles a read-only command resolved.

    Returns:
        One line per legacy bundle, in scope order. Empty when none is legacy.

    """
    return [w for b in bundles if (w := legacy_warning(b.config)) is not None]


def at_least(have: str, wanted: str) -> bool:
    """Whether one dotted version is at least another.

    Args:
        have: The version in hand.
        wanted: The version required.

    Returns:
        ``False`` when either is not dotted integers.

    """
    try:
        mine = [int(p) for p in have.split(".")]
        need = [int(p) for p in wanted.split(".")]
    except ValueError:
        return False
    size = max(len(mine), len(need))
    pad = [0] * size
    return (mine + pad)[:size] >= (need + pad)[:size]


def require_current(cfg: config.Config) -> None:
    """Refuse to write into a bundle in an older format.

    Raises:
        ConfigError: If the bundle predates OKF v0.3.

    """
    version = bundle_version(cfg)
    if is_legacy(version):
        msg = (
            f"{cfg.root} is an OKF {version} bundle; this okf-kb writes "
            f"{OKF_VERSION}. Run `kb-upgrade --dry-run`, then `kb-upgrade`."
        )
        raise config.ConfigError(msg)


def split_emoji(title: str, default: str = DEFAULT_ARTICLE_EMOJI) -> tuple[str, str]:
    """Separate a leading emoji from a title.

    Several articles encode their icon in the frontmatter ``title`` itself
    (``"🏁 CAR-bench Challenge — Project Hub"``). The index renders the icon in
    the bullet rather than inside the link text, so it has to come back off.

    Args:
        title: The raw title.
        default: Emoji to return when the title carries none.

    Returns:
        A tuple of ``(emoji, remaining title)``. The title is returned unchanged
        when its first word is ordinary text.

    """
    stripped = title.strip()
    head, _, rest = stripped.partition(" ")
    if rest.strip() and head and not any(ch.isalnum() for ch in head):
        return head, rest.strip()
    return default, stripped


def trust_tier(frontmatter: fm.Frontmatter) -> str:
    """Derive an article's trust tier from its current verifications (OKF §5.3).

    Args:
        frontmatter: The article's parsed frontmatter.

    Returns:
        :data:`TIER_HUMAN` when a current event names a ``human:`` actor,
        :data:`TIER_MACHINE` when current events name only other actors, and
        :data:`TIER_UNVERIFIED` otherwise. An event is current when its ``at`` is
        on or after ``generated.at``, or when ``generated.at`` is absent. An
        event without both ``by`` and ``at`` is ignored.

    """
    generated = frontmatter.get("generated")
    if not fm.is_blank(generated) and not isinstance(generated, dict):
        return TIER_UNVERIFIED  # no check can be shown to be current
    declared = generated.get("at") if isinstance(generated, dict) else None
    changed = fm.as_instant(declared)
    if changed is None and not fm.is_blank(declared):
        return TIER_UNVERIFIED  # no check can be shown to be current

    actors: list[str] = []
    for event in fm.as_list(frontmatter.get("verified")):
        if not isinstance(event, dict):
            continue
        by = event.get("by")
        actor = by.strip() if isinstance(by, str) else ""
        checked = fm.as_instant(event.get("at"))
        if actor in ("", _HUMAN_ACTOR_PREFIX) or checked is None:
            continue
        if changed is None or checked >= changed:
            actors.append(actor)

    if any(actor.startswith(_HUMAN_ACTOR_PREFIX) for actor in actors):
        return TIER_HUMAN
    return TIER_MACHINE if actors else TIER_UNVERIFIED


def freshness(frontmatter: fm.Frontmatter, now: dt.datetime | None = None) -> str:
    """Judge an article against its ``stale_after`` (OKF §5.5).

    Args:
        frontmatter: The article's parsed frontmatter.
        now: The aware instant to judge at. Defaults to the current time.

    Returns:
        :data:`FRESH_UNSET` without an expiry, :data:`FRESH_MALFORMED` for one
        that cannot be read (never treated as fresh), :data:`FRESH_STALE` from
        the expiry onwards and :data:`FRESH_CURRENT` before it.

    """
    declared = frontmatter.get("stale_after")
    if fm.is_blank(declared):
        return FRESH_UNSET
    expiry = fm.as_instant(declared)
    if expiry is None:
        return FRESH_MALFORMED
    return FRESH_STALE if (now or dt.datetime.now(dt.UTC)) >= expiry else FRESH_CURRENT


def read_status(frontmatter: fm.Frontmatter) -> str:
    """Read the lifecycle status as the raw string it was written as (OKF §5.4).

    Args:
        frontmatter: The article's parsed frontmatter.

    Returns:
        :data:`DEFAULT_STATUS` when the key is absent, null or empty (§11.2). Any
        other value as a stripped string, so an unknown ``status: 1`` is ``"1"``
        and is not current, as §5.4 asks.

    """
    declared = frontmatter.get(fm.STATUS)
    if fm.is_blank(declared):
        return DEFAULT_STATUS
    return str(declared).strip() or DEFAULT_STATUS


@dataclass(frozen=True)
class Standing:
    """What a reader needs to judge how far to trust an article (OKF §5.3-5.5).

    Attributes:
        tier: The trust tier.
        status: The raw lifecycle status, ``stable`` when absent.
        freshness: One of the ``FRESH_*`` states.

    """

    tier: str
    status: str
    freshness: str


def standing(frontmatter: fm.Frontmatter, now: dt.datetime | None = None) -> Standing:
    """Combine trust tier, status and freshness, the one place that does.

    Args:
        frontmatter: The article's parsed frontmatter.
        now: The aware instant to judge freshness at. Defaults to the current
            time.

    Returns:
        The article's :class:`Standing`.

    """
    return Standing(
        tier=trust_tier(frontmatter),
        status=read_status(frontmatter),
        freshness=freshness(frontmatter, now),
    )


@dataclass(frozen=True)
class Article:
    """An article as the index needs to see it.

    Attributes:
        path: Absolute path to the article.
        rel: POSIX path relative to the wiki root.
        frontmatter: The article's parsed frontmatter.

    """

    path: Path
    rel: str
    frontmatter: fm.Frontmatter

    @property
    def title(self) -> str:
        """The display title, with any leading emoji removed."""
        return split_emoji(self._raw_title)[1]

    @property
    def emoji(self) -> str:
        """The bullet emoji: the title's own, or the default."""
        return split_emoji(self._raw_title)[0]

    @property
    def _raw_title(self) -> str:
        declared = self.frontmatter.get("title")
        if isinstance(declared, str) and declared.strip():
            return declared
        return self.path.stem

    @property
    def description(self) -> str:
        """The one-line summary, or an empty string when undeclared."""
        declared = self.frontmatter.get("description")
        return declared.strip() if isinstance(declared, str) else ""

    @property
    def date_added(self) -> dt.date | None:
        """The date the article entered the wiki, if declared."""
        return fm.as_date(self.frontmatter.get("date_added"))

    @property
    def tags(self) -> list[str]:
        """Declared tags, as strings."""
        declared = fm.as_list(self.frontmatter.get("tags"))
        return [str(tag) for tag in declared if not fm.is_blank(tag)]

    @property
    def status(self) -> str:
        """The raw lifecycle status, defaulting to ``stable``."""
        return standing(self.frontmatter).status

    @property
    def source_resources(self) -> list[str]:
        """Repo-relative paths of the article's declared sources."""
        return fm.source_resources(self.frontmatter)

    @property
    def tier(self) -> str:
        """The OKF §5.2 trust tier."""
        return standing(self.frontmatter).tier

    @property
    def freshness(self) -> str:
        """The OKF §5.5 freshness against ``stale_after``."""
        return standing(self.frontmatter).freshness

    @property
    def sort_key(self) -> tuple[dt.date, str]:
        """Sort oldest first, then by filename, matching the curated order."""
        return (self.date_added or dt.date.min, self.path.name)
