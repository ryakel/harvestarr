"""Releases, and asking Sonarr or Radarr what they contain."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from .arr import ArrModel, parse_list
from .client import ArrClient


@dataclass(frozen=True)
class Wanted:
    """What to look for."""

    kind: Literal["movie", "episode"]
    title: str  # of the movie or the series
    year: int | None = None
    season: int | None = None
    episode: int | None = None
    tmdb_id: int | None = None
    tvdb_id: int | None = None  # of the series


@dataclass(frozen=True)
class Release:
    title: str
    indexer: str
    protocol: Literal["usenet", "torrent"]
    published_at: datetime
    size: int
    seeders: int | None
    # {"downloadUrl": ...} or {"magnetUrl": ...}. It can hold an API key, so it must never be
    # logged, stored or sent to the browser. Left out of repr for that reason.
    link: dict[str, str] = field(repr=False)


class _Named(ArrModel):
    name: str


class _Quality(ArrModel):
    quality: _Named


class _Parsed(ArrModel):
    quality: _Quality | None = None


class _Item(ArrModel):
    id: int


class ParseResult(ArrModel):
    episodes: list[_Item] = []
    movie: _Item | None = None
    parsed_episode_info: _Parsed | None = None
    parsed_movie_info: _Parsed | None = None

    @property
    def quality(self) -> str | None:
        parsed = self.parsed_episode_info or self.parsed_movie_info
        return parsed.quality.quality.name if parsed and parsed.quality else None


Match = Literal["exact", "more", "different"]


def identify(
    client: ArrClient, kind: str, title: str, upstream_id: int
) -> tuple[Match, str | None]:
    """Let the application say what a release is, since it decides that again on receipt.

    "more" is a season pack or a double episode: getting it would also touch episodes the
    user did not choose.
    """
    [result] = parse_list(ParseResult, [client.get("api/v3/parse", title=title)], "parse")
    if kind == "radarr":
        ids = {result.movie.id} if result.movie else set()
    else:
        ids = {episode.id for episode in result.episodes}
    if upstream_id not in ids:
        return "different", result.quality
    return ("exact" if len(ids) == 1 else "more"), result.quality
