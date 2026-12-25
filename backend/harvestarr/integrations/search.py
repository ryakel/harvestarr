"""The only code that can ask an application to do something with what it tracks.

To add or remove something, see ``manage.py``.

It can start a search for one item, hand over one release the user picked, or have it
import one video for one episode or movie.
"""

import json
import re

import httpx2

from ..core.redaction import redact
from .arr import ArrModel, QueueView, check_identity, parse_list, read_queue
from .client import ArrClient, ReadOnlyTransport, UpstreamError
from .radarr import Movie
from .releases import Release
from .sonarr import Episode, Series

COMMANDS = {"radarr": ("MoviesSearch", "movieIds"), "sonarr": ("EpisodeSearch", "episodeIds")}


class Decision(ArrModel):
    approved: bool
    temporarily_rejected: bool = False
    rejections: list[str] = []


class CommandBody(ArrModel):
    movie_ids: list[int] = []
    episode_ids: list[int] = []


class RunningCommand(ArrModel):
    name: str
    status: str
    message: str | None = None
    body: CommandBody = CommandBody()


class UnknownOutcomeError(UpstreamError):
    """The request was sent, but we cannot tell whether it was accepted."""


def _is_search(request: httpx2.Request) -> bool:
    if request.method != "POST" or not request.url.path.endswith("/api/v3/command"):
        return False
    try:
        body = json.loads(request.content)
    except ValueError:
        return False
    for name, field in COMMANDS.values():
        ids = body.get(field) if isinstance(body, dict) else None
        if body == {"name": name, field: ids} and isinstance(ids, list) and len(ids) == 1:
            return type(ids[0]) is int
    return False


PUSH_FIELDS = {"title", "protocol", "publishDate", "size", "indexer"}


def _is_push(request: httpx2.Request) -> bool:
    if request.method != "POST" or not request.url.path.endswith("/api/v3/release/push"):
        return False
    try:
        body = json.loads(request.content)
    except ValueError:
        return False
    return isinstance(body, dict) and set(body) in (
        PUSH_FIELDS | {"downloadUrl"},
        PUSH_FIELDS | {"magnetUrl"},
    )


IMPORT_FIELDS = {"path", "quality", "languages", "releaseGroup", "indexerFlags"}


def _is_import(request: httpx2.Request) -> bool:
    """One file for one episode or movie. Copied, so whatever happens our file isn't touched."""
    if request.method != "POST" or not request.url.path.endswith("/api/v3/command"):
        return False
    try:
        body = json.loads(request.content)
    except ValueError:
        return False
    files = body.get("files") if isinstance(body, dict) else None
    if body != {"name": "ManualImport", "importMode": "copy", "files": files}:
        return False
    if not isinstance(files, list) or len(files) != 1 or not isinstance(files[0], dict):
        return False
    [file] = files
    if set(file) == IMPORT_FIELDS | {"movieId"}:
        return type(file["movieId"]) is int
    if set(file) != IMPORT_FIELDS | {"seriesId", "episodeIds", "releaseType"}:
        return False
    ids = file["episodeIds"]
    return isinstance(ids, list) and len(ids) == 1 and type(ids[0]) is int


class ActionTransport(ReadOnlyTransport):
    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        if _is_search(request) or _is_push(request) or _is_import(request):
            return self._inner.handle_request(request)
        return super().handle_request(request)


class SearchClient(ArrClient):
    """Reads like any other client, and can perform the three permitted actions."""

    guard = ActionTransport

    def start_search(self, kind: str, upstream_id: int) -> int | None:
        """Return the id to follow it by, if there is one."""
        name, field = COMMANDS[kind]
        response = send_once(
            self._http, "POST", "api/v3/command", json={"name": name, field: [upstream_id]}
        )
        try:
            return int(response.json()["id"])
        except ValueError, KeyError, TypeError:
            return None  # it was accepted, and that is what counts

    def push_release(self, release: Release) -> tuple[bool, str]:
        """Hand over a release. Return whether it was taken, and what was said about it."""
        response = send_once(
            self._http,
            "POST",
            "api/v3/release/push",
            json={
                "title": release.title,
                "protocol": release.protocol,
                "publishDate": release.published_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "size": release.size,
                "indexer": release.indexer,
                **release.link,
            },
        )
        try:
            [decision] = parse_list(Decision, response.json(), "decision")
        except (ValueError, UpstreamError) as error:
            raise UnknownOutcomeError(
                "The reply made no sense, so it may be downloading"
            ) from error
        reasons = "; ".join(decision.rejections)
        if decision.approved:
            return True, "Accepted for download"
        if decision.temporarily_rejected:
            return True, f"Accepted, but waiting: {reasons}"
        return False, f"Declined: {reasons or 'no reason given'}"

    def start_import(self, file: dict) -> int:
        """Have the application copy a file into its library. Return the id of the command."""
        response = send_once(
            self._http,
            "POST",
            "api/v3/command",
            json={"name": "ManualImport", "importMode": "copy", "files": [file]},
        )
        try:
            return int(response.json()["id"])
        except (ValueError, KeyError, TypeError) as error:
            raise UnknownOutcomeError("The reply made no sense, so it may be importing") from error


