"""Everything Stream Harvestarr kept in a file can be set, or taken over, in the interface."""

import json
import logging
import stat
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_streaming import LOGIN, STREAM, Site, app, wait_for_findings  # noqa: F401

from harvestarr.app import create_app
from harvestarr.core.settings import Settings
from harvestarr.core.time import utcnow
from harvestarr.database.models import Application, Download, Stream, StreamService
from harvestarr.streaming.config import resolve

FIXTURES = Path(__file__).parents[1] / "fixtures"
CONFIG = (FIXTURES / "stream_harvestarr_config.yml").read_text()
RECORDED = json.loads((FIXTURES / "stream_harvestarr_config.json").read_text())
COOKIES = "# Netscape HTTP Cookie File\n.videos.example\tTRUE\t/\tTRUE\t0\tid\thunter2\n"
GENERAL = "/api/v1/system/settings"
IMPORT = "/api/v1/stream/import"


@pytest.fixture(autouse=True)
def _log_level():
    before = logging.getLogger().level
    yield
    logging.getLogger().setLevel(before)


@pytest.fixture
def start(tmp_path, upstream):
    """Start Harvestarr with nothing set by the environment but its folder."""
    clients = []

    def _start(connect=True, **settings):
        client = TestClient(
            create_app(Settings(config_dir=tmp_path / "config", **settings), Site())
        )
        client.__enter__()
        clients.append(client)
        if client.post("/api/v1/auth/setup", json=LOGIN).status_code >= 400:
            client.post("/api/v1/auth/login", json=LOGIN)
        if connect:
            client.server = upstream("sonarr")
            body = {"kind": "sonarr", "name": "Sonarr", "baseUrl": client.server.url}
            client.post("/api/v1/application", json=body | {"apiKey": "demo"})
            wait_for_findings(client, "episode")
        return client

    yield _start
    for client in clients:
        client.__exit__(None, None, None)


def test_general_settings_take_effect_at_once_and_last(start, tmp_path):
    client = start(connect=False)
    staging = tmp_path / "staging"
    staging.mkdir()
    before = client.get(GENERAL).json()
    assert before == {
        "scanIntervalMinutes": 60,
        "logLevel": "INFO",
        "stagingDir": None,
        "streamDomains": ["youtube.com", "youtu.be"],
        "locked": [],
    }
    body = {
        "scanIntervalMinutes": 30,
        "logLevel": "DEBUG",
        "stagingDir": str(staging),
        "streamDomains": ["youtube.com", "Videos.Example"],
    }
    saved = client.put(GENERAL, json=body).json()
    assert saved == body | {"streamDomains": ["youtube.com", "videos.example"], "locked": []}
    state = client.app.state
    assert state.scheduler.interval.total_seconds() == 1800
    assert state.downloader.staging == staging
    assert state.site.domains == ["youtube.com", "videos.example"]
    assert logging.getLogger().level == logging.DEBUG
    assert client.get("/api/v1/system/status").json()["stagingDirectory"] == str(staging)

    client.__exit__(None, None, None)
    assert start(connect=False).get(GENERAL).json() == saved


def test_the_environment_wins(start):
    client = start(connect=False, scan_interval_minutes=15, stream_domains="youtube.com")
    shown = client.get(GENERAL).json()
    assert shown["locked"] == ["scan_interval_minutes", "stream_domains"]
    response = client.put(GENERAL, json=shown | {"scanIntervalMinutes": 20})
    assert response.status_code == 409
    assert "HARVESTARR_SCAN_INTERVAL_MINUTES" in response.text
    assert client.put(GENERAL, json=shown | {"logLevel": "WARNING"}).status_code == 200


def test_an_empty_variable_is_not_a_setting(monkeypatch):
    monkeypatch.setenv("HARVESTARR_STAGING_DIR", "")
    assert Settings().staging_dir is None
    assert "staging_dir" not in Settings().model_fields_set


