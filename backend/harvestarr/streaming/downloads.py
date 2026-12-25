"""Download a video, check it, and have Sonarr or Radarr import it.

One at a time, in one background thread. Nothing is retried by itself.
"""

import fcntl
import json
import logging
import os
import random
import secrets
import shutil
import stat
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session, sessionmaker

from ..actions import ACTIVE_DOWNLOAD, Searcher, item_name
from ..core.redaction import redact
from ..core.time import utcnow
from ..database.models import (
    Application,
    Download,
    Finding,
    Offer,
    Stream,
    StreamOptions,
    StreamService,
)
from ..integrations.client import NotFoundError, UpstreamError
from ..integrations.imports import (
    can_see,
    command_done,
    has_file,
    has_our_file,
    join,
    review,
)
from ..integrations.search import (
    SearchClient,
    UnknownOutcomeError,
    open_for_search,
    search_running,
    still_missing,
)
from .config import StreamConfig, resolve
from .site import (
    DownloadOptions,
    StoppedError,
    StreamError,
    Video,
    file_name,
    picture_lines,
)
from .videos import plausible

logger = logging.getLogger(__name__)
VIDEO_TYPES = (".mkv", ".mp4", ".webm", ".avi", ".flv", ".mov")
IMPORT_SECONDS = 1800


class RefusedError(Exception):
    """It can't be done now. The message says why."""


class Downloading(Protocol):
    def paused_for(self) -> float: ...

    def lines(self, url: str, options: DownloadOptions) -> int: ...

    def download(
        self,
        url: str,
        folder: Path,
        options: DownloadOptions,
        progress: Callable[[float], None],
    ) -> float | None: ...


def probe(path: Path) -> tuple[float, int]:
    """Return the length and height of a video, or raise StreamError if it isn't a whole one."""
    command = ["ffprobe", "-v", "error", "-of", "json"]
    command += ["-show_entries", "format=duration:stream=codec_type,width,height"]
    try:
        result = subprocess.run(  # noqa: S603
            [*command, f"file:{path}"], capture_output=True, timeout=120, check=True
        )
        found = json.loads(result.stdout)
        kinds = {stream.get("codec_type"): stream for stream in found["streams"]}
        length = float(found["format"]["duration"])
        width, height = int(kinds["video"]["width"]), int(kinds["video"]["height"])
    except FileNotFoundError as error:
        raise StreamError("ffprobe is not installed") from error
    except (subprocess.SubprocessError, ValueError, KeyError) as error:
        raise StreamError("The download is not a readable video") from error
    if "audio" not in kinds:
        raise StreamError("The download has no sound")
    return length, picture_lines(width, height)


def resolution(lines: int) -> int:
    return next((step for step in (2160, 1080, 720) if lines > step * 0.8), 480)


def quality_name(lines: int) -> str:
    return f"WEBDL-{resolution(lines)}p"


