from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import Field
from sqlalchemy import Select, and_, case, exists, false, func, or_, select, true
from sqlalchemy.orm import Session

from ..actions import ACTIVE_DOWNLOAD, blocked
from ..core.time import utcnow
from ..database.models import Application, Download, Exclusion, Finding, MediaGroup, Stream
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
    can_search: bool
    can_stream: bool
    downloading: bool  # by Harvestarr itself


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
    missing: list[FindingOut]


class SummaryOut(ApiModel):
    """Counts of what each page shows by default."""

    movies: int
    episodes: int
    collections: int


_group_excluded = exists().where(
    Exclusion.application_id == Finding.application_id,
    Exclusion.scope == "group",
    Exclusion.key == Finding.group_key,
)
_item_excluded = exists().where(
    Exclusion.application_id == Finding.application_id,
    Exclusion.scope == "item",
    Exclusion.key == Finding.key,
)
_excluded = or_(_item_excluded, _group_excluded)
_downloading = exists().where(
    Download.finding_id == Finding.id, Download.status.in_(ACTIVE_DOWNLOAD)
)
_has_stream = exists().where(
    Stream.application_id == Finding.application_id,
    Stream.series_key == Finding.group_key,
    Stream.enabled,
)
_collection_excluded = exists().where(
    Exclusion.application_id == MediaGroup.application_id,
    Exclusion.scope == "group",
    Exclusion.key == MediaGroup.key,
)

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
    "wanted": and_(~_excluded, _wanted),
    "monitored": and_(~_excluded, Finding.monitored),
    "unmonitored": and_(~_excluded, ~Finding.monitored),
    "upcoming": and_(~_excluded, Finding.availability != "available"),
    "attention": and_(
        ~_excluded,
        or_(
            Finding.acquisition.in_(("importFailed", "downloadFailed", "unknown")),
            ~Finding.identity_confirmed,
        ),
    ),
    "excluded": _excluded,
    "all": true(),
}


def _open(kind: str) -> Select:
    return (
        select(
            Finding,
            Application.name.label("application_name"),
            Application.kind.label("application_kind"),
            _excluded.label("excluded"),
            and_(Application.enabled, Application.allow_search).label("allow_search"),
            and_(Application.enabled, Application.allow_import, _has_stream).label("allow_stream"),
            _downloading.label("downloading"),
        )
        .join(Application)
        .where(Finding.kind == kind, Finding.resolved_at.is_(None))
    )


def _finding_out(row) -> FindingOut:
    finding, name, kind, excluded, allow_search, allow_stream, downloading = row
    free = blocked(finding) is None and not downloading
    values = {column.name: getattr(finding, column.name) for column in Finding.__table__.columns}
    return FindingOut(
        **values,
        application_name=name,
        application_kind=kind,
        excluded=bool(excluded),
        can_search=bool(allow_search) and free,
        can_stream=bool(allow_stream) and free,
        downloading=bool(downloading),
    )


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
    rows = db.execute(statement.order_by(*order).offset((page - 1) * page_size).limit(page_size))
    return Page(
        page=page,
        page_size=page_size,
        sort_key=sort_key,
        sort_direction=sort_direction,
        total_records=total,
        records=[_finding_out(row) for row in rows],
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
        select(MediaGroup, Application.name, _collection_excluded)
        .join(Application)
        .where(_incomplete, COLLECTION_FILTERS[filter])
        .order_by(MediaGroup.sort_title, MediaGroup.id)
    ).all()
    missing: dict[tuple[int, str], list[FindingOut]] = {}
    for row in db.execute(_open("movie").order_by(Finding.year, Finding.sort_title)):
        finding = _finding_out(row)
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
            excluded=bool(excluded),
            missing=missing.get((group.application_id, group.key), []),
        )
        for group, name, excluded in groups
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


@router.post("/exclusion", status_code=204)
def exclude(body: ItemsIn, db: Db) -> None:
    """Exclude findings or whole collections/series. Repeating it changes nothing."""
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
            select(Exclusion.id).where(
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
                    created_at=utcnow(),
                )
            )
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
