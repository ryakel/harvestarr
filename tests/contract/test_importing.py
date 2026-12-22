"""Having a real Sonarr import a video. The videos are test pictures made by ffmpeg.

Sorted before test_real_apps.py on purpose: that one ends by breaking the download client.
"""

import subprocess

import pytest
from sqlalchemy import select

from conftest import docker, wait_until
from harvestarr.actions import Searcher
from harvestarr.database.models import Application, Download, Finding, Stream
from harvestarr.integrations.client import ArrClient, UpstreamError
from harvestarr.integrations.imports import can_see, command_done, has_our_file
from harvestarr.integrations.search import SearchClient
from harvestarr.streaming.downloads import Downloader
from harvestarr.streaming.site import Video


class Site:
    """Makes a video of a given length."""

    def paused_for(self):
        return 0

    def __init__(self, seconds):
        self.seconds = seconds

    def download(self, url, folder, options, progress):
        command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=1"]
        command += ["-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono", "-t", str(self.seconds)]
        subprocess.run([*command, str(folder / "download.mkv")], check=True)
        return self.seconds


@pytest.fixture
def run(sessions, scanner, real_sonarr):
    """Scan the real Sonarr, then download one episode of it."""
    with sessions.begin() as session:
        application = Application(
            kind="sonarr", name="Sonarr", base_url=real_sonarr.url, api_key=real_sonarr.api_key,
            allow_import=True, import_path="/staging",
        )  # fmt: skip
        session.add(application)
        session.flush()
        stream = Stream(
            application_id=application.id, series_key="tvdb-series:78874",
            series_title="Firefly", url="https://www.youtube.com/@demo",
        )  # fmt: skip
        session.add(stream)
        session.flush()
        application_id, stream_id = application.id, stream.id
    scanner.scan(application_id, "manual")

    def _run(number, seconds):
        downloader = Downloader(
            sessions, Searcher(sessions), Site(seconds), real_sonarr.staging, poll=0.5
        )
        with sessions() as session:
            finding = session.scalar(
                select(Finding).where(Finding.season == 1, Finding.episode == number)
            )
        video = Video("https://www.youtube.com/watch?v=demo", "Demo", seconds)
        row = downloader.start(finding.id, stream_id, video)
        assert downloader.work()
        with sessions() as session:
            return session.get(Download, row.id), finding.upstream_id

    return _run


def test_sonarr_imports_a_copy(run, real_sonarr):
    row, episode_id = run(8, 1500)
    assert (row.status, row.message) == ("imported", None)
    episode = real_sonarr.get(f"episode/{episode_id}")
    assert episode["hasFile"]
    file = real_sonarr.get(f"episodefile/{episode['episodeFileId']}")
    assert file["quality"]["quality"]["name"] == "WEBDL-720p"
    assert docker("exec", real_sonarr.name, "stat", "-c", "%s", file["path"]) == str(file["size"])
    assert list(real_sonarr.staging.iterdir()) == []
    real_sonarr.call("DELETE", f"episodefile/{file['id']}")  # other tests count the files


def test_sonarr_declines_a_video_that_is_too_short(run, real_sonarr):
    row, episode_id = run(9, 20)
    assert row.status == "failed"
    assert "Sample" in row.message
    assert not real_sonarr.get(f"episode/{episode_id}")["hasFile"]
    assert (real_sonarr.staging / row.folder).is_dir()


def test_whether_sonarr_can_see_a_folder(real_sonarr):
    (real_sonarr.staging / "visible").mkdir(exist_ok=True)
    with ArrClient(real_sonarr.url, real_sonarr.api_key) as client:
        assert can_see(client, "/staging", "visible")
        assert not can_see(client, "/staging", "other")
        assert not can_see(client, "/nowhere", "visible")


def test_an_import_that_copied_nothing_is_not_a_success(real_sonarr):
    """The file vanishes before Sonarr gets to it."""
    [show] = real_sonarr.get("series")
    rows = real_sonarr.get("episode", seriesId=show["id"])
    episode = next(r for r in rows if (r["seasonNumber"], r["episodeNumber"]) == (1, 10))
    file = {
        "path": "/staging/gone.mkv",
        "seriesId": show["id"],
        "episodeIds": [episode["id"]],
        "quality": {"quality": {"id": 5, "name": "WEBDL-720p"}, "revision": {"version": 1}},
        "languages": [{"id": 1, "name": "English"}],
        "releaseGroup": None,
        "indexerFlags": 0,
        "releaseType": "singleEpisode",
    }
    with SearchClient(real_sonarr.url, real_sonarr.api_key) as client:
        command = client.start_import(file)
        with pytest.raises(UpstreamError, match="failed"):
            wait_until(lambda: command_done(client, command), "the import to end")
        assert not has_our_file(client, episode["id"], 1)
