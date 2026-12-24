"""Merge a complete discovery result into the stored findings."""

from dataclasses import asdict, dataclass
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..database.models import Application, Finding, LibraryItem, MediaGroup
from .types import DiscoveryResult


@dataclass(frozen=True)
class Changes:
    added: int
    resolved: int
    open: int


def reconcile(
    session: Session, application: Application, result: DiscoveryResult, now: datetime
) -> Changes:
    """Make stored findings mirror ``result``. Safe to repeat.

    Only call this with a complete result: anything open that ``result`` does
    not mention is marked resolved.
    """
    stored = {
        row.key: row
        for row in session.scalars(select(Finding).where(Finding.application_id == application.id))
    }
    drafts = {draft.key: draft for draft in result.findings}
    added = 0
    for key, draft in drafts.items():
        values = asdict(draft)
        values["evidence"] = list(values["evidence"])
        row = stored.get(key)
        if row is None:
            row = Finding(application_id=application.id, first_seen_at=now)
            session.add(row)
            added += 1
        elif row.resolved_at is not None:
            added += 1
            row.announced = False  # missing again is news again
        for name, value in values.items():
            setattr(row, name, value)
        row.last_seen_at = now
        row.resolved_at = None

    resolved = 0
    for key, row in stored.items():
        if key not in drafts and row.resolved_at is None:
            row.resolved_at = now
            resolved += 1

    session.execute(delete(MediaGroup).where(MediaGroup.application_id == application.id))
    groups = {group.key: group for group in result.groups}
    session.add_all(
        MediaGroup(application_id=application.id, **asdict(group)) for group in groups.values()
    )
    _store_library(session, application, result)
    application.library_size = result.library_size
    return Changes(added=added, resolved=resolved, open=len(drafts))


def _store_library(session: Session, application: Application, result: DiscoveryResult) -> None:
    """Update in place, so that open pages and stored posters keep their ids."""
    stored = {
        row.key: row
        for row in session.scalars(
            select(LibraryItem).where(LibraryItem.application_id == application.id)
        )
    }
    items = {item.key: item for item in result.items}
    for key, item in items.items():
        row = stored.pop(key, None)
        if row is None:
            row = LibraryItem(application_id=application.id)
            session.add(row)
        for name, value in asdict(item).items():
            setattr(row, name, value)
    for row in stored.values():
        session.delete(row)
