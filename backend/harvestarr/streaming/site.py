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
from .matching import is_short, is_single_video, page_url, videos_url

logger = logging.getLogger(__name__)
DEFAULT_FORMAT = "bestvideo[width<=1920]+bestaudio/best[width<=1920]"
_RATE_LIMIT = ("http error 429", "429 too many requests", "rate-limited", "rate limit")
_SUBTITLES_FAILED = "Unable to download video subtitles for"
_FIRST_PAUSE, _LONGEST_PAUSE = 900, 3600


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
class DownloadOptions:
    format: str | None = None
    subtitles: tuple[str, ...] = ()
    auto_subtitles: bool = False
    cookies_file: str | None = None


def check_url(url: str, domains: list[str]) -> str:
    """Return the URL if it is an https page on an allowed site, or raise ValueError."""
    parts = urllib.parse.urlsplit(url.strip())
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("Enter a full https:// address")
    if parts.username or parts.password or parts.port not in (None, 443):
        raise ValueError("The address must not contain a login or a port")
    if not any(parts.hostname == d or parts.hostname.endswith(f".{d}") for d in domains):
        raise ValueError(
            f"{parts.hostname} is not an allowed site. Allowed: {', '.join(domains)}. "
            "HARVESTARR_STREAM_DOMAINS changes this"
        )
    return url.strip()


def check_format(text: str) -> str:
    try:
        yt_dlp.YoutubeDL({"quiet": True}).build_format_selector(text)
    except SyntaxError as error:
        raise ValueError("This is not a yt-dlp format") from error
    return text


class _Log:
    """yt-dlp's output. Its details can hold signed addresses, so only problems are kept."""

    def debug(self, message: str) -> None: ...

    info = debug

    def warning(self, message: str) -> None:
        logger.info("yt-dlp: %s", redact(message))

    error = warning


class YtDlp:
    def __init__(
        self,
        domains: list[str],
        cookies_dir: Path,
        cache_dir: Path,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._domains = domains
        self._cookies_dir = cookies_dir
        self._cache_dir = cache_dir
        self._clock = clock
        self._lock = threading.Lock()
        self._paused_until = 0.0
        self._pause = _FIRST_PAUSE

    def videos(self, url: str, cookies_file: str | None, limit: int | None = None) -> list[Video]:
        """List what a page offers, without opening each video.

        Raises unless the list was read to its end. A half-read playlist looks just like one
        that lacks an episode.
        """
        options = self._options(cookies_file) | {
            "extract_flat": "in_playlist",  # else yt-dlp walks every playlist of a channel
            "lazy_playlist": True,
            "extractor_args": {"youtube": {"raise_incomplete_data": ["true"]}},
        }
        return self._ask(lambda: self._read(options, videos_url(url), limit))

    def download(
        self,
        url: str,
        folder: Path,
        options: DownloadOptions,
        progress: Callable[[float], None],
    ) -> float | None:
        """Save one video in an empty folder. Return how long the site says it is."""
        refusals = []

        def accept(info: dict, *, incomplete: bool = False) -> str | None:
            reason = None
            if info.get("live_status") in ("is_live", "is_upcoming", "post_live"):
                reason = "It is a live stream"
            elif not incomplete:
                try:
                    check_url(info.get("webpage_url") or "", self._domains)
                except ValueError as error:
                    reason = str(error)
            if reason:
                refusals.append(reason)
            return reason

        def on_progress(status: dict) -> None:
            total = status.get("total_bytes") or status.get("total_bytes_estimate")
            progress((status.get("downloaded_bytes") or 0) / total if total else 0)

        settings = self._options(options.cookies_file) | {
            "format": options.format or DEFAULT_FORMAT,
            "merge_output_format": "mkv",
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

        info = self._ask(attempt)
        if refusals:
            raise StreamError(refusals[0])
        if info is None or info.get("entries") is not None:
            raise StreamError("This is not a single video")
        return info.get("duration")

    def _options(self, cookies_file: str | None) -> dict:
        options = {
            "quiet": True,
            "color": "never",
            "logger": _Log(),
            "ignoreerrors": False,
            "socket_timeout": 30,
            "cachedir": str(self._cache_dir),
            "js_runtimes": {"deno": {"path": None}, "node": {"path": None}},
            # The generic extractor opens any address. Without it, only known sites work.
            "allowed_extractors": ["default", "-generic"],
        }
        if cookies_file:
            # From memory, because yt-dlp writes cookie files back, and two of these can overlap.
            options["cookiefile"] = io.StringIO(self._cookies(cookies_file))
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

    def _ask[T](self, question: Callable[[], T]) -> T:
        """Run one request, and leave the sites alone for a while if one says to slow down."""
        with self._lock:
            wait = self._paused_until - self._clock()
        if wait > 0:
            raise StreamError(
                f"The site asked us to slow down. Try again in {int(wait // 60) + 1} minutes"
            )
        try:
            answer = question()
        except (StoppedError, StreamError):
            raise
        # Extractors fail in many ways, and none of them may look like an empty playlist.
        except Exception as error:
            message = redact(error).removeprefix("ERROR: ")
            if any(marker in message.lower() for marker in _RATE_LIMIT):
                with self._lock:
                    self._paused_until = self._clock() + self._pause
                    self._pause = min(self._pause * 2, _LONGEST_PAUSE)
            raise StreamError(message or type(error).__name__) from error
        with self._lock:
            self._pause = _FIRST_PAUSE
        return answer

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
            check_url(page, self._domains)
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
