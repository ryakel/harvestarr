"""Sonarr choosing videos itself, with Harvestarr as its indexer and download client."""

import re
import shutil
import time
from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from test_api import LOGIN
from test_streaming import Site

from harvestarr.app import create_app
from harvestarr.core.settings import Settings
from harvestarr.core.time import utcnow
from harvestarr.database.models import Application, Exclusion, Finding, Offer, Stream
from harvestarr.streaming.site import StreamError

SERIES = "tvdb-series:400001"
EPISODE = {"t": "tvsearch", "tvdbid": "400001", "season": "2", "ep": "5"}


def parse(text):
    return ET.fromstring(text)  # noqa: S314 - our own


def until(check, what):
    deadline = time.monotonic() + 15
    while not (found := check()):
        assert time.monotonic() < deadline, f"no {what}"
        time.sleep(0.03)
    return found


class Sonarr:
    """What Sonarr asks of Harvestarr, and the synthetic Sonarr that Harvestarr asks."""

    def __init__(self, api, server, staging, site):
        self.api, self.server, self.staging, self.site = api, server, staging, site
        self.sessions = api.app.state.sessions
        self.body = {
            "kind": "sonarr", "name": "Sonarr", "baseUrl": server.url, "apiKey": "demo",
            "allowImport": True, "decides": True,
        }  # fmt: skip
        self.id = api.post("/api/v1/application", json=self.body).json()["id"]
        connection = api.get(f"/api/v1/application/{self.id}/connection").json()
        assert connection["urlBase"] == ""
        self.key = connection["key"]
        with self.sessions.begin() as session:
            stream = Stream(
                application_id=self.id, series_key=SERIES, series_title="Harbor Lights",
                url="https://www.youtube.com/@demo", automatic=True, require="harbor",
                strict_parts=True,
            )  # fmt: skip
            session.add(stream)
        self.scan()

    def scan(self):
        """Wait for a scan, then look for videos by hand, so that it is done when we go on."""
        until(lambda: self.finding(), "finding")
        self.api.app.state.automatic.check(self.id)

    def finding(self):
        with self.sessions() as session:
            return session.scalar(select(Finding).where(Finding.title == "Low Tide"))

    def change(self, model, **values):
        with self.sessions.begin() as session:
            session.execute(
                update(model)
                .where(model.title == "Low Tide" if model is Finding else True)
                .values(**values)
            )

    def ask(self, **query):
        response = self.api.get("/newznab/api", params={"apikey": self.key} | query)
        assert response.status_code == 200
        return response

    def titles(self, **query):
        return [item.findtext("title") for item in parse(self.ask(**query).content).iter("item")]

    def fetch(self):
        [item] = parse(self.ask(**EPISODE).content).iter("item")
        return self.api.get(item.findtext("link")).content

    def client(self, mode, **query):
        params = {"mode": mode, "apikey": self.key, "output": "json"} | query
        return self.api.get("/sabnzbd/api", params=params).json()

    def add(self, file):
        params = {"mode": "addfile", "cat": "tv", "apikey": self.key}
        return self.api.post("/sabnzbd/api", params=params, files={"name": ("x.nzb", file)}).json()

    def history(self):
        return self.client("history")["history"]["slots"]

    def rows(self):
        return self.api.get("/api/v1/download").json()

    @property
    def writes(self):
        return [request for request in self.server.state.requests if request[0] != "GET"]


@pytest.fixture
def start(tmp_path, upstream):
    clients = []

    def _start(**settings):
        staging = tmp_path / "staging"
        staging.mkdir()
        site = Site()
        app = create_app(
            Settings(config_dir=tmp_path / "config", staging_dir=staging, **settings), site=site
        )
        api = TestClient(app)
        api.__enter__()
        clients.append(api)
        assert api.post("/api/v1/auth/setup", json=LOGIN).status_code == 204
        return Sonarr(api, upstream("sonarr"), staging, site)

    yield _start
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def sonarr(start):
    return start()


