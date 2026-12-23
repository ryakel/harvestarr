"""Tell the user what Sonarr and Radarr can't: what stays missing, and what became of our own work.

Everything happens in one background thread, so a slow or broken service never holds up a scan or
a download. A message that can't be delivered is dropped, and the connection says why.
"""

import logging
import queue
import threading
from collections.abc import Callable
from datetime import timedelta
from urllib.parse import urlsplit

import httpx2
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from .actions import excluded, item_name
from .core.time import utcnow
from .database.models import Application, Download, Finding, Notification, ScanRun

logger = logging.getLogger(__name__)
# Sonarr and Radarr usually find a new release by themselves. Give them time before saying anything.
GRACE = timedelta(hours=24)
FAILURES = 2  # in a row, before an application counts as unreachable. One is often a restart
LISTED = 10
MAX_LENGTH = 1800  # Discord allows 2000
PUSHOVER = "https://api.pushover.net/1/messages.json"
PUSHOVER_LENGTH = 1024
EVENTS = {"missing": "on_missing", "imported": "on_import", "problem": "on_problem"}


class DeliveryError(Exception):
    """It was not delivered. The message never contains the address, which can hold a secret."""


def validate_url(kind: str, url: str) -> str:
    """Return the address or raise ValueError."""
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Enter a full URL, starting with https://")
    if parts.username or parts.password:
        raise ValueError("Put a token in its own field, not in the URL")
    _ = parts.port  # raises ValueError when out of range
    try:
        httpx2.URL(url)
    except httpx2.InvalidURL as error:
        raise ValueError("This is not a valid URL") from error
    if kind == "ntfy" and (parts.query or not parts.path.strip("/")):
        raise ValueError("Enter the topic's URL, such as https://ntfy.sh/my-topic")
    return url


def _payload(
    kind: str,
    url: str,
    token: str | None,
    user_key: str | None,
    event: str,
    title: str,
    text: str,
) -> tuple[str, dict]:
    """Return where to send it, and what. Titles come from others, so they must stay just text."""
    longest = PUSHOVER_LENGTH if kind == "pushover" else MAX_LENGTH
    text = text if len(text) <= longest else text[: longest - 1] + "…"
    title = title[:150]
    if kind == "discord":
        content = f"**{title}**\n{text}"
        return url, {"content": content, "allowed_mentions": {"parse": []}}
    if kind == "ntfy":
        server, topic = url.rstrip("/").rsplit("/", 1)
        return server, {"topic": topic, "title": title, "message": text or title}
    if kind == "pushover":
        return url, {"token": token, "user": user_key, "title": title, "message": text or title}
    return url, {"event": event, "title": title, "message": text}


def deliver(
    kind: str,
    url: str,
    token: str | None,
    event: str,
    title: str,
    text: str,
    user_key: str | None = None,
    attempts: int = 1,
    wait: Callable[[float], object] = lambda _seconds: None,
) -> None:
    address, body = _payload(kind, url, token, user_key, event, title, text)
    pushover = kind == "pushover"
    headers = {"Authorization": f"Bearer {token}"} if token and not pushover else {}
    for attempt in range(1, attempts + 1):
        again = True
        try:
            with httpx2.Client(timeout=15, follow_redirects=False) as client:
                status = client.post(address, json=body, headers=headers).status_code
            if 200 <= status < 300:
                return
            problem = f"It answered with HTTP {status}"
            again = status == 429 or status >= 500
            if pushover and 400 <= status < 500:
                # Repeating a refused message gets us blocked. Here, 429 lasts until next month.
                again = False
                problem = (
                    "This month's messages are used up"
                    if status == 429
                    else "Pushover refused it. Check the application token and the user key"
                )
        except httpx2.ConnectError:
            problem = "Could not connect"
        except httpx2.HTTPError as error:
            # It may have arrived, so sending it again could repeat it.
            problem, again = f"No answer ({type(error).__name__})", False
        if not again or attempt == attempts:
            raise DeliveryError(problem)
        wait(5 * 3 ** (attempt - 1))


