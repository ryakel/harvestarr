"""What discovery produces, independent of where it came from or is stored."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

Availability = Literal["available", "inCinemas", "unreleased", "unknown"]
# "unknown" means a download client could not be read, so an absent queue entry
# proves nothing.
Acquisition = Literal[
    "none", "queued", "importPending", "importFailed", "downloadFailed", "unknown"
]
Reason = Literal["notInLibrary", "missingFile"]


@dataclass(frozen=True)
class Evidence:
    """One fact behind a finding, shown to the user as-is."""

    label: str
    value: str
    verdict: Literal["info", "ok", "warning"] = "info"


@dataclass(frozen=True)
class FindingDraft:
    key: str
    kind: Literal["movie", "episode"]
    title: str
    sort_title: str
    reason: Reason
    explanation: str
    monitored: bool
    availability: Availability
    acquisition: Acquisition
    identity_confirmed: bool
    evidence: tuple[Evidence, ...]
    external_ids: dict[str, int | str]
    upstream_id: int | None = None
    group_key: str | None = None
    group_title: str | None = None
    year: int | None = None
    season: int | None = None
    episode: int | None = None
    release_date: datetime | None = None
    runtime: int | None = None  # in minutes, as the application expects it
    page: str | None = None  # where to deal with it in the application, below its address


@dataclass(frozen=True)
class GroupDraft:
    key: str
    kind: Literal["collection", "series"]
    title: str
    sort_title: str
    monitored: bool
    total: int
    owned: int
    seasons: list[int] | None = None  # that have episodes, for a series


@dataclass(frozen=True)
class ItemDraft:
    """A movie or series in the library, whether or not anything is missing."""

    key: str
    kind: Literal["movie", "series"]
    upstream_id: int
    title: str
    sort_title: str
    monitored: bool
    total: int
    owned: int
    missing: int
    year: int | None = None
    added_at: datetime | None = None
    page: str | None = None
    poster: str | None = None


@dataclass(frozen=True)
class DiscoveryResult:
    """The outcome of one *complete* read of an application's library."""

    findings: list[FindingDraft] = field(default_factory=list)
    groups: list[GroupDraft] = field(default_factory=list)
    library_size: int = 0
    items: list[ItemDraft] = field(default_factory=list)  # all of it
