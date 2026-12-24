from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import AwareDatetime, Field
from sqlalchemy import Select, and_, case, delete, exists, false, func, or_, select, true
from sqlalchemy.orm import Session

from ..actions import ACTIVE_DOWNLOAD, blocked, in_force, stream_covers
from ..actions import excluded as excluded_now
from ..core.time import utcnow
from ..database.models import (
    Application,
    Download,
    Exclusion,
    Finding,
    MediaGroup,
    Stream,
    UtcDateTime,
)
from ..requests import requesters
from .deps import ApiModel, Db

router = APIRouter(tags=["wanted"])


class EvidenceOut(ApiModel):
    label: str
    value: str
    verdict: str


class FindingOut(ApiModel):
    id: int
    application_id: int
    application_name: str
    application_kind: str
    kind: str
    group_key: str | None
    group_title: str | None
    title: str
    year: int | None
    season: int | None
    episode: int | None
    release_date: datetime | None
    reason: str
    explanation: str
    monitored: bool
    availability: str
    acquisition: str
    identity_confirmed: bool
    evidence: list[EvidenceOut]
    external_ids: dict[str, int | str]
    first_seen_at: datetime
    last_seen_at: datetime
    excluded: bool
    snoozed_until: datetime | None  # when it comes back, if it was not excluded for good
    can_search: bool
    can_stream: bool
    downloading: bool  # by Harvestarr itself
    link: str | None  # to its page in the application
    requested_by: list[str]  # in Seerr


class Page[T](ApiModel):
    page: int
    page_size: int
    sort_key: str
    sort_direction: str
    total_records: int
    records: list[T]


class CollectionOut(ApiModel):
    key: str
    application_id: int
    application_name: str
    title: str
    monitored: bool
    total: int
    owned: int
    excluded: bool
    snoozed_until: datetime | None
    missing: list[FindingOut]


class SummaryOut(ApiModel):
    """Counts of what each page shows by default."""

    movies: int
    episodes: int
    collections: int


_downloading = exists().where(
    Download.finding_id == Finding.id, Download.status.in_(ACTIVE_DOWNLOAD)
)
_has_stream = exists().where(stream_covers, Stream.enabled)
_collection_exclusion = and_(
    Exclusion.application_id == MediaGroup.application_id,
    Exclusion.scope == "group",
    Exclusion.key == MediaGroup.key,
    in_force,
)
_collection_excluded = exists().where(_collection_exclusion)
_FOR_GOOD = datetime(9999, 1, 1, tzinfo=UTC)
_last_exclusion = func.max(func.coalesce(Exclusion.until, _FOR_GOOD), type_=UtcDateTime())
# An item can be excluded by itself and through its group. The one that lasts longest counts.
_hidden_until = (
    select(_last_exclusion)
    .where(
        Exclusion.application_id == Finding.application_id,
        or_(
            and_(Exclusion.scope == "item", Exclusion.key == Finding.key),
            and_(Exclusion.scope == "group", Exclusion.key == Finding.group_key),
        ),
        in_force,
    )
    .correlate(Finding)
    .scalar_subquery()
)
_collection_hidden_until = (
    select(_last_exclusion).where(_collection_exclusion).correlate(MediaGroup).scalar_subquery()
)


def _snoozed_until(hidden_until: datetime | None) -> datetime | None:
    return None if hidden_until == _FOR_GOOD else hidden_until


SORTS = {
    "title": [Finding.sort_title, Finding.season, Finding.episode],
    "episodeTitle": [func.lower(Finding.title)],
    "episode": [Finding.season, Finding.episode, Finding.sort_title],
    "year": [Finding.year, Finding.sort_title],
    "releaseDate": [Finding.release_date, Finding.sort_title],
    "groupTitle": [func.lower(Finding.group_title), Finding.year],
    "firstSeenAt": [Finding.first_seen_at, Finding.sort_title],
}

Filter = Literal["wanted", "monitored", "unmonitored", "upcoming", "attention", "excluded", "all"]
# What the user can act on: they want it and it is out.
_wanted = and_(Finding.monitored, Finding.availability == "available")
FILTERS = {
    "wanted": and_(~excluded_now, _wanted),
    "monitored": and_(~excluded_now, Finding.monitored),
    "unmonitored": and_(~excluded_now, ~Finding.monitored),
    "upcoming": and_(~excluded_now, Finding.availability != "available"),
    "attention": and_(
        ~excluded_now,
        or_(
            Finding.acquisition.in_(("importFailed", "downloadFailed", "unknown")),
            ~Finding.identity_confirmed,
        ),
    ),
    "excluded": excluded_now,
    "all": true(),
}


KINDS = ("movie", "episode")


