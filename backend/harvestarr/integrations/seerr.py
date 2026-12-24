"""Read requests from Seerr, or from Overseerr and Jellyseerr, which it replaces.

Its API key belongs to the first administrator and could change anything. ``ArrClient`` only
lets GET through.

Overseerr and Jellyseerr refuse parameters they don't know, so use only those that all three have.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from .arr import ArrModel, UtcDate, parse_list
from .client import ArrClient, UpstreamError

PAGE = 100
MAX_REQUESTS = 50_000

RequestStatus = Literal["pending", "approved", "declined", "failed", "completed"]
_STATUS: dict[int, RequestStatus] = {
    1: "pending",
    2: "approved",
    3: "declined",
    4: "failed",
    5: "completed",  # not in Overseerr
}
# Media that needs nothing more: available, blocklisted or deleted.
_SETTLED = {5, 6, 7}


class SeerrClient(ArrClient):
    rejections = frozenset({401, 403})  # it answers a wrong key with 403


class Person(ArrModel):
    id: int
    username: str | None = None
    plex_username: str | None = None
    jellyfin_username: str | None = None
    display_name: str | None = None

    @property
    def shown(self) -> str:
        """A name to show. Seerr falls back to the email address, which we don't pass on."""
        name = self.username or self.plex_username or self.jellyfin_username or self.display_name
        return (name or "").split("@")[0].strip() or f"User {self.id}"


class Season(ArrModel):
    season_number: int


class Media(ArrModel):
    tmdb_id: int
    status: int
    tvdb_id: int | None = None
    status4k: int = 1


class SeerrRequest(ArrModel):
    id: int
    status: int
    type: Literal["movie", "tv"]
    created_at: UtcDate
    updated_at: UtcDate
    media: Media
    requested_by: Person
    seasons: list[Season] = []
    is4k: bool = False


@dataclass(frozen=True)
class RequestDraft:
    id: int
    kind: Literal["movie", "tv"]
    status: RequestStatus
    settled: bool  # whether Seerr itself expects nothing more
    tmdb_id: int
    tvdb_id: int | None
    seasons: list[int]
    is_4k: bool
    requested_by: str
    requested_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class Title:
    title: str
    year: int | None
    tvdb_id: int | None


def check_seerr(client: SeerrClient) -> str:
    """Confirm that this is Seerr and that the key works; return its version."""
    status = client.get("api/v1/status")
    if not isinstance(status, dict) or not {"version", "commitTag"} <= status.keys():
        raise UpstreamError("This does not look like Seerr, Overseerr or Jellyseerr")
    client.get("api/v1/request", take=1)  # the status needs no key
    return str(status["version"])


def _draft(request: SeerrRequest) -> RequestDraft:
    status = _STATUS.get(request.status)
    if status is None:
        raise UpstreamError(f"Seerr gave request {request.id} an unknown status")
    media = request.media.status4k if request.is4k else request.media.status
    return RequestDraft(
        id=request.id,
        kind=request.type,
        status=status,
        settled=status in ("declined", "completed") or media in _SETTLED,
        tmdb_id=request.media.tmdb_id,
        tvdb_id=request.media.tvdb_id,
        seasons=sorted({season.season_number for season in request.seasons}),
        is_4k=request.is4k,
        requested_by=request.requested_by.shown,
        requested_at=request.created_at,
        updated_at=request.updated_at,
    )


def read_requests(client: SeerrClient) -> list[RequestDraft]:
    """Every request, or an error. Never part of them."""
    rows: dict[int, dict] = {}
    expected = None
    while len(rows) < MAX_REQUESTS:
        body = client.get("api/v1/request", take=PAGE, skip=len(rows), sort="added")
        before = len(rows)
        try:
            total = body["pageInfo"]["results"]
            rows.update((row["id"], row) for row in body["results"])
        except (KeyError, TypeError) as error:
            raise UpstreamError("Seerr returned a malformed list of requests") from error
        if expected not in (None, total):
            # The pages have shifted, so one may have been missed.
            raise UpstreamError("The requests changed while they were read")
        expected = total
        if len(rows) >= total:
            return [_draft(row) for row in parse_list(SeerrRequest, list(rows.values()), "request")]
        if len(rows) == before:
            break
    raise UpstreamError(f"The requests were incomplete: read {len(rows)} of {total}")


def read_title(client: SeerrClient, kind: str, tmdb_id: int) -> Title:
    """Requests come without titles. Seerr gets this from TMDB, and remembers it for a while."""
    body = client.get(f"api/v1/{kind}/{tmdb_id}")
    title = isinstance(body, dict) and body.get("title" if kind == "movie" else "name")
    if not title or not isinstance(title, str):
        raise UpstreamError(f"Seerr has no title for {kind} {tmdb_id}")
    date = str(body.get("releaseDate" if kind == "movie" else "firstAirDate") or "")
    ids = body.get("externalIds")
    tvdb_id = ids.get("tvdbId") if isinstance(ids, dict) else None
    return Title(
        title=title,
        year=int(date[:4]) if date[:4].isdigit() else None,
        tvdb_id=tvdb_id if isinstance(tvdb_id, int) else None,
    )
