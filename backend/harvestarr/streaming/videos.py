"""Find the videos that could be a missing episode or movie."""

import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from ..database.models import Finding
from .config import Access, StreamConfig
from .matching import (
    Rules,
    matches,
    names_a_part,
    search_url,
    straight_quotes,
    title_pattern,
)
from .site import StreamError, Video

FRESH_SECONDS = 900
KEEP_LISTS = 50
FIRST_RESULTS = 20


@dataclass(frozen=True)
class Movie:
    title: str
    year: int | None = None
    runtime: int | None = None  # in minutes


def sought(finding: Finding) -> str | Movie:
    """What to look for: the title of an episode, or a movie."""
    if finding.kind == "movie":
        return Movie(finding.title, finding.year, finding.runtime)
    return finding.title


class Lister(Protocol):
    def videos(self, url: str, access: Access, limit: int | None = None) -> list[Video]: ...


@dataclass
class Matched:
    videos: list[Video] = field(default_factory=list)
    checked: int = 0
    problem: str | None = None


def rules_for(stream: StreamConfig, episode_title: str) -> Rules:
    return Rules(
        site=(re.compile(stream.site_match), stream.site_replace) if stream.site_match else None,
        require=re.compile(stream.require, re.IGNORECASE) if stream.require else None,
        # An episode that names a part accepts a part.
        allow_parts=not stream.strict_parts or names_a_part(episode_title),
    )


def plausible(seconds: float | None, minutes: int | None) -> bool:
    """Whether a video can be a movie of that length. Trailers, clips and compilations can't."""
    return not seconds or not minutes or 0.75 <= seconds / 60 / minutes <= 1.5


def _pick_movie(stream: StreamConfig, movie: Movie, videos: list[Video]) -> list[Video]:
    """Stricter than for episodes, because the stream isn't about this one title.

    The title must be there as whole words, a year must not be another one, and the length must
    be possible. The user still picks.
    """

    def plain(text: str) -> str:
        return straight_quotes(text).replace("&", "and")

    title = movie.title
    if stream.sonarr_match:
        title = re.sub(stream.sonarr_match, stream.sonarr_replace, title)
    if not title.strip():
        return []
    pattern = re.compile(rf"(?<!\w)(?:{title_pattern(plain(title))})(?!\w)", re.IGNORECASE)
    rules = rules_for(stream, title)

    def fits(video: Video) -> bool:
        # An empty pattern leaves the rules about the title as the site has it.
        if not matches(video.title, "", rules) or not plausible(video.duration, movie.runtime):
            return False
        text = rules.site[0].sub(rules.site[1], video.title) if rules.site else video.title
        if not pattern.search(plain(text)):
            return False
        # Not the year in a title such as "Blade Runner 2049".
        rest = pattern.sub(" ", plain(video.title), count=1)
        years = [int(year) for year in re.findall(r"\b(?:19|20)\d\d\b", rest)]
        return not (movie.year and years) or any(abs(year - movie.year) <= 1 for year in years)

    return [video for video in videos if fits(video)]


def pick(stream: StreamConfig, wanted: str | Movie, videos: list[Video]) -> list[Video]:
    if isinstance(wanted, Movie):
        return _pick_movie(stream, wanted, videos)
    episode_title = wanted
    if stream.sonarr_match:
        episode_title = re.sub(stream.sonarr_match, stream.sonarr_replace, episode_title)
    if not episode_title.strip():
        return []  # an empty pattern would match everything
    pattern, rules = title_pattern(episode_title), rules_for(stream, episode_title)
    return [video for video in videos if matches(video.title, pattern, rules)]


class Videos:
    """Remembers each list for a while, so browsing episodes doesn't hammer the site."""

    def __init__(self, site: Lister, clock: Callable[[], float] = time.monotonic):
        self._site = site
        self._clock = clock
        self._lock = threading.Lock()  # one list at a time
        self._lists: dict[tuple[str, Access], tuple[float, list[Video]]] = {}

    def all(self, stream: StreamConfig, fresh: bool = False) -> tuple[list[Video], str | None]:
        """Every video in the order to try them, and what went wrong if the list is an older one."""
        videos, problem = self._list(stream, fresh)
        return (videos[::-1] if stream.oldest_first else videos), problem

    def _list(self, stream: StreamConfig, fresh: bool) -> tuple[list[Video], str | None]:
        key = (stream.url, stream.access)
        with self._lock:
            known = self._lists.get(key)
            if known and not fresh and self._clock() - known[0] < FRESH_SECONDS:
                return known[1], None
            try:
                videos = self._site.videos(stream.url, stream.access)
            except StreamError as error:
                if known is None:
                    raise
                return known[1], f"Using an earlier list, because the last read failed: {error}"
            self._lists.pop(key, None)
            self._lists[key] = (self._clock(), videos)
            while len(self._lists) > KEEP_LISTS:
                del self._lists[next(iter(self._lists))]
            return videos, None

    def find(self, stream: StreamConfig, wanted: str | Movie) -> Matched:
        checked = 0
        title = wanted.title if isinstance(wanted, Movie) else wanted
        if stream.channel_search and (url := search_url(stream.url, title)):
            # Usually one of the first results. If not, read them all before the whole channel.
            for limit in (FIRST_RESULTS, None):
                with self._lock:
                    videos = self._site.videos(url, stream.access, limit)
                checked = max(checked, len(videos))
                if found := pick(stream, wanted, videos):
                    return Matched(found, checked)
        videos, problem = self.all(stream)
        return Matched(pick(stream, wanted, videos), max(checked, len(videos)), problem)
