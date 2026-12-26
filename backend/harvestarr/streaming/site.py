"""The only code that talks to streaming sites. It does so through yt-dlp."""

import io
import logging
import re
import threading
import time
import urllib.parse
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

import yt_dlp
from yt_dlp.utils import DownloadCancelled

from ..core.redaction import redact
from .config import Access
from .matching import is_short, is_single_video, page_url, videos_url

logger = logging.getLogger(__name__)
_RATE_LIMIT = ("http error 429", "429 too many requests", "rate-limited", "rate limit")
_SUBTITLES_FAILED = "Unable to download video subtitles for"
_FORBIDDEN = ("http error 403", "403 forbidden")
_FORBIDDEN_LIMIT, _FORBIDDEN_PAUSE = 3, 900


class StreamError(Exception):
    """A site gave no complete answer. The message is safe to show."""


class StoppedError(DownloadCancelled):
    """Raised by a progress callback to stop a download. yt-dlp lets this type through."""


@dataclass(frozen=True)
class Video:
    url: str
    title: str
    duration: float | None = None


@dataclass(frozen=True)
class SiteOptions:
    """How to treat every site. The same fields as the StreamOptions row."""

    default_format: str = "bestvideo[width<=1920]+bestaudio/best[width<=1920]"
    container: str = "mkv"
    sleep_requests: int = 0
    rate_limit_sleep: int = 900
    exponential_backoff: bool = True
    backoff_multiplier: float = 2.0
    backoff_max: int = 3600


@dataclass(frozen=True)
class DownloadOptions:
    format: str | None = None
    subtitles: tuple[str, ...] = ()
    auto_subtitles: bool = False
    access: Access = Access()


def picture_lines(width: int, height: int) -> int:
    """A wide film is 1080p even when it is only 800 lines high."""
    return max(height, round(width * 9 / 16))


_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def check_url(url: str, domains: list[str]) -> str:
    """Return the URL if it is an https page on an allowed site, or raise ValueError."""
    url = url.strip()
    # urlsplit drops tabs and newlines before parsing, and keeps a backslash in the host, where
    # other parsers end the host. Either way the site checked would not be the site opened.
    if any(char.isspace() or not char.isprintable() for char in url):
        raise ValueError("The address must not contain spaces or control characters")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("Enter a full https:// address")
    if (
        not parts.netloc.isascii()
        or "[" in parts.netloc
        or len(parts.hostname) > 253
        or not all(_HOST_LABEL.fullmatch(label) for label in parts.hostname.split("."))
    ):
        raise ValueError("The address's site must be a plain domain name")
    if parts.username or parts.password or parts.port not in (None, 443):
        raise ValueError("The address must not contain a login or a port")
    if not any(parts.hostname == d or parts.hostname.endswith(f".{d}") for d in domains):
        raise ValueError(
            f"{parts.hostname} is not an allowed site. Allowed: {', '.join(domains)}. "
            "Settings > General changes this"
        )
    return url


def check_format(text: str) -> str:
    try:
        yt_dlp.YoutubeDL({"quiet": True}).build_format_selector(text)
    except SyntaxError as error:
        raise ValueError("This is not a yt-dlp format") from error
    return text


def _clean(message: object, access: Access) -> str:
    text = redact(message)
    for secret in (access.password, access.username):
        if secret:
            text = text.replace(secret, "***")
    return text


class _Log:
    """yt-dlp's output. Its details can hold signed addresses, so only problems are kept."""

    def __init__(self, access: Access):
        self._access = access

    def debug(self, message: str) -> None: ...

    info = debug

    def warning(self, message: str) -> None:
        logger.info("yt-dlp: %s", _clean(message, self._access))

    error = warning


