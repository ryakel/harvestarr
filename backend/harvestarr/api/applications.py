import secrets
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import AfterValidator, Field, model_validator
from sqlalchemy import select

from ..database.models import Application, Source
from ..integrations.arr import check_identity
from ..integrations.client import ArrClient, UpstreamError, validate_base_url
from .deps import ApiModel, Db, not_in_demo

router = APIRouter(prefix="/application", tags=["applications"])


class ApplicationOut(ApiModel):
    """Never includes the API key, only whether one is stored."""

    id: int
    kind: str
    name: str
    base_url: str
    external_url: str | None
    enabled: bool
    version: str | None
    last_success_at: datetime | None
    last_error: str | None
    empty_library_held: bool
    allow_search: bool
    allow_import: bool
    allow_manage: bool
    import_path: str | None
    decides: bool = False  # whether it chooses videos itself, see connect.py


class ConnectionOut(ApiModel):
    key: str
    url_base: str


class ApplicationIn(ApiModel):
    kind: Literal["sonarr", "radarr"]
    name: Annotated[str, Field(min_length=1, max_length=100)]
    base_url: Annotated[str, AfterValidator(validate_base_url)]
    external_url: Annotated[str, AfterValidator(validate_base_url)] | None = None
    # Omit when editing to keep the stored key.
    api_key: Annotated[str, Field(min_length=1, pattern=r"^[\x21-\x7e]+$")] | None = None
    enabled: bool = True
    allow_search: bool = False
    allow_import: bool = False
    allow_manage: bool = False
    import_path: Annotated[str, Field(max_length=500)] | None = None
    decides: bool = False

    @model_validator(mode="after")
    def _tidy_path(self):
        self.import_path = (self.import_path or "").strip() or None
        if self.decides and (self.kind != "sonarr" or not self.allow_import):
            raise ValueError("Only Sonarr can choose videos itself, and only with imports allowed")
        return self


class TestIn(ApplicationIn):
    id: int | None = None


class TestOut(ApiModel):
    version: str


def _out(application: Application) -> ApplicationOut:
    out = ApplicationOut.model_validate(application)
    out.decides = application.connect_key is not None
    return out


def new_application(body: ApplicationIn) -> Application:
    application = Application(**body.model_dump(exclude={"decides"}))
    application.connect_key = secrets.token_hex(16) if body.decides else None
    return application


def _find(db: Db, application_id: int) -> Application:
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(404, "No such application")
    return application


def _check_name(db: Db, name: str, own_id: int | None = None) -> None:
    other = db.scalar(select(Application).where(Application.name == name))
    if other is not None and other.id != own_id:
        raise HTTPException(409, f'An application named "{name}" already exists')


def key_for(stored: Application | Source, body: ApplicationIn) -> str:
    """Reuse the stored key only for the address it was entered for.

    Otherwise anyone with a session could read the key back by pointing the
    application at a server of their own.
    """
    if body.api_key:
        return body.api_key
    if body.base_url != stored.base_url or body.kind != stored.kind:
        raise HTTPException(400, "Enter the API key again when changing the URL")
    return stored.api_key


@router.get("")
def list_applications(db: Db) -> list[ApplicationOut]:
    rows = db.scalars(select(Application).order_by(Application.name))
    return [_out(row) for row in rows]


@router.post("", status_code=201, dependencies=[Depends(not_in_demo)])
def create(body: ApplicationIn, request: Request, db: Db) -> ApplicationOut:
    if not body.api_key:
        raise HTTPException(400, "Enter an API key")
    _check_name(db, body.name)
    application = new_application(body)
    db.add(application)
    db.commit()
    request.app.state.scheduler.request([application.id])
    return _out(application)


@router.put("/{application_id}", dependencies=[Depends(not_in_demo)])
def update(application_id: int, body: ApplicationIn, request: Request, db: Db) -> ApplicationOut:
    application = _find(db, application_id)
    _check_name(db, body.name, application_id)
    if body.kind != application.kind:
        raise HTTPException(400, "Add a new application instead of changing the type")
    application.api_key = key_for(application, body)
    application.name = body.name
    application.base_url = body.base_url
    application.external_url = body.external_url
    application.enabled = body.enabled
    application.allow_search = body.allow_search
    application.allow_import = body.allow_import
    application.allow_manage = body.allow_manage
    application.import_path = body.import_path
    if body.decides != (application.connect_key is not None):
        application.connect_key = secrets.token_hex(16) if body.decides else None
    db.commit()
    request.app.state.scheduler.request([application.id])
    return _out(application)


@router.get("/{application_id}/connection", dependencies=[Depends(not_in_demo)])
def connection(application_id: int, request: Request, db: Db) -> ConnectionOut:
    """What to enter in Sonarr, so that it can use Harvestarr."""
    application = _find(db, application_id)
    if application.connect_key is None:
        raise HTTPException(404, f"{application.name} doesn't choose videos itself")
    return ConnectionOut(
        key=application.connect_key, url_base=request.app.state.environment.url_base
    )


@router.delete("/{application_id}", status_code=204, dependencies=[Depends(not_in_demo)])
def delete(application_id: int, db: Db) -> None:
    db.delete(_find(db, application_id))
    db.commit()


@router.post("/test", dependencies=[Depends(not_in_demo)])
def test(body: TestIn, db: Db) -> TestOut:
    api_key = key_for(_find(db, body.id), body) if body.id is not None else body.api_key
    if not api_key:
        raise HTTPException(400, "Enter an API key")
    try:
        with ArrClient(body.base_url, api_key, attempts=1) as client:
            return TestOut(version=check_identity(client, body.kind))
    except UpstreamError as error:
        raise HTTPException(400, str(error)) from error
