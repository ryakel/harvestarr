"""Runs discovery on an interval, in one background thread."""

import logging
import threading
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..core.time import utcnow
from ..database.models import Application, ScanRun
from ..discovery.scan import Scanner

logger = logging.getLogger(__name__)
RETRY_AFTER_FAILURE = timedelta(minutes=5)


class Scheduler:
    def __init__(self, sessions: sessionmaker[Session], scanner: Scanner, interval: timedelta):
        self._sessions = sessions
        self._scanner = scanner
        self.interval = interval
        self._wake = threading.Event()
        self._requests: dict[int, bool] = {}  # application id -> accept an empty library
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

    def request(self, application_ids: list[int], accept_empty: bool = False) -> None:
        """Queue scans to run now. Repeated requests collapse into one."""
        with self._lock:
            for application_id in application_ids:
                self._requests[application_id] = accept_empty
        self._wake.set()

    @property
    def pending(self) -> set[int]:
        with self._lock:
            return set(self._requests)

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
        failed = last.status in ("failed", "interrupted")
        return last.started_at + (
            min(self.interval, RETRY_AFTER_FAILURE) if failed else self.interval
        )

    def _run(self) -> None:
        while not self._scanner.stopping.is_set():
            self._wake.clear()
            try:
                self._tick()
            except Exception:
                logger.exception("Scheduler pass failed; trying again shortly")
            self._wake.wait(timeout=15)

    def _tick(self) -> None:
        while not self._scanner.stopping.is_set():
            with self._lock:
                if not self._requests:
                    break
                application_id = next(iter(self._requests))
                accept_empty = self._requests.pop(application_id)
            self._scanner.scan(application_id, "manual", accept_empty)

        now = utcnow()
        with self._sessions() as session:
            enabled = session.scalars(select(Application).where(Application.enabled)).all()
            due = [app.id for app in enabled if (self.next_run(session, app) or now) <= now]
        for application_id in due:
            if self._scanner.stopping.is_set():
                return
            self._scanner.scan(application_id, "scheduled")
