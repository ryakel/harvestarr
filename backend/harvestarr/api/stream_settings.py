"""Settings that streams share: services, and how to treat every site."""

import re
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AfterValidator, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..core.settings import Settings
from ..database.models import Stream, StreamOptions, StreamService
from ..streaming.config import full_url, origin
from ..streaming.site import SiteOptions, check_format, check_url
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
Format = Annotated[Text, AfterValidator(check_format)]


class SettingsIn(ApiModel):
    """What a stream can have of its own, or take from a service."""

    channel_search: bool = False
    sonarr_match: Pattern | None = None
    sonarr_replace: Text = ""
    site_match: Pattern | None = None
    site_replace: Text = ""
    require: Pattern | None = None
    strict_parts: bool = False
    format: Format | None = None
    subtitles: Annotated[
        list[Annotated[str, Field(pattern=r"^[A-Za-z][\w.*-]{0,30}$")]], Field(max_length=20)
    ] = []
    auto_subtitles: bool = False
    cookies_file: Annotated[str, Field(pattern=r"^\w[\w.-]{0,99}$")] | None = None
    username: Annotated[Text, Field(min_length=1)] | None = None
    # Omit when editing to keep the stored one.
    password: Annotated[Text, Field(min_length=1)] | None = None
    oldest_first: bool = True
    offset_minutes: Annotated[int, Field(ge=0, le=525_600)] = 0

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


def password_for(stored, body: SettingsIn, old_url: str, new_url: str) -> str | None:
    """Reuse the stored password only for the site and user it was entered for."""
    if body.username is None:
        return None
    if body.password:
        return body.password
    if stored is None or not stored.password or stored.username != body.username:
        raise HTTPException(400, "Enter the password")
    if origin(old_url) != origin(new_url):
        raise HTTPException(400, "Enter the password again when changing the site")
    return stored.password


def checked(url: str, config: Settings) -> str:
    try:
        return check_url(url, config.stream_domain_list)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


class ServiceIn(SettingsIn):
    title: Annotated[str, Field(min_length=1, max_length=100)]
    url: Text | None = None


class ServiceOut(ServiceIn):
    id: int
    password: None = None
    has_password: bool


def _service_out(service: StreamService) -> ServiceOut:
    values = {column.name: getattr(service, column.name) for column in service.__table__.columns}
    has_password = values.pop("password") is not None
    return ServiceOut(**values, has_password=has_password)


def find_service(db: Session, service_id: int) -> StreamService:
    service = db.get(StreamService, service_id)
    if service is None:
        raise HTTPException(404, "No such shared settings")
    return service


def store_service(
    db: Session, config: Settings, service: StreamService, body: ServiceIn
) -> StreamService:
    """Check and store it, without committing."""
    other = db.scalar(select(StreamService.id).where(StreamService.title == body.title))
    if other not in (None, service.id):
        raise HTTPException(409, f'"{body.title}" already exists')
    url = checked(body.url, config) if body.url and body.url.strip() else None
    for stream in db.scalars(select(Stream).where(Stream.service_id == service.id)):
        checked(full_url(stream.url, url), config)
    password = password_for(service, body, service.url or "", url or "")
    for name, value in body.model_dump().items():
        setattr(service, name, value)
    service.url, service.password = url, password
    db.add(service)
    db.flush()
    return service


def _save(db: Session, config: Settings, service: StreamService, body: ServiceIn) -> ServiceOut:
    store_service(db, config, service, body)
    db.commit()
    return _service_out(service)


@router.get("/service")
def list_services(db: Db) -> list[ServiceOut]:
    return [
        _service_out(row) for row in db.scalars(select(StreamService).order_by(StreamService.title))
    ]


@router.post("/service", status_code=201, dependencies=[Depends(not_in_demo)])
def create_service(body: ServiceIn, db: Db, config: Config) -> ServiceOut:
    return _save(db, config, StreamService(), body)


@router.put("/service/{service_id}", dependencies=[Depends(not_in_demo)])
def update_service(service_id: int, body: ServiceIn, db: Db, config: Config) -> ServiceOut:
    return _save(db, config, find_service(db, service_id), body)


@router.delete("/service/{service_id}", status_code=204, dependencies=[Depends(not_in_demo)])
def delete_service(service_id: int, db: Db) -> None:
    service = find_service(db, service_id)
    users = db.scalars(select(Stream.series_title).where(Stream.service_id == service_id)).all()
    if users:
        raise HTTPException(409, f"Still used by {', '.join(sorted(set(users)))}")
    db.delete(service)
    db.commit()


Prefer = Literal["streams", "indexers"]
Seconds = Annotated[int, Field(ge=0, le=86_400)]


class OptionsBody(ApiModel):
    default_format: Format = SiteOptions.default_format
    container: Literal["mkv", "mp4", "webm", "mov", "avi", "flv"] = "mkv"
    sleep_requests: Annotated[int, Field(ge=0, le=300)] = 0
    download_delay: Seconds = 0
    rate_limit_sleep: Seconds = 900
    exponential_backoff: bool = True
    backoff_multiplier: Annotated[float, Field(gt=0, le=100, allow_inf_nan=False)] = 2.0
    backoff_max: Seconds = 3600
    prefer: Prefer = "streams"
    head_start_hours: Annotated[int, Field(ge=1, le=8760)] = 24
    auto_search: bool = False


def site_options(sessions: sessionmaker[Session]) -> SiteOptions:
    with sessions() as session:
        row = session.scalar(select(StreamOptions))
        if row is None:
            return SiteOptions()
        return SiteOptions(**{name: getattr(row, name) for name in SiteOptions.__annotations__})


@router.get("/options")
def options(db: Db) -> OptionsBody:
    row = db.scalar(select(StreamOptions))
    return OptionsBody.model_validate(row) if row else OptionsBody()


@router.put("/options", dependencies=[Depends(not_in_demo)])
def update_options(body: OptionsBody, db: Db) -> OptionsBody:
    db.merge(StreamOptions(id=1, **body.model_dump()))
    db.commit()
    return body
