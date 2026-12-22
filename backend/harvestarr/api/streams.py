import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import AfterValidator, Field, model_validator
from sqlalchemy import select

from ..core.time import utcnow
from ..database.models import Application, Finding, MediaGroup, Stream
from ..streaming.site import StreamError, check_format, check_url
from ..streaming.videos import pick
from .deps import ApiModel, Config, Db, not_in_demo

router = APIRouter(prefix="/stream", tags=["streams"])


def _pattern(text: str) -> str:
    try:
        re.compile(text)
    except re.error as error:
        raise ValueError(f"Not a valid pattern: {error}") from error
    return text


Text = Annotated[str, Field(max_length=500)]
Pattern = Annotated[Text, AfterValidator(_pattern)]


class StreamIn(ApiModel):
    application_id: int
    series_key: str
    url: Text
    enabled: bool = True
    channel_search: bool = False
    sonarr_match: Pattern | None = None
    sonarr_replace: Text = ""
    site_match: Pattern | None = None
    site_replace: Text = ""
    require: Pattern | None = None
    strict_parts: bool = False
    format: Annotated[Text, AfterValidator(check_format)] | None = None
    subtitles: Annotated[
        list[Annotated[str, Field(pattern=r"^[A-Za-z][\w.*-]{0,30}$")]], Field(max_length=20)
    ] = []
    auto_subtitles: bool = False
    cookies_file: Annotated[str, Field(pattern=r"^\w[\w.-]{0,99}$")] | None = None

    @model_validator(mode="after")
    def _replacements(self):
        for match, replacement in (
            (self.sonarr_match, self.sonarr_replace),
            (self.site_match, self.site_replace),
        ):
            try:
                re.sub(match or "", replacement, "")
            except (re.error, IndexError) as error:
                raise ValueError(f"Not a valid replacement: {error}") from error
        return self


class StreamOut(StreamIn):
    id: int
    application_name: str
    series_title: str


class SeriesOut(ApiModel):
    application_id: int
    application_name: str
    key: str
    title: str


class EpisodeTest(ApiModel):
    season: int
    episode: int
    title: str
    videos: list[str]


class TestOut(ApiModel):
    videos: int
    examples: list[str]
    episodes: list[EpisodeTest]


def _find(db: Db, stream_id: int) -> Stream:
    stream = db.get(Stream, stream_id)
    if stream is None:
        raise HTTPException(404, "No such stream")
    return stream


def _series(db: Db, body: StreamIn) -> MediaGroup:
    series = db.scalar(
        select(MediaGroup).where(
            MediaGroup.application_id == body.application_id,
            MediaGroup.kind == "series",
            MediaGroup.key == body.series_key,
        )
    )
    if series is None:
        raise HTTPException(404, "No such series. Scan again first")
    return series


def _apply(db: Db, config: Config, stream: Stream, body: StreamIn) -> Stream:
    try:
        check_url(body.url, config.stream_domain_list)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    stream.series_title = _series(db, body).title
    for name, value in body.model_dump().items():
        setattr(stream, name, value.strip() if name == "url" else value)
    return stream


def _out(stream: Stream, application_name: str) -> StreamOut:
    values = {column.name: getattr(stream, column.name) for column in Stream.__table__.columns}
    return StreamOut(**values, application_name=application_name)


def _save(db: Db, stream: Stream) -> StreamOut:
    other = db.scalar(
        select(Stream.id).where(
            Stream.application_id == stream.application_id, Stream.series_key == stream.series_key
        )
    )
    if other not in (None, stream.id):
        raise HTTPException(409, f"{stream.series_title} already has a stream")
    db.add(stream)
    db.commit()
    return _out(stream, db.get(Application, stream.application_id).name)


@router.get("")
def list_streams(db: Db) -> list[StreamOut]:
    rows = db.execute(
        select(Stream, Application.name).join(Application).order_by(Stream.series_title, Stream.id)
    )
    return [_out(stream, name) for stream, name in rows]


@router.get("/series")
def list_series(db: Db) -> list[SeriesOut]:
    rows = db.execute(
        select(MediaGroup, Application.name)
        .join(Application)
        .where(MediaGroup.kind == "series")
        .order_by(MediaGroup.sort_title, MediaGroup.id)
    )
    return [
        SeriesOut(
            application_id=group.application_id,
            application_name=name,
            key=group.key,
            title=group.title,
        )
        for group, name in rows
    ]


@router.post("", status_code=201, dependencies=[Depends(not_in_demo)])
def create(body: StreamIn, db: Db, config: Config) -> StreamOut:
    with db.no_autoflush:
        return _save(db, _apply(db, config, Stream(), body))


@router.put("/{stream_id}", dependencies=[Depends(not_in_demo)])
def update(stream_id: int, body: StreamIn, db: Db, config: Config) -> StreamOut:
    stream = _find(db, stream_id)
    with db.no_autoflush:
        return _save(db, _apply(db, config, stream, body))


@router.delete("/{stream_id}", status_code=204, dependencies=[Depends(not_in_demo)])
def delete(stream_id: int, db: Db) -> None:
    db.delete(_find(db, stream_id))
    db.commit()


@router.post("/test")
def test(body: StreamIn, request: Request, db: Db, config: Config) -> TestOut:
    """Read the videos, and show which missing episodes these rules would find among them."""
    stream = _apply(db, config, Stream(), body)
    missing = db.execute(
        select(Finding.season, Finding.episode, Finding.title)
        .where(
            Finding.application_id == body.application_id,
            Finding.group_key == body.series_key,
            Finding.resolved_at.is_(None),
            Finding.release_date <= utcnow(),
        )
        .order_by(Finding.season, Finding.episode)
        .limit(200)
    ).all()
    db.close()  # don't hold the database while waiting for the site
    try:
        videos, _ = request.app.state.videos.all(stream, fresh=True)
    except StreamError as error:
        raise HTTPException(502, str(error)) from error
    return TestOut(
        videos=len(videos),
        examples=[video.title for video in videos[:5]],
        episodes=[
            EpisodeTest(
                season=season,
                episode=episode,
                title=title,
                videos=[video.title for video in pick(stream, title, videos)][:5],
            )
            for season, episode, title in missing
        ],
    )
