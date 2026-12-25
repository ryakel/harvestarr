"""The only code that can change what Sonarr or Radarr tracks: add something, remove it, turn an
import list on or off, or unblock what lists may not add.

What it can't do is delete a file, change anything else, or handle two at a time.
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
    list_switch: str  # the field that says whether an import list is on
    exclusions: str  # where the things are that lists may not add


KINDS = {
    "radarr": Kind(
        "movie",
        "tmdbId",
        "tmdb",
        frozenset(_COMMON | {"tmdbId", "minimumAvailability"}),
        frozenset({"monitor", "searchForMovie"}),
        "addImportExclusion",
        "movie_id",
        "enabled",
        "exclusions",
    ),
    "sonarr": Kind(
        "series",
        "tvdbId",
        "tvdb",
        frozenset(_COMMON | {"tvdbId", "seasonFolder"}),
        frozenset({"monitor", "searchForMissingEpisodes"}),
        "addImportListExclusion",
        "series_id",
        "enableAutomaticAdd",
        "importlistexclusion",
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


def _is_switch(request: httpx2.Request) -> bool:
    """One import list on or off, and nothing else about it."""
    if request.method != "PUT" or request.url.query:
        return False
    if not request.url.path.endswith("/api/v3/importlist/bulk"):
        return False
    try:
        body = json.loads(request.content)
    except ValueError:
        return False
    return any(
        isinstance(body, dict)
        and set(body) == {"ids", kind.list_switch}
        and type(body[kind.list_switch]) is bool
        and isinstance(body["ids"], list)
        and len(body["ids"]) == 1
        and type(body["ids"][0]) is int
        for kind in KINDS.values()
    )


def _is_unblock(request: httpx2.Request) -> bool:
    if request.method != "DELETE" or request.content or request.url.query:
        return False
    return any(
        re.search(rf"/api/v3/{kind.exclusions}/[1-9][0-9]*$", request.url.path)
        for kind in KINDS.values()
    )


class ManageTransport(ReadOnlyTransport):
    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        if any(check(request) for check in (_is_add, _is_remove, _is_switch, _is_unblock)):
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


class ImportList(ArrModel):
    """Without its `fields`: they can hold keys, and Sonarr doesn't hide them."""

    id: int
    name: str
    implementation_name: str = ""
    root_folder_path: str | None = None
    enabled: bool | None = None  # only Radarr has this,
    enable_auto: bool | None = None  # and this: whether it adds, or only suggests
    enable_automatic_add: bool | None = None  # only Sonarr has this

    @property
    def on(self) -> bool:
        state = self.enable_automatic_add if self.enabled is None else self.enabled
        if state is None:
            raise UpstreamError(f"It is not clear whether the list {self.name} is on")
        return state

    @property
    def only_suggests(self) -> bool:
        return self.enable_auto is False


class Blocked(ArrModel):
    """Something that lists may not add."""

    id: int
    tmdb_id: int = 0
    tvdb_id: int = 0
    movie_title: str | None = None
    movie_year: int = 0
    title: str | None = None

    @property
    def name(self) -> str:
        title = self.movie_title or self.title or f"ID {self.external_id}"
        return f"{title} ({self.movie_year})" if self.movie_year else title

    @property
    def external_id(self) -> int:
        return self.tmdb_id or self.tvdb_id


class ListOptions(ArrModel):
    # What happens to things that are on no list any more.
    list_sync_level: str = "disabled"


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

    def switch_list(self, kind: str, list_id: int, on: bool) -> None:
        body = {"ids": [list_id], KINDS[kind].list_switch: on}
        send_once(self._http, "PUT", "api/v3/importlist/bulk", json=body)

    def unblock(self, kind: str, exclusion_id: int) -> None:
        send_once(self._http, "DELETE", f"api/v3/{KINDS[kind].exclusions}/{exclusion_id}")


def read_lists(client: ArrClient) -> list[ImportList]:
    return parse_list(ImportList, client.get_list("api/v3/importlist"), "import list")


def read_blocked(client: ArrClient, kind: str) -> list[Blocked]:
    return parse_list(Blocked, client.get_list(f"api/v3/{KINDS[kind].exclusions}"), "exclusion")


def read_sync_level(client: ArrClient) -> str:
    [options] = parse_list(ListOptions, [client.get("api/v3/config/importlist")], "list options")
    return options.list_sync_level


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
