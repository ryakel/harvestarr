"""Pick and queue videos without being asked, for the streams where the user turned that on.

It only chooses. Every check before a download and before an import is the same as for a video
the user picked, and is made by the Downloader.
"""

import logging
import threading
from datetime import timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from ..actions import ACTIVE_DOWNLOAD, blocked, excluded
from ..core.time import utcnow
from ..database.models import Application, Download, Finding, Stream, StreamService
from .config import StreamConfig, resolve
from .downloads import Downloader, RefusedError
from .site import StreamError, Video
from .videos import Videos

logger = logging.getLogger(__name__)
LONGEST_WAIT_HOURS = 24


def may_try(last: Download | None) -> bool:
    """Whether to download again, given how the last attempt ended."""
    if last is None:
        return True
    # A kept video or a cancelled download is for the user to deal with, by removing it.
    if last.status in ACTIVE_DOWNLOAD or last.kept or last.status in ("cancelled", "unknown"):
        return False
    wait = min(2 ** (last.attempts - 1), LONGEST_WAIT_HOURS)
    return last.finished_at + timedelta(hours=wait) <= utcnow()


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
        failed: dict[int, str] = {}  # not usable in this pass
        stale: dict[int, str] = {}  # usable, but only with an older list
        queued = 0
        for finding in wanted:
            if self._stopping.is_set():
                return queued
            queued += self._try(finding, streams[finding.group_key], failed, stale)
        ids = [stream.id for rows in streams.values() for stream, _ in rows]
        self._note(ids, stale | failed)
        if queued:
            logger.info("Queued %d videos by itself", queued)
        return queued

    def _try(self, finding: Finding, streams: list, failed: dict, stale: dict) -> bool:
        with self._sessions() as session:
            last = session.scalar(
                select(Download)
                .where(Download.finding_id == finding.id)
                .order_by(Download.id.desc())
                .limit(1)
            )
        if blocked(finding) or not may_try(last):
            return False
        choice: tuple[int, Video] | None = None
        for stream, config in streams:
            out = finding.release_date
            if out and out + timedelta(minutes=config.offset_minutes) > utcnow():
                continue
            if stream.id in failed:
                continue
            try:
                matched = self._videos.find(config, finding.title)
            except StreamError as error:
                failed[stream.id] = str(error)
                continue
            if matched.problem:
                stale[stream.id] = matched.problem
            if matched.videos:
                first = matched.videos[0]
                if last is None or first.url != last.url:
                    choice = stream.id, first
                    break
                # This one failed before, so see whether another stream has the episode too.
                choice = choice or (stream.id, first)
        if choice is None:
            return False
        stream_id, video = choice
        attempts = last.attempts + 1 if last and last.status != "imported" else 1
        try:
            self._downloader.start(finding.id, stream_id, video, automatic=True, attempts=attempts)
        except RefusedError as error:
            logger.info("Not downloading %s: %s", finding.title, error)
            return False
        return True

    def _note(self, stream_ids: list[int], problems: dict[int, str]) -> None:
        with self._sessions.begin() as session:
            for stream in session.scalars(select(Stream).where(Stream.id.in_(stream_ids))):
                stream.checked_at = utcnow()
                stream.last_error = problems.get(stream.id)
