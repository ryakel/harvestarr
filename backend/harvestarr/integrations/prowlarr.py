"""Find releases through Prowlarr."""

import re
from datetime import datetime
from typing import Literal
from urllib.parse import urlsplit

from .arr import ArrModel, UtcDate, parse_list
from .client import ArrClient
from .releases import Release, Wanted

CATEGORIES = {"movie": 2000, "episode": 5000}


class ProwlarrRelease(ArrModel):
    guid: str
    title: str
    protocol: Literal["usenet", "torrent"]
    publish_date: UtcDate
    indexer: str = "Unknown"
    size: int = 0
    seeders: int | None = None
    download_url: str | None = None
    magnet_url: str | None = None


class IndexerStatus(ArrModel):
    indexer_id: int
    disabled_till: UtcDate | None = None


class Indexer(ArrModel):
    id: int
    name: str
    enable: bool = True


def _words(title: str) -> str:
    """Indexers match on words, and drop apostrophes rather than splitting on them."""
    return " ".join(re.sub(r"[^\w\s]", " ", re.sub(r"['’]", "", title)).split())


def _queries(wanted: Wanted) -> list[dict]:
    """By id, which survives odd titles, and by name, for indexers that know no ids."""
    queries = []
    if wanted.kind == "movie":
        if wanted.tmdb_id:
            queries.append({"type": "movie", "query": f"{{TmdbId:{wanted.tmdb_id}}}"})
        name = f"{_words(wanted.title)} {wanted.year or ''}".strip()
        queries.append({"type": "search", "query": name})
    else:
        if wanted.tvdb_id:
            place = f"{{Season:{wanted.season}}} {{Episode:{wanted.episode}}}"
            queries.append({"type": "tvsearch", "query": f"{{TvdbId:{wanted.tvdb_id}}} {place}"})
        number = f"S{wanted.season:02}E{wanted.episode:02}"
        queries.append({"type": "search", "query": f"{_words(wanted.title)} {number}"})
    return [query | {"categories": CATEGORIES[wanted.kind], "limit": 100} for query in queries]


def _origin(url: str) -> tuple[str, str | None, int | None]:
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port


def _link(client: ArrClient, release: ProwlarrRelease) -> dict[str, str] | None:
    """The link to hand over, if it is one we can vouch for.

    Whoever gets the link will fetch it, and indexers are not trusted to choose addresses on
    this network. Prowlarr's own download links and plain magnets are all we need.
    """
    for field, url in (("downloadUrl", release.download_url), ("magnetUrl", release.magnet_url)):
        if not url:
            continue
        try:
            ours = _origin(url) == _origin(client.base_url)
        except ValueError:
            continue
        if ours or (field == "magnetUrl" and url.startswith("magnet:?")):
            return {field: url}
    return None


def search_prowlarr(client: ArrClient, wanted: Wanted) -> list[Release]:
    found: dict[tuple[str, str], Release] = {}
    for query in _queries(wanted):
        rows = client.get_list("api/v1/search", **query)
        for release in parse_list(ProwlarrRelease, rows, "release"):
            link = _link(client, release)
            if link:
                found[(release.indexer, release.guid)] = Release(
                    title=release.title,
                    indexer=release.indexer,
                    protocol=release.protocol,
                    published_at=release.publish_date,
                    size=release.size,
                    seeders=release.seeders,
                    link=link,
                )
    return list(found.values())


def unavailable_indexers(client: ArrClient, now: datetime) -> list[str]:
    """Indexers Prowlarr has paused after failures. It leaves them out without saying so."""
    statuses = parse_list(IndexerStatus, client.get_list("api/v1/indexerstatus"), "indexer status")
    paused = {s.indexer_id for s in statuses if s.disabled_till and s.disabled_till > now}
    if not paused:
        return []
    indexers = parse_list(Indexer, client.get_list("api/v1/indexer"), "indexer")
    return sorted(i.name for i in indexers if i.enable and i.id in paused)
