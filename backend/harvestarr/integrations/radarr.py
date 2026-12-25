"""Find missing movies and incomplete collections in Radarr."""

from collections.abc import Callable
from datetime import datetime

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


class CollectionRef(ArrModel):
    tmdb_id: int
    title: str | None = None


class Movie(ArrModel):
    id: int
    title: str
    tmdb_id: int
    monitored: bool
    status: str
    is_available: bool
    sort_title: str | None = None
    title_slug: str | None = None
    imdb_id: str | None = None
    year: int = 0
    runtime: int = 0  # in minutes
    has_file: bool | None = None
    movie_file_id: int | None = None
    in_cinemas: UtcDate | None = None
    digital_release: UtcDate | None = None
    physical_release: UtcDate | None = None
    collection: CollectionRef | None = None
    added: UtcDate | None = None
    images: list[Image] = []

    @property
    def key(self) -> str:
        return f"tmdb:{self.tmdb_id}" if self.tmdb_id > 0 else f"radarr:{self.id}"

    @property
    def owned(self) -> bool:
        if self.has_file is None and self.movie_file_id is None:
            raise UpstreamError(f"Radarr did not say whether {self.title} has a file")
        return bool(self.has_file) or bool(self.movie_file_id)

    @property
    def home_release(self) -> datetime | None:
        return min(filter(None, (self.digital_release, self.physical_release)), default=None)


class CollectionMovie(ArrModel):
    tmdb_id: int
    title: str
    status: str = "unknown"
    sort_title: str | None = None
    imdb_id: str | None = None
    year: int = 0
    is_excluded: bool = False  # absent before Radarr 5.5.3


class Collection(ArrModel):
    title: str
    tmdb_id: int
    monitored: bool
    movies: list[CollectionMovie]
    sort_title: str | None = None


_STATUS: dict[str, tuple[Availability, str]] = {
    "released": ("available", "Released"),
    "inCinemas": ("inCinemas", "In cinemas, not yet out for home viewing"),
    "announced": ("unreleased", "Announced, not yet released"),
    "tba": ("unreleased", "No release date announced"),
}


def _availability(movie: Movie | CollectionMovie) -> tuple[Availability, Evidence]:
    availability, text = _STATUS.get(movie.status, ("unknown", f"Unclear: {movie.status}"))
    # isAvailable alone is no proof of release: with a minimum availability of
    # "announced" it is always true. It can only hold a released movie back.
    if availability == "available" and isinstance(movie, Movie) and not movie.is_available:
        return "unreleased", Evidence(
            "Release", "Released, but not yet past Radarr's minimum availability", "info"
        )
    verdict = {"available": "ok", "unknown": "warning"}.get(availability, "info")
    return availability, Evidence("Release", text, verdict)


def _sort(title: str, sort_title: str | None) -> str:
    return (sort_title or title).lower()


def _ids(movie: Movie | CollectionMovie) -> dict[str, int | str]:
    ids: dict[str, int | str] = {}
    if movie.tmdb_id > 0:
        ids["tmdb"] = movie.tmdb_id
    if movie.imdb_id:
        ids["imdb"] = movie.imdb_id
    return ids


def _identity(ids: dict) -> Evidence:
    if "tmdb" in ids:
        return Evidence("Identity", f"TMDB {ids['tmdb']}", "ok")
    return Evidence("Identity", "No TMDB ID, so this match is by title only", "warning")


def _library_finding(
    movie: Movie, group: tuple[str, str, Evidence] | None, queue: QueueView
) -> FindingDraft:
    availability, release = _availability(movie)
    acquisition, queued = queue.lookup(movie.id)
    ids = _ids(movie)
    evidence = [
        Evidence("Library", "In Radarr, with no movie file", "warning"),
        Evidence("Monitoring", "Monitored" if movie.monitored else "Not monitored"),
        release,
    ]
    if movie.home_release:
        evidence.append(released_evidence("Home release", movie.home_release))
    evidence += [queued, _identity(ids)]
    if group:
        evidence.append(group[2])
    return FindingDraft(
        key=movie.key,
        kind="movie",
        title=movie.title,
        sort_title=_sort(movie.title, movie.sort_title),
        year=movie.year or None,
        release_date=movie.home_release or movie.in_cinemas,
        runtime=movie.runtime or None,
        upstream_id=movie.id,
        page=page_of("movie", movie.title_slug),
        reason="missingFile",
        explanation="Radarr tracks this movie but has no file for it.",
        monitored=movie.monitored,
        availability=availability,
        acquisition=acquisition,
        identity_confirmed="tmdb" in ids,
        evidence=tuple(evidence),
        external_ids=ids,
        group_key=group[0] if group else None,
        group_title=group[1] if group else None,
    )


