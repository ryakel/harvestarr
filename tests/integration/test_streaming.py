"""From picking a video to Sonarr having it, with a synthetic site and Sonarr."""

import time

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_api import LOGIN, make
from test_releases import find, wait_for_findings

from harvestarr.actions import Searcher
from harvestarr.app import create_app
from harvestarr.core.settings import Settings
from harvestarr.database.models import Action, Application, Download, Finding, Stream
from harvestarr.integrations.search import SearchClient, UnknownOutcomeError
from harvestarr.streaming.demo import DemoSite
from harvestarr.streaming.downloads import Downloader, RefusedError
from harvestarr.streaming.site import StreamError, Video

VIDEO = Video("https://www.youtube.com/watch?v=demo1", "Harbor Lights: Low Tide", 20)


class Site(DemoSite):
    seconds = 2
    says = 2
    before = staticmethod(lambda folder: None)  # runs once the video is there

    def download(self, url, folder, options, progress):
        super().download(url, folder, options, progress)
        self.before(folder)
        progress(1)
        return self.says


class Setup:
    """A scanned Sonarr with a stream, and a downloader driven by hand."""

    def __init__(self, sessions, scanner, server, staging):
        self.sessions, self.server, self.staging = sessions, server, staging
        self.site, self.rescans = Site(), []
        with sessions.begin() as session:
            session.get(Application, server.id).allow_import = True
            stream = Stream(
                application_id=server.id,
                series_key="tvdb-series:400001",
                series_title="Harbor Lights",
                url="https://www.youtube.com/@demo",
            )
            session.add(stream)
            session.flush()
            self.stream_id = stream.id
        scanner.scan(server.id, "manual")

        def client(app):
            return SearchClient(app.base_url, app.api_key, backoff=0)

        self.searcher = Searcher(sessions, client)
        self.downloader = Downloader(
            sessions, self.searcher, self.site, staging, self.rescans.append, client, poll=0
        )

    def finding(self, title="Low Tide"):
        with self.sessions() as session:
            return session.scalar(select(Finding).where(Finding.title == title))

    def start(self, title="Low Tide"):
        return self.downloader.start(self.finding(title).id, self.stream_id, VIDEO)

    def get(self, row):
        with self.sessions() as session:
            return session.get(Download, row.id)

    def run(self):
        row = self.start()
        assert self.downloader.work()
        return self.get(row)

    def allow(self, value):
        with self.sessions.begin() as session:
            session.get(Application, self.server.id).allow_import = value

    @property
    def writes(self):
        return [request for request in self.server.state.requests if request[0] != "GET"]


@pytest.fixture
def setup(sessions, scanner, connect, tmp_path):
    staging = tmp_path / "staging"
    staging.mkdir()
    return Setup(sessions, scanner, connect("sonarr"), staging)


def test_a_video_is_downloaded_checked_and_imported(setup):
    row = setup.run()
    assert (row.status, row.message) == ("imported", None)
    [file] = setup.server.state.imported
    assert file["path"].endswith("/Harbor Lights - S02E05 - Low Tide WEBDL-720p.mkv")
    assert file["episodeIds"] == [setup.finding().upstream_id]
    assert setup.writes == [("POST", "/api/v3/command")]
    assert setup.rescans == [setup.server.id]
    assert list(setup.staging.iterdir()) == []
    with setup.sessions() as session:
        [action] = session.scalars(select(Action))
        assert (action.kind, action.status) == ("import", "sent")
        assert action.release_title == VIDEO.title


def test_it_is_off_until_allowed(setup):
    setup.allow(False)
    with pytest.raises(RefusedError, match="turned off"):
        setup.start()
    setup.downloader.staging = None
    with pytest.raises(RefusedError, match="staging folder"):
        setup.start()


def test_one_episode_is_not_downloaded_twice(setup):
    setup.start()
    with pytest.raises(RefusedError, match="already downloading"):
        setup.start()
    with setup.sessions.begin() as session:
        session.get(Application, setup.server.id).allow_search = True
    [action] = setup.searcher.search([setup.finding().id])
    assert (action.status, action.message) == ("refused", "Harvestarr is already downloading it")
    assert setup.writes == []


def got_a_file(setup):
    for rows in setup.server.state.library["episodes"].values():
        for row in rows:
            if row["title"] == "Low Tide":
                row["hasFile"] = True