@pytest.mark.parametrize(
    "change",
    [
        {"scanIntervalMinutes": 4},
        {"logLevel": "LOUD"},
        {"stagingDir": "relative"},
        {"stagingDir": "/does/not/exist"},
        {"stagingDir": "/"},
        {"streamDomains": []},
        {"streamDomains": ["com"]},
        {"streamDomains": ["127.0.0.1"]},
        {"streamDomains": ["youtube.com,evil"]},
        {"streamDomains": ["https://youtube.com"]},
    ],
)
def test_bad_general_settings(start, change):
    client = start(connect=False)
    before = client.get(GENERAL).json()
    assert client.put(GENERAL, json=before | change).status_code in (400, 422)
    assert client.get(GENERAL).json() == before


def test_the_staging_folder_stays_while_it_is_in_use(start, tmp_path):
    client = start(connect=False)
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    body = client.get(GENERAL).json() | {"stagingDir": str(tmp_path / "a")}
    assert client.put(GENERAL, json=body).status_code == 200
    with client.app.state.sessions.begin() as session:
        row = {"application_name": "x", "title": "x", "video_title": "x", "url": "x"}
        session.add(
            Download(**row, folder="harvestarr-x", status="failed", kept=True, created_at=utcnow())
        )
    assert client.put(GENERAL, json=body | {"stagingDir": str(tmp_path / "b")}).status_code == 409


def test_settings_need_a_login(start):
    client = start(connect=False)
    client.cookies.clear()
    for path in (GENERAL, "/api/v1/stream/cookies"):
        assert client.get(path).status_code == 401
    assert client.post(IMPORT, json={"content": CONFIG}).status_code == 401


def test_cookies_go_in_and_never_come_out(app, tmp_path):  # noqa: F811
    path = "/api/v1/stream/cookies"
    assert app.get(path).json() == []
    assert app.put(f"{path}/mine.txt", json={"content": COOKIES}).status_code == 204
    file = tmp_path / "config/cookies/mine.txt"
    assert file.read_text() == COOKIES
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    listed = app.get(path)
    assert [row["name"] for row in listed.json()] == ["mine.txt"]
    assert "hunter2" not in listed.text
    for name in ("..%2Fharvestarr.db", ".hidden", "a%2Fb"):
        assert app.put(f"{path}/{name}", json={"content": COOKIES}).status_code >= 400
        assert app.delete(f"{path}/{name}").status_code >= 400
    for content in ("", "# nothing", "id=hunter2", '{"id": "hunter2"}'):
        assert app.put(f"{path}/mine.txt", json={"content": content}).status_code == 400
    assert file.read_text() == COOKIES

    body = STREAM | {"applicationId": app.application_id, "cookiesFile": "mine.txt"}
    stream = app.post("/api/v1/stream", json=body).json()
    assert app.delete(f"{path}/mine.txt").status_code == 409
    app.delete(f"/api/v1/stream/{stream['id']}")
    assert app.delete(f"{path}/mine.txt").status_code == 204
    assert app.delete(f"{path}/mine.txt").status_code == 404


def contents(client):
    with client.app.state.sessions() as session:
        return [
            len(session.scalars(select(table)).all())
            for table in (Application, Stream, StreamService)
        ]


def test_an_import_comes_to_what_the_original_made_of_the_file(start):
    client = start()
    previewed = client.post(f"{IMPORT}/preview", json={"content": CONFIG}).json()
    assert contents(client) == [1, 0, 0]
    assert client.get(GENERAL).json()["scanIntervalMinutes"] == 60

    response = client.post(IMPORT, json={"content": CONFIG})
    assert response.json() == previewed
    assert "made-up-password" not in response.text
    assert "made-up-key" not in response.text
    assert (previewed["skipped"], previewed["again"]) == ([], False)
    assert contents(client) == [1, 4, 1]

    general = client.get(GENERAL).json()
    assert general["scanIntervalMinutes"] == RECORDED["scan_interval"]
    assert (general["logLevel"] == "DEBUG") == RECORDED["debug"]
    assert general["streamDomains"] == ["youtube.com", "youtu.be", "videos.example"]
    options = client.get("/api/v1/stream/options").json()
    assert options == {
        name.split("_")[0] + "".join(part.capitalize() for part in name.split("_")[1:]): value
        for name, value in RECORDED["options"].items()
    } | {
        "prefer": "streams",
        "headStartHours": 24,
        "autoSearch": False,
    }  # which the original doesn't have
    with client.app.state.sessions() as session:
        streams = session.scalars(select(Stream).order_by(Stream.id)).all()
        assert not any(stream.automatic for stream in streams)
        for stream, expected in zip(streams, RECORDED["streams"], strict=True):
            service = session.get(StreamService, stream.service_id) if stream.service_id else None
            found = resolve(stream, service)
            access = found.access
            assert {
                name: getattr(access if hasattr(access, name) else found, name) for name in expected
            } == expected | {"subtitles": tuple(expected["subtitles"])}

    again = client.post(IMPORT, json={"content": CONFIG}).json()
    assert again["changes"] == []
    assert contents(client) == [1, 4, 1]


