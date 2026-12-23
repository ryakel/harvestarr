"""Searching: off by default, rechecked, sent once, and always recorded."""

from datetime import timedelta

import httpx2
import pytest
from sqlalchemy import select

from harvestarr.actions import Searcher
from harvestarr.database.models import Action, Application, Finding
from harvestarr.integrations.client import UpstreamError
from harvestarr.integrations.search import SearchClient


@pytest.fixture
def searcher(sessions):
    return Searcher(sessions, lambda app: SearchClient(app.base_url, app.api_key, backoff=0))


@pytest.fixture
def ready(connect, scanner, sessions):
    """A scanned application that allows searches."""

    def start(kind, allow=True):
        server = connect(kind)
        with sessions.begin() as session:
            session.get(Application, server.id).allow_search = allow
        scanner.scan(server.id, "manual")
        server.state.requests.clear()
        return server

    return start


@pytest.fixture
def find(sessions):
    def _find(title):
        with sessions() as session:
            return session.scalar(select(Finding).where(Finding.title == title)).id

    return _find


def writes(server):
    return [request for request in server.state.requests if request[0] != "GET"]


def test_a_search_is_sent_once_and_recorded(ready, searcher, find, sessions):
    server = ready("radarr")
    glass = find("Glass Harbor")
    [action] = searcher.search([glass])
    assert (action.status, action.title) == ("sent", "Glass Harbor (2024)")
    assert writes(server) == [("POST", "/api/v3/command")]

    server.state.library["queue"].pop()  # not in the queue yet, so only we know
    [again] = searcher.search([glass])
    assert again.status == "refused" and "last 10 minutes" in again.message
    assert len(writes(server)) == 1
    with sessions() as session:
        assert list(session.scalars(select(Action.status))) == ["sent", "refused"]


def test_episodes_can_be_searched(ready, searcher, find):
    server = ready("sonarr")
    [action] = searcher.search([find("Low Tide")])
    assert (action.status, action.title) == ("sent", "Harbor Lights - S02E05 - Low Tide")
    low_tide = next(
        row["id"]
        for rows in server.state.library["episodes"].values()
        for row in rows
        if row["title"] == "Low Tide"
    )
    assert server.state.library["queue"][-1]["episodeId"] == low_tide


def test_searching_is_off_until_allowed(ready, searcher, find):
    server = ready("radarr", allow=False)
    [action] = searcher.search([find("Glass Harbor")])
    assert action.status == "refused" and "turned off" in action.message
    assert server.state.requests == []


@pytest.mark.parametrize(
    "title, reason",
    [
        ("Saltmarsh Rising", "Already in the queue"),
        ("The Long Way to Marrow", "needs attention"),
        ("The Cartographer: Edge of the Map", "not in the library"),
        ("Untitled Tidewater Project", "not out yet"),
    ],
)
def test_the_last_scan_can_rule_a_search_out(ready, searcher, find, title, reason):
    server = ready("radarr")
    [action] = searcher.search([find(title)])
    assert action.status == "refused" and reason in action.message
    assert server.state.requests == []


def movie(server, title):
    return next(m for m in server.state.library["movies"] if m["title"] == title)


@pytest.mark.parametrize("mode", ["client-lost", "client-down"])
def test_an_unknown_queue_refuses(ready, searcher, find, mode):
    server = ready("radarr")
    server.state.mode = mode
    [action] = searcher.search([find("Glass Harbor")])
    assert action.status == "refused" and "could not be read" in action.message
    assert writes(server) == []


@pytest.mark.parametrize("mode", ["offline", "unauthorized", "truncated-queue"])
def test_a_failed_recheck_sends_nothing(ready, searcher, find, mode):
    server = ready("radarr")
    server.state.mode = mode
    [action] = searcher.search([find("Glass Harbor")])
    assert action.status == "failed"
    assert writes(server) == []


def test_changes_since_the_last_scan_are_noticed(ready, searcher, find):
    server = ready("radarr")
    glass, row = find("Glass Harbor"), movie(server, "Glass Harbor")

    row["hasFile"] = True
    assert "already has a file" in searcher.search([glass])[0].message
    row["hasFile"] = False

    row["tmdbId"] += 1  # the library was rebuilt and the id now means another movie
    assert "changed since" in searcher.search([glass])[0].message
    row["tmdbId"] -= 1

    server.state.library["queue"].append({"id": 99, "movieId": row["id"], "status": "queued"})
    assert "Already in the queue" in searcher.search([glass])[0].message
    assert writes(server) == []


def test_a_lost_reply_is_not_retried_and_not_called_a_failure(ready, sessions, find):
    server = ready("radarr")
    sent = []

    class LosesReplies(httpx2.HTTPTransport):
        def handle_request(self, request):
            if request.method == "POST":
                sent.append(request)
                raise httpx2.ReadTimeout("timed out")
            return super().handle_request(request)

    searcher = Searcher(
        sessions, lambda app: SearchClient(app.base_url, app.api_key, transport=LosesReplies())
    )
    glass = find("Glass Harbor")
    assert searcher.search([glass])[0].status == "unknown"
    assert searcher.search([glass])[0].status == "refused"
    assert len(sent) == 1
    assert server.state.mode == "none"


