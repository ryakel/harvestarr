"""What Harvestarr asks of an application: rechecked first, always recorded.

A user starts each one, except for series with a stream they set to automatic: imports, and
searches if they turned those on too.
"""

import logging
import threading
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy import and_, bindparam, exists, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from .core.redaction import redact
from .core.time import utcnow
from .database.models import (
    ALL_MOVIES,
    Action,
    Application,
    Download,
    Exclusion,
    Finding,
    Stream,
    UtcDateTime,
)
from .integrations.arr import ACQUISITION_TEXT
from .integrations.client import NotFoundError, UpstreamError
from .integrations.releases import Release, identify
from .integrations.search import (
    SearchClient,
    UnknownOutcomeError,
    open_for_search,
    search_result,
    search_running,
    still_missing,
)

logger = logging.getLogger(__name__)
# A search takes a while to show up in the queue. Until then only we know about it.
COOLDOWN = timedelta(minutes=10)
FOLLOW_FOR = timedelta(hours=1)  # how long to ask how a search ended
ACTIVE_DOWNLOAD = ("queued", "downloading", "importing", "ready")


# The time is read each time a query runs, not when this module loads.
_now = bindparam("now", callable_=utcnow, type_=UtcDateTime())
in_force = or_(Exclusion.until.is_(None), Exclusion.until > _now)  # not a snooze that ended
_group_excluded = exists().where(
    Exclusion.application_id == Finding.application_id,
    Exclusion.scope == "group",
    Exclusion.key == Finding.group_key,
    in_force,
)
_item_excluded = exists().where(
    Exclusion.application_id == Finding.application_id,
    Exclusion.scope == "item",
    Exclusion.key == Finding.key,
    in_force,
)
excluded = or_(_item_excluded, _group_excluded)
stream_covers = and_(
    Stream.application_id == Finding.application_id,
    or_(
        Stream.series_key == Finding.group_key,
        and_(Finding.kind == "movie", Stream.series_key == ALL_MOVIES),
    ),
)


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


def item_name(finding: Finding) -> str:
    if finding.kind == "episode":
        number = f"S{finding.season:02}E{finding.episode:02}"
        return f"{finding.group_title} - {number} - {finding.title}"
    return f"{finding.title} ({finding.year})" if finding.year else finding.title


def record(
    sessions: sessionmaker[Session],
    application: Application,
    key: str,
    title: str,
    status: str,
    message: str | None,
    kind: str,
    release_title: str | None = None,
    automatic: bool = False,
) -> Action:
    action = Action(
        application_id=application.id,
        application_name=application.name,
        finding_key=key,
        title=title,
        kind=kind,
        release_title=release_title,
        status=status,
        message=message,
        requested_at=utcnow(),
        automatic=automatic,
    )
    with sessions.begin() as session:
        session.add(action)
    return action


def send(
    sessions: sessionmaker[Session],
    application: Application,
    key: str,
    title: str,
    start: Callable[[], tuple[bool, str]],
    kind: str,
    release_title: str | None = None,
    automatic: bool = False,
) -> Action:
    """Do it, once, and record what came of it."""
    # Written down before sending, so not even a crash can leave it unrecorded.
    action = record(
        sessions, application, key, title, "sending", None, kind, release_title, automatic
    )
    try:
        taken, message = start()
        status = "sent" if taken else "refused"
    except UnknownOutcomeError as error:
        status, message = "unknown", str(error)
    except UpstreamError as error:
        status, message = "failed", str(error)
    with sessions.begin() as session:
        action = session.get(Action, action.id)
        action.status, action.message = status, redact(message)
    logger.info("%s for %s: %s", action.kind.capitalize(), action.title, status)
    return action


