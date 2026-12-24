"""Changing what Radarr and Sonarr track, and their import lists. Only on a click."""

import logging
import threading
import time
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from .actions import ACTIVE_DOWNLOAD, record, send
from .core.redaction import redact
from .database.models import Action, Application, Download, Finding, LibraryItem
from .integrations.arr import check_identity
from .integrations.client import NotFoundError, UpstreamError
from .integrations.manage import (
    KINDS,
    ManageClient,
    Monitor,
    look_up_one,
    read_blocked,
    read_choices,
    read_lists,
    removal_problem,
)

logger = logging.getLogger(__name__)
# Sonarr fetches the episodes of a new series after it has answered.
SETTLE_SECONDS = 30


def default_client(application: Application) -> ManageClient:
    # Reading is retried. Changing something never is.
    return ManageClient(application.base_url, application.api_key, timeout=30)


def not_allowed(application: Application) -> str | None:
    if application.enabled and application.allow_manage:
        return None
    return f"Adding and removing are turned off for {application.name}"


class Librarian:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        scan: Callable[[int], None],
        client_factory: Callable[[Application], ManageClient] = default_client,
    ):
        self._sessions = sessions
        self._scan = scan
        self._client_factory = client_factory
        self._lock = threading.Lock()  # one at a time, so two clicks can't both pass the checks
        self._again: dict[int, float] = {}  # applications to scan once more, and when

    def scan_again(self) -> None:
        """Called every few seconds."""
        for application_id, due in list(self._again.items()):
            if time.monotonic() >= due:
                del self._again[application_id]
                self._scan(application_id)

    def add(
        self,
        application_id: int,
        external_id: int,
        *,
        profile_id: int,
        folder: str,
        monitor: Monitor,
        search: bool,
    ) -> Action | None:
        with self._lock:
            with self._sessions() as session:
                application = session.get(Application, application_id)
            if application is None:
                return None
            kind = application.kind
            key = f"tmdb:{external_id}" if kind == "radarr" else f"tvdb-series:{external_id}"
            title = f"{KINDS[kind].prefix.upper()} {external_id}"

            def refuse(reason: str, status: str = "refused") -> Action:
                return record(self._sessions, application, key, title, status, reason, "add")

            if reason := not_allowed(application):
                return refuse(reason)
            if search and not application.allow_search:
                return refuse(f"Searches are turned off for {application.name}")
            with self._client_factory(application) as client:
                try:
                    check_identity(client, kind)
                    found = look_up_one(client, kind, external_id)
                    title = f"{found.title} ({found.year})" if found.year else found.title
                    if found.id:
                        return refuse(f"It is already in {application.name}")
                    profiles, folders = read_choices(client)
                except UpstreamError as error:
                    return refuse(redact(error), "failed")
                if profile_id not in {profile.id for profile in profiles}:
                    return refuse("That quality profile no longer exists")
                if folder not in folders:
                    return refuse("That folder is not available")

                def start() -> tuple[bool, str]:
                    client.add(
                        kind,
                        found,
                        profile_id=profile_id,
                        folder=folder,
                        monitor=monitor,
                        search=search,
                    )
                    then = " and is searching for it" if search else ""
                    return True, f"{application.name} added it{then}"

                action = send(self._sessions, application, key, title, start, "add")
            if action.status == "sent":
                with self._sessions.begin() as session:
                    if stored := session.get(Application, application_id):
                        stored.add_choices = {
                            "profileId": profile_id,
                            "folder": folder,
                            "monitor": monitor,
                        }
            self._changed(application, action)
            if kind == "sonarr" and action.status != "failed":
                self._again[application_id] = time.monotonic() + SETTLE_SECONDS
            return action

    def remove(self, item_id: int, block: bool) -> Action | None:
        with self._lock:
            with self._sessions() as session:
                row = session.execute(
                    select(LibraryItem, Application)
                    .join(Application)
                    .where(LibraryItem.id == item_id)
                ).first()
                if row is None:
                    return None
                item, application = row
                busy = session.scalar(
                    select(Download.id)
                    .join(Finding)
                    .where(
                        Finding.application_id == application.id,
                        (Finding.key == item.key) | (Finding.group_key == item.key),
                        Download.status.in_(ACTIVE_DOWNLOAD),
                    )
                )
            title = f"{item.title} ({item.year})" if item.year else item.title

            def refuse(reason: str, status: str = "refused") -> Action:
                return record(
                    self._sessions, application, item.key, title, status, reason, "remove"
                )

            if reason := not_allowed(application):
                return refuse(reason)
            if busy:
                return refuse("Harvestarr is downloading something for it")
            with self._client_factory(application) as client:
                try:
                    reason = removal_problem(client, application.kind, item.upstream_id, item.key)
                except NotFoundError:
                    self._scan(application.id)
                    return refuse(f"It is no longer in {application.name}")
                except UpstreamError as error:
                    return refuse(redact(error), "failed")
                if reason:
                    return refuse(reason)

                def start() -> tuple[bool, str]:
                    client.remove(application.kind, item.upstream_id, block)
                    lists = " Lists won't add it again" if block else ""
                    return True, f"{application.name} removed it and kept its files.{lists}"

                action = send(self._sessions, application, item.key, title, start, "remove")
            if action.status == "sent":
                # The scan would do this too, but the page is refreshed before that.
                with self._sessions.begin() as session:
                    if stored := session.get(LibraryItem, item.id):
                        session.delete(stored)
            self._changed(application, action)
            return action

    def switch_list(self, application_id: int, list_id: int, name: str, on: bool) -> Action | None:
        def prepare(client: ManageClient, application: Application) -> str | Callable:
            found = next((row for row in read_lists(client) if row.id == list_id), None)
            if found is None or found.name != name:
                return "That list has changed or is gone. Reload the page"
            if found.on == on:
                return f"It is already {'on' if on else 'off'}"

            def start() -> tuple[bool, str]:
                client.switch_list(application.kind, list_id, on)
                return True, f"{application.name} turned the list {'on' if on else 'off'}"

            return start

        return self._about_lists(application_id, f"list:{list_id}", name, "list", prepare)

    def unblock(self, application_id: int, exclusion_id: int, external_id: int) -> Action | None:
        def prepare(client: ManageClient, application: Application) -> str | Callable:
            rows = read_blocked(client, application.kind)
            found = next((row for row in rows if row.id == exclusion_id), None)
            if found is None or found.external_id != external_id:
                return "It is no longer blocked. Reload the page"

            def start() -> tuple[bool, str]:
                client.unblock(application.kind, exclusion_id)
                return True, f"Lists in {application.name} can add {found.name} again"

            return start

        key = f"blocked:{external_id}"
        return self._about_lists(application_id, key, f"ID {external_id}", "unblock", prepare)

    def _about_lists(
        self,
        application_id: int,
        key: str,
        title: str,
        kind: str,
        prepare: Callable[[ManageClient, Application], str | Callable],
    ) -> Action | None:
        """`prepare` looks at it as it is now, and returns what to do, or why not."""
        with self._lock:
            with self._sessions() as session:
                application = session.get(Application, application_id)
            if application is None:
                return None

            def refuse(reason: str, status: str = "refused") -> Action:
                return record(self._sessions, application, key, title, status, reason, kind)

            if reason := not_allowed(application):
                return refuse(reason)
            with self._client_factory(application) as client:
                try:
                    check_identity(client, application.kind)
                    start = prepare(client, application)
                except UpstreamError as error:
                    return refuse(redact(error), "failed")
                if isinstance(start, str):
                    return refuse(start)
                return send(self._sessions, application, key, title, start, kind)

    def _changed(self, application: Application, action: Action) -> None:
        if action.status in ("sent", "unknown"):
            self._scan(application.id)