def _untracked_finding(
    movie: CollectionMovie, collection: Collection, group: tuple[str, str, Evidence]
) -> FindingDraft:
    availability, release = _availability(movie)
    ids = _ids(movie)
    evidence = [
        Evidence("Library", "Not in Radarr", "warning"),
        Evidence("Collection", "Monitored" if collection.monitored else "Not monitored"),
        release,
        _identity(ids),
        group[2],
    ]
    explanation = f"Part of {collection.title}, but Radarr does not track it."
    if movie.is_excluded:
        evidence.append(Evidence("Exclusions", "On Radarr's exclusion list", "warning"))
        explanation += " It is on Radarr's exclusion list, so its lists will not add it."
    return FindingDraft(
        key=f"tmdb:{movie.tmdb_id}" if "tmdb" in ids else f"collection:{movie.title}",
        kind="movie",
        title=movie.title,
        sort_title=_sort(movie.title, movie.sort_title),
        year=movie.year or None,
        page=f"add/new?term=tmdb:{movie.tmdb_id}" if "tmdb" in ids else None,
        reason="notInLibrary",
        explanation=explanation,
        monitored=collection.monitored and not movie.is_excluded,
        availability=availability,
        acquisition="none",
        identity_confirmed="tmdb" in ids,
        evidence=tuple(evidence),
        external_ids=ids,
        group_key=group[0],
        group_title=group[1],
    )


def _item(movie: Movie) -> ItemDraft:
    return ItemDraft(
        key=movie.key,
        kind="movie",
        upstream_id=movie.id,
        title=movie.title,
        sort_title=_sort(movie.title, movie.sort_title),
        year=movie.year or None,
        added_at=movie.added,
        monitored=movie.monitored,
        total=1,
        owned=int(movie.owned),
        missing=int(not movie.owned and _availability(movie)[0] == "available"),
        page=page_of("movie", movie.title_slug),
        poster=poster_version(movie.images),
    )


def discover_radarr(client: ArrClient, cancelled: Callable[[], bool]) -> DiscoveryResult:
    movies = parse_list(Movie, client.get_list("api/v3/movie"), "movie")
    collections = parse_list(Collection, client.get_list("api/v3/collection"), "collection")
    queue = read_queue(client, "movie_id")
    if cancelled():
        raise UpstreamError("Harvestarr is shutting down")

    library = {movie.tmdb_id: movie for movie in movies if movie.tmdb_id > 0}
    findings: list[FindingDraft] = []
    groups: list[GroupDraft] = []
    membership: dict[int, tuple[str, str, Evidence]] = {}

    for collection in collections:
        key = f"tmdb-collection:{collection.tmdb_id}"
        # Library movies can be ahead of the collection's cached member list.
        members = {movie.tmdb_id: movie for movie in collection.movies}
        extra = [
            movie
            for movie in library.values()
            if movie.collection
            and movie.collection.tmdb_id == collection.tmdb_id
            and movie.tmdb_id not in members
        ]
        tracked = [library[tmdb_id] for tmdb_id in members if tmdb_id in library] + extra
        owned = sum(movie.owned for movie in tracked)
        total = len(members) + len(extra)
        evidence = Evidence("Collection progress", f"{owned} of {total} in {collection.title}")
        group = (key, collection.title, evidence)
        for movie in tracked:
            membership[movie.id] = group
        findings.extend(
            _untracked_finding(movie, collection, group)
            for tmdb_id, movie in members.items()
            if tmdb_id not in library
        )
        groups.append(
            GroupDraft(
                key=key,
                kind="collection",
                title=collection.title,
                sort_title=_sort(collection.title, collection.sort_title),
                monitored=collection.monitored,
                total=total,
                owned=owned,
            )
        )

    findings.extend(
        _library_finding(movie, membership.get(movie.id), queue)
        for movie in movies
        if not movie.owned
    )
    return DiscoveryResult(
        findings,
        groups,
        library_size=len(movies),
        items=[_item(movie) for movie in movies],
    )
