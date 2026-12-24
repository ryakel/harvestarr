"""Find missing episodes in Sonarr."""

from collections.abc import Callable
from datetime import datetime, timedelta

from ..core.time import utcnow
from ..discovery.types import (
    Availability,
    DiscoveryResult,
    Evidence,
    FindingDraft,
    GroupDraft,
    ItemDraft,
)
from .arr import (
    ArrModel,
    Image,
    QueueView,
    UtcDate,
    page_of,
    parse_list,
    poster_version,
    read_queue,
    released_evidence,
)
from .client import ArrClient, UpstreamError


class SeriesStatistics(ArrModel):
    total_episode_count: int = 0


class Series(ArrModel):
    id: int
    title: str
    monitored: bool
    tvdb_id: int = 0
    sort_title: str | None = None
    title_slug: str | None = None
    status: str = "unknown"
    series_type: str = "standard"
    runtime: int = 0
    statistics: SeriesStatistics | None = None
    year: int = 0
    added: UtcDate | None = None
    images: list[Image] = []

    @property
    def key(self) -> str:
        return f"tvdb-series:{self.tvdb_id}" if self.tvdb_id > 0 else f"sonarr-series:{self.id}"


class Episode(ArrModel):
    id: int
    season_number: int
    episode_number: int
    has_file: bool
    monitored: bool
    series_id: int = 0
    title: str = "TBA"
    tvdb_id: int = 0
    air_date_utc: UtcDate | None = None
    runtime: int = 0
    absolute_episode_number: int | None = None
    episode_file_id: int = 0

    @property
    def number(self) -> str:
        return f"S{self.season_number:02}E{self.episode_number:02}"


def _availability(series: Series, episode: Episode, now: datetime) -> Availability:
    if episode.air_date_utc is None:
        return "unknown"
    # Same rule as Sonarr's Wanted page: missing once it has finished airing.
    finished = episode.air_date_utc + timedelta(minutes=episode.runtime or series.runtime)
    return "available" if finished <= now else "unreleased"


def _finding(series: Series, episode: Episode, queue: QueueView, now: datetime) -> FindingDraft:
    acquisition, queued = queue.lookup(episode.id)
    monitored = series.monitored and episode.monitored
    if monitored:
        monitoring = "Monitored"
    elif series.monitored:
        monitoring = "Episode not monitored"
    else:
        monitoring = "Series not monitored"

    ids: dict[str, int | str] = {}
    if series.tvdb_id > 0:
        ids["tvdbSeries"] = series.tvdb_id
    if episode.tvdb_id > 0:
        ids["tvdbEpisode"] = episode.tvdb_id
        key = f"tvdb:{episode.tvdb_id}"
        identity = Evidence("Identity", f"TVDB episode {episode.tvdb_id}", "ok")
    else:
        key = f"{series.key}:{episode.number}"
        identity = Evidence(
            "Identity", "No TVDB episode ID, so this is known by number only", "warning"
        )

    evidence = [
        Evidence("Library", "In Sonarr, with no episode file", "warning"),
        Evidence("Monitoring", monitoring),
        released_evidence("Air date", episode.air_date_utc),
        queued,
        identity,
        Evidence("Series", f"{series.status.capitalize()}, {series.series_type} numbering"),
    ]
    if episode.absolute_episode_number is not None:
        evidence.append(Evidence("Absolute number", str(episode.absolute_episode_number)))
    if episode.season_number == 0:
        evidence.append(Evidence("Special", "Season 0, outside the regular run"))
    return FindingDraft(
        key=key,
        kind="episode",
        title=episode.title,
        sort_title=(series.sort_title or series.title).lower(),
        season=episode.season_number,
        episode=episode.episode_number,
        release_date=episode.air_date_utc,
        runtime=episode.runtime or series.runtime or None,
        page=page_of("series", series.title_slug),
        upstream_id=episode.id,
        reason="missingFile",
        explanation="Sonarr tracks this episode but has no file for it.",
        monitored=monitored,
        availability=_availability(series, episode, now),
        acquisition=acquisition,
        identity_confirmed="tvdbEpisode" in ids,
        evidence=tuple(evidence),
        external_ids=ids,
        group_key=series.key,
        group_title=series.title,
    )


def discover_sonarr(client: ArrClient, cancelled: Callable[[], bool]) -> DiscoveryResult:
    library = parse_list(Series, client.get_list("api/v3/series"), "series")
    queue = read_queue(client, "episode_id")
    now = utcnow()
    findings: list[FindingDraft] = []
    groups: list[GroupDraft] = []
    items: list[ItemDraft] = []
    for series in library:
        if cancelled():
            raise UpstreamError("Harvestarr is shutting down")
        rows = client.get_list("api/v3/episode", seriesId=series.id)
        if not rows and series.statistics and series.statistics.total_episode_count > 0:
            raise UpstreamError(f"Sonarr returned no episodes for {series.title}, which has some")
        episodes = parse_list(Episode, rows, "episode")
        findings.extend(
            _finding(series, episode, queue, now) for episode in episodes if not episode.has_file
        )
        regular = [episode for episode in episodes if episode.season_number > 0]
        groups.append(
            GroupDraft(
                key=series.key,
                kind="series",
                title=series.title,
                sort_title=(series.sort_title or series.title).lower(),
                monitored=series.monitored,
                total=len(regular),
                owned=sum(episode.has_file for episode in regular),
                seasons=sorted({episode.season_number for episode in episodes}),
            )
        )
        items.append(
            ItemDraft(
                key=series.key,
                kind="series",
                upstream_id=series.id,
                title=series.title,
                sort_title=(series.sort_title or series.title).lower(),
                year=series.year or None,
                added_at=series.added,
                monitored=series.monitored,
                total=len(regular),
                owned=sum(episode.has_file for episode in regular),
                missing=sum(
                    not episode.has_file and _availability(series, episode, now) == "available"
                    for episode in regular
                ),
                page=page_of("series", series.title_slug),
                poster=poster_version(series.images),
            )
        )
    return DiscoveryResult(findings, groups, library_size=len(library), items=items)