class YtDlp:
    def __init__(
        self,
        domains: list[str],
        cookies_dir: Path,
        cache_dir: Path,
        clock: Callable[[], float] = time.monotonic,
        site_options: Callable[[], SiteOptions] = SiteOptions,
    ):
        self.domains = domains
        self._cookies_dir = cookies_dir
        self._cache_dir = cache_dir
        self._clock = clock
        self._lock = threading.Lock()
        self._paused_until = 0.0
        self._site_options = site_options
        self._limited = 0  # times in a row that a site said to slow down
        self._forbidden = 0  # refusals in a row

    def paused_for(self) -> float:
        """Seconds until the sites may be asked anything again."""
        with self._lock:
            return max(0.0, self._paused_until - self._clock())

    def videos(self, url: str, access: Access, limit: int | None = None) -> list[Video]:
        """List what a page offers, without opening each video.

        Raises unless the list was read to its end. A half-read playlist looks just like one
        that lacks an episode.
        """
        self._check(url)
        options = self._options(access) | {
            "extract_flat": "in_playlist",  # else yt-dlp walks every playlist of a channel
            "lazy_playlist": True,
            "extractor_args": {"youtube": {"raise_incomplete_data": ["true"]}},
        }
        return self._ask(lambda: self._read(options, videos_url(url), limit), access)

    def download(
        self,
        url: str,
        folder: Path,
        options: DownloadOptions,
        progress: Callable[[float], None],
    ) -> float | None:
        """Save one video in an empty folder. Return how long the site says it is."""
        self._check(url)
        site = self._site_options()
        refusals = []

        def accept(info: dict, *, incomplete: bool = False) -> str | None:
            reason = None
            if info.get("live_status") in ("is_live", "is_upcoming", "post_live"):
                reason = "It is a live stream"
            elif not incomplete:
                try:
                    check_url(info.get("webpage_url") or "", self.domains)
                except ValueError as error:
                    reason = str(error)
            if reason:
                refusals.append(reason)
            return reason

        def on_progress(status: dict) -> None:
            total = status.get("total_bytes") or status.get("total_bytes_estimate")
            progress((status.get("downloaded_bytes") or 0) / total if total else 0)

        settings = self._options(options.access) | {
            "format": options.format or site.default_format,
            "merge_output_format": site.container,
            "outtmpl": str(folder / "download").replace("%", "%%") + ".%(ext)s",
            "noplaylist": True,
            "playlistend": 1,
            "match_filter": accept,
            "progress_hooks": [on_progress],
            "postprocessor_hooks": [lambda _status: progress(1)],
            "throttledratelimit": 102400,
            "allow_multiple_audio_streams": True,
        }
        subtitles = {
            "writesubtitles": True,
            "writeautomaticsub": options.auto_subtitles,
            "subtitleslangs": list(options.subtitles),
            "postprocessors": [
                {"key": "FFmpegSubtitlesConvertor", "format": "srt"},
                {"key": "FFmpegEmbedSubtitle"},
            ],
        }

        def run(extra: dict) -> dict | None:
            with self._open(settings | extra) as ydl:
                return ydl.extract_info(url, download=True)

        def attempt() -> dict | None:
            if not options.subtitles:
                return run({})
            try:
                return run(subtitles)
            except yt_dlp.utils.DownloadError as error:
                if _SUBTITLES_FAILED not in str(error):
                    raise
                logger.info("Subtitles failed; downloading without them")
                return run({})

        info = self._ask(attempt, options.access)
        with self._lock:
            self._limited = 0
        if refusals:
            raise StreamError(refusals[0])
        if info is None or info.get("entries") is not None:
            raise StreamError("This is not a single video")
        return info.get("duration")

    def lines(self, url: str, options: DownloadOptions) -> int:
        """Return the height of the picture a download would get, without downloading it."""
        self._check(url)
        settings = self._options(options.access) | {
            "format": options.format or self._site_options().default_format,
            "noplaylist": True,
            "playlistend": 1,
        }

        def look() -> dict | None:
            with self._open(settings) as ydl:
                return ydl.extract_info(url, download=False)

        info = self._ask(look, options.access)
        if info is None or info.get("entries") is not None:
            raise StreamError("This is not a single video")
        if info.get("live_status") in ("is_live", "is_upcoming", "post_live"):
            raise StreamError("It is a live stream")
        chosen = info.get("requested_formats") or [info]
        sizes = [(part.get("width") or 0, part.get("height") or 0) for part in chosen]
        lines = max(picture_lines(width, height) for width, height in sizes)
        if not lines:
            raise StreamError("The site does not say how large the picture is")
        return lines

    def _check(self, url: str) -> None:
        try:
            check_url(url, self.domains)  # the list of sites may be shorter than it was
        except ValueError as error:
            raise StreamError(str(error)) from error

    def _options(self, access: Access) -> dict:
        options = {
            "quiet": True,
            "color": "never",
            "logger": _Log(access),
            "ignoreerrors": False,
            "socket_timeout": 30,
            "cachedir": str(self._cache_dir),
            "js_runtimes": {"deno": {"path": None}, "node": {"path": None}},
            # The generic extractor opens any address. Without it, only known sites work.
            "allowed_extractors": ["default", "-generic"],
        }
        if seconds := self._site_options().sleep_requests:
            options["sleep_interval_requests"] = seconds
        if access.username and access.password:
            options |= {"username": access.username, "password": access.password}
        if access.cookies_file:
            # From memory, because yt-dlp writes cookie files back, and two of these can overlap.
            options["cookiefile"] = io.StringIO(self._cookies(access.cookies_file))
        return options

    def _cookies(self, name: str) -> str:
        path = (self._cookies_dir / name).resolve()
        if path.parent != self._cookies_dir.resolve():
            raise StreamError("The cookies file must be in the cookies folder")
        try:
            return path.read_text()
        except (OSError, UnicodeDecodeError) as error:
            raise StreamError(f"The cookies file {name} can't be read") from error

    def _open(self, options: dict) -> yt_dlp.YoutubeDL:
        return yt_dlp.YoutubeDL(options)

    def _ask[T](self, question: Callable[[], T], access: Access) -> T:
        """Run one request, and leave the sites alone for a while if one says to slow down."""
        if wait := self.paused_for():
            raise StreamError(
                f"The site asked us to slow down. Try again in {int(wait // 60) + 1} minutes"
            )
        try:
            answer = question()
        except StoppedError, StreamError:
            raise
        # Extractors fail in many ways, and none of them may look like an empty playlist.
        except Exception as error:
            message = _clean(error, access).removeprefix("ERROR: ")
            self._slow_down(message.lower())
            raise StreamError(message or type(error).__name__) from error
        with self._lock:
            self._forbidden = 0
        return answer

    def _slow_down(self, message: str) -> None:
        site = self._site_options()
        with self._lock:
            self._forbidden = (
                self._forbidden + 1 if any(marker in message for marker in _FORBIDDEN) else 0
            )
            pause = 0.0
            if any(marker in message for marker in _RATE_LIMIT):
                pause = site.rate_limit_sleep
                if site.exponential_backoff:
                    pause *= site.backoff_multiplier ** min(self._limited, 50)
                pause = min(pause, site.backoff_max)
                self._limited += 1
            elif self._forbidden >= _FORBIDDEN_LIMIT:
                pause, self._forbidden = _FORBIDDEN_PAUSE, 0
            if pause:
                self._paused_until = self._clock() + pause

    def _read(self, options: dict, url: str, limit: int | None) -> list[Video]:
        with self._open(options) as ydl:
            return [
                Video(page, entry.get("title") or "", entry.get("duration"))
                for entry in _entries(ydl, url, limit)
                if entry and (page := page_url(entry)) and self._usable(entry, page)
            ]

    def _usable(self, entry: dict, page: str) -> bool:
        if not is_single_video(entry) or is_short(page):
            return False
        try:
            check_url(page, self.domains)
        except ValueError:
            return False
        return True


def _entries(ydl: yt_dlp.YoutubeDL, url: str, limit: int | None) -> Iterator[dict]:
    """Stream the pages of YouTube tabs, and let yt-dlp handle everything else as usual."""
    seen = set()
    key = None
    while (url, key) not in seen:
        seen.add((url, key))
        result = ydl.extract_info(url, download=False, process=False, ie_key=key)
        if result is None:
            raise StreamError("The site returned nothing")
        if result.get("extractor_key") != "YoutubeTab" or result.get("_type") == "url_transparent":
            result = ydl.process_ie_result(result, download=False)
            if result is None:
                raise StreamError("The site returned nothing")
        elif result.get("_type") == "url":
            url, key = result["url"], result.get("ie_key")
            continue
        entries = result.get("entries")
        yield from islice(entries if entries is not None else (result,), limit)
        return
    raise StreamError("The address leads back to itself")


def file_name(text: str) -> str:
    """Text as a file name that every file system takes."""
    text = re.sub(r'[\x00-\x1f/\\:*?"<>|]+', " ", text)
    return re.sub(r"\s+", " ", text).strip(" .").encode()[:180].decode(errors="ignore").strip(" .")
