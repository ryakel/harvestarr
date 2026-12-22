"""Look in every source for one missing item, and remember what was offered."""

import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .core.redaction import redact
from .core.time import utcnow
from .database.models import Application, Finding, Source
from .integrations.client import ArrClient, UpstreamError
from .integrations.prowlarr import search_prowlarr, unavailable_indexers
from .integrations.releases import Match, Release, Wanted, identify

MAX_RELEASES = 100
KEEP_SECONDS = 1800


class Offers:
    """Releases shown to the user, by random id.

    The browser only ever gets the id. The links stay here, in memory, because they can
    contain API keys and because the browser must not be able to supply one of its own.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._offers: dict[str, tuple[float, int, Release]] = {}

    def add(self, finding_id: int, release: Release) -> str:
        offer_id = secrets.token_urlsafe(16)
        with self._lock:
            now = self._clock()
            self._offers = {key: offer for key, offer in self._offers.items() if offer[0] > now}
            self._offers[offer_id] = (now + KEEP_SECONDS, finding_id, release)
        return offer_id

    def get(self, offer_id: str) -> tuple[int, Release] | None:
        with self._lock:
            offer = self._offers.get(offer_id)
            if offer is None or offer[0] <= self._clock():
                return None
            return offer[1], offer[2]


@dataclass
class Found:
    releases: list[tuple[Release, Match, str | None]] = field(default_factory=list)
    unrelated: int = 0  # results that the application says are something else
    problems: list[str] = field(default_factory=list)  # sources that gave no complete answer


def wanted_from(finding: Finding) -> Wanted:
    ids = finding.external_ids
    if finding.kind == "movie":
        return Wanted("movie", finding.title, year=finding.year, tmdb_id=ids.get("tmdb"))
    return Wanted(
        "episode",
        finding.group_title or finding.title,
        season=finding.season,
        episode=finding.episode,
        tvdb_id=ids.get("tvdbSeries"),
    )


def find_releases(application: Application, finding: Finding, sources: list[Source]) -> Found:
    """Raises UpstreamError if the application can't say what the releases are."""
    found = Found()
    wanted = wanted_from(finding)
    candidates: list[Release] = []
    for source in sources:
        try:
            # Prowlarr answers once its slowest indexer has.
            with ArrClient(source.base_url, source.api_key, attempts=1, timeout=120) as client:
                candidates += search_prowlarr(client, wanted)
                paused = unavailable_indexers(client, utcnow())
        except UpstreamError as error:
            found.problems.append(f"{source.name}: {redact(error)}")
            continue
        if paused:
            found.problems.append(f"{source.name} has paused {', '.join(paused)} after failures")

    if len(candidates) > MAX_RELEASES:
        found.problems.append(f"Only the first {MAX_RELEASES} of {len(candidates)} were checked")
    with ArrClient(application.base_url, application.api_key) as client:
        known: dict[str, tuple[Match, str | None]] = {}
        for release in candidates[:MAX_RELEASES]:
            if release.title not in known:
                known[release.title] = identify(
                    client, application.kind, release.title, finding.upstream_id
                )
            match, quality = known[release.title]
            if match == "different":
                found.unrelated += 1
            else:
                found.releases.append((release, match, quality))
    found.releases.sort(key=lambda row: (row[1] != "exact", -row[0].published_at.timestamp()))
    return found
