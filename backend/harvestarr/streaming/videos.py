"""Find the videos that could be a missing episode."""

import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from ..database.models import Stream
from .matching import Rules, matches, names_a_part, search_url, title_pattern
from .site import StreamError, Video

FRESH_SECONDS = 900
KEEP_LISTS = 50
FIRST_RESULTS = 20


class Lister(Protocol):
    def videos(
        self, url: str, cookies_file: str | None, limit: int | None = None
    ) -> list[Video]: ...


@dataclass
class Matched:
    videos: list[Video] = field(default_factory=list)
    checked: int = 0
    problem: str | None = None


def rules_for(stream: Stream, episode_title: str) -> Rules:
    return Rules(
        site=(re.compile(stream.site_match), stream.site_replace) if stream.site_match else None,
        require=re.compile(stream.require, re.IGNORECASE) if stream.require else None,
        # An episode that names a part accepts a part.
        allow_parts=not stream.strict_parts or names_a_part(episode_title),
    )


def pick(stream: Stream, episode_title: str, videos: list[Video]) -> list[Video]:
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
        self._lists: dict[tuple[str, str | None], tuple[float, list[Video]]] = {}

    def all(self, stream: Stream, fresh: bool = False) -> tuple[list[Video], str | None]:
        """Every video, and what went wrong if they come from an older list."""
        key = (stream.url, stream.cookies_file)
        with self._lock:
            known = self._lists.get(key)
            if known and not fresh and self._clock() - known[0] < FRESH_SECONDS:
                return known[1], None
            try:
                videos = self._site.videos(stream.url, stream.cookies_file)
            except StreamError as error:
                if known is None:
                    raise
                return known[1], f"Using an earlier list, because the last read failed: {error}"
            self._lists.pop(key, None)
            self._lists[key] = (self._clock(), videos)
            while len(self._lists) > KEEP_LISTS:
                del self._lists[next(iter(self._lists))]
            return videos, None

    def find(self, stream: Stream, episode_title: str) -> Matched:
        checked = 0
        if stream.channel_search and (url := search_url(stream.url, episode_title)):
            # Usually one of the first results. If not, read them all before the whole channel.
            for limit in (FIRST_RESULTS, None):
                with self._lock:
                    videos = self._site.videos(url, stream.cookies_file, limit)
                checked = max(checked, len(videos))
                if found := pick(stream, episode_title, videos):
                    return Matched(found, checked)
        videos, problem = self.all(stream)
        return Matched(pick(stream, episode_title, videos), max(checked, len(videos)), problem)