def send_once(http: httpx2.Client, method: str, path: str, **content) -> httpx2.Response:
    """Never retried, because a lost reply may hide a success."""
    try:
        response = http.request(method, path, **content)
    except (httpx2.ConnectError, httpx2.ConnectTimeout) as error:
        raise UpstreamError(f"Could not connect: {redact(error)}") from error
    except httpx2.HTTPError as error:
        raise UnknownOutcomeError(
            f"No reply, so it may or may not have started: {redact(error) or type(error).__name__}"
        ) from error
    if response.status_code >= 500:
        raise UnknownOutcomeError(f"HTTP {response.status_code}, so it may or may not have started")
    if not response.is_success:
        raise UpstreamError(f"The request was rejected with HTTP {response.status_code}")
    return response


def open_for_search(client: SearchClient, kind: str) -> QueueView:
    """Confirm the application is the expected one, and read its queue as it is now."""
    check_identity(client, kind)
    return read_queue(client, "movie_id" if kind == "radarr" else "episode_id")


def search_result(client: ArrClient, kind: str, command_id: int) -> tuple[bool, int | None]:
    """Whether a search has ended, and how many releases it sent to a download client.

    That number is only in the text the application shows its own users.
    """
    row = client.get(f"api/v3/command/{command_id}")
    [command] = parse_list(RunningCommand, [row], "command")
    if command.name != COMMANDS[kind][0]:
        return True, None
    if command.status in ("queued", "started"):
        return False, None
    said = re.search(r"(\d+) reports? downloaded", command.message or "")
    return True, int(said[1]) if said and command.status == "completed" else None


def search_running(client: SearchClient, kind: str, upstream_id: int) -> bool:
    """Whether the application is itself still searching for this item."""
    name = COMMANDS[kind][0]
    return any(
        command.name == name
        and command.status in ("queued", "started")
        and upstream_id in command.body.movie_ids + command.body.episode_ids
        for command in parse_list(RunningCommand, client.get_list("api/v3/command"), "command")
    )


def still_missing(
    client: SearchClient, kind: str, upstream_id: int, expected: dict, automatic: bool = False
) -> str | None:
    """Look at the item as it is now. Return why it must not be searched, or None.

    Application ids can be reassigned when a library is rebuilt, so the item has to be
    recognisably the same one and not just have the same id. Without a click, it must also still be
    monitored.
    """
    if kind == "radarr":
        [movie] = parse_list(Movie, [client.get(f"api/v3/movie/{upstream_id}")], "movie")
        same = (
            movie.tmdb_id == expected["tmdb"]
            if expected["tmdb"]
            else (movie.title == expected["title"])
        )
        has_file, monitored = movie.owned, movie.monitored
    else:
        [episode] = parse_list(Episode, [client.get(f"api/v3/episode/{upstream_id}")], "episode")
        same = (episode.season_number, episode.episode_number) == expected["number"] and (
            episode.tvdb_id == expected["tvdb"]
            if expected["tvdb"]
            else episode.title == expected["title"]
        )
        has_file, monitored = episode.has_file, episode.monitored
        if automatic and monitored:
            series = client.get(f"api/v3/series/{episode.series_id}")
            monitored = parse_list(Series, [series], "series")[0].monitored
    if not same:
        return "It has changed since the last scan. Scan again first"
    if has_file:
        return "It already has a file"
    if automatic and not monitored:
        return "It is no longer monitored"
    return None