def test_sonarr_finds_downloads_and_imports_a_video(sonarr):
    assert sonarr.rows() == []  # it is offered, not downloaded
    name = "Harbor.Lights.S02E05.Low.Tide.720p.WEB-DL-Harvestarr"
    assert sonarr.titles(**EPISODE) == [name]
    assert sonarr.titles(t="search") == [name, "Harvestarr is connected"]

    added = sonarr.add(sonarr.fetch())
    assert added["status"] is True
    [job] = added["nzo_ids"]
    assert sonarr.titles(**EPISODE) == []  # not twice
    [done] = until(sonarr.history, "finished download")
    assert (done["nzo_id"], done["status"]) == (job, "Completed")
    [video] = (sonarr.staging / done["storage"].rsplit("/", 1)[1]).rglob("*.mkv")
    assert video.name == "Harbor Lights - S02E05 - Low Tide WEBDL-720p.mkv"
    assert sonarr.rows()[0]["status"] == "ready"

    # Sonarr moves it, and tells its download client to forget about it.
    video.unlink()
    for rows in sonarr.server.state.library["episodes"].values():
        for row in rows:
            if row["title"] == "Low Tide":
                row["hasFile"] = True
    assert sonarr.client("history", name="delete", del_files="1", value=job) == {"status": True}
    until(lambda: sonarr.rows()[0]["status"] == "imported", "import")
    assert sonarr.history() == []
    assert list(sonarr.staging.iterdir()) == []
    until(lambda: sonarr.finding().resolved_at, "scan after the import")
    assert sonarr.writes == []  # Sonarr did all of it


def test_what_sonarr_drops_is_not_called_imported(sonarr):
    sonarr.add(sonarr.fetch())
    [done] = until(sonarr.history, "finished download")
    sonarr.client("history", name="delete", del_files="1", value=done["nzo_id"])
    until(lambda: sonarr.rows()[0]["status"] == "cancelled", "end")
    assert "without importing it" in sonarr.rows()[0]["message"]
    assert list(sonarr.staging.iterdir()) == []


def test_a_failure_is_reported_and_the_next_offer_is_a_new_one(sonarr):
    with sonarr.sessions() as session:
        first = session.scalar(select(Offer.token))
    sonarr.site.says = 900  # so the download seems cut short
    sonarr.add(sonarr.fetch())
    [failed] = until(sonarr.history, "failed download")
    assert (failed["status"], failed["storage"]) == ("Failed", "")
    assert "seconds long" in failed["fail_message"]
    assert list(sonarr.staging.iterdir()) == []
    assert sonarr.titles(**EPISODE) == []
    with sonarr.sessions() as session:
        assert first not in session.scalars(select(Offer.token)).all()


def test_the_user_can_cancel_what_waits_for_sonarr(sonarr):
    sonarr.add(sonarr.fetch())
    until(sonarr.history, "finished download")
    [row] = sonarr.rows()
    assert sonarr.api.post(f"/api/v1/download/{row['id']}/cancel").status_code == 204
    assert sonarr.history()[0]["status"] == "Failed"
    assert list(sonarr.staging.iterdir()) == []


@pytest.mark.parametrize(
    "query",
    [
        {"t": "tvsearch", "tvdbid": "400002"},
        {"t": "tvsearch", "tvdbid": "400001", "season": "1"},
        {"t": "tvsearch", "tvdbid": "400001", "season": "2", "ep": "6"},
        {"t": "tvsearch", "q": "Another Show"},
        {"t": "search", "q": "???"},
    ],
)
def test_other_things_are_not_offered(sonarr, query):
    assert sonarr.titles(**query) == []


def test_a_search_by_name_works_too(sonarr):
    assert len(sonarr.titles(t="tvsearch", q="Harbor Lights", season="02", ep="05")) == 1


@pytest.mark.parametrize(
    ("model", "values"),
    [
        (Finding, {"monitored": False}),
        (Finding, {"acquisition": "queued"}),
        (Finding, {"availability": "unreleased"}),
        (Finding, {"resolved_at": utcnow()}),
        (Stream, {"automatic": False}),
        (Stream, {"enabled": False}),
        (Application, {"allow_import": False}),
        (Application, {"enabled": False}),
    ],
)
def test_the_limits_of_automatic_downloads_hold(sonarr, model, values):
    file = sonarr.fetch()
    sonarr.change(model, **values)
    assert sonarr.add(file)["status"] is False
    assert sonarr.rows() == []
    if values != {"enabled": False} or model is not Application:
        assert sonarr.titles(**EPISODE) == []