class Searcher:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        client_factory: Callable[[Application], SearchClient] = (
            lambda app: SearchClient(app.base_url, app.api_key)
        ),
        import_series: frozenset[str] = frozenset(),
    ):
        self._sessions = sessions
        self._import_series = import_series
        self._client_factory = client_factory
        self.lock = threading.Lock()  # one at a time, so two clicks can't both pass the checks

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

    def search(self, finding_ids: list[int], automatic: bool = False) -> list[Action]:
        with self.lock:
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
                for action in self._search_in(application, findings, automatic)
            ]

    def grab(self, finding_id: int, release: Release) -> Action | None:
        """Hand a release the user picked to the application that wants it."""
        with self.lock:
            with self._sessions() as session:
                row = session.execute(
                    select(Finding, Application).join(Application).where(Finding.id == finding_id)
                ).first()
            if row is None:
                return None
            finding, application = row
            if reason := self.refusal(application, finding, "grab"):
                return self._record(application, finding, "refused", reason, "grab", release.title)
            with self._client_factory(application) as client:
                try:
                    queue = open_for_search(client, application.kind)
                    reason = self.live_refusal(client, application, finding, queue)
                    if reason is None and search_running(
                        client, application.kind, finding.upstream_id
                    ):
                        reason = f"{application.name} is still searching for it. Try again shortly"
                    if reason is None:
                        match, _ = identify(
                            client, application.kind, release.title, finding.upstream_id
                        )
                        if match != "exact":
                            reason = f"{application.name} would take this for something else"
                except UpstreamError as error:
                    return self._record(
                        application, finding, "failed", redact(error), "grab", release.title
                    )
                if reason:
                    return self._record(
                        application, finding, "refused", reason, "grab", release.title
                    )
                return self.send(
                    application,
                    finding,
                    lambda: client.push_release(release),
                    "grab",
                    release.title,
                )

    def _search_in(
        self, application: Application, findings: list[Finding], automatic: bool
    ) -> list[Action]:
        def record(finding: Finding, status: str, message: str) -> Action:
            return self._record(application, finding, status, message, automatic=automatic)

        actions = []
        ready = []
        for finding in findings:
            if reason := self.refusal(application, finding, "search"):
                actions.append(record(finding, "refused", reason))
            else:
                ready.append(finding)
        if not ready:
            return actions
        with self._client_factory(application) as client:
            try:
                queue = open_for_search(client, application.kind)
            except UpstreamError as error:
                return actions + [record(finding, "failed", redact(error)) for finding in ready]
            for finding in ready:
                actions.append(self._search_one(client, application, finding, queue, automatic))
        return actions

    def out_of_scope(self, finding: Finding) -> str | None:
        """The administrator's limit on imports. Nothing in the interface can widen it."""
        if self._import_series and finding.group_key not in self._import_series:
            what = "movies" if finding.kind == "movie" else "this series"
            return f"HARVESTARR_IMPORT_SERIES does not include {what}"
        return None

    def refusal(self, application: Application, finding: Finding, kind: str) -> str | None:
        """What we already know against it. `kind` is search, grab or import."""
        allowed = application.allow_import if kind == "import" else application.allow_search
        if not application.enabled or not allowed:
            what = "Imports" if kind == "import" else "Searches"
            return f"{what} are turned off for {application.name}"
        if kind == "import" and (reason := self.out_of_scope(finding)):
            return reason
        if reason := blocked(finding):
            return reason
        # The application itself guards against a grab right after a search: it is asked whether
        # the search is still running, and it knows what that search grabbed.
        kinds = ("search", "grab", "import") if kind == "search" else ("grab", "import")
        with self._sessions() as session:
            if session.scalar(
                select(Download.id).where(
                    Download.finding_id == finding.id, Download.status.in_(ACTIVE_DOWNLOAD)
                )
            ):
                return "Harvestarr is already downloading it"
            recent = session.scalar(
                select(Action.id).where(
                    Action.application_id == application.id,
                    Action.finding_key == finding.key,
                    Action.kind.in_(kinds),
                    Action.status.in_(("sending", "sent", "unknown")),
                    Action.requested_at > utcnow() - COOLDOWN,
                )
            )
        return "This was already done in the last 10 minutes" if recent else None

    @staticmethod
    def live_refusal(
        client, application: Application, finding: Finding, queue, automatic: bool = False
    ) -> str | None:
        """What the application says right now, against what the last scan said."""
        acquisition, evidence = queue.lookup(finding.upstream_id)
        if acquisition != "none":
            return evidence.value
        expected = Searcher.expected(finding)
        return still_missing(client, application.kind, finding.upstream_id, expected, automatic)

    @staticmethod
    def expected(finding: Finding) -> dict:
        """What the application must still say of an item for it to be the same one."""
        return {
            "title": finding.title,
            "tmdb": finding.external_ids.get("tmdb"),
            "tvdb": finding.external_ids.get("tvdbEpisode"),
            "number": (finding.season, finding.episode),
        }

    def _search_one(self, client, application, finding, queue, automatic) -> Action:
        try:
            reason = self.live_refusal(client, application, finding, queue, automatic)
        except UpstreamError as error:
            return self._record(application, finding, "failed", redact(error), automatic=automatic)
        if reason:
            return self._record(application, finding, "refused", reason, automatic=automatic)

        command_id: int | None = None

        def start() -> tuple[bool, str]:
            nonlocal command_id
            command_id = client.start_search(application.kind, finding.upstream_id)
            return True, f"{application.name} is searching its indexers"

        action = self.send(application, finding, start, automatic=automatic)
        with self._sessions.begin() as session:
            action = session.get(Action, action.id)
            action.command_id = command_id
        return action

    def follow_up(self) -> None:
        """Find out how the searches we started have ended. Only reads."""
        with self._sessions() as session:
            rows = session.execute(
                select(Action, Application).join(Application).where(Action.command_id.is_not(None))
            ).all()
        unreachable = set()
        for action, application in rows:
            grabbed, done = None, True
            if application.enabled and action.requested_at > utcnow() - FOLLOW_FOR:
                if application.id in unreachable:
                    continue
                try:
                    with self._client_factory(application) as client:
                        done, grabbed = search_result(client, application.kind, action.command_id)
                except NotFoundError:
                    pass  # forgotten, so there is nothing more to learn
                except UpstreamError:
                    unreachable.add(application.id)
                    continue
            if not done:
                continue
            if grabbed:
                what = "1 release" if grabbed == 1 else f"{grabbed} releases"
                message = f"{application.name} sent {what} to its download client"
            elif grabbed == 0:
                message = (
                    f"{application.name} searched, but downloaded nothing. "
                    "Its own Interactive Search shows what there was, and why not"
                )
            else:
                message = f"{application.name} did not say how the search ended"
            with self._sessions.begin() as session:
                session.execute(
                    update(Action)
                    .where(Action.id == action.id)
                    .values(command_id=None, grabbed=grabbed, message=message)
                )

    def send(
        self,
        application: Application,
        finding: Finding,
        start: Callable[[], tuple[bool, str]],
        kind: str = "search",
        release_title: str | None = None,
        automatic: bool = False,
    ) -> Action:
        return send(
            self._sessions,
            application,
            finding.key,
            item_name(finding),
            start,
            kind,
            release_title,
            automatic,
        )

    def _record(
        self,
        application: Application,
        finding: Finding,
        status: str,
        message: str | None,
        kind: str = "search",
        release_title: str | None = None,
        automatic: bool = False,
    ) -> Action:
        return record(
            self._sessions,
            application,
            finding.key,
            item_name(finding),
            status,
            message,
            kind,
            release_title,
            automatic,
        )
