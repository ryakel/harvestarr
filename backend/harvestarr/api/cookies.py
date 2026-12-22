"""Cookies files for streaming sites. Their contents go in, and never come out."""

import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path as FilePath
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import Field
from sqlalchemy import select

from ..database.models import Stream, StreamService
from .deps import ApiModel, Config, Db, not_in_demo

router = APIRouter(prefix="/stream/cookies", tags=["streams"])
NAME = r"^\w[\w.-]{0,99}$"
Name = Annotated[str, Path(pattern=NAME)]


class CookiesOut(ApiModel):
    name: str
    changed_at: datetime


class CookiesIn(ApiModel):
    content: Annotated[str, Field(max_length=1_000_000, repr=False)]


def folder(config: Config) -> FilePath:
    return config.config_dir / "cookies"


def _is_cookies_file(text: str) -> bool:
    """Whether it is in the format browsers' export tools and yt-dlp use, with a cookie in it."""
    rows = [
        line.removeprefix("#HttpOnly_")
        for line in text.splitlines()
        if line.strip() and (not line.startswith("#") or line.startswith("#HttpOnly_"))
    ]
    return bool(rows) and all(len(row.split("\t")) == 7 for row in rows)


@router.get("")
def list_cookies(config: Config) -> list[CookiesOut]:
    try:
        files = [path for path in folder(config).iterdir() if path.is_file()]
    except FileNotFoundError:
        return []
    return [
        CookiesOut(name=path.name, changed_at=datetime.fromtimestamp(path.stat().st_mtime, UTC))
        for path in sorted(files)
        if not path.name.startswith(".")
    ]


@router.put("/{name}", status_code=204, dependencies=[Depends(not_in_demo)])
def save(name: Name, body: CookiesIn, config: Config) -> None:
    if not _is_cookies_file(body.content):
        raise HTTPException(400, "This is not a cookies file in the Netscape format")
    target = folder(config)
    temporary = None
    try:
        target.mkdir(mode=0o700, exist_ok=True)
        # mkstemp makes it readable only by us, and the rename replaces the old one in one step.
        handle, temporary = tempfile.mkstemp(dir=target, prefix=".")
        with os.fdopen(handle, "w") as file:
            file.write(body.content)
        os.replace(temporary, target / name)
    except OSError as error:
        if temporary:
            FilePath(temporary).unlink(missing_ok=True)
        raise HTTPException(500, f"Can't write to {target}: {error.strerror}") from error


@router.delete("/{name}", status_code=204, dependencies=[Depends(not_in_demo)])
def delete(name: Name, db: Db, config: Config) -> None:
    users = [
        *db.scalars(select(Stream.series_title).where(Stream.cookies_file == name)),
        *db.scalars(select(StreamService.title).where(StreamService.cookies_file == name)),
    ]
    if users:
        raise HTTPException(409, f"Still used by {', '.join(sorted(set(users)))}")
    try:
        (folder(config) / name).unlink()
    except FileNotFoundError as error:
        raise HTTPException(404, "No such file") from error
    except OSError as error:
        raise HTTPException(500, f"Can't delete it: {error.strerror}") from error
