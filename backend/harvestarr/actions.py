"""Actions a user asks for: rechecked first, never automatic, always recorded."""

import logging
import threading
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from .core.redaction import redact
from .core.time import utcnow
from .database.models import Action, Application, Finding
from .integrations.arr import ACQUISITION_TEXT
from .integrations.client import UpstreamError
from .integrations.search import (
    SearchClient,
    UnknownOutcomeError,
    open_for_search,
    still_missing,
)

logger = logging.getLogger(__name__)
# A search takes a while to show up in the queue. Until then only we know about it.
COOLDOWN = timedelta(minutes=10)


def blocked(finding: Finding) -> str | None:
    """Why the last scan already rules out a search, or None."""
    if finding.resolved_at is not None:
        return "It is no longer missing"
    if finding.reason != "missingFile":
        return "It is not in the library, so there is nothing to search for yet"
    if finding.upstream_id is None:
        return "Scan again first"
    if finding.availability == "unreleased":
        return "It is not out yet"
    if finding.acquisition != "none":
        return ACQUISITION_TEXT[finding.acquisition][0]
    return None


def _name(finding: Finding) -> str:
    if finding.kind == "episode":
        number = f"S{finding.season:02}E{finding.episode:02}"
        return f"{finding.group_title} - {number} - {finding.title}"
    return f"{finding.title} ({finding.year})" if finding.year else finding.title


class Searcher:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        client_factory: Callable[[Application], SearchClient] = (
            lambda app: SearchClient(app.base_url, app.api_key)
        ),
    ):
        self._sessions = sessions
        self._client_factory = client_factory
        self._lock = threading.Lock()  # one at a time, so two clicks can't both pass the checks

    def recover_interrupted(self) -> None:
        with self._sessions.begin() as session:
            session.execute(
                update(Action)
                .where(Action.status == "sending")
                .values(
                    status="unknown",
                    message="Harvestarr stopped while sending this, so it may have started",
                )
            )

    def search(self, finding_ids: list[int]) -> list[Action]:
        with self._lock:
            with self._sessions() as session:
                rows = session.execute(
                    select(Finding, Application)
                    .join(Application)
                    .where(Finding.id.in_(finding_ids))
                    .order_by(Finding.id)
                ).all()
            by_application: dict[int, tuple[Application, list[Finding]]] = {}
            for finding, application in rows:
                by_application.setdefault(application.id, (application, []))[1].append(finding)
            return [
                action
                for application, findings in by_application.values()
                for action in self._search_in(application, findings)
            ]

    def _search_in(self, application: Application, findings: list[Finding]) -> list[Action]:
        actions = []
        ready = []
        for finding in findings:
            if reason := self._refusal(application, finding):
                actions.append(self._record(application, finding, "refused", reason))
            else:
                ready.append(finding)
        if not ready:
            return actions
        with self._client_factory(application) as client:
            try:
                queue = open_for_search(client, application.kind)
            except UpstreamError as error:
                return actions + [
                    self._record(application, finding, "failed", redact(error)) for finding in ready
                ]
            for finding in ready:
                actions.append(self._search_one(client, application, finding, queue))
        return actions

    def _refusal(self, application: Application, finding: Finding) -> str | None:
        if not application.enabled or not application.allow_search:
            return f"Searches are turned off for {application.name}"
        if reason := blocked(finding):
            return reason
        with self._sessions() as session:
            recent = session.scalar(
                select(Action.id).where(
                    Action.application_id == application.id,
                    Action.finding_key == finding.key,
                    Action.status.in_(("sending", "sent", "unknown")),
                    Action.requested_at > utcnow() - COOLDOWN,
                )
            )
        return "It was searched for in the last 10 minutes" if recent else None

    def _search_one(self, client, application, finding, queue) -> Action:
        expected = {
            "title": finding.title,
            "tmdb": finding.external_ids.get("tmdb"),
            "tvdb": finding.external_ids.get("tvdbEpisode"),
            "number": (finding.season, finding.episode),
        }
        try:
            acquisition, evidence = queue.lookup(finding.upstream_id)
            reason = (
                evidence.value
                if acquisition != "none"
                else still_missing(client, application.kind, finding.upstream_id, expected)
            )
        except UpstreamError as error:
            return self._record(application, finding, "failed", redact(error))
        if reason:
            return self._record(application, finding, "refused", reason)

        # Written down before sending, so not even a crash can leave it unrecorded.
        action = self._record(application, finding, "sending", None)
        try:
            client.start_search(application.kind, finding.upstream_id)
            status, message = "sent", f"{application.name} is searching its indexers"
        except UnknownOutcomeError as error:
            status, message = "unknown", redact(error)
        except UpstreamError as error:
            status, message = "failed", redact(error)
        with self._sessions.begin() as session:
            action = session.get(Action, action.id)
            action.status, action.message = status, message
        logger.info("Search for %s: %s", action.title, status)
        return action

    def _record(
        self, application: Application, finding: Finding, status: str, message: str | None
    ) -> Action:
        action = Action(
            application_id=application.id,
            application_name=application.name,
            finding_key=finding.key,
            title=_name(finding),
            kind="search",
            status=status,
            message=message,
            requested_at=utcnow(),
        )
        with self._sessions.begin() as session:
            session.add(action)
        return action
