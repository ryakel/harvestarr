from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import select

from ..database.models import Notification
from ..notifications import DeliveryError, deliver, validate_url
from .deps import ApiModel, Db, not_in_demo

router = APIRouter(prefix="/notification", tags=["notifications"])
Token = Annotated[str, Field(pattern=r"^[\x21-\x7e]*$", max_length=500)]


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
    kind: Literal["discord", "ntfy", "webhook"]
    name: Annotated[str, Field(min_length=1, max_length=100)]
    # Omit when editing to keep what is stored. An empty token removes it.
    url: Annotated[str, Field(min_length=1, max_length=2000)] | None = None
    token: Token | None = None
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


def _target(body: NotificationIn, stored: Notification | None) -> tuple[str, str | None]:
    """The address and token to use. A stored token never goes to a new address."""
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
    return url, token or None


def _apply(row: Notification, body: NotificationIn, url: str, token: str | None) -> None:
    for name, value in body.model_dump(exclude={"id", "url", "token"}).items():
        setattr(row, name, value)
    row.url, row.token, row.last_error = url, token, None


@router.get("")
def list_notifications(db: Db) -> list[NotificationOut]:
    return [_out(row) for row in db.scalars(select(Notification).order_by(Notification.name))]


@router.post("", status_code=201, dependencies=[Depends(not_in_demo)])
def create(body: NotificationIn, db: Db) -> NotificationOut:
    url, token = _target(body, None)
    _check_name(db, body.name)
    row = Notification()
    _apply(row, body, url, token)
    db.add(row)
    db.commit()
    return _out(row)


@router.put("/{notification_id}", dependencies=[Depends(not_in_demo)])
def change(notification_id: int, body: NotificationIn, db: Db) -> NotificationOut:
    row = _find(db, notification_id)
    url, token = _target(body, row)
    _check_name(db, body.name, notification_id)
    _apply(row, body, url, token)
    db.commit()
    return _out(row)


@router.delete("/{notification_id}", status_code=204, dependencies=[Depends(not_in_demo)])
def delete(notification_id: int, db: Db) -> None:
    db.delete(_find(db, notification_id))
    db.commit()


@router.post("/test", status_code=204, dependencies=[Depends(not_in_demo)])
def test(body: NotificationTestIn, db: Db) -> None:
    """Send a real message."""
    url, token = _target(body, _find(db, body.id) if body.id is not None else None)
    try:
        deliver(body.kind, url, token, "test", "Harvestarr test", "Notifications work.")
    except DeliveryError as error:
        raise HTTPException(400, str(error)) from error
