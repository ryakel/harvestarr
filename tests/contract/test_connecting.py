"""A real Sonarr that uses Harvestarr as its indexer and download client.

It has a Sonarr of its own, because this one needs to write to the staging folder, and because the
others would otherwise find what is offered here. The video is a test picture made by ffmpeg.
"""

import subprocess
import sys
import threading

import httpx2
import pytest
import uvicorn
from sqlalchemy import select

from conftest import FIREFLY, RealApp, docker, wait_until
from harvestarr.app import create_app
from harvestarr.core.settings import Settings
from harvestarr.database.models import Finding, Offer, Stream
from harvestarr.streaming.site import Video

NAME = "Firefly.S01E03.Our.Mrs.Reynolds.720p.WEB-DL-Harvestarr"


class Site:
    domains = ()

    def paused_for(self):
        return 0

    def videos(self, url, access, limit=None):
        return [Video("https://www.youtube.com/watch?v=six", "Firefly: Our Mrs. Reynolds", 1500)]

    def lines(self, url, options):
        return 720

    def download(self, url, folder, options, progress):
        command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=1"]
        command += ["-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono", "-t", "1500"]
        subprocess.run([*command, str(folder / "download.mkv")], check=True)
        # Sonarr runs as another user here. Normally both have the same PUID and PGID.
        for path in (folder.parent, folder):
            path.chmod(0o777)
        return 1500


@pytest.fixture
def sonarr(docker_run, tmp_path):
    run, network = docker_run
    staging = (tmp_path / "staging").resolve()
    staging.mkdir()
    staging.chmod(0o777)
    app = RealApp("sonarr", network, f"{run}-own", ("a", "b", "c"), staging, writable=True)
    app.staging = staging
    docker("exec", app.name, "sh", "-c", "mkdir -p /tv && chmod 777 /tv")
    app.call("POST", "rootfolder", json={"path": "/tv"})
    show = app.get("series/lookup", term=f"tvdb:{FIREFLY}")[0]
    app.show = app.call(
        "POST", "series",
        json=show | {
            "qualityProfileId": app.get("qualityprofile")[0]["id"], "rootFolderPath": "/tv",
            "monitored": True, "seasonFolder": True,
            "addOptions": {"monitor": "all", "searchForMissingEpisodes": False},
        },
    )["id"]  # fmt: skip
    wait_until(lambda: len(app.get("episode", seriesId=app.show)) >= 14, "episodes")
    app.settle()
    return app


@pytest.fixture
def harvestarr(tmp_path, sonarr):
    app = create_app(
        Settings(config_dir=tmp_path / "config", staging_dir=sonarr.staging, url_base="/hv"),
        site=Site(),
    )
    # Docker on a Mac passes connections on to 127.0.0.1. On Linux they arrive at its bridge.
    host = "127.0.0.1" if sys.platform == "darwin" else "0.0.0.0"  # noqa: S104
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=0, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    wait_until(lambda: server.started, "Harvestarr to start")
    port = server.servers[0].sockets[0].getsockname()[1]
    with httpx2.Client(base_url=f"http://127.0.0.1:{port}/hv/api/v1/", timeout=60) as client:
        login = {"username": "owner", "password": "correct horse"}
        assert client.post("auth/setup", json=login).status_code == 204
        client.state, client.port = app.state, port
        yield client
    server.should_exit = True
    thread.join(20)


def add(app, kind, implementation, values, options):
    """Fill in a form of Sonarr's as the instructions in Harvestarr say, and have Sonarr test it."""
    schema = next(r for r in app.get(f"{kind}/schema") if r["implementation"] == implementation)
    for field in schema["fields"]:
        if field["name"] in values:
            field["value"] = values[field["name"]]
    return app.call("POST", kind, json=schema | {"name": "Harvestarr", "enable": True} | options)


def test_sonarr_chooses_a_video_and_imports_it(sonarr, harvestarr):
    body = {
        "kind": "sonarr", "name": "Sonarr", "baseUrl": sonarr.url, "apiKey": sonarr.api_key,
        "allowImport": True, "decides": True, "importPath": "/staging",
    }  # fmt: skip
    ours = harvestarr.post("application", json=body).json()["id"]
    key = harvestarr.get(f"application/{ours}/connection").json()["key"]
    state = harvestarr.state
    with state.sessions.begin() as session:
        stream = Stream(
            application_id=ours, series_key=f"tvdb-series:{FIREFLY}", series_title="Firefly",
            url="https://www.youtube.com/@demo", automatic=True,
        )  # fmt: skip
        session.add(stream)

    def rows(model):
        with state.sessions() as session:
            return session.scalars(select(model)).all()

    wait_until(lambda: rows(Finding), "the scan")
    state.automatic.check(ours)
    assert len(rows(Offer)) == 1

    server = {"host": "host.docker.internal", "port": harvestarr.port, "apiKey": key}
    client = add(
        sonarr, "downloadclient", "Sabnzbd",
        server | {"urlBase": "/hv/sabnzbd", "tvCategory": "tv"}, {"priority": 50},
    )  # fmt: skip
    base = f"http://host.docker.internal:{harvestarr.port}/hv/newznab"
    add(
        sonarr, "indexer", "Newznab", {"baseUrl": base, "apiPath": "/api", "apiKey": key},
        {
            "enableRss": True, "enableAutomaticSearch": True, "enableInteractiveSearch": True,
            "downloadClientId": client["id"],
        },
    )  # fmt: skip

    def episode():
        found = sonarr.get("episode", seriesId=sonarr.show)
        return next(e for e in found if (e["seasonNumber"], e["episodeNumber"]) == (1, 3))

    [release] = sonarr.get("release", episodeId=episode()["id"])
    assert (release["title"], release["approved"]) == (NAME, True)
    assert release["quality"]["quality"]["name"] == "WEBDL-720p"

    sonarr.command("RssSync")  # what it does by itself every 15 minutes
    [download] = wait_until(lambda: harvestarr.get("download").json(), "Sonarr to choose it")

    def imported():
        sonarr.command("RefreshMonitoredDownloads")
        return episode()["hasFile"]

    wait_until(imported, "the import")
    wait_until(
        lambda: harvestarr.get("download").json()[0]["status"] == "imported", "Sonarr to say so"
    )
    file = sonarr.get(f"episodefile/{episode()['episodeFileId']}")
    assert file["quality"]["quality"]["name"] == "WEBDL-720p"
    assert download["automatic"] is True
    assert list(sonarr.staging.iterdir()) == []
    assert sonarr.get("queue")["totalRecords"] == 0
    assert not [row for row in sonarr.get("health") if row["type"] == "error"]
    only = [e for e in sonarr.get("episode", seriesId=sonarr.show) if e["hasFile"]]
    assert len(only) == 1
