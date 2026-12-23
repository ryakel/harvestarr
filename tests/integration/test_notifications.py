"""What the user is told, when, and what never leaves."""

from datetime import timedelta
from functools import partial

import pytest
from fastapi import FastAPI, Request, Response
from sqlalchemy import select, update
from test_api import api, library, wait_for_scan  # noqa: F401
from test_streaming import app, setup  # noqa: F401

from harvestarr import notifications
from harvestarr.core.time import utcnow
from harvestarr.database.models import Application, Download, Exclusion, Finding, Notification
from harvestarr.notifications import DeliveryError, Notifier, deliver, validate_url

SECRET = "s3cret-path"  # noqa: S105


class Inbox:
    """A service that takes messages, or answers with something else."""

    def __init__(self):
        self.messages, self.tokens, self.answers = [], [], []
        self.app = FastAPI()

        @self.app.post("/{path:path}")
        async def take(path: str, request: Request):
            self.messages.append((path, await request.json()))
            self.tokens.append(request.headers.get("authorization"))
            status = self.answers.pop(0) if self.answers else 204
            return Response(status_code=status, headers={"location": "/elsewhere"})

    def titles(self):
        found = [body["title"] for _, body in self.messages]
        self.messages.clear()
        return found


@pytest.fixture
def inbox(serve):
    inbox = Inbox()
    inbox.url = serve(inbox.app)
    return inbox


class Told:
    """A scanner whose results go to a notifier that is driven by hand."""

    def __init__(self, sessions, scanner, inbox):
        self.sessions, self.scanner, self.inbox = sessions, scanner, inbox
        self.notifier = Notifier(sessions)
        scanner.scanned = lambda application_id, _trigger: self.notifier._after_scan(application_id)
        scanner.failed = self.notifier._after_failure

    def connect(self, **values):
        with self.sessions.begin() as session:
            session.add(
                Notification(
                    kind="webhook", name="Hook", url=f"{self.inbox.url}/{SECRET}", **values
                )
            )

    def change(self, **values):
        with self.sessions.begin() as session:
            session.execute(update(Finding).where(Finding.title == "Glass Harbor").values(**values))

    def settled(self, server):
        """Get past the first scan, which is silent."""
        assert self.scan(server) + self.scan(server) == []

    def scan(self, server):
        self.scanner.scan(server.id, "scheduled")
        return self.inbox.titles()


@pytest.fixture
def told(sessions, scanner, inbox):
    return Told(sessions, scanner, inbox)


def test_the_first_scan_is_silent_and_each_item_is_told_once(told, connect):
    told.connect()
    radarr = connect("radarr")
    assert told.scan(radarr) == []
    assert told.scan(radarr) == []
    told.change(resolved_at=utcnow())  # it had a file, and now it is gone again
    told.scanner.scan(radarr.id, "scheduled")
    [(path, body)] = told.inbox.messages
    assert path == SECRET
    assert body == {
        "event": "missing",
        "title": "radarr is missing 1 movie",
        "message": "Glass Harbor (2024)",
    }
    told.inbox.messages.clear()
    assert told.scan(radarr) == []


def test_a_connection_added_later_starts_with_what_is_new(told, connect):
    radarr = connect("radarr")
    told.scan(radarr)
    told.change(announced=False)
    told.scan(radarr)
    told.connect()
    assert told.scan(radarr) == []


@pytest.mark.parametrize("why", ["fresh", "excluded", "snoozed"])
def test_what_is_not_worth_telling_yet(told, connect, why):
    told.connect()
    radarr = connect("radarr")
    told.settled(radarr)
    told.change(announced=False)
    now = utcnow()
    with told.sessions.begin() as session:
        item = session.scalar(select(Finding).where(Finding.title == "Glass Harbor"))
        if why == "fresh":
            item.release_date = now - timedelta(hours=1)
        else:
            until = now + timedelta(days=1) if why == "snoozed" else None
            session.add(
                Exclusion(
                    application_id=radarr.id,
                    scope="item",
                    key=item.key,
                    title="x",
                    created_at=now,
                    until=until,
                )
            )
    # Without a scan, which would read the release date again.
    told.notifier._after_scan(radarr.id)
    assert told.inbox.titles() == []
    with told.sessions.begin() as session:
        session.query(Exclusion).delete()
    told.change(release_date=now - timedelta(days=2))
    told.notifier._after_scan(radarr.id)
    assert told.inbox.titles() == ["radarr is missing 1 movie"]


def test_a_long_list_is_shortened(told, connect):
    told.connect()
    sonarr = connect("sonarr")
    told.settled(sonarr)
    with told.sessions.begin() as session:
        session.execute(
            update(Finding).values(announced=False, monitored=True, availability="available")
        )
        session.execute(update(Finding).values(release_date=None, acquisition="none"))
    told.notifier._after_scan(sonarr.id)
    [(_, body)] = told.inbox.messages
    lines = body["message"].splitlines()
    assert len(lines) == 11
    assert lines[-1].startswith("and ")


