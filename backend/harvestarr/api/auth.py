import math
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field

from ..core.auth import (
    COOKIE,
    SESSION_SECONDS,
    get_auth,
    hash_password,
    issue_session,
    verify_password,
)
from .deps import ApiModel, Config, Db, is_authenticated

router = APIRouter(prefix="/auth", tags=["auth"])


class SessionInfo(ApiModel):
    authenticated: bool
    setup_required: bool
    demo: bool


class Credentials(ApiModel):
    username: Annotated[str, Field(min_length=1, max_length=100)]
    password: Annotated[str, Field(max_length=1000)]


class NewCredentials(Credentials):
    password: Annotated[str, Field(min_length=8, max_length=1000)]


def _start_session(request: Request, response: Response, config: Config, token: str) -> None:
    response.set_cookie(
        COOKIE,
        token,
        max_age=SESSION_SECONDS,
        path=config.url_base or "/",
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
    )


@router.get("/session")
def session_info(request: Request, db: Db, config: Config) -> SessionInfo:
    return SessionInfo(
        authenticated=is_authenticated(request, db, config),
        setup_required=not config.demo and get_auth(db).password_hash is None,
        demo=config.demo,
    )


@router.post("/setup", status_code=204)
def setup(
    body: NewCredentials, request: Request, response: Response, db: Db, config: Config
) -> None:
    state = get_auth(db)
    if config.demo or state.password_hash is not None:
        raise HTTPException(409, "A login already exists")
    state.username, state.password_hash = body.username, hash_password(body.password)
    db.commit()
    _start_session(request, response, config, issue_session(state))


@router.post("/login", status_code=204)
def login(body: Credentials, request: Request, response: Response, db: Db, config: Config) -> None:
    limiter = request.app.state.login_limiter
    caller = request.client.host if request.client else "unknown"
    if wait := limiter.attempt(caller):
        minutes = math.ceil(wait / 60)
        raise HTTPException(
            429,
            f"Too many attempts. Try again in {minutes} minute{'' if minutes == 1 else 's'}",
            headers={"Retry-After": str(wait)},
        )
    state = get_auth(db)
    if (
        state.password_hash is None
        or not verify_password(body.password, state.password_hash)
        or body.username != state.username
    ):
        raise HTTPException(401, "Incorrect username or password")
    limiter.forget(caller)
    _start_session(request, response, config, issue_session(state))


@router.post("/logout", status_code=204)
def logout(response: Response, config: Config) -> None:
    response.delete_cookie(COOKIE, path=config.url_base or "/")
