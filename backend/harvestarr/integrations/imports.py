"""Ask Sonarr about a file, before and after it imports it. Only reads."""

import re

from .arr import ArrModel, parse_list
from .client import ArrClient, UpstreamError
from .sonarr import Episode

SAMPLE = (
    ". It is much shorter than Sonarr expects of this episode. If it is the right video, import it "
    "in Sonarr with Manual Import"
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
    """A file in a folder, and what Sonarr takes it for."""

    path: str
    size: int
    series: _Id | None = None
    episodes: list[_Id] = []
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
    """Extend a path in the style of the computer Sonarr runs on."""
    mark = "\\" if re.match(r"[A-Za-z]:|\\\\", folder) else "/"
    return mark.join((folder.rstrip("/\\"), *names))


def can_see(client: ArrClient, folder: str, name: str) -> bool:
    [listing] = parse_list(
        _Listing, [client.get("api/v3/filesystem", path=join(folder, ""))], "folder"
    )
    return any(entry.name == name for entry in listing.directories)


def review(
    client: ArrClient, folder: str, name: str, size: int, episode_id: int
) -> tuple[dict | None, str | None]:
    """Let Sonarr judge the only file in a folder.

    Return what to send to import it, or why not to. Sonarr doesn't repeat these checks when it
    imports, so nothing may be sent unless it has no objection here.
    """
    rows = client.get_list("api/v3/manualimport", folder=folder, filterExistingFiles=True)
    found = parse_list(_Candidate, rows, "import")
    if len(found) != 1 or found[0].path != join(folder, name):
        return None, "Sonarr doesn't see the video"
    [file] = found
    if file.size != size:
        return None, "Sonarr sees a file of another size"
    if file.rejections:
        reasons = [row.reason for row in file.rejections]
        advice = SAMPLE if "Sample" in reasons else ""
        return None, "Sonarr declined it: " + "; ".join(reasons) + advice
    if file.series is None or [row.id for row in file.episodes] != [episode_id]:
        return None, "Sonarr takes it for something else"
    if file.quality is None:
        return None, "Sonarr doesn't know its quality"
    return {
        "path": file.path,
        "seriesId": file.series.id,
        "episodeIds": [episode_id],
        "quality": file.quality,
        "languages": file.languages,
        "releaseGroup": file.release_group,
        "indexerFlags": file.indexer_flags,
        "releaseType": file.release_type,
    }, None


def command_done(client: ArrClient, command_id: int) -> bool:
    """Whether a command has ended. Raises if it failed."""
    [command] = parse_list(_Command, [client.get(f"api/v3/command/{command_id}")], "command")
    if command.status in ("failed", "aborted", "cancelled", "orphaned"):
        raise UpstreamError(
            f"The import ended as {command.status}: {command.message or 'no reason'}"
        )
    return command.status == "completed"


def has_our_file(client: ArrClient, episode_id: int, size: int) -> bool:
    [episode] = parse_list(Episode, [client.get(f"api/v3/episode/{episode_id}")], "episode")
    if not episode.has_file:
        return False
    row = client.get(f"api/v3/episodefile/{episode.episode_file_id}")
    return parse_list(_File, [row], "episode file")[0].size == size