def test_an_outage_is_told_once_and_so_is_its_end(told, connect):
    told.connect()
    radarr = connect("radarr")
    told.scan(radarr)
    radarr.state.mode = "offline"
    assert told.scan(radarr) == []  # it may only be restarting
    assert told.scan(radarr) == ["Harvestarr can't read radarr"]
    assert told.scan(radarr) == told.scan(radarr) == []
    radarr.state.mode = "none"
    assert told.scan(radarr) == ["Harvestarr can read radarr again"]
    assert told.scan(radarr) == []
    radarr.state.mode = "offline"
    told.scan(radarr)
    radarr.state.mode = "none"
    assert told.scan(radarr) == []  # nobody heard of it, so there is nothing to take back


def test_only_what_was_chosen(told, connect):
    told.connect(on_problem=False)
    radarr = connect("radarr")
    told.scan(radarr)
    radarr.state.mode = "offline"
    assert told.scan(radarr) + told.scan(radarr) == []


def test_downloads(told, setup):  # noqa: F811
    told.connect()
    setup.downloader._finished = told.notifier._after_download
    row = setup.run()
    assert told.inbox.titles() == ["Imported: Harbor Lights - S02E05 - Low Tide"]

    def ended(**values):
        with told.sessions.begin() as session:
            session.execute(update(Download).values(kept=False, message="Too short", **values))
        told.notifier._after_download(row.id)
        return told.inbox.titles()

    assert ended(status="failed") == ["Download failed: Harbor Lights - S02E05 - Low Tide"]
    assert ended(status="cancelled") == []
    assert ended(status="failed", automatic=True, attempts=2) == []
    with told.sessions.begin() as session:
        session.execute(update(Download).values(kept=True))
    told.notifier._after_download(row.id)
    assert told.inbox.titles() == ["Not imported: Harbor Lights - S02E05 - Low Tide"]
    told.notifier._after_download(999)  # removed meanwhile


def test_a_lost_message_is_recorded_without_the_address(told, connect, caplog):
    told.connect()
    radarr = connect("radarr")
    told.settled(radarr)
    told.change(announced=False)
    told.inbox.answers = [404]
    caplog.clear()
    told.notifier._after_scan(radarr.id)
    with told.sessions() as session:
        assert session.scalar(select(Notification.last_error)) == "It answered with HTTP 404"
    ours = [r.getMessage() for r in caplog.records if r.name.startswith("harvestarr")]
    assert ours
    assert not any(SECRET in line for line in ours)
    told.change(announced=False)
    told.notifier._after_scan(radarr.id)
    with told.sessions() as session:
        assert session.scalar(select(Notification.last_error)) is None


def test_each_service_gets_its_own_format(inbox):
    deliver("discord", f"{inbox.url}/api/webhooks/1/x", None, "missing", "T", "@everyone")
    deliver("ntfy", f"{inbox.url}/ntfy/my-topic/", "tk", "missing", "Tïtle", "text")
    deliver("webhook", f"{inbox.url}/hook", None, "missing", "T", "x" * 5000)
    discord, ntfy, webhook = inbox.messages
    assert discord == (
        "api/webhooks/1/x",
        {"content": "**T**\n@everyone", "allowed_mentions": {"parse": []}},
    )
    assert ntfy == ("ntfy", {"topic": "my-topic", "title": "Tïtle", "message": "text"})
    assert len(webhook[1]["message"]) == notifications.MAX_LENGTH
    assert inbox.tokens == [None, "Bearer tk", None]


@pytest.mark.parametrize(
    ("answers", "sent", "arrives"),
    [([503, 429], 3, True), ([500, 500, 500], 3, False), ([400], 1, False), ([302], 1, False)],
)
def test_trying_again(inbox, answers, sent, arrives):
    inbox.answers = list(answers)
    try:
        deliver("webhook", f"{inbox.url}/x", None, "test", "T", "t", attempts=3)
        arrived = True
    except DeliveryError:
        arrived = False
    assert (len(inbox.messages), arrived) == (sent, arrives)  # and a redirect is not followed


USER, APP = "u" * 30, "a" * 30


def test_pushover(inbox):
    send = partial(deliver, "pushover", f"{inbox.url}/1", APP, "missing", user_key=USER)
    send("T", "<b>text</b>")
    send("T", "x" * 5000)
    send("T", "")
    first, long, empty = [body for _, body in inbox.messages]
    assert first == {"token": APP, "user": USER, "title": "T", "message": "<b>text</b>"}
    assert len(long["message"]) == 1024
    assert empty["message"] == "T"  # it refuses an empty one
    assert inbox.tokens == [None] * 3