class Notifier:
    def __init__(self, sessions: sessionmaker[Session]):
        self._sessions = sessions
        self._jobs: queue.Queue[Callable[[], None] | None] = queue.Queue()
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._run, name="notifications", daemon=True)

    def run(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stopping.set()
        self._jobs.put(None)
        if self._thread.ident:
            self._thread.join(timeout=20)

    @property
    def alive(self) -> bool:
        return self._thread.is_alive()

    # What others report. These return at once.

    def scanned(self, application_id: int) -> None:
        self._jobs.put(lambda: self._after_scan(application_id))

    def scan_failed(self, application_id: int) -> None:
        self._jobs.put(lambda: self._after_failure(application_id))

    def downloaded(self, download_id: int) -> None:
        self._jobs.put(lambda: self._after_download(download_id))

    def _run(self) -> None:
        while not self._stopping.is_set():
            job = self._jobs.get()
            if job is None:
                return
            try:
                job()
            except Exception:
                logger.exception("A notification failed")

    # The work

    def _after_scan(self, application_id: int) -> None:
        now = utcnow()
        with self._sessions.begin() as session:
            application = session.get(Application, application_id)
            if application is None:
                return
            name = application.name
            earlier = self._failures_before(session, application_id)
            good_scans = session.scalar(
                select(func.count())
                .select_from(ScanRun)
                .where(ScanRun.application_id == application_id, ScanRun.status == "success")
            )
            found = session.scalars(
                select(Finding)
                .where(
                    Finding.application_id == application_id,
                    Finding.resolved_at.is_(None),
                    ~Finding.announced,
                    Finding.monitored,
                    Finding.availability == "available",
                    Finding.acquisition == "none",
                    or_(Finding.release_date.is_(None), Finding.release_date <= now - GRACE),
                    ~excluded,
                )
                .order_by(Finding.sort_title, Finding.season, Finding.episode)
            ).all()
            # Remembered even if nobody is listening, so that a connection added later doesn't
            # start with everything there is.
            for finding in found:
                finding.announced = True
            names = [item_name(finding) for finding in found]
            noun = "movie" if application.kind == "radarr" else "episode"
        if earlier >= FAILURES:
            self._send("problem", f"Harvestarr can read {name} again", "Scans work again.")
        if names and good_scans > 1:  # the first finds everything there is
            lines = names[:LISTED]
            if len(names) > LISTED:
                lines.append(f"and {len(names) - LISTED} more")
            count = f"1 {noun}" if len(names) == 1 else f"{len(names)} {noun}s"
            self._send("missing", f"{name} is missing {count}", "\n".join(lines))

    @staticmethod
    def _failures_before(session: Session, application_id: int) -> int:
        """How many scans in a row failed right before the last one that worked."""
        count = 0
        for status in session.scalars(
            select(ScanRun.status)
            .where(ScanRun.application_id == application_id, ScanRun.finished_at.is_not(None))
            .order_by(ScanRun.id.desc())
            .offset(1)
            .limit(FAILURES)
        ):
            if status != "failed":
                break
            count += 1
        return count

    def _after_failure(self, application_id: int) -> None:
        with self._sessions() as session:
            application = session.get(Application, application_id)
            statuses = session.scalars(
                select(ScanRun.status)
                .where(ScanRun.application_id == application_id, ScanRun.finished_at.is_not(None))
                .order_by(ScanRun.id.desc())
                .limit(FAILURES + 1)
            ).all()
        # Exactly this many: once per outage.
        if (
            application is None
            or statuses.count("failed") != FAILURES
            or (statuses[:FAILURES] != ["failed"] * FAILURES)
        ):
            return
        self._send(
            "problem",
            f"Harvestarr can't read {application.name}",
            f"{application.last_error}. It keeps the last good results and goes on trying.",
        )

    def _after_download(self, download_id: int) -> None:
        with self._sessions() as session:
            row = session.get(Download, download_id)
        if row is None:
            return
        if row.status == "imported":
            text = f"{row.application_name} has it now, from the video “{row.video_title}”."
            self._send("imported", f"Imported: {row.title}", text)
        elif row.kept:
            text = f"{row.message}. Decide what to do under Activity > Queue."
            self._send("problem", f"Not imported: {row.title}", text)
        elif row.status == "failed" and not (row.automatic and row.attempts > 1):
            # Automatic downloads try again by themselves. Once is enough to hear about it.
            self._send("problem", f"Download failed: {row.title}", f"{row.message}.")

    def _send(self, event: str, title: str, text: str) -> None:
        with self._sessions() as session:
            wanted = getattr(Notification, EVENTS[event])
            targets = session.scalars(
                select(Notification).where(Notification.enabled, wanted)
            ).all()
        for target in targets:
            problem = None
            try:
                deliver(
                    target.kind,
                    target.url,
                    target.token,
                    event,
                    title,
                    text,
                    user_key=target.user_key,
                    attempts=3,
                    wait=self._stopping.wait,
                )
            except DeliveryError as error:
                problem = str(error)
                logger.warning("Notification through %s failed: %s", target.name, problem)
            with self._sessions.begin() as session:
                session.execute(
                    update(Notification)
                    .where(Notification.id == target.id)
                    .values(last_error=problem)
                )