def test_a_crash_while_sending_is_recorded_as_unknown(ready, searcher, find, sessions, monkeypatch):
    ready("radarr")

    def crash(*_args):
        raise SystemExit

    monkeypatch.setattr(SearchClient, "start_search", crash)
    with pytest.raises(SystemExit):
        searcher.search([find("Glass Harbor")])
    searcher.recover_interrupted()
    with sessions() as session:
        assert session.scalar(select(Action.status)) == "unknown"


def test_the_record_outlives_the_application(ready, searcher, find, sessions):
    server = ready("radarr")
    searcher.search([find("Glass Harbor")])
    with sessions.begin() as session:
        session.delete(session.get(Application, server.id))
    with sessions() as session:
        action = session.scalar(select(Action))
        assert (action.application_id, action.application_name) == (None, "radarr")


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("POST", "command", {"name": "RefreshMovie", "movieIds": [1]}),
        ("POST", "command", {"name": "MoviesSearch", "movieIds": [1, 2]}),
        ("POST", "command", {"name": "MoviesSearch", "movieIds": []}),
        ("POST", "command", {"name": "MoviesSearch", "movieIds": ["1"]}),
        ("POST", "command", {"name": "MoviesSearch", "movieIds": [1], "extra": True}),
        ("POST", "command", {"name": "EpisodeSearch", "movieIds": [1]}),
        ("POST", "command", ["MoviesSearch"]),
        ("POST", "movie", {"name": "MoviesSearch", "movieIds": [1]}),
        ("PUT", "command", {"name": "MoviesSearch", "movieIds": [1]}),
        ("DELETE", "movie/1", None),
    ],
)
def test_nothing_but_a_single_search_can_be_sent(method, path, body):
    def fail(request):
        raise AssertionError("must not leave the process")

    client = SearchClient("http://arr.test", "k", transport=httpx2.MockTransport(fail))
    with client, pytest.raises(UpstreamError, match="not a permitted action"):
        client._http.request(method, f"api/v3/{path}", json=body)


@pytest.mark.parametrize(
    ("kind", "title", "finds", "says"),
    [
        ("radarr", "Glass Harbor", 1, "sent 1 release to"),
        ("sonarr", "Low Tide", 2, "sent 2 releases to"),
        ("sonarr", "Low Tide", 0, "downloaded nothing"),
    ],
)
def test_how_a_search_ended(ready, searcher, find, sessions, kind, title, finds, says):
    server = ready(kind)
    server.state.finds = finds
    [action] = searcher.search([find(title)])
    [running] = server.state.searches.values()

    def now():
        with sessions() as session:
            return session.get(Action, action.id)

    running["status"] = "started"
    searcher.follow_up()
    assert now().command_id and now().grabbed is None

    server.state.mode = "offline"
    running["status"] = "completed"
    searcher.follow_up()
    assert now().command_id  # so it asks again

    server.state.mode = "none"
    searcher.follow_up()
    assert (now().command_id, now().grabbed, now().status) == (None, finds, "sent")
    assert says in now().message
    server.state.requests.clear()
    searcher.follow_up()
    assert server.state.requests == []


@pytest.mark.parametrize(
    "ended",
    [
        {"status": "failed", "message": "1 reports downloaded"},
        {"message": "Completed"},
        {"message": None},
        {"name": "RefreshMovie"},  # the id was given to something else
    ],
)
def test_a_search_that_does_not_say_how_it_ended(ready, searcher, find, sessions, ended):
    server = ready("radarr")
    [action] = searcher.search([find("Glass Harbor")])
    server.state.searches[action.command_id] |= ended
    searcher.follow_up()
    with sessions() as session:
        action = session.get(Action, action.id)
    assert (action.command_id, action.grabbed) == (None, None)
    assert "did not say" in action.message


def test_a_search_is_not_followed_forever(ready, searcher, find, sessions):
    server = ready("radarr")
    [action] = searcher.search([find("Glass Harbor")])
    with sessions.begin() as session:
        session.get(Action, action.id).requested_at -= timedelta(hours=2)
    server.state.requests.clear()
    searcher.follow_up()
    assert server.state.requests == []
    with sessions() as session:
        assert session.get(Action, action.id).command_id is None


def test_a_forgotten_search_does_not_hold_up_the_others(ready, searcher, find, sessions):
    server = ready("sonarr")
    actions = searcher.search([find("Low Tide"), find("Mile Marker Zero")])
    assert [action.status for action in actions] == ["sent", "sent"]
    del server.state.searches[actions[0].command_id]
    searcher.follow_up()
    with sessions() as session:
        assert [session.get(Action, a.id).grabbed for a in actions] == [None, 1]
        assert not session.scalar(select(Action).where(Action.command_id.is_not(None)))
