"""Ask Sonarr or Radarr about a file, before and after it imports it. Only reads."""

import re

from .arr import ArrModel, parse_list
from .client import ArrClient, UpstreamError
from .radarr import Movie
from .sonarr import Episode

SAMPLE = (
    ". It is much shorter than {app} expects. If it is the right video, import it in {app} with "
    "Manual Import"
)


class _Entry(ArrModel):
    name: str


class _Listing(ArrModel):
    directories: list[_Entry] = []


class _Id(ArrModel):
    id: int


class _Rejection(ArrModel):
    reason: str


class _Candidate(ArrModel):
    """A file in a folder, and what the application takes it for."""

    path: str
    size: int
    series: _Id | None = None
    episodes: list[_Id] = []
    movie: _Id | None = None
    quality: dict | None = None
    languages: list[dict] = []
    release_group: str | None = None
    indexer_flags: int = 0
    release_type: str = "unknown"
    rejections: list[_Rejection] = []


class _Command(ArrModel):
    status: str
    message: str | None = None


class _File(ArrModel):
    size: int


def join(folder: str, *names: str) -> str:
    """Extend a path in the style of the computer the application runs on."""
    mark = "\\" if re.match(r"[A-Za-z]:|\\\\", folder) else "/"
    return mark.join((folder.rstrip("/\\"), *names))


def can_see(client: ArrClient, folder: str, name: str) -> bool:
    [listing] = parse_list(
        _Listing, [client.get("api/v3/filesystem", path=join(folder, ""))], "folder"
    )
    return any(entry.name == name for entry in listing.directories)


def review(
    client: ArrClient, kind: str, folder: str, name: str, size: int, upstream_id: int
) -> tuple[dict | None, str | None]:
    """Let the application judge the only file in a folder.

    Return what to send to import it, or why not to. These checks aren't repeated when it
    imports, so nothing may be sent unless it has no objection here.
    """
    app = kind.capitalize()
    rows = client.get_list("api/v3/manualimport", folder=folder, filterExistingFiles=True)
    found = parse_list(_Candidate, rows, "import")
    if len(found) != 1 or found[0].path != join(folder, name):
        return None, f"{app} doesn't see the video"
    [file] = found
    if file.size != size:
        return None, f"{app} sees a file of another size"
    if file.rejections:
        reasons = [row.reason for row in file.rejections]
        advice = SAMPLE.format(app=app) if "Sample" in reasons else ""
        return None, f"{app} declined it: " + "; ".join(reasons) + advice
    if kind == "radarr":
        ours = file.movie is not None and file.movie.id == upstream_id
        target = {"movieId": upstream_id}
    else:
        ours = file.series is not None and [row.id for row in file.episodes] == [upstream_id]
        target = {"episodeIds": [upstream_id], "releaseType": file.release_type}
        if ours:
            target["seriesId"] = file.series.id
    if not ours:
        return None, f"{app} takes it for something else"
    if file.quality is None:
        return None, f"{app} doesn't know its quality"
    return target | {
        "path": file.path,
        "quality": file.quality,
        "languages": file.languages,
        "releaseGroup": file.release_group,
        "indexerFlags": file.indexer_flags,
    }, None


def command_done(client: ArrClient, command_id: int) -> bool:
    """Whether a command has ended. Raises if it failed."""
    [command] = parse_list(_Command, [client.get(f"api/v3/command/{command_id}")], "command")
    if command.status in ("failed", "aborted", "cancelled", "orphaned"):
        raise UpstreamError(
            f"The import ended as {command.status}: {command.message or 'no reason'}"
        )
    return command.status == "completed"


def has_file(client: ArrClient, kind: str, upstream_id: int) -> bool:
    if kind == "radarr":
        [movie] = parse_list(Movie, [client.get(f"api/v3/movie/{upstream_id}")], "movie")
        return movie.owned
    [episode] = parse_list(Episode, [client.get(f"api/v3/episode/{upstream_id}")], "episode")
    return episode.has_file


def has_our_file(client: ArrClient, kind: str, upstream_id: int, size: int) -> bool:
    if kind == "radarr":
        [movie] = parse_list(Movie, [client.get(f"api/v3/movie/{upstream_id}")], "movie")
        path = f"moviefile/{movie.movie_file_id}" if movie.movie_file_id else None
    else:
        [episode] = parse_list(Episode, [client.get(f"api/v3/episode/{upstream_id}")], "episode")
        path = f"episodefile/{episode.episode_file_id}" if episode.has_file else None
    if path is None:
        return False
    return parse_list(_File, [client.get(f"api/v3/{path}")], "file")[0].size == size
