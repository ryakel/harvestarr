"""From picking a video to Radarr having the movie, with a synthetic site and Radarr."""

import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_api import LOGIN, make
from test_releases import find, wait_for_findings
from test_streaming import Site

from harvestarr.actions import Searcher
from harvestarr.app import create_app
from harvestarr.core.settings import Settings
from harvestarr.database.models import ALL_MOVIES, Application, Download, Finding, Stream
from harvestarr.integrations.search import SearchClient
from harvestarr.streaming.downloads import Downloader, RefusedError
from harvestarr.streaming.site import Video

VIDEO = Video("https://www.youtube.com/watch?v=demo6", "Glass Harbor (2024) Full Movie")


class Setup:
    def __init__(self, sessions, scanner, server, staging):
        self.sessions, self.server, self.staging, self.site = sessions, server, staging, Site()
        with sessions.begin() as session:
            session.get(Application, server.id).allow_import = True
            stream = Stream(
                application_id=server.id,
                series_key=ALL_MOVIES,
                series_title="All Movies",
                url="https://www.youtube.com/@films",
            )
            session.add(stream)
            session.flush()
            self.stream_id = stream.id
        self.scan = lambda: scanner.scan(server.id, "manual")
        self.scan()

        def client(app):
            return SearchClient(app.base_url, app.api_key, backoff=0)

        self.searcher = Searcher(sessions, client)
        self.downloader = Downloader(
            sessions, self.searcher, self.site, staging, client_factory=client, poll=0
        )

    def movie(self, title="Glass Harbor"):
        return next(m for m in self.server.state.library["movies"] if m["title"] == title)

    def finding(self, title="Glass Harbor"):
        with self.sessions() as session:
            return session.scalar(select(Finding).where(Finding.title == title))

    def start(self, title="Glass Harbor"):
        return self.downloader.start(self.finding(title).id, self.stream_id, VIDEO)

    def run(self):
        row = self.start()
        assert self.downloader.work()
        with self.sessions() as session:
            return session.get(Download, row.id)

    @property
    def writes(self):
        return [request for request in self.server.state.requests if request[0] != "GET"]


@pytest.fixture
def setup(sessions, scanner, connect, tmp_path):
    staging = tmp_path / "staging"
    staging.mkdir()
    return Setup(sessions, scanner, connect("radarr"), staging)


def test_a_movie_is_downloaded_checked_and_imported(setup):
    row = setup.run()
    assert (row.status, row.message, row.title) == ("imported", None, "Glass Harbor (2024)")
    [file] = setup.server.state.imported
    assert file["path"].endswith("/Glass Harbor (2024) WEBDL-720p.mkv")
    assert file["movieId"] == setup.finding().upstream_id
    assert setup.writes == [("POST", "/api/v3/command")]
    assert list(setup.staging.iterdir()) == []


def test_a_movie_that_arrived_meanwhile_is_left_alone(setup):
    setup.site.before = lambda _folder: setup.movie().update(hasFile=True, movieFileId=1)
    row = setup.run()
    assert row.status == "failed"
    assert "already has a file" in row.message
    assert setup.writes == []


def test_a_video_that_radarr_takes_for_another_movie_is_not_imported(setup):
    other = setup.movie("Return to Saltmarsh")

    def rename(_folder):  # in Radarr, after the scan
        other.update(title="Glass Harbor", year=2024)
        setup.server.state.library["movies"].insert(0, other)

    setup.site.before = rename
    row = setup.run()
    assert "Radarr takes it for something else" in row.message
    assert setup.writes == []


def test_what_radarr_objects_to_is_not_imported(setup):
    setup.server.state.rejections = ["Sample"]
    row = setup.run()
    assert "Radarr declined it: Sample. It is much shorter than Radarr expects" in row.message
    assert setup.writes == []


def test_an_import_that_did_nothing_is_a_failure(setup):
    setup.server.state.import_works = False
    row = setup.run()
    assert row.status == "failed"
    assert "did not import it" in row.message


def test_a_video_of_another_length_is_thrown_away(setup):
    setup.movie()["runtime"] = 96
    setup.scan()
    row = setup.run()
    assert row.message == "The download is 0 minutes long, but the movie is 96"
    assert setup.writes == []
    assert list(setup.staging.iterdir()) == []