def _open(*kinds: str) -> Select:
    """Everything still missing, of these kinds or of any."""
    return (
        select(
            Finding,
            Application.name.label("application_name"),
            Application.kind.label("application_kind"),
            func.coalesce(Application.external_url, Application.base_url).label("address"),
            _hidden_until.label("hidden_until"),
            and_(Application.enabled, Application.allow_search).label("allow_search"),
            and_(Application.enabled, Application.allow_import, _has_stream).label("allow_stream"),
            _downloading.label("downloading"),
        )
        .join(Application)
        .where(Finding.kind.in_(kinds or KINDS), Finding.resolved_at.is_(None))
    )


def _finding_out(row, asked: Callable[[Finding], list[str]]) -> FindingOut:
    finding, name, kind, address, hidden_until, allow_search, allow_stream, downloading = row
    free = blocked(finding) is None and not downloading
    values = {column.name: getattr(finding, column.name) for column in Finding.__table__.columns}
    return FindingOut(
        **values,
        application_name=name,
        application_kind=kind,
        excluded=hidden_until is not None,
        snoozed_until=_snoozed_until(hidden_until),
        can_search=bool(allow_search) and free,
        can_stream=bool(allow_stream) and free,
        downloading=bool(downloading),
        link=f"{address}/{finding.page}" if finding.page else None,
        requested_by=asked(finding),
    )


def _findings_out(db: Session, statement: Select) -> list[FindingOut]:
    asked = requesters(db)
    return [_finding_out(row, asked) for row in db.execute(statement)]


def findings_out(db: Session, condition) -> list[FindingOut]:
    return _findings_out(db, _open().where(condition))


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _page(
    db: Session,
    kind: str,
    page: int,
    page_size: int,
    sort_key: str,
    sort_direction: str,
    filter_: str,
    query: str,
    specials: bool,
) -> Page[FindingOut]:
    if sort_key not in SORTS:
        raise HTTPException(400, f"Cannot sort by {sort_key}. Use one of: {', '.join(SORTS)}")
    statement = _open(kind).where(FILTERS[filter_])
    if query:
        pattern = f"%{_escape_like(query)}%"
        statement = statement.where(
            or_(
                Finding.title.ilike(pattern, escape="\\"),
                Finding.group_title.ilike(pattern, escape="\\"),
            )
        )
    if not specials:
        statement = statement.where(or_(Finding.season.is_(None), Finding.season > 0))
    total = db.scalar(select(func.count()).select_from(statement.subquery()))
    descending = sort_direction == "descending"
    first, *rest = SORTS[sort_key]
    # Unknown values go last in both directions; ties always read top to bottom.
    order = [
        case((first.is_(None), 1), else_=0),
        first.desc() if descending else first.asc(),
        *rest,
        Finding.id,
    ]
    statement = statement.order_by(*order).offset((page - 1) * page_size).limit(page_size)
    return Page(
        page=page,
        page_size=page_size,
        sort_key=sort_key,
        sort_direction=sort_direction,
        total_records=total,
        records=_findings_out(db, statement),
    )


PageNo = Annotated[int, Query(ge=1, le=1_000_000)]
PageSize = Annotated[int, Query(alias="pageSize", ge=1, le=500)]
SortKey = Annotated[str, Query(alias="sortKey")]
Direction = Annotated[Literal["ascending", "descending"], Query(alias="sortDirection")]


@router.get("/wanted/movie")
def wanted_movies(
    db: Db,
    page: PageNo = 1,
    page_size: PageSize = 20,
    sort_key: SortKey = "title",
    sort_direction: Direction = "ascending",
    filter: Filter = "wanted",
    query: str = "",
) -> Page[FindingOut]:
    return _page(
        db, "movie", page, page_size, sort_key, sort_direction, filter, query.strip(), True
    )


@router.get("/wanted/episode")
def wanted_episodes(
    db: Db,
    page: PageNo = 1,
    page_size: PageSize = 20,
    sort_key: SortKey = "releaseDate",
    sort_direction: Direction = "descending",
    filter: Filter = "wanted",
    query: str = "",
    specials: bool = True,
) -> Page[FindingOut]:
    return _page(
        db, "episode", page, page_size, sort_key, sort_direction, filter, query.strip(), specials
    )


LONGEST_CALENDAR = timedelta(days=62)


@router.get("/calendar")
def calendar(
    db: Db, start: AwareDatetime, end: AwareDatetime, filter: Filter = "monitored"
) -> list[FindingOut]:
    """What came out, or will, from ``start`` until ``end`` and has not arrived.

    Movie dates are whole days, at midnight UTC. Air dates are moments.
    """
    if not timedelta() < end - start <= LONGEST_CALENDAR:
        raise HTTPException(400, f"Ask for 1 to {LONGEST_CALENDAR.days} days")
    return _findings_out(
        db,
        _open()
        .where(FILTERS[filter], Finding.release_date >= start, Finding.release_date < end)
        .order_by(
            Finding.release_date, Finding.sort_title, Finding.season, Finding.episode, Finding.id
        ),
    )


