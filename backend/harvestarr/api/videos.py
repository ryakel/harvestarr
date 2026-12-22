from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select

from ..actions import blocked
from ..database.models import Application, Finding, Stream, StreamService
from ..streaming.config import resolve
from ..streaming.downloads import RefusedError
from ..streaming.site import StreamError, Video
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
    rows = db.execute(
        select(Finding, Application, Stream, StreamService)
        .select_from(Finding)
        .join(Application)
        .join(
            Stream,
            (Stream.application_id == Finding.application_id)
            & (Stream.series_key == Finding.group_key),
        )
        .outerjoin(StreamService, Stream.service_id == StreamService.id)
        .where(Finding.id == findingId, Stream.enabled)
        .order_by(Stream.id)
    ).all()
    if not rows:
        raise HTTPException(404, "This item has no stream")
    finding, application = rows[0][:2]
    if not application.enabled or not application.allow_import:
        raise HTTPException(409, f"Imports are turned off for {application.name}")
    if reason := blocked(finding) or request.app.state.searcher.out_of_scope(finding):
        raise HTTPException(409, reason)
    streams = [(stream.id, resolve(stream, service)) for _, _, stream, service in rows]
    db.close()  # don't hold the database while waiting for the site
    found: dict[str, tuple[int, Video]] = {}
    checked, problems, failures = 0, [], 0
    for stream_id, config in streams:
        try:
            result = request.app.state.videos.find(config, finding.title)
        except StreamError as error:
            problems.append(str(error))
            failures += 1
            continue
        checked += result.checked
        if result.problem:
            problems.append(result.problem)
        for video in result.videos:
            found.setdefault(video.url, (stream_id, video))
    if failures == len(streams):
        raise HTTPException(502, "; ".join(problems))
    offers = request.app.state.video_offers
    return VideosOut(
        videos=[
            VideoOut(
                id=offers.add(finding.id, (stream_id, video)),
                title=video.title,
                url=video.url,
                duration=video.duration,
            )
            for stream_id, video in list(found.values())[:MAX_VIDEOS]
        ],
        checked=checked,
        problem="; ".join(problems) or None,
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
