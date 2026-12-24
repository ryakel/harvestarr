"""Everything Sonarr and Radarr track, as of the last good scan."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from sqlalchemy import case, func, select, true

from ..database.models import Application, Finding, LibraryItem
from ..discovery.scan import default_client
from ..integrations.client import NotFoundError, UpstreamError
from .deps import ApiModel, Db
from .wanted import Direction, FindingOut, Page, PageNo, PageSize, _escape_like, findings_out

router = APIRouter(prefix="/library", tags=["library"])
Kind = Literal["movie", "series"]


class ItemOut(ApiModel):
    id: int
    application_id: int
    application_name: str
    kind: Kind
    title: str
    year: int | None
    added_at: datetime | None
    monitored: bool
    total: int
    owned: int
    missing: int
    poster: str | None  # its address below the API
    link: str | None  # to its page in the application


class ItemDetailsOut(ApiModel):
    item: ItemOut
    findings: list[FindingOut]  # what it lacks, released or not


FILTERS = {
    "all": true(),
    "missing": LibraryItem.missing > 0,
    "complete": (LibraryItem.missing == 0) & (LibraryItem.owned > 0),
    "monitored": LibraryItem.monitored,
    "unmonitored": ~LibraryItem.monitored,
}
SORTS = {
    "title": LibraryItem.sort_title,
    "year": LibraryItem.year,
    "added": LibraryItem.added_at,
    "missing": LibraryItem.missing,
}
_items = select(
    LibraryItem,
    Application.name,
    func.coalesce(Application.external_url, Application.base_url),
).join(Application)


def _out(item: LibraryItem, name: str, address: str) -> ItemOut:
    values = {column.name: getattr(item, column.name) for column in LibraryItem.__table__.columns}
    values["poster"] = f"library/{item.id}/poster?v={item.poster}" if item.poster else None
    return ItemOut(
        **values,
        application_name=name,
        link=f"{address}/{item.page}" if item.page else None,
    )


@router.get("")
def library(
    db: Db,
    kind: Kind,
    page: PageNo = 1,
    page_size: PageSize = 60,
    sort_key: Annotated[Literal["title", "year", "added", "missing"], Query(alias="sortKey")] = (
        "title"
    ),
    sort_direction: Direction = "ascending",
    filter: Literal["all", "missing", "complete", "monitored", "unmonitored"] = "all",
    query: str = "",
) -> Page[ItemOut]:
    statement = _items.where(LibraryItem.kind == kind, FILTERS[filter])
    if query.strip():
        pattern = f"%{_escape_like(query.strip())}%"
        statement = statement.where(LibraryItem.title.ilike(pattern, escape="\\"))
    total = db.scalar(select(func.count()).select_from(statement.subquery()))
    first = SORTS[sort_key]
    # Unknown values go last in both directions; ties read alphabetically.
    order = [
        case((first.is_(None), 1), else_=0),
        first.desc() if sort_direction == "descending" else first.asc(),
        LibraryItem.sort_title,
        LibraryItem.id,
    ]
    rows = db.execute(statement.order_by(*order).offset((page - 1) * page_size).limit(page_size))
    return Page(
        page=page,
        page_size=page_size,
        sort_key=sort_key,
        sort_direction=sort_direction,
        total_records=total,
        records=[_out(*row) for row in rows],
    )


@router.get("/{item_id}")
def details(item_id: int, db: Db) -> ItemDetailsOut:
    row = db.execute(_items.where(LibraryItem.id == item_id)).first()
    if row is None:
        raise HTTPException(404, "It is no longer in the library")
    item = row[0]
    mine = Finding.key if item.kind == "movie" else Finding.group_key
    found = findings_out(db, (Finding.application_id == item.application_id) & (mine == item.key))
    found.sort(key=lambda finding: (finding.season or 0, finding.episode or 0))
    return ItemDetailsOut(item=_out(*row), findings=found)


@router.get("/{item_id}/poster")
def poster(item_id: int, db: Db) -> Response:
    """Fetched from the application, so that the browser needs neither its address nor its key."""
    item = db.get(LibraryItem, item_id)
    if item is None or item.poster is None:
        raise HTTPException(404, "No poster")
    application = db.get(Application, item.application_id)
    path = f"api/v3/mediacover/{item.upstream_id}/poster-250.jpg"
    db.close()  # the application can be slow, and connections are few
    try:
        with default_client(application) as client:
            kind, content = client.get_image(path)
    except NotFoundError as error:
        raise HTTPException(404, "No poster") from error
    except UpstreamError as error:
        raise HTTPException(502, "The poster could not be read") from error
    headers = {
        # The address changes with the poster.
        "Cache-Control": "private, max-age=2592000",
        "X-Content-Type-Options": "nosniff",
    }
    return Response(content, media_type=kind, headers=headers)
