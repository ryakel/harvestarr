"""What the calendar shows, and when."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from harvestarr.app import create_app
from harvestarr.core.settings import Settings
from harvestarr.core.time import utcnow
from harvestarr.database.models import Application, Finding
from harvestarr.database.session import make_engine, make_sessions

DAY = datetime(2031, 5, 10, tzinfo=UTC)


@pytest.fixture
def api(tmp_path):
    with TestClient(create_app(Settings(config_dir=tmp_path / "config"))) as client:
        login = {"username": "owner", "password": "correct horse"}
        assert client.post("/api/v1/auth/setup", json=login).status_code == 204
        engine = make_engine(tmp_path / "config" / "harvestarr.db")
        client.sessions = make_sessions(engine)
        with client.sessions.begin() as session:
            app = Application(kind="sonarr", name="S", base_url="http://127.0.0.1:9", api_key="x")
            app.enabled = False  # so that no scan replaces what a test adds
            session.add(app)
            session.flush()
            client.app_id = app.id
        yield client
        engine.dispose()


def add(api, title, **values):
    values = {
        "kind": "episode",
        "season": 1,
        "episode": 1,
        "release_date": DAY,
        "monitored": True,
        "availability": "unreleased",
    } | values
    with api.sessions.begin() as session:
        finding = Finding(
            application_id=api.app_id,
            key=title,
            title=title,
            sort_title=title.lower(),
            reason="missingFile",
            explanation="",
            acquisition="none",
            identity_confirmed=True,
            evidence=[],
            external_ids={},
            first_seen_at=utcnow(),
            last_seen_at=utcnow(),
            **values,
        )
        session.add(finding)
        session.flush()
        return finding.id


def ask(api, start=DAY, end=DAY + timedelta(days=1), **params):
    params |= {"start": start.isoformat(), "end": end.isoformat()}
    return api.get("/api/v1/calendar", params=params)


def shown(api, *args, **params):
    response = ask(api, *args, **params)
    assert response.status_code == 200, response.text
    return [item["title"] for item in response.json()]


def test_the_start_counts_and_the_end_does_not(api):
    add(api, "Late", release_date=DAY + timedelta(hours=23))
    add(api, "First")
    add(api, "Film", kind="movie", season=None, episode=None, release_date=DAY + timedelta(hours=1))
    add(api, "Before", release_date=DAY - timedelta(seconds=1))
    add(api, "After", release_date=DAY + timedelta(days=1))
    add(api, "Undated", release_date=None)
    assert shown(api) == ["First", "Film", "Late"]


def test_an_offset_is_understood(api):
    add(api, "Evening", release_date=DAY + timedelta(hours=26))
    start = datetime.fromisoformat("2031-05-10T00:00:00-05:00")
    assert shown(api, start, start + timedelta(days=1)) == ["Evening"]


def test_filters(api):
    add(api, "Wanted")
    add(api, "Unwanted", monitored=False)
    hidden = add(api, "Hidden")
    arrived = add(api, "Arrived")
    api.post("/api/v1/exclusion", json={"findingIds": [hidden]})
    with api.sessions.begin() as session:
        session.execute(update(Finding).where(Finding.id == arrived).values(resolved_at=utcnow()))
    assert shown(api) == ["Wanted"]
    assert shown(api, filter="unmonitored") == ["Unwanted"]
    assert shown(api, filter="excluded") == ["Hidden"]
    assert shown(api, filter="all") == ["Hidden", "Unwanted", "Wanted"]


def test_unusable_ranges_are_refused(api):
    assert ask(api, DAY, DAY).status_code == 400
    assert ask(api, DAY, DAY - timedelta(days=1)).status_code == 400
    assert ask(api, DAY, DAY + timedelta(days=63)).status_code == 400
    assert ask(api, DAY, DAY + timedelta(days=62)).status_code == 200
    naive = {"start": "2031-05-10T00:00:00", "end": "2031-05-11T00:00:00"}
    assert api.get("/api/v1/calendar", params=naive).status_code == 422
