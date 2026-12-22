"""Process settings that can be changed in the interface. They take effect at once.

What the environment sets wins and can't be changed here, so that whoever runs the container keeps
the last word.
"""

import logging
import os
import re
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from pydantic import AfterValidator, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..actions import ACTIVE_DOWNLOAD
from ..core.settings import EDITABLE, Settings
from ..database.models import Download, GeneralOptions
from .deps import ApiModel, Config, Db, not_in_demo

router = APIRouter(prefix="/system/settings", tags=["system"])

_LABEL = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
DOMAIN = re.compile(rf"({_LABEL}\.)+[a-z][a-z0-9-]{{0,61}}[a-z0-9]")


def _domain(text: str) -> str:
    text = text.strip().lower()
    if not DOMAIN.fullmatch(text):
        raise ValueError(f"{text} is not a site name such as youtube.com")
    return text


class GeneralIn(ApiModel):
    scan_interval_minutes: Annotated[int, Field(ge=5, le=43_200)]
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
    staging_dir: Annotated[str, Field(max_length=500)] | None
    stream_domains: Annotated[
        list[Annotated[str, AfterValidator(_domain)]], Field(min_length=1, max_length=100)
    ]


class GeneralOut(GeneralIn):
    stream_domains: list[str]
    locked: list[str]  # set by the environment, as names of these fields


def values(settings: Settings) -> dict:
    return {
        "scan_interval_minutes": settings.scan_interval_minutes,
        "log_level": settings.log_level.upper(),
        "staging_dir": str(settings.staging_dir) if settings.staging_dir else None,
        "stream_domains": settings.stream_domain_list,
    }


def effective(environment: Settings, row: GeneralOptions | None) -> Settings:
    changes = {
        name: value
        for name in EDITABLE
        if name not in environment.model_fields_set
        and (value := getattr(row, name, None)) is not None
    }
    if "staging_dir" in changes:
        changes["staging_dir"] = Path(changes["staging_dir"])
    return environment.model_copy(update=changes)


def apply(app: FastAPI) -> None:
    """Make the stored settings take effect."""
    state = app.state
    with state.sessions() as session:
        state.settings = effective(state.environment, session.scalar(select(GeneralOptions)))
    state.scheduler.set_interval(timedelta(minutes=state.settings.scan_interval_minutes))
    state.downloader.staging = state.settings.staging_dir
    state.site.domains = state.settings.stream_domain_list
    logging.getLogger().setLevel(state.settings.log_level.upper())


def _check_folder(db: Session, config: Settings, folder: str) -> None:
    path = Path(folder)
    if not path.is_absolute() or ".." in path.parts:
        raise HTTPException(400, "Enter the full path of the staging folder")
    if not path.is_dir():
        raise HTTPException(400, f"{folder} does not exist. In Docker, mount it first")
    if not os.access(path, os.R_OK | os.W_OK | os.X_OK):
        raise HTTPException(400, f"Harvestarr can't write to {folder}")
    resolved, own = path.resolve(), config.config_dir.resolve()
    if resolved.is_relative_to(own) or own.is_relative_to(resolved):
        raise HTTPException(400, "Keep the staging folder apart from the configuration folder")


def store_general(
    db: Session, config: Settings, environment: Settings, body: GeneralIn
) -> Settings:
    """Check and store it, without committing. Return the settings that result.

    The caller holds the searcher's lock, so that no download starts meanwhile.
    """
    now, new = values(config), body.model_dump()
    new["staging_dir"] = (new["staging_dir"] or "").strip() or None
    changed = {name for name in EDITABLE if new[name] != now[name]}
    if locked := changed & environment.model_fields_set:
        names = ", ".join(f"HARVESTARR_{name.upper()}" for name in sorted(locked))
        raise HTTPException(409, f"Set by {names}")
    if "staging_dir" in changed:
        busy = or_(Download.status.in_(ACTIVE_DOWNLOAD), Download.kept)
        if db.scalar(select(Download.id).where(busy).limit(1)) is not None:
            raise HTTPException(
                409, "Finish or remove what is in Activity > Queue before changing the folder"
            )
        if new["staging_dir"]:
            _check_folder(db, config, new["staging_dir"])
    row = db.get(GeneralOptions, 1) or GeneralOptions(id=1)
    for name in changed:
        setattr(row, name, ",".join(new[name]) if name == "stream_domains" else new[name])
    db.add(row)
    db.flush()
    return effective(environment, row)


def out(request: Request) -> GeneralOut:
    state = request.app.state
    locked = [name for name in EDITABLE if name in state.environment.model_fields_set]
    return GeneralOut(**values(state.settings), locked=locked)


@router.get("")
def show(request: Request) -> GeneralOut:
    return out(request)


@router.put("", dependencies=[Depends(not_in_demo)])
def update(body: GeneralIn, request: Request, db: Db, config: Config) -> GeneralOut:
    with request.app.state.searcher.lock:
        store_general(db, config, request.app.state.environment, body)
        db.commit()
        apply(request.app)
    return out(request)
