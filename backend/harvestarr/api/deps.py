"""Shared request dependencies."""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from sqlalchemy.orm import Session

from ..core.auth import COOKIE, api_key_valid, get_auth, session_valid
from ..core.settings import Settings


class ApiModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)


def get_db(request: Request) -> Iterator[Session]:
    with request.app.state.sessions() as session:
        yield session


def settings(request: Request) -> Settings:
    return request.app.state.settings


Db = Annotated[Session, Depends(get_db)]
Config = Annotated[Settings, Depends(settings)]


def is_authenticated(request: Request, db: Session, config: Settings) -> bool:
    if config.demo:
        return True
    state = get_auth(db)
    if api_key_valid(state, request.headers.get("X-Api-Key")):
        return True
    return session_valid(state, request.cookies.get(COOKIE))


def require_auth(request: Request, db: Db, config: Config) -> None:
    if not is_authenticated(request, db, config):
        raise HTTPException(401, "Sign in or send an X-Api-Key header")


def not_in_demo(config: Config) -> None:
    if config.demo:
        raise HTTPException(403, "Applications are fixed in demo mode")
