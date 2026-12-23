"""Run discovery against one application and record the outcome."""

import logging
import threading
from collections.abc import Callable

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from ..core.redaction import redact
from ..core.time import utcnow
from ..database.models import Application, Finding, MediaGroup, ScanRun
from ..integrations import discover
from ..integrations.client import ArrClient, UpstreamError
from .reconcile import reconcile

logger = logging.getLogger(__name__)
KEEP_RUNS = 200

ClientFactory = Callable[[Application], ArrClient]


def default_client(application: Application) -> ArrClient:
    return ArrClient(application.base_url, application.api_key)


class EmptyLibraryError(UpstreamError):
    """A library that used to have content now claims to have none."""


class Scanner:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        client_factory: ClientFactory = default_client,
        scanned: Callable[[int, str], None] = lambda _application_id, _trigger: None,
        failed: Callable[[int], None] = lambda _application_id: None,
    ):
        self._sessions = sessions
        self._client_factory = client_factory
        self.scanned = scanned  # told of each good scan
        self.failed = failed  # and of each other one
        self._locks: dict[int, threading.Lock] = {}
        self._guard = threading.Lock()
        self.stopping = threading.Event()

    def recover_interrupted(self) -> None:
        """Close runs a previous process left open."""
        with self._sessions.begin() as session:
            session.execute(
                update(ScanRun)
                .where(ScanRun.status == "running")
                .values(
                    status="interrupted",
                    finished_at=utcnow(),
                    message="Harvestarr stopped during this scan",
                )
            )

    def scan(self, application_id: int, trigger: str, accept_empty: bool = False) -> int | None:
        """Scan once. Returns the run id, or None if a scan is already running."""
        with self._guard:
            lock = self._locks.setdefault(application_id, threading.Lock())
        if not lock.acquire(blocking=False):
            return None
        try:
            return self._scan(application_id, trigger, accept_empty)
        finally:
            lock.release()

    def _scan(self, application_id: int, trigger: str, accept_empty: bool) -> int | None:
        with self._sessions.begin() as session:
            application = session.get(Application, application_id)
            if application is None or not application.enabled:
                return None
            run = ScanRun(
                application_id=application_id,
                trigger=trigger,
                status="running",
                started_at=utcnow(),
            )
            session.add(run)
            session.flush()
            run_id = run.id

        # Read everything before opening the write transaction. If any part of
        # the read fails, the previous findings stay exactly as they were.
        try:
            with self._client_factory(application) as client:
                version, result = discover(application.kind, client, self.stopping.is_set)
            with self._sessions.begin() as session:
                application = session.get(Application, application_id)
                if application is None:
                    return None
                if result.library_size == 0 and not accept_empty:
                    self._refuse_if_populated(session, application)
                now = utcnow()
                changes = reconcile(session, application, result, now)
                application.version = version
                application.last_success_at = now
                application.last_error = None
                application.empty_library_held = False
                run = session.get(ScanRun, run_id)
                run.status, run.finished_at = "success", now
                run.added, run.resolved = changes.added, changes.resolved
                run.open_findings = changes.open
            logger.info(
                "Scanned %s: %d open, %d new, %d resolved",
                application.name,
                changes.open,
                changes.added,
                changes.resolved,
            )
            self.scanned(application_id, trigger)
        except Exception as error:
            if not isinstance(error, UpstreamError):
                logger.exception("Scan of application %d failed", application_id)
                message = "Unexpected error; see the log"
            else:
                message = redact(error)
                logger.warning("Scan of application %d failed: %s", application_id, message)
            self._record_failure(
                application_id, run_id, message, isinstance(error, EmptyLibraryError)
            )
            self.failed(application_id)
        self._prune(application_id)
        return run_id

    @staticmethod
    def _refuse_if_populated(session: Session, application: Application) -> None:
        groups = select(MediaGroup.id).where(MediaGroup.application_id == application.id)
        findings = select(Finding.id).where(
            Finding.application_id == application.id, Finding.resolved_at.is_(None)
        )
        if session.scalar(groups.limit(1)) or session.scalar(findings.limit(1)):
            raise EmptyLibraryError(
                "The library came back empty, but the last scan found content. "
                "Keeping the previous results"
            )

    def _record_failure(self, application_id: int, run_id: int, message: str, held: bool) -> None:
        with self._sessions.begin() as session:
            application = session.get(Application, application_id)
            if application is None:
                return  # deleted mid-scan, runs went with it
            application.last_error = message
            application.empty_library_held = held
            run = session.get(ScanRun, run_id)
            run.status, run.finished_at, run.message = "failed", utcnow(), message

    def _prune(self, application_id: int) -> None:
        with self._sessions.begin() as session:
            stale = session.scalars(
                select(ScanRun)
                .where(ScanRun.application_id == application_id)
                .order_by(ScanRun.id.desc())
                .offset(KEEP_RUNS)
            )
            for run in stale:
                session.delete(run)
