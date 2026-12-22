from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Request
from pydantic import Field
from sqlalchemy import select

from ..database.models import Action
from .deps import ApiModel, Db

router = APIRouter(tags=["actions"])


class ActionOut(ApiModel):
    id: int
    application_name: str
    title: str
    kind: str
    release_title: str | None
    status: str
    message: str | None
    requested_at: datetime
    automatic: bool


class SearchIn(ApiModel):
    # Each one queries every indexer the application has, so keep a click modest.
    finding_ids: Annotated[list[int], Field(min_length=1, max_length=20)]


@router.post("/search")
def search(body: SearchIn, request: Request) -> list[ActionOut]:
    """Ask Sonarr or Radarr to search. Refusals are results too, not errors."""
    actions = request.app.state.searcher.search(body.finding_ids)
    return [ActionOut.model_validate(action) for action in actions]


@router.get("/history")
def history(db: Db) -> list[ActionOut]:
    rows = db.scalars(select(Action).order_by(Action.id.desc()).limit(200))
    return [ActionOut.model_validate(row) for row in rows]