def test_an_excluded_episode_is_not_offered(sonarr):
    with sonarr.sessions.begin() as session:
        session.add(
            Exclusion(
                application_id=sonarr.id, scope="group", key=SERIES, title="x", created_at=utcnow()
            )
        )
    assert sonarr.titles(**EPISODE) == []


def test_the_administrators_limit_holds(start):
    sonarr = start(import_series="tvdb-series:1")
    assert sonarr.titles(**EPISODE) == []


def test_what_arrived_meanwhile_is_not_downloaded(sonarr):
    file = sonarr.fetch()
    for rows in sonarr.server.state.library["episodes"].values():
        for row in rows:
            row["hasFile"] = True
    sonarr.site.before = lambda _folder: pytest.fail("downloaded anyway")
    sonarr.add(file)
    [failed] = until(sonarr.history, "failed download")
    assert "already has a file" in failed["fail_message"]


def test_only_our_own_files_are_taken(sonarr):
    assert "only takes" in sonarr.add(b"<nzb/>")["error"]
    assert "only takes" in sonarr.add(b"0" * 200_000)["error"]
    assert "no longer" in sonarr.add(b"0" * 32 + b"@harvestarr")["error"]
    assert sonarr.rows() == []


def test_it_needs_its_own_key(sonarr):
    main = sonarr.api.get("/api/v1/system/apikey").json()["apiKey"]
    file, right = sonarr.fetch(), sonarr.key
    for key in ("", "wrong", "é", main):
        sonarr.key = key
        assert parse(sonarr.ask(t="search").content).tag == "error"
        for mode in ("queue", "history", "get_config"):
            assert sonarr.client(mode) == {"status": False, "error": "API Key Incorrect"}
        assert sonarr.add(file)["status"] is False
    # And it opens nothing else.
    sonarr.api.cookies.clear()
    answer = sonarr.api.get("/api/v1/download", headers={"X-Api-Key": right})
    assert answer.status_code == 401


def test_turning_it_off_ends_it(sonarr):
    path = f"/api/v1/application/{sonarr.id}"
    assert "decides" in sonarr.api.get("/api/v1/application").text
    assert sonarr.key not in sonarr.api.get("/api/v1/application").text
    body = {k: v for k, v in sonarr.body.items() if k != "apiKey"}
    assert sonarr.api.put(path, json=body).json()["decides"] is True
    assert sonarr.titles(t="search")  # saving kept the key
    assert sonarr.api.put(path, json=body | {"decides": False}).json()["decides"] is False
    assert parse(sonarr.ask(t="search").content).tag == "error"
    assert sonarr.api.get(f"{path}/connection").status_code == 404


@pytest.mark.parametrize("change", [{"kind": "radarr"}, {"allowImport": False}])
def test_only_sonarr_and_only_with_imports(sonarr, change):
    body = sonarr.body | {"name": "Other"} | change
    assert sonarr.api.post("/api/v1/application", json=body).status_code == 422


def test_a_video_the_site_cannot_describe_is_not_offered(start, monkeypatch):
    def unknown(*_args):
        raise StreamError("The site does not say how large the picture is")

    monkeypatch.setattr(Site, "lines", unknown)
    sonarr = start()
    assert sonarr.titles(**EPISODE) == []
    with sonarr.sessions() as session:
        assert "how large" in session.scalar(select(Stream.last_error))


def test_names_and_answers_are_safe(sonarr):
    sonarr.change(Finding, group_title="Harbor & <Lights>", title="Low Tide")
    [title] = sonarr.titles(**EPISODE)
    assert re.fullmatch(r"[\w.-]+", title)
    assert title.startswith("Harbor.Lights.S02E05")
    shutil.rmtree(sonarr.staging)
    assert "<script>" not in sonarr.ask(t="<script>").text