def test_an_episode_that_arrived_meanwhile_is_left_alone(setup):
    setup.site.before = lambda _folder: got_a_file(setup)
    row = setup.run()
    assert row.status == "failed"
    assert "already has a file" in row.message
    assert setup.writes == []


def test_permission_can_be_withdrawn_during_a_download(setup):
    setup.site.before = lambda _folder: setup.allow(False)
    assert "turned off" in setup.run().message
    assert setup.writes == []


@pytest.mark.parametrize("mode", ["offline", "client-lost"])
def test_nothing_is_downloaded_while_sonarr_or_its_queue_is_unreadable(setup, mode):
    row = setup.start()
    setup.server.state.mode = mode
    setup.site.before = lambda _folder: pytest.fail("downloaded anyway")
    setup.downloader.work()
    assert setup.get(row).status == "failed"
    assert list(setup.staging.iterdir()) == []


def test_sonarr_must_see_the_staging_folder(setup):
    with setup.sessions.begin() as session:
        session.get(Application, setup.server.id).import_path = "/somewhere/else"
    setup.site.before = lambda _folder: pytest.fail("downloaded anyway")
    assert "can't see the staging folder at /somewhere/else" in setup.run().message


def test_what_sonarr_objects_to_is_not_imported(setup):
    setup.server.state.rejections = ["Sample"]
    row = setup.run()
    assert row.status == "failed"
    assert "Sonarr declined it: Sample. It is much shorter" in row.message
    assert setup.writes == []
    assert list((setup.staging / row.folder).rglob("*.mkv"))  # kept for the user
    assert setup.downloader.remove(row.id)
    assert list(setup.staging.iterdir()) == []


def test_an_import_that_did_nothing_is_a_failure(setup):
    setup.server.state.import_works = False
    row = setup.run()
    assert row.status == "failed"
    assert "did not import it" in row.message
    assert (setup.staging / row.folder).is_dir()


def test_a_lost_reply_is_unknown_and_never_repeated(setup, monkeypatch):
    def lost(*_):
        raise UnknownOutcomeError("No reply")

    monkeypatch.setattr(SearchClient, "start_import", lost)
    row = setup.run()
    assert row.status == "unknown"
    assert (setup.staging / row.folder).is_dir()
    assert not setup.downloader.work()
    with pytest.raises(RefusedError, match="last 10 minutes"):
        setup.start()


def test_a_broken_or_short_video_is_thrown_away(setup):
    setup.site.before = lambda folder: (folder / "download.mkv").write_bytes(b"nonsense")
    assert "not a readable video" in setup.run().message
    setup.site.before = lambda _folder: None
    setup.site.says = 1300
    assert "2 seconds long, but the site says 1300" in setup.run().message
    assert setup.writes == []
    assert list(setup.staging.iterdir()) == []


def test_a_site_error_is_reported(setup, monkeypatch):
    def fail(*_):
        raise StreamError("Video unavailable")

    monkeypatch.setattr(setup.site, "download", fail)
    row = setup.run()
    assert (row.status, row.message) == ("failed", "Video unavailable")


def test_cancelling(setup):
    row = setup.start()
    assert setup.downloader.cancel(row.id)
    assert not setup.downloader.work()
    assert setup.get(row).status == "cancelled"

    row = setup.start()
    setup.site.before = lambda _folder: setup.downloader.cancel(row.id)
    setup.downloader.work()
    assert setup.get(row).status == "cancelled"
    assert not setup.downloader.cancel(row.id)
    assert setup.writes == []
    assert list(setup.staging.iterdir()) == []


def test_after_a_crash(setup):
    downloading = setup.start()
    with setup.sessions.begin() as session:
        row = session.get(Download, downloading.id)
        row.status = "downloading"
        (setup.staging / row.folder).mkdir()
    setup.downloader.recover_interrupted()
    assert setup.get(downloading).status == "interrupted"
    assert not (setup.staging / downloading.folder).exists()

    second = setup.start()
    with setup.sessions.begin() as session:
        session.get(Download, second.id).status = "importing"
    (setup.staging / second.folder).mkdir()
    setup.downloader.recover_interrupted()
    assert setup.get(second).status == "unknown"
    assert (setup.staging / second.folder).exists()


# Through the HTTP API

STREAM = {"seriesKey": "tvdb-series:400001", "url": "https://www.youtube.com/@demo"}


