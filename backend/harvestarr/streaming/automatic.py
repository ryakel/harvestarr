"""Pick and queue videos without being asked, for the streams where the user turned that on.

It only chooses the source. For a stream, the Downloader makes the same checks as for a video the
user picked. For indexers, Sonarr is asked to search, and does everything else.
"""

import logging
import secrets
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from ..actions import ACTIVE_DOWNLOAD, blocked, excluded
from ..core.time import utcnow
from ..database.models import (
    Action,
    Application,
    Download,
    Finding,
    Offer,
    Stream,
    StreamOptions,
    StreamService,
)
from .config import StreamConfig, resolve
from .downloads import Downloader, RefusedError
from .site import DownloadOptions, StreamError, Video
from .videos import Videos

logger = logging.getLogger(__name__)
LONGEST_WAIT_HOURS = 24
SEARCH_TIME = timedelta(hours=1)  # for a search to put something in the queue
ASK_AGAIN = timedelta(days=30)
MAX_SEARCHES = 5  # in one pass, because indexers limit how much they can be asked
MAX_OFFERS = 20  # new ones in one pass, because each means opening a video's page


@dataclass
class Pass:
    """One look at all wanted episodes of one application."""

    options: StreamOptions
    may_ask: bool  # whether Sonarr may be asked to search without a click
    decides: bool = False  # whether Sonarr chooses, instead of us downloading at once
    searches: int = 0
    offers: int = 0
    failed: dict[int, str] = field(default_factory=dict)  # streams not usable this time
    remarks: dict[int, str] = field(default_factory=dict)  # usable, but not without a remark


def too_short(video: Video, finding: Finding) -> bool:
    """Whether Sonarr is sure to decline it as a sample. These are its own limits."""
    if not video.duration or not finding.runtime or finding.season == 0:
        return False
    limits = ((3, 15), (10, 90), (30, 300))  # up to so many minutes, at least so many seconds
    least = next((seconds for minutes, seconds in limits if finding.runtime <= minutes), 600)
    return video.duration < least


def may_try(last: Download | None) -> bool:
    """Whether to download again, given how the last attempt ended."""
    if last is None:
        return True
    # A kept video or a cancelled download is for the user to deal with, by removing it.
    if last.status in ACTIVE_DOWNLOAD or last.kept or last.status in ("cancelled", "unknown"):
        return False
    wait = min(2 ** (last.attempts - 1), LONGEST_WAIT_HOURS)
    return last.finished_at + timedelta(hours=wait) <= utcnow()


def next_attempt(last: Download | None) -> int:
    return last.attempts + 1 if last and last.status != "imported" else 1


