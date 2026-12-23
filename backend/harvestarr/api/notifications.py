import re
from typing import Annotated, Literal, NamedTuple
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import select

from .. import notifications
from ..database.models import Notification
from ..notifications import DeliveryError, deliver, validate_url
from .deps import ApiModel, Db, not_in_demo

router = APIRouter(prefix="/notification", tags=["notifications"])
Token = Annotated[str, Field(pattern=r"^[\x21-\x7e]*$", max_length=500)]
PUSHOVER_KEY = re.compile(r"[A-Za-z0-9]{30}")


class NotificationOut(ApiModel):
    """The address can hold a secret, so only its host is shown."""

    id: int
    kind: str
    name: str
    host: str
    has_token: bool
    enabled: bool
    on_missing: bool
    on_import: bool
    on_problem: bool
    last_error: str | None


class NotificationIn(ApiModel):
    kind: Literal["discord", "ntfy", "pushover", "webhook"]
    name: Annotated[str, Field(min_length=1, max_length=100)]
    # Omit when editing to keep what is stored. An empty token removes it.
    url: Annotated[str, Field(min_length=1, max_length=2000)] | None = None
    token: Token | None = None
    user_key: Token | None = None  # only for Pushover, which needs no URL
    enabled: bool = True
    on_missing: bool = True
    on_import: bool = True
    on_problem: bool = True


class NotificationTestIn(NotificationIn):
    id: int | None = None


def _out(row: Notification) -> NotificationOut:
    values = {
        name: getattr(row, name)
        for name in NotificationOut.model_fields
        if name not in ("host", "has_token")
    }
    return NotificationOut(**values, host=urlsplit(row.url).hostname, has_token=bool(row.token))


def _find(db: Db, notification_id: int) -> Notification:
    row = db.get(Notification, notification_id)
    if row is None:
        raise HTTPException(404, "No such connection")
    return row


def _check_name(db: Db, name: str, own_id: int | None = None) -> None:
    other = db.scalar(select(Notification).where(Notification.name == name))
    if other is not None and other.id != own_id:
        raise HTTPException(409, f'A connection named "{name}" already exists')


class Target(NamedTuple):
    url: str
    token: str | None
    user_key: str | None = None


def _pushover(body: NotificationIn, stored: Notification | None) -> Target:
    token = body.token or (stored.token if stored else None)
    user_key = body.user_key or (stored.user_key if stored else None)
    for label, value in (("application token", token), ("user key", user_key)):
        if not PUSHOVER_KEY.fullmatch(value or ""):
            raise HTTPException(400, f"Enter the {label}: 30 letters and digits")
    return Target(notifications.PUSHOVER, token, user_key)


def _target(body: NotificationIn, stored: Notification | None) -> Target:
    """The address and secrets to use. A stored token never goes to a new address."""
    if stored is not None and "pushover" in (body.kind, stored.kind) and body.kind != stored.kind:
        stored = None  # nothing of the one makes sense for the other
    if body.kind == "pushover":
        return _pushover(body, stored)
    url = body.url or (stored.url if stored else None)
    if not url:
        raise HTTPException(400, "Enter a URL")
    try:
        url = validate_url(body.kind, url)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    token = body.token
    if token is None and stored is not None and stored.token:
        if url != stored.url:
            raise HTTPException(400, "Enter the token again, because the URL changed")
        token = stored.token
    return Target(url, token or None)


def _apply(row: Notification, body: NotificationIn, target: Target) -> None:
    for name, value in body.model_dump(exclude={"id", *Target._fields}).items():
        setattr(row, name, value)
    row.url, row.token, row.user_key = target
    row.last_error = None


@router.get("")
def list_notifications(db: Db) -> list[NotificationOut]:
    return [_out(row) for row in db.scalars(select(Notification).order_by(Notification.name))]


@router.post("", status_code=201, dependencies=[Depends(not_in_demo)])
def create(body: NotificationIn, db: Db) -> NotificationOut:
    target = _target(body, None)
    _check_name(db, body.name)
    row = Notification()
    _apply(row, body, target)
    db.add(row)
    db.commit()
    return _out(row)


@router.put("/{notification_id}", dependencies=[Depends(not_in_demo)])
def change(notification_id: int, body: NotificationIn, db: Db) -> NotificationOut:
    row = _find(db, notification_id)
    target = _target(body, row)
    _check_name(db, body.name, notification_id)
    _apply(row, body, target)
    db.commit()
    return _out(row)


@router.delete("/{notification_id}", status_code=204, dependencies=[Depends(not_in_demo)])
def delete(notification_id: int, db: Db) -> None:
    db.delete(_find(db, notification_id))
    db.commit()


@router.post("/test", status_code=204, dependencies=[Depends(not_in_demo)])
def test(body: NotificationTestIn, db: Db) -> None:
    """Send a real message."""
    target = _target(body, _find(db, body.id) if body.id is not None else None)
    try:
        deliver(
            body.kind,
            target.url,
            target.token,
            "test",
            "Harvestarr test",
            "Notifications work.",
            user_key=target.user_key,
        )
    except DeliveryError as error:
        raise HTTPException(400, str(error)) from error
