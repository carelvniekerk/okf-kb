"""The article model shared by the index generator and the read-side commands.

An article is a markdown file with OKF frontmatter. The index generator renders
it, and the graph and search commands read it, so the model lives here, below
all three, and none of them has to import another's module for it.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import TYPE_CHECKING

from okf_kb import frontmatter as fm

if TYPE_CHECKING:
    from pathlib import Path

#: The generated index filename, and one of the OKF reserved names.
INDEX_FILENAME = "INDEX.md"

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
        """The lifecycle status, defaulting to ``stable``."""
        status = self.frontmatter.get("status")
        if isinstance(status, str) and status.strip():
            return status.strip()
        return DEFAULT_STATUS

    @property
    def source_resources(self) -> list[str]:
        """Repo-relative paths of the article's declared sources."""
        return fm.source_resources(self.frontmatter)

    @property
    def tier(self) -> str:
        """The OKF §5.2 trust tier."""
        return trust_tier(self.frontmatter)

    @property
    def sort_key(self) -> tuple[dt.date, str]:
        """Sort oldest first, then by filename, matching the curated order."""
        return (self.date_added or dt.date.min, self.path.name)
