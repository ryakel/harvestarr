from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select

from ..actions import blocked
from ..core.redaction import redact
from ..database.models import Application, Finding, Source
from ..integrations.client import UpstreamError
from ..releases import find_releases
from .actions import ActionOut
from .deps import ApiModel, Db

router = APIRouter(prefix="/release", tags=["releases"])


class ReleaseOut(ApiModel):
    """Has no link, on purpose: links can contain API keys."""

    id: str | None  # to grab it with; absent if it can't be
    title: str
    indexer: str
    protocol: str
    published_at: datetime
    size: int
    seeders: int | None
    quality: str | None


class ReleasesOut(ApiModel):
    releases: list[ReleaseOut]
    unrelated: int
    problems: list[str]


class GrabIn(ApiModel):
    release_id: str


@router.get("")
def search(findingId: int, request: Request, db: Db) -> ReleasesOut:  # noqa: N803
    """Ask every source for one item. Slow: it waits for the slowest indexer."""
    row = db.execute(
        select(Finding, Application).join(Application).where(Finding.id == findingId)
    ).first()
    if row is None:
        raise HTTPException(404, "No such item")
    finding, application = row
    if not application.enabled or not application.allow_search:
        raise HTTPException(409, f"Searches are turned off for {application.name}")
    if reason := blocked(finding):
        raise HTTPException(409, reason)
    sources = list(db.scalars(select(Source).where(Source.enabled).order_by(Source.name)))
    if not sources:
        raise HTTPException(409, "Add a source under Settings > Sources first")
    db.close()  # don't hold the database while waiting for indexers
    try:
        found = find_releases(application, finding, sources)
    except UpstreamError as error:
        raise HTTPException(502, f"{application.name}: {redact(error)}") from error
    offers = request.app.state.offers
    return ReleasesOut(
        releases=[
            ReleaseOut(
                id=offers.add(finding.id, release) if match == "exact" else None,
                title=release.title,
                indexer=release.indexer,
                protocol=release.protocol,
                published_at=release.published_at,
                size=release.size,
                seeders=release.seeders,
                quality=quality,
            )
            for release, match, quality in found.releases
        ],
        unrelated=found.unrelated,
        problems=found.problems,
    )


@router.post("")
def grab(body: GrabIn, request: Request) -> ActionOut:
    offer = request.app.state.offers.get(body.release_id)
    if offer is None:
        raise HTTPException(410, "These results have expired. Search again")
    action = request.app.state.searcher.grab(*offer)
    if action is None:
        raise HTTPException(404, "No such item")
    return ActionOut.model_validate(action)