_incomplete = and_(
    MediaGroup.kind == "collection", MediaGroup.owned > 0, MediaGroup.owned < MediaGroup.total
)
COLLECTION_FILTERS = {
    "monitored": and_(~_collection_excluded, MediaGroup.monitored),
    "unmonitored": and_(~_collection_excluded, ~MediaGroup.monitored),
    "all": ~_collection_excluded,
    "excluded": _collection_excluded,
}


@router.get("/wanted/collection")
def wanted_collections(
    db: Db, filter: Literal["monitored", "unmonitored", "all", "excluded"] = "all"
) -> list[CollectionOut]:
    """Collections with at least one movie owned and at least one missing."""
    groups = db.execute(
        select(MediaGroup, Application.name, _collection_hidden_until)
        .join(Application)
        .where(_incomplete, COLLECTION_FILTERS[filter])
        .order_by(MediaGroup.sort_title, MediaGroup.id)
    ).all()
    missing: dict[tuple[int, str], list[FindingOut]] = {}
    for finding in _findings_out(db, _open("movie").order_by(Finding.year, Finding.sort_title)):
        missing.setdefault((finding.application_id, finding.group_key), []).append(finding)
    return [
        CollectionOut(
            key=group.key,
            application_id=group.application_id,
            application_name=name,
            title=group.title,
            monitored=group.monitored,
            total=group.total,
            owned=group.owned,
            excluded=hidden_until is not None,
            snoozed_until=_snoozed_until(hidden_until),
            missing=missing.get((group.application_id, group.key), []),
        )
        for group, name, hidden_until in groups
    ]


@router.get("/wanted/summary")
def summary(db: Db) -> SummaryOut:
    def count(kind: str) -> int:
        return db.scalar(
            select(func.count())
            .select_from(Finding)
            .where(Finding.kind == kind, Finding.resolved_at.is_(None), FILTERS["wanted"])
        )

    return SummaryOut(
        movies=count("movie"),
        episodes=count("episode"),
        collections=db.scalar(
            select(func.count())
            .select_from(MediaGroup)
            .where(_incomplete, COLLECTION_FILTERS["all"])
        ),
    )


class ItemsIn(ApiModel):
    finding_ids: Annotated[list[int], Field(max_length=500)] = []
    groups: Annotated[list[tuple[int, str]], Field(max_length=500)] = []  # (application id, key)


class ExcludeIn(ItemsIn):
    days: Annotated[int, Field(ge=1, le=365)] | None = None  # to snooze instead


@router.post("/exclusion", status_code=204)
def exclude(body: ExcludeIn, db: Db) -> None:
    """Exclude findings or whole collections/series, for good or for some days.

    What is already excluded for good stays that way.
    """
    now = utcnow()
    until = now + timedelta(days=body.days) if body.days else None
    db.execute(delete(Exclusion).where(Exclusion.until <= now))
    wanted: dict[tuple[int, str, str], str] = {}
    for finding in db.scalars(select(Finding).where(Finding.id.in_(body.finding_ids))):
        wanted[(finding.application_id, "item", finding.key)] = finding.title
    for application_id, key in body.groups:
        group = db.scalar(
            select(MediaGroup).where(
                MediaGroup.application_id == application_id, MediaGroup.key == key
            )
        )
        if group is None:
            raise HTTPException(404, "No such collection or series")
        wanted[(application_id, "group", key)] = group.title
    for (application_id, scope, key), title in wanted.items():
        present = db.scalar(
            select(Exclusion).where(
                Exclusion.application_id == application_id,
                Exclusion.scope == scope,
                Exclusion.key == key,
            )
        )
        if present is None:
            db.add(
                Exclusion(
                    application_id=application_id,
                    scope=scope,
                    key=key,
                    title=title,
                    created_at=now,
                    until=until,
                )
            )
        elif present.until is not None:
            present.until = until
    db.commit()


@router.post("/exclusion/remove", status_code=204)
def include(body: ItemsIn, db: Db) -> None:
    """Undo exclusions.

    Restoring an item hidden by its group lifts the group's exclusion, since
    nothing else would bring the item back.
    """
    conditions = [false()]
    for finding in db.scalars(select(Finding).where(Finding.id.in_(body.finding_ids))):
        mine = Exclusion.application_id == finding.application_id
        conditions.append(and_(mine, Exclusion.scope == "item", Exclusion.key == finding.key))
        if finding.group_key:
            conditions.append(
                and_(mine, Exclusion.scope == "group", Exclusion.key == finding.group_key)
            )
    for application_id, key in body.groups:
        conditions.append(
            and_(
                Exclusion.application_id == application_id,
                Exclusion.scope == "group",
                Exclusion.key == key,
            )
        )
    for row in db.scalars(select(Exclusion).where(or_(*conditions))):
        db.delete(row)
    db.commit()
