"""What people asked for in Seerr, and what became of it."""

import logging
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import timedelta
from typing import Literal

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, sessionmaker

from .core.redaction import redact
from .core.time import utcnow
from .database.models import (
    Application,
    Finding,
    LibraryItem,
    MediaGroup,
    MediaRequest,
    Seerr,
)
from .integrations.client import UpstreamError
from .integrations.seerr import SeerrClient, check_seerr, read_requests, read_title

logger = logging.getLogger(__name__)
RETRY_AFTER_FAILURE = timedelta(minutes=5)
TITLES_PER_PASS = 25
GIVE_UP_AFTER = 3  # titles in a row that could not be looked up


def default_client(seerr: Seerr) -> SeerrClient:
    return SeerrClient(seerr.base_url, seerr.api_key, attempts=1, timeout=30)


class RequestReader:
    """Copies the requests from Seerr now and then. Runs in the scheduler's thread."""

    def __init__(
        self,
        sessions: sessionmaker[Session],
        interval: Callable[[], timedelta],
        client_factory: Callable[[Seerr], SeerrClient] = default_client,
    ):
        self._sessions = sessions
        self._interval = interval
        self._client_factory = client_factory
        self._due = 0.0  # on the monotonic clock
        self._untitled: set[int] = set()  # those whose title could not be found

    def request(self) -> None:
        """Read again on the next pass."""
        self._due = 0.0

    def run_if_due(self) -> None:
        with self._sessions() as session:
            seerr = session.get(Seerr, 1)
        if seerr is None:
            return
        if time.monotonic() >= self._due:
            # Set first, so that a request made during the read is not lost.
            self._due = time.monotonic() + self._interval().total_seconds()
            if not self._read(seerr):
                retry = min(self._interval(), RETRY_AFTER_FAILURE)
                self._due = min(self._due, time.monotonic() + retry.total_seconds())
                return
        self._look_up_titles(seerr)

    def _current(self, session: Session, seerr: Seerr) -> Seerr | None:
        """The connection, unless the user has changed it since we started."""
        now = session.get(Seerr, 1)
        same = now and (now.base_url, now.api_key) == (seerr.base_url, seerr.api_key)
        return now if same else None

    def _read(self, seerr: Seerr) -> bool:
        try:
            with self._client_factory(seerr) as client:
                version = check_seerr(client)
                drafts = [draft for draft in read_requests(client) if draft.status != "declined"]
        except Exception as error:
            if isinstance(error, UpstreamError):
                message = redact(error)
                logger.warning("Reading Seerr failed: %s", message)
            else:
                logger.exception("Reading Seerr failed")
                message = "Unexpected error; see the log"
            with self._sessions.begin() as session:
                if current := self._current(session, seerr):
                    current.last_error = message
            return False
        self._untitled.clear()
        with self._sessions.begin() as session:
            current = self._current(session, seerr)
            if current is None:
                return False
            stored = {row.id: row for row in session.scalars(select(MediaRequest))}
            for draft in drafts:
                row = stored.pop(draft.id, None)
                if row is not None and (row.kind, row.tmdb_id) != (draft.kind, draft.tmdb_id):
                    row.title = row.year = None
                if row is None:
                    row = MediaRequest(id=draft.id)
                    session.add(row)
                values = asdict(draft)
                # Seerr can lack the TVDB id that the title brought.
                values["tvdb_id"] = draft.tvdb_id or (row.tvdb_id if row.title else None)
                for name, value in values.items():
                    setattr(row, name, value)
            for row in stored.values():
                session.delete(row)
            current.version = version
            current.last_success_at = utcnow()
            current.last_error = None
        logger.info("Read %d requests from Seerr", len(drafts))
        return True

    def _look_up_titles(self, seerr: Seerr) -> None:
        with self._sessions() as session:
            wanted = session.execute(
                select(MediaRequest.kind, MediaRequest.tmdb_id, func.max(MediaRequest.id))
                .where(MediaRequest.title.is_(None), MediaRequest.id.not_in(self._untitled))
                .group_by(MediaRequest.kind, MediaRequest.tmdb_id)
                .order_by(func.min(MediaRequest.settled), func.max(MediaRequest.id).desc())
                .limit(TITLES_PER_PASS)
            ).all()
        if not wanted:
            return
        failures = 0
        with self._client_factory(seerr) as client:
            for kind, tmdb_id, _newest in wanted:
                try:
                    found = read_title(client, kind, tmdb_id)
                    failures = 0
                except UpstreamError as error:
                    logger.info("No title for %s %d: %s", kind, tmdb_id, redact(error))
                    found = None
                    failures += 1
                with self._sessions.begin() as session:
                    if self._current(session, seerr) is None:
                        return
                    rows = session.scalars(
                        select(MediaRequest).where(
                            MediaRequest.kind == kind, MediaRequest.tmdb_id == tmdb_id
                        )
                    ).all()
                    for row in rows:
                        if found is None:
                            self._untitled.add(row.id)
                            continue
                        row.title, row.year = found.title, found.year
                        row.tvdb_id = row.tvdb_id or found.tvdb_id
                if failures == GIVE_UP_AFTER:
                    # Seerr or TMDB is having trouble. Leave the rest until the next read.
                    with self._sessions() as session:
                        self._untitled.update(
                            session.scalars(
                                select(MediaRequest.id).where(MediaRequest.title.is_(None))
                            )
                        )
                    return


