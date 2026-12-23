from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field
from sqlalchemy import and_, select

from ..core.time import utcnow
from ..database.models import (
    ALL_MOVIES,
    Application,
    Finding,
    MediaGroup,
    Stream,
    StreamService,
)
from ..streaming.config import GROUPS, full_url, resolve
from ..streaming.site import StreamError
from ..streaming.videos import pick, sought
from .deps import ApiModel, Config, Db, not_in_demo
from .stream_settings import Prefer, SettingsIn, Text, checked, find_service, password_for

router = APIRouter(prefix="/stream", tags=["streams"])


class StreamIn(SettingsIn):
    application_id: int
    series_key: str
    service_id: int | None = None
    # Names of the settings groups that come from the service.
    inherit: Annotated[list[Literal[*GROUPS]], Field(max_length=len(GROUPS))] = []
    url: Text = ""  # with a service, it can be relative or empty
    enabled: bool = True
    automatic: bool = False
    prefer: Prefer | None = None  # None follows the options


class TestIn(StreamIn):
    id: int | None = None  # to test with the stored password


class StreamOut(StreamIn):
    id: int
    application_name: str
    series_title: str
    full_url: str
    password: None = None
    has_password: bool
    checked_at: datetime | None
    last_error: str | None


class SeriesOut(ApiModel):
    application_id: int
    application_name: str
    key: str
    title: str


class ItemTest(ApiModel):
    season: int | None
    episode: int | None
    year: int | None
    title: str
    videos: list[str]


class TestOut(ApiModel):
    videos: int
    examples: list[str]
    items: list[ItemTest]


def _find(db: Db, stream_id: int) -> Stream:
    stream = db.get(Stream, stream_id)
    if stream is None:
        raise HTTPException(404, "No such stream")
    return stream


def _title(db: Db, body: StreamIn) -> str:
    """What the stream is for. Raises if there is no such thing."""
    if body.series_key == ALL_MOVIES:
        application = db.get(Application, body.application_id)
        if application is None or application.kind != "radarr":
            raise HTTPException(404, "No such Radarr")
        if body.automatic:
            raise HTTPException(400, "Movies are only downloaded when you pick a video")
        return "All Movies"
    series = db.scalar(
        select(MediaGroup).where(
            MediaGroup.application_id == body.application_id,
            MediaGroup.kind == "series",
            MediaGroup.key == body.series_key,
        )
    )
    if series is None:
        raise HTTPException(404, "No such series. Scan again first")
    return series.title


def _apply(
    db: Db, config: Config, stream: Stream, body: StreamIn, stored: Stream | None
) -> StreamService | None:
    service = find_service(db, body.service_id) if body.service_id else None
    if service is None and body.inherit:
        raise HTTPException(400, "Choose the shared settings to use")
    body.url = body.url.strip()
    url = checked(full_url(body.url, service.url if service else None), config)
    title = _title(db, body)
    old_url = ""
    if stored is not None:
        old = db.get(StreamService, stored.service_id) if stored.service_id else None
        old_url = full_url(stored.url, old.url if old else None)
    if "login" in body.inherit:
        body.username = None
    password = password_for(stored, body, old_url, url)
    for name, value in body.model_dump(exclude={"id"}).items():
        setattr(stream, name, value)
    stream.password, stream.series_title, stream.last_error = password, title, None
    return service


def _out(stream: Stream, application_name: str, service: StreamService | None) -> StreamOut:
    values = {column.name: getattr(stream, column.name) for column in Stream.__table__.columns}
    has_password = values.pop("password") is not None
    return StreamOut(
        **values,
        application_name=application_name,
        full_url=full_url(stream.url, service.url if service else None),
        has_password=has_password,
    )


