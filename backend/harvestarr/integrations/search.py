"""The only code that can ask an application to do something: search for one item."""

import json

import httpx

from ..core.redaction import redact
from .arr import QueueView, check_identity, parse_list, read_queue
from .client import ArrClient, ReadOnlyTransport, UpstreamError
from .radarr import Movie
from .sonarr import Episode

COMMANDS = {"radarr": ("MoviesSearch", "movieIds"), "sonarr": ("EpisodeSearch", "episodeIds")}


class UnknownOutcomeError(UpstreamError):
    """The request was sent, but we cannot tell whether it was accepted."""


def _is_search(request: httpx.Request) -> bool:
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


class SearchOnlyTransport(ReadOnlyTransport):
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if _is_search(request):
            return self._inner.handle_request(request)
        return super().handle_request(request)


class SearchClient(ArrClient):
    """Reads like any other client, and can start a search for one item."""

    guard = SearchOnlyTransport

    def start_search(self, kind: str, upstream_id: int) -> None:
        """Send the command once. Never retried, because a lost reply may hide a success."""
        name, field = COMMANDS[kind]
        try:
            response = self._http.post("api/v3/command", json={"name": name, field: [upstream_id]})
        except (httpx.ConnectError, httpx.ConnectTimeout) as error:
            raise UpstreamError(f"Could not connect: {redact(error)}") from error
        except httpx.HTTPError as error:
            raise UnknownOutcomeError(
                f"No reply, so the search may or may not have started: "
                f"{redact(error) or type(error).__name__}"
            ) from error
        if response.status_code >= 500:
            raise UnknownOutcomeError(
                f"HTTP {response.status_code}, so the search may or may not have started"
            )
        if not response.is_success:
            raise UpstreamError(f"The search was rejected with HTTP {response.status_code}")


def open_for_search(client: SearchClient, kind: str) -> QueueView:
    """Confirm the application is the expected one, and read its queue as it is now."""
    check_identity(client, kind)
    return read_queue(client, "movie_id" if kind == "radarr" else "episode_id")


def still_missing(client: SearchClient, kind: str, upstream_id: int, expected: dict) -> str | None:
    """Look at the item as it is now. Return why it must not be searched, or None.

    Application ids can be reassigned when a library is rebuilt, so the item has to be
    recognisably the same one and not just have the same id.
    """
    if kind == "radarr":
        [movie] = parse_list(Movie, [client.get(f"api/v3/movie/{upstream_id}")], "movie")
        same = (
            movie.tmdb_id == expected["tmdb"]
            if expected["tmdb"]
            else (movie.title == expected["title"])
        )
        has_file = movie.owned
    else:
        [episode] = parse_list(Episode, [client.get(f"api/v3/episode/{upstream_id}")], "episode")
        same = (episode.season_number, episode.episode_number) == expected["number"] and (
            episode.tvdb_id == expected["tvdb"]
            if expected["tvdb"]
            else episode.title == expected["title"]
        )
        has_file = episode.has_file
    if not same:
        return "It has changed since the last scan. Scan again first"
    if has_file:
        return "It already has a file"
    return None
