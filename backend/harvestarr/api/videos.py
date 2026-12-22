from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select

from ..actions import blocked
from ..database.models import Application, Finding, Stream
from ..streaming.downloads import RefusedError
from ..streaming.site import StreamError
from .deps import ApiModel, Db
from .downloads import DownloadOut, to_out

router = APIRouter(prefix="/video", tags=["videos"])
MAX_VIDEOS = 50


class VideoOut(ApiModel):
    id: str
    title: str
    url: str
    duration: float | None


class VideosOut(ApiModel):
    videos: list[VideoOut]
    checked: int
    problem: str | None


class PickIn(ApiModel):
    video_id: str


@router.get("")
def search(findingId: int, request: Request, db: Db) -> VideosOut:  # noqa: N803
    """Look for a missing episode among the videos of its series' stream."""
    row = db.execute(
        select(Finding, Application, Stream)
        .select_from(Finding)
        .join(Application)
        .join(
            Stream,
            (Stream.application_id == Finding.application_id)
            & (Stream.series_key == Finding.group_key),
        )
        .where(Finding.id == findingId, Stream.enabled)
    ).first()
    if row is None:
        raise HTTPException(404, "This item has no stream")
    finding, application, stream = row
    if not application.enabled or not application.allow_import:
        raise HTTPException(409, f"Imports are turned off for {application.name}")
    if reason := blocked(finding):
        raise HTTPException(409, reason)
    db.close()  # don't hold the database while waiting for the site
    try:
        found = request.app.state.videos.find(stream, finding.title)
    except StreamError as error:
        raise HTTPException(502, str(error)) from error
    offers = request.app.state.video_offers
    return VideosOut(
        videos=[
            VideoOut(
                id=offers.add(finding.id, (stream.id, video)),
                title=video.title,
                url=video.url,
                duration=video.duration,
            )
            for video in found.videos[:MAX_VIDEOS]
        ],
        checked=found.checked,
        problem=found.problem,
    )


@router.post("")
def pick(body: PickIn, request: Request) -> DownloadOut:
    offer = request.app.state.video_offers.get(body.video_id)
    if offer is None:
        raise HTTPException(410, "These results have expired. Search again")
    finding_id, (stream_id, video) = offer
    try:
        return to_out(request.app.state.downloader.start(finding_id, stream_id, video))
    except RefusedError as error:
        raise HTTPException(409, str(error)) from error
