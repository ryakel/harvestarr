from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AfterValidator, Field
from sqlalchemy import select

from ..database.models import Source
from ..integrations.arr import check_identity
from ..integrations.client import ArrClient, UpstreamError, validate_base_url
from .applications import TestOut, key_for
from .deps import ApiModel, Db, not_in_demo

router = APIRouter(prefix="/source", tags=["sources"])


class SourceOut(ApiModel):
    id: int
    kind: str
    name: str
    base_url: str
    enabled: bool


class SourceIn(ApiModel):
    kind: Literal["prowlarr"] = "prowlarr"
    name: Annotated[str, Field(min_length=1, max_length=100)]
    base_url: Annotated[str, AfterValidator(validate_base_url)]
    # Omit when editing to keep the stored key.
    api_key: Annotated[str, Field(min_length=1, pattern=r"^[\x21-\x7e]+$")] | None = None
    enabled: bool = True


class SourceTestIn(SourceIn):
    id: int | None = None


def _find(db: Db, source_id: int) -> Source:
    source = db.get(Source, source_id)
    if source is None:
        raise HTTPException(404, "No such source")
    return source


def _check_name(db: Db, name: str, own_id: int | None = None) -> None:
    other = db.scalar(select(Source).where(Source.name == name))
    if other is not None and other.id != own_id:
        raise HTTPException(409, f'A source named "{name}" already exists')


@router.get("")
def list_sources(db: Db) -> list[SourceOut]:
    return [
        SourceOut.model_validate(row) for row in db.scalars(select(Source).order_by(Source.name))
    ]


@router.post("", status_code=201, dependencies=[Depends(not_in_demo)])
def create(body: SourceIn, db: Db) -> SourceOut:
    if not body.api_key:
        raise HTTPException(400, "Enter an API key")
    _check_name(db, body.name)
    source = Source(**body.model_dump())
    db.add(source)
    db.commit()
    return SourceOut.model_validate(source)


@router.put("/{source_id}", dependencies=[Depends(not_in_demo)])
def update(source_id: int, body: SourceIn, db: Db) -> SourceOut:
    source = _find(db, source_id)
    _check_name(db, body.name, source_id)
    source.api_key = key_for(source, body)
    source.name, source.base_url, source.enabled = body.name, body.base_url, body.enabled
    db.commit()
    return SourceOut.model_validate(source)


@router.delete("/{source_id}", status_code=204, dependencies=[Depends(not_in_demo)])
def delete(source_id: int, db: Db) -> None:
    db.delete(_find(db, source_id))
    db.commit()


@router.post("/test", dependencies=[Depends(not_in_demo)])
def test(body: SourceTestIn, db: Db) -> TestOut:
    api_key = key_for(_find(db, body.id), body) if body.id is not None else body.api_key
    if not api_key:
        raise HTTPException(400, "Enter an API key")
    try:
        with ArrClient(body.base_url, api_key, attempts=1) as client:
            return TestOut(version=check_identity(client, body.kind, api="v1"))
    except UpstreamError as error:
        raise HTTPException(400, str(error)) from error