@pytest.fixture
def app(tmp_path, upstream):
    (tmp_path / "staging").mkdir()
    static = make(tmp_path).state.settings.static_dir
    settings = Settings(
        config_dir=tmp_path / "config", static_dir=static, staging_dir=tmp_path / "staging"
    )
    server = upstream("sonarr")
    with TestClient(create_app(settings, site=Site())) as client:
        client.post("/api/v1/auth/setup", json=LOGIN)
        body = {"kind": "sonarr", "name": "Sonarr", "baseUrl": server.url, "apiKey": "demo"}
        row = client.post("/api/v1/application", json=body | {"allowImport": True}).json()
        wait_for_findings(client, "episode")
        client.server, client.application_id = server, row["id"]
        yield client


def test_the_whole_way_through_the_api(app):
    body = STREAM | {"applicationId": app.application_id}
    tested = app.post("/api/v1/stream/test", json=body).json()
    assert tested["videos"] == 5
    low_tide = next(row for row in tested["episodes"] if row["title"] == "Low Tide")
    assert low_tide["videos"] == [
        "Slow Tide Rising | Coastal Music",  # what "require" is for
        "Harbor Lights: Low Tide (Part 1/3)",
        "Harbor Lights: Low Tide",  # the site lists the newest first
    ]

    episode = find(app, "Low Tide")
    assert app.get("/api/v1/video", params={"findingId": episode}).status_code == 404
    created = app.post("/api/v1/stream", json=body | {"strictParts": True, "require": "harbor"})
    assert created.status_code == 201, created.text
    assert app.post("/api/v1/stream", json=body).status_code == 409
    assert app.get("/api/v1/stream").json() == [created.json()]
    second = app.post("/api/v1/stream", json=body | {"url": f"{body['url']}/videos"}).json()
    found = app.get("/api/v1/video", params={"findingId": episode}).json()
    assert ([v["title"] for v in found["videos"]][0], found["checked"]) == (VIDEO.title, 10)
    assert len(found["videos"]) == 3  # what both have is shown once
    assert app.delete(f"/api/v1/stream/{second['id']}").status_code == 204

    found = app.get("/api/v1/video", params={"findingId": episode}).json()
    assert ([v["title"] for v in found["videos"]], found["checked"]) == ([VIDEO.title], 5)
    picked = app.post("/api/v1/video", json={"videoId": found["videos"][0]["id"]})
    assert picked.json()["status"] == "queued"

    deadline = time.monotonic() + 20
    while (row := app.get("/api/v1/download").json()[0])["status"] != "imported":
        assert time.monotonic() < deadline, row
        time.sleep(0.1)
    assert app.delete(f"/api/v1/download/{row['id']}").status_code == 204
    assert app.get("/api/v1/history").json()[0]["kind"] == "import"


@pytest.mark.parametrize(
    "change",
    [
        {"url": "https://elsewhere.example/@demo"},
        {"url": "http://127.0.0.1/"},
        {"require": "("},
        {"siteMatch": "a", "siteReplace": r"\2"},
        {"format": "best["},
        {"cookiesFile": "../harvestarr.db"},
        {"subtitles": ["--exec"]},
        {"offsetMinutes": -1},
        {"username": "me"},
        {"inherit": ["format"]},
        {"serviceId": 99},
        {"url": "@demo"},
        {"seriesKey": "tvdb-series:1"},
    ],
)
def test_bad_streams_are_refused(app, change):
    body = STREAM | {"applicationId": app.application_id} | change
    assert app.post("/api/v1/stream", json=body).status_code in (400, 404, 422)
    assert app.get("/api/v1/stream").json() == []


def test_radarr_cannot_be_allowed_to_import(app):
    body = {"kind": "radarr", "name": "R", "baseUrl": "http://r:1", "apiKey": "k"}
    response = app.post("/api/v1/application", json=body | {"allowImport": True})
    assert response.status_code == 422


def test_the_synthetic_sonarr_only_shows_its_own_folder(upstream, tmp_path):
    (tmp_path / "inside" / "job").mkdir(parents=True)
    url = f"{upstream('sonarr').url}/api/v3/filesystem"
    for path, names in (
        (f"{tmp_path}/inside/", ["job"]),
        (f"{tmp_path.parent}/", []),
        (f"{tmp_path}/../", []),
        ("/", []),
    ):
        listing = httpx2.get(url, params={"path": path}, headers={"X-Api-Key": "demo"}).json()
        assert [row["name"] for row in listing["directories"]] == names