@pytest.mark.parametrize(
    ("answers", "sent", "problem"),
    [([400], 1, "Check the application token"), ([429], 1, "used up"), ([500, 200], 2, None)],
)
def test_pushover_is_not_asked_again_after_a_refusal(inbox, answers, sent, problem):
    inbox.answers = list(answers)
    send = partial(deliver, "pushover", f"{inbox.url}/1", APP, "test", "T", "t", USER, attempts=3)
    if problem:
        with pytest.raises(DeliveryError, match=problem):
            send()
    else:
        send()
    assert len(inbox.messages) == sent


def test_setting_up_pushover(library, inbox, monkeypatch):  # noqa: F811
    monkeypatch.setattr(notifications, "PUSHOVER", f"{inbox.url}/1/messages.json")
    path = "/api/v1/notification"
    body = {"kind": "pushover", "name": "Phone", "token": APP, "userKey": USER}
    for wrong in ({"token": None}, {"userKey": None}, {"userKey": "short"}):
        assert library.post(path, json=body | wrong).status_code == 400
    # The address is fixed, so the keys can't be sent elsewhere.
    made = library.post(path, json=body | {"url": f"{inbox.url}/elsewhere"})
    assert made.status_code == 201
    assert USER not in made.text
    assert APP not in made.text
    one = made.json()["id"]
    edit = {"kind": "pushover", "name": "Phone", "id": one}
    assert library.post(f"{path}/test", json=edit).status_code == 204
    [(address, sent)] = inbox.messages
    assert (address, sent["user"], sent["token"]) == ("1/messages.json", USER, APP)

    # Another type starts from nothing.
    hook = {"kind": "webhook", "name": "Phone"}
    assert library.put(f"{path}/{one}", json=hook).status_code == 400
    moved = library.put(f"{path}/{one}", json=hook | {"url": f"{inbox.url}/hook"})
    assert moved.json()["hasToken"] is False
    assert library.put(f"{path}/{one}", json=edit).status_code == 400


@pytest.mark.parametrize(
    ("kind", "url"),
    [
        ("webhook", "ftp://example.com/x"),
        ("webhook", "example.com/x"),
        ("webhook", "https://user:pass@example.com/x"),
        ("webhook", "https://example.com:99999/x"),
        ("ntfy", "https://ntfy.sh/"),
        ("ntfy", "https://ntfy.sh/topic?auth=x"),
    ],
)
def test_addresses_that_cannot_work(kind, url):
    with pytest.raises(ValueError):
        validate_url(kind, url)


def test_the_interface_never_gives_back_a_secret(library, inbox):  # noqa: F811
    path = "/api/v1/notification"
    body = {
        "kind": "webhook",
        "name": "Hook",
        "url": f"{inbox.url}/{SECRET}",
        "token": "tok3n",
    }
    assert library.post(path, json=body | {"url": None}).status_code == 400
    assert library.post(path, json=body | {"url": "nonsense"}).status_code == 400
    assert library.post(f"{path}/test", json=body).status_code == 204
    made = library.post(path, json=body)
    assert made.status_code == 201
    assert library.post(path, json=body).status_code == 409
    listed = library.get(path)
    for response in (made, listed):
        assert SECRET not in response.text
        assert "tok3n" not in response.text
    [item] = listed.json()
    assert (item["host"], item["hasToken"], item["onMissing"]) == ("127.0.0.1", True, True)

    # What is stored is used without sending it again, but a token stays with its address.
    one = f"{path}/{item['id']}"
    edit = {"kind": "webhook", "name": "Renamed"}
    assert library.post(f"{path}/test", json=edit | {"id": item["id"]}).status_code == 204
    assert inbox.tokens == ["Bearer tok3n"] * 2
    moved = edit | {"id": item["id"], "url": f"{inbox.url}/other"}
    assert library.post(f"{path}/test", json=moved).status_code == 400
    assert len(inbox.messages) == 2
    assert library.put(one, json=edit | {"token": ""}).json()["hasToken"] is False

    inbox.answers = [500]
    failed = library.post(f"{path}/test", json=edit | {"id": item["id"]})
    assert failed.json()["detail"] == "It answered with HTTP 500"
    assert library.delete(one).status_code == 204
    assert library.get(path).json() == []


def test_the_running_application_sends(library, inbox):  # noqa: F811
    made = library.post(
        "/api/v1/notification",
        json={"kind": "webhook", "name": "Hook", "url": f"{inbox.url}/x"},
    )
    assert made.status_code == 201
    library.radarr.state.mode = "offline"
    for count in (3, 4):
        library.post(
            "/api/v1/command",
            json={"name": "DiscoveryScan", "applicationId": library.radarr_id},
        )
        wait_for_scan(library, count)
    library.app.state.notifier.stop()  # after what it was told so far
    assert [body["title"] for _, body in inbox.messages] == ["Harvestarr can't read Radarr"]


def test_deleting_an_application_meanwhile(told, connect):
    radarr = connect("radarr")
    with told.sessions.begin() as session:
        session.delete(session.get(Application, radarr.id))
    told.notifier._after_scan(radarr.id)
    told.notifier._after_failure(radarr.id)