def test_an_import_connects_sonarr_and_waits_for_its_first_scan(start):
    client = start(connect=False)
    first = client.post(IMPORT, json={"content": CONFIG}).json()
    assert first["again"]
    assert contents(client) == [1, 0, 1]
    [row] = client.get("/api/v1/application").json()
    assert (row["baseUrl"], row["allowImport"], row["allowSearch"]) == (
        RECORDED["base_url"],
        False,
        False,
    )


def test_automatic_is_a_choice(start):
    client = start()
    client.post(IMPORT, json={"content": CONFIG, "automatic": True})
    assert all(row["automatic"] for row in client.get("/api/v1/stream").json())


def test_one_bad_entry_does_not_stop_the_rest(start):
    client = start()
    text = """
series:
  - {title: Not In Sonarr, url: "https://www.youtube.com/@a"}
  - {title: Harbor Lights, url: "https://www.youtube.com/@b", service: Gone}
  - {title: Harbor Lights, url: "https://www.youtube.com/@c", regex: {require: "("}}
  - {title: Harbor Lights, url: "https://www.youtube.com/@d", offset: {days: soon}}
  - {title: Harbor Lights}
  - title: Harbor Lights
    url: http://www.youtube.com/@e
    username: me
    typo: 1
    offset: {days: -1}
"""
    found = client.post(IMPORT, json={"content": text}).json()
    assert len(found["skipped"]) == 5
    assert found["changes"] == ["Add a stream for Harbor Lights: https://www.youtube.com/@e"]
    notes = " ".join(found["notes"])
    assert "typo means nothing" in notes
    assert "a login needs" in notes
    assert "negative offset" in notes


def test_an_import_suggests_the_title_that_was_meant(start):
    text = """
series:
  - {title: Harbour Lights, url: "https://www.youtube.com/@a"}
  - {title: Something Else, url: "https://www.youtube.com/@b"}
"""
    found = start().post(f"{IMPORT}/preview", json={"content": text}).json()
    assert found["skipped"] == [
        'Harbour Lights: Sonarr has no series with exactly this title. Is it "Harbor Lights"?',
        "Something Else: Sonarr has no series with exactly this title",
    ]


def test_an_import_says_which_sections_it_leaves_out(start):
    client = start()
    text = "series: []\nx-off:\n  - {title: Harbor Lights, password: hunter2}\n"
    response = client.post(f"{IMPORT}/preview", json={"content": text})
    assert response.json()["notes"] == [
        "x-off is left out, because Stream Harvestarr doesn't use it either"
    ]
    assert "hunter2" not in response.text


def test_a_site_locked_by_the_environment_is_not_added(start):
    client = start(stream_domains="youtube.com")
    found = client.post(IMPORT, json={"content": CONFIG}).json()
    assert client.get(GENERAL).json()["streamDomains"] == ["youtube.com"]
    assert any("HARVESTARR_STREAM_DOMAINS" in note for note in found["notes"])
    assert len(found["skipped"]) == 1


@pytest.mark.parametrize(
    "text", ["", "just text", "a: 1", "series: [", "!!python/object/apply:os.getcwd []", "[" * 5000]
)
def test_other_files_are_refused(start, text):
    client = start(connect=False)
    assert client.post(f"{IMPORT}/preview", json={"content": text}).status_code == 400