def store_stream(
    db: Db, config: Config, stream: Stream, body: StreamIn, stored: Stream | None
) -> StreamService | None:
    """Check and store it, without committing. Return its service."""
    with db.no_autoflush:
        service = _apply(db, config, stream, body, stored)
        twin = db.scalar(
            select(Stream.id).where(
                Stream.application_id == stream.application_id,
                Stream.series_key == stream.series_key,
                Stream.url == stream.url,
                Stream.service_id.is_not_distinct_from(stream.service_id),
                Stream.id.is_distinct_from(stream.id),
            )
        )
    if twin is not None:
        raise HTTPException(409, f"{stream.series_title} already has this stream")
    db.add(stream)
    db.flush()
    return service


def _save(
    request: Request, db: Db, config: Config, stream: Stream, body: StreamIn, stored: Stream | None
) -> StreamOut:
    service = store_stream(db, config, stream, body, stored)
    db.commit()
    if stream.enabled and stream.automatic:
        request.app.state.automatic.request(stream.application_id)
    return _out(stream, db.get(Application, stream.application_id).name, service)


@router.get("")
def list_streams(db: Db) -> list[StreamOut]:
    rows = db.execute(
        select(Stream, Application.name, StreamService)
        .join(Application, Stream.application_id == Application.id)
        .outerjoin(StreamService, Stream.service_id == StreamService.id)
        .order_by(Stream.series_title, Stream.id)
    )
    return [_out(stream, name, service) for stream, name, service in rows]


@router.get("/series")
def list_series(db: Db) -> list[SeriesOut]:
    rows = db.execute(
        select(MediaGroup, Application.name)
        .join(Application)
        .where(MediaGroup.kind == "series")
        .order_by(MediaGroup.sort_title, MediaGroup.id)
    )
    movies = db.scalars(
        select(Application).where(Application.kind == "radarr").order_by(Application.name)
    )
    return [
        SeriesOut(
            application_id=application.id,
            application_name=application.name,
            key=ALL_MOVIES,
            title="All Movies",
        )
        for application in movies
    ] + [
        SeriesOut(
            application_id=group.application_id,
            application_name=name,
            key=group.key,
            title=group.title,
        )
        for group, name in rows
    ]


@router.post("", status_code=201, dependencies=[Depends(not_in_demo)])
def create(body: StreamIn, request: Request, db: Db, config: Config) -> StreamOut:
    return _save(request, db, config, Stream(), body, None)


@router.put("/{stream_id}", dependencies=[Depends(not_in_demo)])
def update(stream_id: int, body: StreamIn, request: Request, db: Db, config: Config) -> StreamOut:
    stream = _find(db, stream_id)
    return _save(request, db, config, stream, body, stream)


@router.delete("/{stream_id}", status_code=204, dependencies=[Depends(not_in_demo)])
def delete(stream_id: int, db: Db) -> None:
    db.delete(_find(db, stream_id))
    db.commit()


@router.post("/test")
def test(body: TestIn, request: Request, db: Db, config: Config) -> TestOut:
    """Read the videos, and show which missing items these rules would find among them."""
    stream = Stream()
    stored = _find(db, body.id) if body.id is not None else None
    stream = resolve(stream, _apply(db, config, stream, body, stored))
    if body.series_key == ALL_MOVIES:
        covered = and_(Finding.kind == "movie", Finding.reason == "missingFile")
        released = Finding.availability != "unreleased"
    else:
        covered = Finding.group_key == body.series_key
        released = Finding.release_date <= utcnow()
    missing = db.scalars(
        select(Finding)
        .where(
            Finding.application_id == body.application_id,
            covered,
            Finding.resolved_at.is_(None),
            released,
        )
        .order_by(Finding.season, Finding.episode, Finding.sort_title)
        .limit(500)
    ).all()
    db.close()  # don't hold the database while waiting for the site
    try:
        videos, _ = request.app.state.videos.all(stream, fresh=True)
    except StreamError as error:
        raise HTTPException(502, str(error)) from error
    return TestOut(
        videos=len(videos),
        examples=[video.title for video in videos[:5]],
        items=[
            ItemTest(
                season=row.season,
                episode=row.episode,
                year=row.year,
                title=row.title,
                videos=[video.title for video in pick(stream, sought(row), videos)][:5],
            )
            for row in missing
        ],
    )