@pytest.mark.parametrize(
    ("title", "reason"),
    [
        ("The Cartographer: Edge of the Map", "not in the library"),
        ("Saltmarsh Rising", "Already in the queue"),
        ("Orbital Decay: Splashdown", "not in the library"),
        ("Untitled Tidewater Project", "not out yet"),
    ],
)
def test_what_cannot_be_downloaded(setup, title, reason):
    with pytest.raises(RefusedError, match=reason):
        setup.start(title)


def test_a_limit_to_some_series_keeps_movies_out(setup):
    setup.searcher._import_series = frozenset({"tvdb-series:400001"})
    with pytest.raises(RefusedError, match="HARVESTARR_IMPORT_SERIES does not include movies"):
        setup.start()


# Through the HTTP API


@pytest.fixture
def app(tmp_path, upstream):
    (tmp_path / "staging").mkdir()
    static = make(tmp_path).state.settings.static_dir
    settings = Settings(
        config_dir=tmp_path / "config", static_dir=static, staging_dir=tmp_path / "staging"
    )
    with TestClient(create_app(settings, site=Site())) as client:
        client.post("/api/v1/auth/setup", json=LOGIN)
        client.ids = {}
        for kind, media in (("radarr", "movie"), ("sonarr", "episode")):
            server = upstream(kind)
            body = {"kind": kind, "name": kind, "baseUrl": server.url, "apiKey": "demo"}
            row = client.post("/api/v1/application", json=body | {"allowImport": True})
            assert row.status_code == 201, row.text
            client.ids[kind] = row.json()["id"]
            wait_for_findings(client, media)
        yield client


def test_the_whole_way_through_the_api(app):
    first = app.get("/api/v1/stream/series").json()[0]
    assert (first["key"], first["title"]) == (ALL_MOVIES, "All Movies")
    body = {
        "applicationId": first["applicationId"],
        "seriesKey": ALL_MOVIES,
        "url": "https://www.youtube.com/@films",
    }
    tested = app.post("/api/v1/stream/test", json=body).json()
    matched = {row["title"]: row["videos"] for row in tested["items"] if row["videos"]}
    assert matched == {
        "Glass Harbor": ["Glass Harbor (2024) Full Movie"],
        "Return to Saltmarsh": ["Return to Saltmarsh | Full Movie"],
    }
    assert "Untitled Tidewater Project" not in [row["title"] for row in tested["items"]]

    movie = find(app, "Glass Harbor")
    assert app.get("/api/v1/video", params={"findingId": movie}).status_code == 404
    created = app.post("/api/v1/stream", json=body)
    assert created.status_code == 201, created.text
    assert created.json()["seriesTitle"] == "All Movies"

    # It is for the movies and nothing else.
    rows = app.get("/api/v1/wanted/movie", params={"pageSize": 100, "filter": "all"}).json()
    assert {row["title"] for row in rows["records"] if row["canStream"]} >= {"Glass Harbor"}
    episodes = app.get("/api/v1/wanted/episode", params={"pageSize": 100}).json()["records"]
    assert not any(row["canStream"] for row in episodes)

    [video] = app.get("/api/v1/video", params={"findingId": movie}).json()["videos"]
    assert app.post("/api/v1/video", json={"videoId": video["id"]}).json()["status"] == "queued"
    deadline = time.monotonic() + 20
    while (row := app.get("/api/v1/download").json()[0])["status"] != "imported":
        assert time.monotonic() < deadline, row
        time.sleep(0.1)


def test_movies_are_never_downloaded_without_a_click(app):
    body = {
        "applicationId": app.ids["radarr"],
        "seriesKey": ALL_MOVIES,
        "url": "https://www.youtube.com/@films",
    }
    refused = app.post("/api/v1/stream", json=body | {"automatic": True})
    assert (refused.status_code, "pick a video" in refused.text) == (400, True)
    refused = app.post("/api/v1/stream", json=body | {"applicationId": app.ids["sonarr"]})
    assert refused.status_code == 404
    assert app.get("/api/v1/stream").json() == []

    # Not even if the database says so.
    state = app.app.state
    with state.sessions.begin() as session:
        session.add(Stream(
            application_id=app.ids["radarr"], series_key=ALL_MOVIES, series_title="All Movies",
            url=body["url"], automatic=True,
        ))  # fmt: skip
    assert state.automatic.check(app.ids["radarr"]) == 0
    assert app.get("/api/v1/download").json() == []