class Downloader:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        searcher: Searcher,
        site: Downloading,
        staging: Path | None,
        imported: Callable[[int], None] = lambda _application_id: None,
        client_factory: Callable[[Application], SearchClient] = (
            lambda app: SearchClient(app.base_url, app.api_key)
        ),
        pause: tuple[float, float] = (5, 30),
        poll: float = 1,
        lock_file: Path | None = None,
        finished: Callable[[int], None] = lambda _download_id: None,
    ):
        self._sessions = sessions
        self._searcher = searcher
        self._site = site
        self.staging = staging
        self._imported = imported
        self._client_factory = client_factory
        self._pause = pause
        self._poll = poll
        self._lock_file = lock_file
        self._finished = finished  # told of each download that ended, however it did
        self._stopping = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._current: int | None = None
        self._progress = 0.0
        self._cancelled: set[int] = set()
        self._thread = threading.Thread(target=self._run, name="downloads", daemon=True)

    @property
    def searcher(self) -> Searcher:
        return self._searcher

    @property
    def site(self) -> Downloading:
        return self._site

    # For the API

    def start(
        self,
        finding_id: int,
        stream_id: int,
        video: Video,
        automatic: bool = False,
        attempts: int = 1,
        handed: bool = False,
    ) -> Download:
        with self._searcher.lock:
            with self._sessions() as session:
                finding, application = self._load(session, finding_id)
                stream = session.get(Stream, stream_id)
            if self.staging is None:
                raise RefusedError("Set a staging folder under Settings > General first")
            if stream is None or not stream.enabled:
                raise RefusedError("This stream has been removed or turned off")
            if reason := self._searcher.refusal(application, finding, "import"):
                raise RefusedError(reason)
            row = Download(
                finding_id=finding.id,
                application_name=application.name,
                title=item_name(finding),
                video_title=video.title,
                url=video.url,
                stream_id=stream.id,
                automatic=automatic,
                attempts=attempts,
                folder=f"harvestarr-{secrets.token_hex(8)}",
                handed="open" if handed else None,
                status="queued",
                created_at=utcnow(),
            )
            with self._sessions.begin() as session:
                # This attempt takes the place of earlier ones that left nothing behind.
                session.execute(
                    delete(Download).where(
                        Download.finding_id == finding.id,
                        Download.status.in_(("failed", "interrupted", "cancelled")),
                        ~Download.kept,
                    )
                )
                session.add(row)
        self._wake.set()
        return row

    def progress_of(self, download_id: int) -> float | None:
        with self._lock:
            return self._progress if self._current == download_id else None

    def cancel(self, download_id: int) -> bool:
        """Stop it, unless we may already be having it imported."""
        with self._sessions.begin() as session:
            queued = session.execute(
                update(Download)
                .where(Download.id == download_id, Download.status == "queued")
                .values(status="cancelled", finished_at=utcnow())
            ).rowcount
            if queued:
                return True
        with self._lock, self._sessions() as session:
            row = session.get(Download, download_id)
            if row is not None and row.status == "downloading":
                self._cancelled.add(download_id)
                return True
        with self._sessions.begin() as session:
            row = session.get(Download, download_id)
            if row is None or row.status != "ready":
                return False
            row.status, row.finished_at = "cancelled", utcnow()
            self._delete_folder(row.folder)
        return True

    def let_go(self, download_id: int) -> None:
        """The application is done with a download it chose, or no longer wants it."""
        with self._sessions.begin() as session:
            row = session.get(Download, download_id)
            if row is None or row.handed is None:
                return
            row.handed = "closed"
            status = row.status
        if status in ("queued", "downloading"):
            self.cancel(download_id)
        self._wake.set()

    def _settle(self) -> None:
        """Find out what became of the videos that the application has let go of."""
        with self._sessions() as session:
            rows = session.scalars(
                select(Download).where(Download.status == "ready", Download.handed == "closed")
            ).all()
        for row in rows:
            status, message, application_id = "unknown", None, None
            try:
                with self._sessions() as session:
                    finding, application = self._load(session, row.finding_id)
                application_id = application.id
                with self._client_factory(application) as client:
                    arrived = has_file(client, application.kind, finding.upstream_id)
                status = "imported" if arrived else "cancelled"
                if not arrived:
                    message = f"{application.name} removed it without importing it"
            except RefusedError as error:
                message = str(error)
            except NotFoundError:
                message = f"It is no longer in {row.application_name}"
            except UpstreamError as error:
                logger.info("Can't tell yet what became of %s: %s", row.title, error)
                continue
            self._delete_folder(row.folder)
            self._set(row.id, status, message)
            if status == "imported":
                self._imported(application_id)
            self._finished(row.id)

    def _commit_to_import(self, download_id: int) -> None:
        """From here on it can't be cancelled. Raises if it just was."""
        with self._lock:
            if download_id in self._cancelled or self._stopping.is_set():
                raise StoppedError
            self._set(download_id, "importing", None)

    def _make_ready(self, download_id: int) -> None:
        """Let the application have it. Raises if it was just cancelled."""
        with self._lock:
            if download_id in self._cancelled or self._stopping.is_set():
                raise StoppedError
            self._set(download_id, "ready", None)

    def remove(self, download_id: int) -> bool:
        """Forget a finished download, and delete our copy of its video."""
        with self._sessions.begin() as session:
            row = session.get(Download, download_id)
            if row is None or row.status in ACTIVE_DOWNLOAD:
                return False
            self._delete_folder(row.folder)
            session.delete(row)
        return True

    # Life cycle

    def recover_interrupted(self) -> None:
        with self._sessions.begin() as session:
            for row in session.scalars(select(Download).where(Download.status == "downloading")):
                row.status, row.finished_at = "interrupted", utcnow()
                row.message = "Harvestarr stopped during the download"
                self._delete_folder(row.folder)
            for row in session.scalars(select(Download).where(Download.status == "importing")):
                row.status, row.finished_at = "unknown", utcnow()
                row.message = (
                    "Harvestarr stopped during the import. "
                    f"See whether {row.application_name} has it"
                )
                row.kept = True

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

    def _run(self) -> None:
        while not self._stopping.is_set():
            self._wake.clear()
            try:
                self._settle()
                with self._turn() as mine:
                    worked = mine and self.work()
            except Exception:
                logger.exception("Download pass failed; trying again shortly")
                worked = False
            if worked:
                self._rest(random.uniform(*self._pause) + self._delay())  # noqa: S311
            else:
                self._wake.wait(timeout=60)

    def _rest(self, seconds: float) -> None:
        """Leave the site alone for a while, but not the applications."""
        deadline = time.monotonic() + seconds
        while not self._stopping.is_set() and (left := deadline - time.monotonic()) > 0:
            if self._wake.wait(left):
                self._wake.clear()
                self._settle()

    def _delay(self) -> int:
        with self._sessions() as session:
            return session.scalar(select(StreamOptions.download_delay)) or 0

    @contextmanager
    def _turn(self) -> Iterator[bool]:
        """Hold the deployment's lock, if there is one. Yield whether we may work."""
        if self._lock_file is None:
            yield True
            return
        handle = os.open(self._lock_file, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            if not stat.S_ISREG(os.fstat(handle).st_mode):
                raise OSError(f"{self._lock_file} is not a regular file")
            while True:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if self._stopping.wait(1):
                        yield False
                        return
            yield True
        finally:
            os.close(handle)

    # The work

    def work(self) -> bool:
        """Handle the next queued download. Return whether there was one.

        What the user picked goes first. While a site wants to be left alone, all of them wait.
        """
        if self._site.paused_for():
            return False
        with self._sessions() as session:
            download_id = session.scalar(
                select(Download.id)
                .where(Download.status == "queued")
                .order_by(Download.automatic, Download.id)
                .limit(1)
            )
        if download_id is None or not self._claim(download_id):
            return False
        with self._sessions() as session:
            row = session.get(Download, download_id)
        keep = False
        try:
            status, message, keep = self._handle(row)
        except StoppedError:
            status = "interrupted" if self._stopping.is_set() else "cancelled"
            message = "Harvestarr stopped during the download" if status == "interrupted" else None
        except (RefusedError, StreamError, UpstreamError) as error:
            status, message = "failed", str(error)
        except Exception as error:
            logger.exception("Download %s failed", download_id)
            status, message = "failed", f"{type(error).__name__}: {error}"
        if not keep:
            self._delete_folder(row.folder)
        # What is ready may already be on its way out, so don't touch it again.
        if status != "ready":
            self._set(download_id, status, message, keep)
        with self._lock:
            self._current = None
            self._cancelled.discard(download_id)
        logger.info("Download for %s: %s", row.title, status)
        if status != "ready":
            self._finished(download_id)
        return True

    def _claim(self, download_id: int) -> bool:
        with self._lock:
            self._current, self._progress = download_id, 0.0
        with self._sessions.begin() as session:
            return bool(
                session.execute(
                    update(Download)
                    .where(Download.id == download_id, Download.status == "queued")
                    .values(status="downloading")
                ).rowcount
            )

    def _on_progress(self, fraction: float) -> None:
        with self._lock:
            # Sound comes after pictures and would start from zero again.
            self._progress = max(self._progress, min(fraction, 1))
            cancelled = self._current in self._cancelled
        if cancelled or self._stopping.is_set():
            raise StoppedError

    def _handle(self, row: Download) -> tuple[str, str | None, bool]:
        """Return the status, a message, and whether to keep the video."""
        with self._sessions() as session:
            finding, application = self._load(session, row.finding_id)
            stream = self._stream(session, row.stream_id)
        name = file_name(item_name(finding))
        folder = self._folder(row.folder) / name
        try:
            folder.parent.mkdir()
            folder.mkdir()
        except OSError as error:
            raise RefusedError(f"Can't write to {self.staging}: {error.strerror}") from error
        theirs = join(application.import_path or str(self.staging), row.folder)
        with self._client_factory(application) as client:
            self._check(client, application, finding, row)
            if not can_see(client, theirs, name):
                raise RefusedError(
                    f"{application.name} can't see the staging folder at {theirs}. "
                    "Give it the same folder, or set its path under Settings > Applications"
                )
        expected = self._site.download(
            row.url,
            folder,
            DownloadOptions(stream.format, stream.subtitles, stream.auto_subtitles, stream.access),
            self._on_progress,
        )
        self._on_progress(1)
        runtime = finding.runtime if finding.kind == "movie" else None
        video = self._validate(folder, name, expected, runtime)

        if row.handed:
            with self._client_factory(application) as client:
                self._check(client, application, finding, row)
            self._make_ready(row.id)
            return "ready", None, True
        with self._client_factory(application) as client:
            try:
                self._check(client, application, finding, row)
                size = video.stat().st_size
                file, reason = review(
                    client,
                    application.kind,
                    join(theirs, name),
                    video.name,
                    size,
                    finding.upstream_id,
                )
            except (RefusedError, UpstreamError) as error:
                file, reason = None, str(error)
            if file is None:
                return "failed", f"{reason}. The video is kept in {row.folder}", True
            self._commit_to_import(row.id)
            action = self._searcher.send(
                application,
                finding,
                lambda: self._import(client, application, finding, file, size),
                "import",
                row.video_title,
                row.automatic,
            )
        if action.status == "sent":
            self._imported(application.id)
            return "imported", None, False
        status = "unknown" if action.status == "unknown" else "failed"
        return status, f"{action.message}. The video is kept in {row.folder}", True

    def _check(
        self, client: SearchClient, application: Application, finding: Finding, row: Download
    ) -> None:
        """Raise unless it still needs a file, going by the application's own word."""
        with self._sessions() as session:
            fresh = session.get(Application, application.id)
            if fresh is None or not fresh.enabled or not fresh.allow_import:
                raise RefusedError(f"Imports are turned off for {application.name}")
        if reason := self._searcher.out_of_scope(finding):
            raise RefusedError(reason)
        if row.handed:
            if fresh.connect_key is None:
                raise RefusedError(f"{application.name} no longer chooses videos itself")
            # Its queue already has this very download, and the search that chose it may still run.
            expected = self._searcher.expected(finding)
            reason = still_missing(client, application.kind, finding.upstream_id, expected, True)
            if reason:
                raise RefusedError(reason)
            return
        queue = open_for_search(client, application.kind)
        reason = self._searcher.live_refusal(client, application, finding, queue, row.automatic)
        if reason:
            raise RefusedError(reason)
        if search_running(client, application.kind, finding.upstream_id):
            raise RefusedError(f"{application.name} is searching for it")

    @staticmethod
    def _validate(
        folder: Path, name: str, expected: float | None, runtime: int | None = None
    ) -> Path:
        videos = [path for path in folder.iterdir() if path.suffix in VIDEO_TYPES]
        if len(videos) != 1 or videos[0].is_symlink() or not videos[0].is_file():
            raise StreamError("The download did not produce one video")
        length, lines = probe(videos[0])
        if expected and abs(length - expected) > max(15, expected * 0.05):
            raise StreamError(
                f"The download is {length:.0f} seconds long, but the site says {expected:.0f}"
            )
        if not plausible(length, runtime):
            raise StreamError(
                f"The download is {length / 60:.0f} minutes long, but the movie is {runtime}"
            )
        for path in folder.iterdir():
            if path != videos[0]:
                path.unlink()
        return videos[0].rename(folder / f"{name} {quality_name(lines)}{videos[0].suffix}")

    def _import(
        self,
        client: SearchClient,
        application: Application,
        finding: Finding,
        file: dict,
        size: int,
    ) -> tuple[bool, str]:
        command = client.start_import(file)
        deadline = time.monotonic() + IMPORT_SECONDS
        try:
            while not command_done(client, command):
                if time.monotonic() > deadline or self._stopping.wait(self._poll):
                    raise UnknownOutcomeError(f"{application.name} had not finished importing it")
            if has_our_file(client, application.kind, finding.upstream_id, size):
                return True, f"{application.name} imported it"
        except UnknownOutcomeError:
            raise
        except UpstreamError as error:
            raise UnknownOutcomeError(f"It was sent, but then: {error}") from error
        return False, f"{application.name} did not import it. Its log says why"

    # Helpers

    @staticmethod
    def _load(session: Session, finding_id: int | None) -> tuple[Finding, Application]:
        row = session.execute(
            select(Finding, Application).join(Application).where(Finding.id == finding_id)
        ).first()
        if row is None:
            raise RefusedError("This item no longer exists")
        return row[0], row[1]

    @staticmethod
    def _stream(session: Session, stream_id: int | None) -> StreamConfig:
        row = session.execute(
            select(Stream, StreamService)
            .outerjoin(StreamService, Stream.service_id == StreamService.id)
            .where(Stream.id == stream_id, Stream.enabled)
        ).first()
        if row is None:
            raise RefusedError("This stream has been removed or turned off")
        return resolve(row[0], row[1])

    def _set(self, download_id: int, status: str, message: str | None, kept: bool = False) -> None:
        with self._sessions.begin() as session:
            row = session.get(Download, download_id)
            if row.handed and status != "ready":
                # Sonarr refuses one that failed for good. A later attempt has to be a new offer.
                session.execute(delete(Offer).where(Offer.finding_id == row.finding_id))
            row.status, row.kept = status, kept
            row.message = redact(message) if message else None
            row.finished_at = None if status in ACTIVE_DOWNLOAD else utcnow()

    def _folder(self, name: str) -> Path:
        return self.staging / name

    def _delete_folder(self, name: str) -> None:
        """Only ever a folder this class made."""
        if self.staging is None or not name.startswith("harvestarr-") or "/" in name:
            return
        shutil.rmtree(self._folder(name), ignore_errors=True)
