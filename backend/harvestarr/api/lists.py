"""The import lists of Sonarr and Radarr, and what those may not add. Read when asked for."""

from concurrent.futures import ThreadPoolExecutor
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field
from sqlalchemy import select

from ..core.redaction import redact
from ..database.models import Application
from ..integrations.client import ArrClient, UpstreamError
from ..integrations.manage import read_blocked, read_lists, read_sync_level
from .actions import ActionOut
from .deps import ApiModel, Db

router = APIRouter(prefix="/list", tags=["lists"])


class ListOut(ApiModel):
    id: int
    name: str
    source: str
    folder: str | None
    on: bool
    only_suggests: bool


class BlockedOut(ApiModel):
    id: int
    external_id: int
    name: str


class ApplicationListsOut(ApiModel):
    application_id: int
    application_name: str
    kind: str
    can_change: bool
    link: str  # to its own page for lists
    error: str | None = None
    sync_level: str = "disabled"  # what it does with things that are on no list any more
    lists: list[ListOut] = []
    blocked: list[BlockedOut] = []


class SwitchIn(ApiModel):
    list_id: int
    name: Annotated[str, Field(max_length=500)]  # as the user saw it
    on: bool


class UnblockIn(ApiModel):
    id: int
    external_id: int


def _read(application: Application) -> ApplicationListsOut:
    result = ApplicationListsOut(
        application_id=application.id,
        application_name=application.name,
        kind=application.kind,
        can_change=application.allow_manage,
        link=f"{application.external_url or application.base_url}/settings/importlists",
    )
    try:
        with ArrClient(application.base_url, application.api_key, attempts=2, timeout=20) as client:
            lists = [
                ListOut(
                    id=row.id,
                    name=row.name,
                    source=row.implementation_name,
                    folder=row.root_folder_path,
                    on=row.on,
                    only_suggests=row.only_suggests,
                )
                for row in read_lists(client)
            ]
            blocked = [
                BlockedOut(id=row.id, external_id=row.external_id, name=row.name)
                for row in read_blocked(client, application.kind)
            ]
            level = read_sync_level(client)
    except UpstreamError as error:
        return result.model_copy(update={"error": redact(error)})
    lists.sort(key=lambda row: row.name.lower())
    blocked.sort(key=lambda row: row.name.lower())
    return result.model_copy(update={"lists": lists, "blocked": blocked, "sync_level": level})


@router.get("")
def lists(db: Db) -> list[ApplicationListsOut]:
    rows = db.scalars(
        select(Application).where(Application.enabled).order_by(Application.name)
    ).all()
    db.close()  # the applications can be slow, and connections are few
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(_read, rows))


@router.post("/{application_id}/switch")
def switch(application_id: int, body: SwitchIn, request: Request) -> ActionOut:
    """Turn a list on or off. A refusal is a result too, not an error."""
    return _done(request.app.state.librarian.switch_list(application_id, **body.model_dump()))


@router.post("/{application_id}/unblock")
def unblock(application_id: int, body: UnblockIn, request: Request) -> ActionOut:
    """Let lists add something again."""
    return _done(request.app.state.librarian.unblock(application_id, body.id, body.external_id))


def _done(action) -> ActionOut:
    if action is None:
        raise HTTPException(404, "No such application")
    return ActionOut.of(action)