State = Literal[
    "pending", "failed", "missing", "upcoming", "untracked", "unclear", "unknown", "arrived"
]


@dataclass(frozen=True)
class Outcome:
    state: State
    explanation: str
    missing: int = 0  # released episodes without a file
    finding_id: int | None = None  # the missing movie


@dataclass
class _Holding:
    """What one application has of something."""

    app: str
    complete: bool
    missing: int = 0
    upcoming: int = 0
    unknown_seasons: list[int] = field(default_factory=list)
    finding: Finding | None = None


def _names(items: list[str]) -> str:
    return " and ".join(items) if len(items) < 3 else f"{', '.join(items[:-1])} and {items[-1]}"


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


class Outcomes:
    """Works out what became of requests. Reads what it needs once, for all of them."""

    def __init__(self, session: Session, requests: list[MediaRequest]):
        open_ = [request for request in requests if not request.settled]
        self._apps = {app.id: app for app in session.scalars(select(Application))}
        self._movies: dict[int, list[_Holding]] = defaultdict(list)
        self._series: dict[int, list[tuple[Application, dict, list[int] | None]]] = defaultdict(
            list
        )
        movies = {request.tmdb_id for request in open_ if request.kind == "movie"}
        series = {f"tvdb-series:{r.tvdb_id}" for r in open_ if r.kind == "tv" and r.tvdb_id}
        if movies:
            self._load_movies(session, movies)
        if series:
            self._load_series(session, series)

    def _load_movies(self, session: Session, tmdb_ids: set[int]) -> None:
        keys = {f"tmdb:{tmdb_id}": tmdb_id for tmdb_id in tmdb_ids}
        owned = select(LibraryItem).where(
            LibraryItem.kind == "movie", LibraryItem.owned > 0, LibraryItem.key.in_(keys)
        )
        for item in session.scalars(owned):
            app = self._apps[item.application_id]
            self._movies[keys[item.key]].append(_Holding(app.name, complete=True))
        findings = select(Finding).where(
            Finding.kind == "movie",
            Finding.resolved_at.is_(None),
            Finding.reason == "missingFile",  # others are not in the library at all
            Finding.key.in_(keys),
        )
        for finding in session.scalars(findings):
            app = self._apps[finding.application_id]
            self._movies[keys[finding.key]].append(
                _Holding(app.name, complete=False, finding=finding)
            )

    def _load_series(self, session: Session, keys: set[str]) -> None:
        released = func.sum(case((Finding.availability == "available", 1), else_=0))
        counts: dict[tuple[int, str], dict[int, tuple[int, int]]] = defaultdict(dict)
        for app_id, key, season, total, out in session.execute(
            select(
                Finding.application_id, Finding.group_key, Finding.season, func.count(), released
            )
            .where(
                Finding.kind == "episode",
                Finding.resolved_at.is_(None),
                Finding.group_key.in_(keys),
            )
            .group_by(Finding.application_id, Finding.group_key, Finding.season)
        ):
            counts[app_id, key][season] = (out, total - out)
        groups = select(MediaGroup).where(MediaGroup.kind == "series", MediaGroup.key.in_(keys))
        for group in session.scalars(groups):
            tvdb_id = int(group.key.rpartition(":")[2])
            self._series[tvdb_id].append(
                (
                    self._apps[group.application_id],
                    counts[group.application_id, group.key],
                    group.seasons,
                )
            )

    def _holdings(self, request: MediaRequest) -> list[_Holding]:
        if request.kind == "movie":
            return self._movies.get(request.tmdb_id, [])
        holdings = []
        for app, counts, known in self._series.get(request.tvdb_id or 0, []):
            asked = request.seasons or [season for season in counts if season > 0]
            missing = sum(counts.get(season, (0, 0))[0] for season in asked)
            upcoming = sum(counts.get(season, (0, 0))[1] for season in asked)
            unknown = [s for s in request.seasons if known is not None and s not in known]
            complete = not (missing or upcoming or unknown)
            holdings.append(_Holding(app.name, complete, missing, upcoming, unknown))
        return holdings

    def of(self, request: MediaRequest) -> Outcome:
        if request.settled:
            return Outcome("arrived", "Seerr has this as done.")
        thing = "movie" if request.kind == "movie" else "series"
        holdings = self._holdings(request)
        having = [holding.app for holding in holdings if holding.complete]
        lacking = [holding for holding in holdings if not holding.complete]
        # Any copy answers an ordinary request. Only one in every application proves a 4K one.
        if having and not (request.is_4k and lacking):
            if request.is_4k:
                return Outcome(
                    "unclear",
                    f"{_names(having)} has it, but Harvestarr can't tell whether that is the 4K "
                    "version. Seerr says it isn't.",
                )
            return Outcome(
                "arrived", f"{_names(having)} has it, but Seerr hasn't noticed that yet."
            )
        if request.status == "pending":
            return Outcome("pending", "Someone has to approve or decline this in Seerr first.")
        if lacking:
            return self._lacking(request, lacking)
        kind = "radarr" if request.kind == "movie" else "sonarr"
        apps = [app for app in self._apps.values() if app.kind == kind and app.enabled]
        name = kind.capitalize()
        if request.status == "failed":
            return Outcome(
                "failed", f"Seerr could not pass this on to {name}. Open it in Seerr and retry it."
            )
        if not apps:
            return Outcome("unknown", f"No {name} is connected, so Harvestarr can't check this.")
        if thing == "series" and not request.tvdb_id:
            return Outcome("unknown", "Seerr gave no TVDB ID, so Harvestarr can't find it.")
        # Before the first scan with this version, nothing says which movies have a file.
        late = [
            app.name
            for app in apps
            if app.library_size is None
            or app.last_success_at is None
            or app.last_success_at < request.updated_at
        ]
        if late:
            return Outcome(
                "unknown", f"Harvestarr has not scanned {_names(late)} since this last changed."
            )
        return Outcome(
            "untracked",
            f"Seerr approved this, but {_names([app.name for app in apps])} doesn't have the "
            f"{thing}. It was removed there or never arrived. Add it there, or ask again in Seerr.",
        )

    @staticmethod
    def _lacking(request: MediaRequest, lacking: list[_Holding]) -> Outcome:
        if request.kind == "movie":
            finding = lacking[0].finding
            released = finding.availability == "available"
            return Outcome(
                "missing" if released else "upcoming",
                f"{lacking[0].app} has the movie, but no file for it.",
                finding_id=finding.id,
            )
        worst = max(lacking, key=lambda holding: (holding.missing, holding.upcoming))
        parts = []
        if worst.missing:
            parts.append(f"{_count(worst.missing, 'released episode')} missing")
        if worst.upcoming:
            parts.append(f"{_count(worst.upcoming, 'episode')} not aired yet")
        if worst.unknown_seasons:
            seasons = _names([str(season) for season in worst.unknown_seasons])
            parts.append(f"no episodes known yet for season {seasons}")
        return Outcome(
            "missing" if worst.missing else "upcoming",
            f"{worst.app} has the series: {', '.join(parts)}.",
            missing=worst.missing,
        )


def requesters(session: Session) -> Callable[[Finding], list[str]]:
    """Who asked for an item, in the order they did."""
    movies: dict[str, list[str]] = defaultdict(list)
    series: dict[str, list[tuple[list[int], str]]] = defaultdict(list)
    for kind, tmdb_id, tvdb_id, seasons, name in session.execute(
        select(
            MediaRequest.kind,
            MediaRequest.tmdb_id,
            MediaRequest.tvdb_id,
            MediaRequest.seasons,
            MediaRequest.requested_by,
        ).order_by(MediaRequest.requested_at, MediaRequest.id)
    ):
        if kind == "movie":
            movies[f"tmdb:{tmdb_id}"].append(name)
        elif tvdb_id:
            series[f"tvdb-series:{tvdb_id}"].append((seasons, name))

    def of(finding: Finding) -> list[str]:
        if finding.kind == "movie":
            names = movies.get(finding.key, [])
        else:
            names = [
                name
                for seasons, name in series.get(finding.group_key or "", [])
                if finding.season in seasons or (not seasons and finding.season)
            ]
        return list(dict.fromkeys(names))

    return of