class Automatic:
    def __init__(self, sessions: sessionmaker[Session], videos: Videos, downloader: Downloader):
        self._sessions = sessions
        self._videos = videos
        self._downloader = downloader
        self._requests: set[int] = set()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._run, name="automatic", daemon=True)

    def run(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stopping.set()
        self._wake.set()
        if self._thread.ident:
            self._thread.join(timeout=20)

    @property
    def alive(self) -> bool:
        return self._thread.is_alive()

    def request(self, application_id: int) -> None:
        with self._lock:
            self._requests.add(application_id)
        self._wake.set()

    def _run(self) -> None:
        while not self._stopping.is_set():
            self._wake.wait()
            self._wake.clear()
            while not self._stopping.is_set():
                with self._lock:
                    if not self._requests:
                        break
                    application_id = self._requests.pop()
                try:
                    self.check(application_id)
                except Exception:
                    logger.exception("Automatic pass failed")

    def check(self, application_id: int) -> int:
        """Queue what can be found for one application. Return how many videos that was."""
        if self._downloader.staging is None:
            return 0
        with self._sessions() as session:
            options = session.scalar(select(StreamOptions)) or StreamOptions(
                prefer="streams", head_start_hours=24, auto_search=False
            )
            application = session.get(Application, application_id)
            if application is None:
                return 0
            streams: dict[str, list[tuple[Stream, StreamConfig]]] = {}
            for stream, service in session.execute(
                select(Stream, StreamService)
                .outerjoin(StreamService, Stream.service_id == StreamService.id)
                .join(Application, Stream.application_id == Application.id)
                .where(
                    Application.id == application_id,
                    Application.enabled,
                    Application.allow_import,
                    Stream.enabled,
                    Stream.automatic,
                )
                .order_by(Stream.id)
            ):
                streams.setdefault(stream.series_key, []).append((stream, resolve(stream, service)))
            wanted = session.scalars(
                select(Finding)
                .where(
                    Finding.application_id == application_id,
                    Finding.group_key.in_(streams),
                    Finding.resolved_at.is_(None),
                    Finding.monitored,
                    ~excluded,
                    or_(Finding.release_date.is_(None), Finding.release_date <= utcnow()),
                )
                .order_by(Finding.sort_title, Finding.season, Finding.episode)
            ).all()
        turn = Pass(options, may_ask=options.auto_search and application.allow_search)
        turn.decides = application.connect_key is not None
        queued = 0
        for finding in wanted:
            if self._stopping.is_set():
                return queued
            queued += self._try(finding, streams[finding.group_key], turn)
        ids = [stream.id for rows in streams.values() for stream, _ in rows]
        self._note(ids, turn.remarks | turn.failed)
        if queued:
            logger.info("Queued %d videos by itself", queued)
        return queued

    def _try(self, finding: Finding, streams: list, turn: Pass) -> bool:
        """Use the source whose turn it is. Return whether a video was queued."""
        searcher = self._downloader.searcher
        if blocked(finding) or searcher.out_of_scope(finding):
            return False
        with self._sessions() as session:
            last = session.scalar(
                select(Download)
                .where(Download.finding_id == finding.id)
                .order_by(Download.id.desc())
                .limit(1)
            )
            asked = session.scalar(
                select(func.max(Action.requested_at)).where(
                    Action.application_id == finding.application_id,
                    Action.finding_key == finding.key,
                    Action.kind.in_(("search", "grab")),
                    Action.status.in_(("sent", "unknown")),
                    Action.requested_at > utcnow() - ASK_AGAIN,
                )
            )
        if not may_try(last):
            # The stream let us down, so the indexers are next.
            if last.status == "failed" and not last.kept and asked is None:
                self._ask(finding, turn)
            return False
        choice: tuple[int, Video] | None = None
        ask = tried = unread = False
        for stream, config in streams:
            state = self._turn_of(finding, stream, config, turn, asked)
            ask = ask or state == "ask"
            if state != "stream":
                continue
            if stream.id in turn.failed:
                unread = True
                continue
            try:
                matched = self._videos.find(config, finding.title)
            except StreamError as error:
                turn.failed[stream.id] = str(error)
                unread = True
                continue
            tried = True
            if matched.problem:
                turn.remarks[stream.id] = matched.problem
            videos = [video for video in matched.videos if not too_short(video, finding)]
            if matched.videos and not videos:
                turn.remarks[stream.id] = (
                    f'The video found for "{finding.title}" is too short: Sonarr expects about '
                    f"{finding.runtime} minutes and would decline it. If it is the right one, pick "
                    "it yourself"
                )
            if videos:
                first = videos[0]
                if last is None or first.url != last.url:
                    choice = stream.id, first
                    break
                # This one failed before, so see whether another stream has the episode too.
                choice = choice or (stream.id, first)
        if choice is None:
            # A stream that couldn't be read may still have it.
            if asked is None and (ask or (tried and not unread)):
                self._ask(finding, turn)
            return False
        stream_id, video = choice
        if turn.decides:
            config = next(config for stream, config in streams if stream.id == stream_id)
            self._offer(finding, stream_id, config, video, turn)
            return False
        attempts = next_attempt(last)
        try:
            self._downloader.start(finding.id, stream_id, video, automatic=True, attempts=attempts)
        except RefusedError as error:
            logger.info("Not downloading %s: %s", finding.title, error)
            return False
        return True

    @staticmethod
    def _turn_of(
        finding: Finding,
        stream: Stream,
        config: StreamConfig,
        turn: Pass,
        asked: datetime | None,
    ) -> str:
        """Whether to use the stream, to ask Sonarr to search first, or to wait."""
        now, out = utcnow(), finding.release_date
        if out and out + timedelta(minutes=config.offset_minutes) > now:
            return "wait"
        if (stream.prefer or turn.options.prefer) == "streams":
            return "stream"
        head_start = timedelta(hours=turn.options.head_start_hours)
        if not turn.may_ask:
            # An old episode counts from when it was found missing, or Sonarr would get no time.
            known = max(out, finding.first_seen_at) if out else finding.first_seen_at
            return "stream" if known + head_start <= now else "wait"
        if out and out + head_start > now:
            return "wait"  # Sonarr sees new releases by itself
        if asked is None:
            return "ask"
        return "stream" if asked + SEARCH_TIME <= now else "wait"

    def _offer(
        self, finding: Finding, stream_id: int, config: StreamConfig, video: Video, turn: Pass
    ) -> None:
        """List it for Sonarr, which decides whether to take it. See connect.py."""
        with self._sessions() as session:
            known = session.scalar(select(Offer).where(Offer.finding_id == finding.id))
        if known and (known.url, known.stream_id) == (video.url, stream_id):
            return
        if turn.offers >= MAX_OFFERS:
            return
        turn.offers += 1
        try:
            lines = self._downloader.site.lines(
                video.url, DownloadOptions(config.format, access=config.access)
            )
        except StreamError as error:
            turn.remarks[stream_id] = f'"{video.title}" can\'t be offered: {error}'
            return
        with self._sessions.begin() as session:
            session.execute(delete(Offer).where(Offer.finding_id == finding.id))
            session.add(
                Offer(
                    finding_id=finding.id,
                    stream_id=stream_id,
                    token=secrets.token_hex(16),
                    url=video.url,
                    video_title=video.title,
                    lines=lines,
                    created_at=utcnow(),
                )
            )

    def _ask(self, finding: Finding, turn: Pass) -> None:
        """Have Sonarr search its indexers. Which release to take, and how, is up to Sonarr."""
        if turn.may_ask and turn.searches < MAX_SEARCHES and not self._stopping.is_set():
            turn.searches += 1
            self._downloader.searcher.search([finding.id], automatic=True)

    def _note(self, stream_ids: list[int], problems: dict[int, str]) -> None:
        with self._sessions.begin() as session:
            for stream in session.scalars(select(Stream).where(Stream.id.in_(stream_ids))):
                stream.checked_at = utcnow()
                stream.last_error = problems.get(stream.id)
