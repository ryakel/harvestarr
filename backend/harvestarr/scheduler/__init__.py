"""Runs discovery on an interval, in one background thread."""

import logging
import threading
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..core.time import utcnow
from ..database.models import Application, ScanRun
from ..discovery.scan import Scanner

logger = logging.getLogger(__name__)
RETRY_AFTER_FAILURE = timedelta(minutes=5)


class Scheduler:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        scanner: Scanner,
        interval: timedelta,
        chore: Callable[[], None] = lambda: None,
    ):
        self._sessions = sessions
        self._scanner = scanner
        self.interval = interval
        self._chore = chore  # something small to do on every pass
        self._wake = threading.Event()
        # application id -> what asked for it, and whether to accept an empty library
        self._requests: dict[int, tuple[str, bool]] = {}
        self._active: int | None = None
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name="scheduler", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._scanner.stopping.set()
        self._wake.set()
        self._thread.join(timeout=20)

    @property
    def alive(self) -> bool:
        return self._thread.is_alive()

    def request(
        self, application_ids: list[int], accept_empty: bool = False, trigger: str = "manual"
    ) -> None:
        """Queue scans to run now. Repeated requests collapse into one."""
        with self._lock:
            for application_id in application_ids:
                if trigger == "manual" or application_id not in self._requests:
                    self._requests[application_id] = (trigger, accept_empty)
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def set_interval(self, interval: timedelta) -> None:
        self.interval = interval
        self._wake.set()

    @property
    def busy(self) -> set[int]:
        """Applications queued or being scanned, with no gap between the two."""
        with self._lock:
            active = set() if self._active is None else {self._active}
            return active | set(self._requests)

    def next_run(self, session: Session, application: Application) -> datetime | None:
        """When the application is next due. None means now."""
        last = session.scalar(
            select(ScanRun)
            .where(ScanRun.application_id == application.id)
            .order_by(ScanRun.id.desc())
            .limit(1)
        )
        if last is None:
            return None
        if last.status == "success" and application.library_size is None:
            return None  # an update needs what older scans did not store
        failed = last.status in ("failed", "interrupted")
        return last.started_at + (
            min(self.interval, RETRY_AFTER_FAILURE) if failed else self.interval
        )

    def _run(self) -> None:
        while not self._scanner.stopping.is_set():
            self._wake.clear()
            try:
                self._tick()
                self._chore()
            except Exception:
                logger.exception("Scheduler pass failed; trying again shortly")
            self._wake.wait(timeout=15)

    def _tick(self) -> None:
        while not self._scanner.stopping.is_set():
            with self._lock:
                if not self._requests:
                    break
                application_id = next(iter(self._requests))
                trigger, accept_empty = self._requests.pop(application_id)
                self._active = application_id
            self._scan(application_id, trigger, accept_empty)

        now = utcnow()
        with self._sessions() as session:
            enabled = session.scalars(select(Application).where(Application.enabled)).all()
            due = [app.id for app in enabled if (self.next_run(session, app) or now) <= now]
        for application_id in due:
            if self._scanner.stopping.is_set():
                return
            with self._lock:
                self._active = application_id
            self._scan(application_id, "scheduled")

    def _scan(self, application_id: int, trigger: str, accept_empty: bool = False) -> None:
        try:
            self._scanner.scan(application_id, trigger, accept_empty)
        finally:
            with self._lock:
                self._active = None
