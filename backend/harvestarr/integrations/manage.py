"""The only code that can add something to Sonarr or Radarr, or remove it.

What it can't do is delete a file, change something that is there, or handle two at a time.
"""

import json
import re
from dataclasses import dataclass
from typing import Literal

import httpx2

from .arr import ArrModel, check_identity, parse_list, read_queue
from .client import ArrClient, NotFoundError, ReadOnlyTransport, UpstreamError
from .radarr import Movie
from .search import send_once
from .sonarr import Series

Monitor = Literal["all", "future", "none"]
_COMMON = {"title", "qualityProfileId", "rootFolderPath", "monitored", "addOptions"}


@dataclass(frozen=True)
class Kind:
    """How Radarr and Sonarr differ."""

    path: str
    id_name: str  # of the id that both sides know it by
    prefix: str  # to look that id up
    fields: frozenset[str]  # of a request to add one
    options: frozenset[str]
    block: str  # the parameter that keeps lists from adding it again
    queue_field: str


KINDS = {
    "radarr": Kind(
        "movie",
        "tmdbId",
        "tmdb",
        frozenset(_COMMON | {"tmdbId", "minimumAvailability"}),
        frozenset({"monitor", "searchForMovie"}),
        "addImportExclusion",
        "movie_id",
    ),
    "sonarr": Kind(
        "series",
        "tvdbId",
        "tvdb",
        frozenset(_COMMON | {"tvdbId", "seasonFolder"}),
        frozenset({"monitor", "searchForMissingEpisodes"}),
        "addImportListExclusion",
        "series_id",
    ),
}


def _is_add(request: httpx2.Request) -> bool:
    if request.method != "POST" or request.url.query:
        return False
    try:
        body = json.loads(request.content)
    except ValueError:
        return False
    return any(
        request.url.path.endswith(f"/api/v3/{kind.path}")
        and isinstance(body, dict)
        and set(body) == kind.fields
        and type(body[kind.id_name]) is int
        and isinstance(body["addOptions"], dict)
        and set(body["addOptions"]) == kind.options
        for kind in KINDS.values()
    )


def _is_remove(request: httpx2.Request) -> bool:
    """One movie or series, and explicitly without its files."""
    if request.method != "DELETE" or request.content:
        return False
    params = request.url.params.multi_items()
    return any(
        re.search(rf"/api/v3/{kind.path}/[1-9][0-9]*$", request.url.path)
        and sorted(params)
        in (
            sorted([("deleteFiles", "false"), (kind.block, "true")]),
            sorted([("deleteFiles", "false"), (kind.block, "false")]),
        )
        for kind in KINDS.values()
    )


class ManageTransport(ReadOnlyTransport):
    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        if _is_add(request) or _is_remove(request):
            return self._inner.handle_request(request)
        return super().handle_request(request)


class Found(ArrModel):
    """What Radarr or Sonarr knows about something that may not be in its library."""

    title: str
    year: int = 0
    overview: str | None = None
    status: str | None = None
    tmdb_id: int = 0
    tvdb_id: int = 0
    id: int = 0  # only if it is in the library


class Profile(ArrModel):
    id: int
    name: str


class RootFolder(ArrModel):
    path: str
    accessible: bool = True


class ManageClient(ArrClient):
    guard = ManageTransport

    def add(
        self,
        kind: str,
        found: Found,
        *,
        profile_id: int,
        folder: str,
        monitor: Monitor,
        search: bool,
    ) -> None:
        body = {
            "title": found.title,
            "qualityProfileId": profile_id,
            "rootFolderPath": folder,
            "monitored": monitor != "none",
        }
        if kind == "radarr":
            body |= {
                "tmdbId": found.tmdb_id,
                "minimumAvailability": "released",
                "addOptions": {
                    "monitor": "none" if monitor == "none" else "movieOnly",
                    "searchForMovie": search,
                },
            }
        else:
            body |= {
                "tvdbId": found.tvdb_id,
                "seasonFolder": True,
                "addOptions": {"monitor": monitor, "searchForMissingEpisodes": search},
            }
        send_once(self._http, "POST", f"api/v3/{KINDS[kind].path}", json=body)

    def remove(self, kind: str, upstream_id: int, block: bool) -> None:
        """Remove it from the library. The files stay where they are."""
        params = {"deleteFiles": "false", KINDS[kind].block: "true" if block else "false"}
        path = f"api/v3/{KINDS[kind].path}/{upstream_id}"
        send_once(self._http, "DELETE", path, params=params)


def look_up(client: ArrClient, kind: str, term: str) -> list[Found]:
    """Search the catalogue that the application uses. What it can't identify is left out."""
    try:
        rows = client.get_list(f"api/v3/{KINDS[kind].path}/lookup", term=term)
    except UpstreamError as error:
        if "HTTP 503" in str(error):  # its online catalogue, not the application itself
            name = kind.capitalize()
            raise UpstreamError(
                f"{name} couldn't reach its online catalogue. Try again in a minute"
            ) from error
        raise
    found = parse_list(Found, rows, "search result")
    return [item for item in found if external_id(kind, item) > 0]


def external_id(kind: str, found: Found) -> int:
    return found.tmdb_id if kind == "radarr" else found.tvdb_id


def look_up_one(client: ArrClient, kind: str, wanted: int) -> Found:
    for found in look_up(client, kind, f"{KINDS[kind].prefix}:{wanted}"):
        if external_id(kind, found) == wanted:
            return found
    raise NotFoundError(f"{kind.capitalize()} can't find it any more")


def read_choices(client: ArrClient) -> tuple[list[Profile], list[str]]:
    """Quality profiles, and the folders that new things can go in."""
    profiles = parse_list(Profile, client.get_list("api/v3/qualityprofile"), "quality profile")
    folders = parse_list(RootFolder, client.get_list("api/v3/rootfolder"), "root folder")
    return profiles, [folder.path for folder in folders if folder.accessible]


def removal_problem(client: ArrClient, kind: str, upstream_id: int, key: str) -> str | None:
    """Look at it as it is now. Return why it must not be removed, or None.

    Ids can be reassigned when a library is rebuilt, so it has to be recognisably the same thing.
    """
    check_identity(client, kind)
    queue = read_queue(client, KINDS[kind].queue_field)
    row = client.get(f"api/v3/{KINDS[kind].path}/{upstream_id}")
    [item] = parse_list(Movie if kind == "radarr" else Series, [row], KINDS[kind].path)
    if item.key != key:
        return "It has changed since the last scan. Scan again first"
    acquisition, evidence = queue.lookup(upstream_id)
    if acquisition == "none":
        return None
    if acquisition == "unknown":
        return f"{evidence.value}, so it may be downloading"
    return f"{evidence.value}. Finish or remove that download first"
