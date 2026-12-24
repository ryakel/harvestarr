from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import AfterValidator, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..database.models import Finding, MediaRequest, Seerr
from ..integrations.client import UpstreamError, validate_base_url
from ..integrations.seerr import SeerrClient, check_seerr
from ..requests import Outcome, Outcomes
from .applications import TestOut
from .deps import ApiModel, Db, not_in_demo
from .wanted import FindingOut, Page, PageNo, PageSize, findings_out

router = APIRouter(tags=["requests"])


class SeerrOut(ApiModel):
    """Never includes the API key."""

    base_url: str
    external_url: str | None
    version: str | None
    last_success_at: datetime | None
    last_error: str | None


class SeerrIn(ApiModel):
    base_url: Annotated[str, AfterValidator(validate_base_url)]
    external_url: Annotated[str, AfterValidator(validate_base_url)] | None = None
    # Omit when editing to keep the stored key.
    api_key: Annotated[str, Field(min_length=1, pattern=r"^[\x21-\x7e]+$")] | None = None


class RequestOut(ApiModel):
    id: int
    kind: Literal["movie", "tv"]
    title: str | None
    year: int | None
    tmdb_id: int
    seasons: list[int]
    is_4k: bool
    requested_by: str
    requested_at: datetime
    state: str
    explanation: str
    missing: int
    finding: FindingOut | None  # for a movie that Radarr has without a file
    link: str  # to its page in Seerr


def _key(db: Session, body: SeerrIn) -> str:
    """The key to use. The stored one only goes to the address it was entered for."""
    if body.api_key:
        return body.api_key
    stored = db.get(Seerr, 1)
    if stored is None:
        raise HTTPException(400, "Enter an API key")
    if body.base_url != stored.base_url:
        raise HTTPException(400, "Enter the API key again when changing the URL")
    return stored.api_key


@router.get("/seerr")
def connection(db: Db) -> SeerrOut | None:
    row = db.get(Seerr, 1)
    return row and SeerrOut.model_validate(row)


@router.put("/seerr", dependencies=[Depends(not_in_demo)])
def connect(body: SeerrIn, request: Request, db: Db) -> SeerrOut:
    key = _key(db, body)
    row = db.get(Seerr, 1)
    if row is None or row.base_url != body.base_url:
        # Another server numbers its requests in its own way.
        db.execute(delete(MediaRequest))
        db.execute(delete(Seerr))
        db.expunge_all()
        row = Seerr(id=1)
        db.add(row)
    row.base_url, row.external_url, row.api_key = body.base_url, body.external_url, key
    row.last_error = None
    db.commit()
    request.app.state.requests.request()
    request.app.state.scheduler.wake()
    return SeerrOut.model_validate(row)


@router.delete("/seerr", status_code=204, dependencies=[Depends(not_in_demo)])
def disconnect(db: Db) -> None:
    db.execute(delete(MediaRequest))
    db.execute(delete(Seerr))
    db.commit()


@router.post("/seerr/test", dependencies=[Depends(not_in_demo)])
def test(body: SeerrIn, db: Db) -> TestOut:
    try:
        with SeerrClient(body.base_url, _key(db, body), attempts=1, timeout=30) as client:
            return TestOut(version=check_seerr(client))
    except UpstreamError as error:
        raise HTTPException(400, str(error)) from error


def _waiting(db: Session) -> list[tuple[MediaRequest, Outcome]]:
    """Requests that have not arrived, the newest first."""
    rows = db.scalars(
        select(MediaRequest)
        .where(~MediaRequest.settled)
        .order_by(MediaRequest.requested_at.desc(), MediaRequest.id.desc())
    ).all()
    outcomes = Outcomes(db, rows)
    return [(row, outcome) for row in rows if (outcome := outcomes.of(row)).state != "arrived"]


@router.get("/request")
def requests(
    db: Db,
    page: PageNo = 1,
    page_size: PageSize = 20,
    filter: Literal["waiting", "all"] = "waiting",
) -> Page[RequestOut]:
    start = (page - 1) * page_size
    if filter == "waiting":
        everything = _waiting(db)
        total, shown = len(everything), everything[start : start + page_size]
    else:
        rows = db.scalars(
            select(MediaRequest).order_by(MediaRequest.requested_at.desc(), MediaRequest.id.desc())
        ).all()
        total, rows = len(rows), rows[start : start + page_size]
        outcomes = Outcomes(db, rows)
        shown = [(row, outcomes.of(row)) for row in rows]
    ids = [outcome.finding_id for _, outcome in shown if outcome.finding_id]
    findings = {finding.id: finding for finding in findings_out(db, Finding.id.in_(ids))}
    seerr = db.get(Seerr, 1)
    address = seerr and (seerr.external_url or seerr.base_url)
    return Page(
        page=page,
        page_size=page_size,
        sort_key="requestedAt",
        sort_direction="descending",
        total_records=total,
        records=[
            RequestOut(
                id=row.id,
                kind=row.kind,
                title=row.title,
                year=row.year,
                tmdb_id=row.tmdb_id,
                seasons=row.seasons,
                is_4k=row.is_4k,
                requested_by=row.requested_by,
                requested_at=row.requested_at,
                state=outcome.state,
                explanation=outcome.explanation,
                missing=outcome.missing,
                finding=findings.get(outcome.finding_id),
                link=f"{address}/{row.kind}/{row.tmdb_id}",
            )
            for row, outcome in shown
        ],
    )


@router.get("/request/summary")
def summary(db: Db) -> dict[str, int]:
    """How many have not arrived."""
    return {"waiting": len(_waiting(db))}
