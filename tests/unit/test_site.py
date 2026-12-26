"""The yt-dlp wrapper. Everything here runs the real yt-dlp, with a made-up site."""

import http.server
import subprocess
import threading
from functools import partial

import pytest
import yt_dlp
from yt_dlp.extractor.common import InfoExtractor

from harvestarr.streaming.config import Access
from harvestarr.streaming.site import (
    DownloadOptions,
    SiteOptions,
    StoppedError,
    StreamError,
    Video,
    YtDlp,
    check_format,
    check_url,
    file_name,
)

PAGE = "https://videos.example/watch?v="
LIST = "https://videos.example/playlist?list=1"


class SiteIE(InfoExtractor):
    """videos.example, as an extractor."""

    _VALID_URL = r"https://videos\.example/(?P<kind>watch|playlist)\?\w+=(?P<id>\w+)"
    media = ""
    entries: list = []
    extra: dict = {}

    def _real_extract(self, url):
        kind, video_id = self._match_valid_url(url).group("kind", "id")
        if kind == "playlist":
            return self.playlist_result(self._listed(), video_id)
        if video_id == "limited":
            raise yt_dlp.utils.ExtractorError("HTTP Error 429: Too Many Requests", expected=True)
        if video_id == "forbidden":
            raise yt_dlp.utils.ExtractorError("HTTP Error 403: Forbidden", expected=True)
        if video_id == "leaky":
            login = " ".join(self._get_login_info())
            raise yt_dlp.utils.ExtractorError(f"Bad login: {login}", expected=True)
        formats = [{"format_id": "1", "url": self.media, "ext": "mp4", "width": 320, "height": 180}]
        info = {"id": video_id, "title": "One", "duration": 2, "formats": formats}
        return info | {"webpage_url": url} | self.extra

    def _listed(self):
        for entry in self.entries:
            if isinstance(entry, Exception):
                raise entry
            yield entry


class Site(YtDlp):
    def _open(self, options):
        ydl = super()._open(options)
        ydl.add_info_extractor(SiteIE())
        return ydl


@pytest.fixture
def clock():
    return [0.0]


@pytest.fixture
def site(tmp_path, clock):
    (tmp_path / "cookies").mkdir()
    return Site(["videos.example"], tmp_path / "cookies", tmp_path / "cache", lambda: clock[0])


@pytest.fixture
def media(tmp_path, monkeypatch):
    """A real two-second video on a local server."""
    folder = tmp_path / "www"
    folder.mkdir()
    command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=5"]
    command += ["-f", "lavfi", "-i", "sine", "-t", "2"]
    subprocess.run([*command, str(folder / "one.mp4")], check=True)
    handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(folder))
    handler.log_message = lambda *_: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(SiteIE, "media", f"http://127.0.0.1:{server.server_port}/one.mp4")
    yield
    server.shutdown()


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "100% staged"
    path.mkdir()
    return path


def listed(monkeypatch, *entries):
    monkeypatch.setattr(SiteIE, "entries", list(entries))


def entry(url, title="One", **more):
    return {"_type": "url", "url": url, "title": title, **more}


def test_only_single_videos_on_allowed_sites_are_listed(site, monkeypatch):
    listed(
        monkeypatch,
        entry(f"{PAGE}a", "First", duration=61),
        entry("https://videos.example/playlist?list=2", "A playlist"),
        entry("https://videos.example/shorts/b", "A short"),
        entry("https://elsewhere.example/watch?v=c", "Another site"),
        entry(f"{PAGE}d", None),
    )
    assert site.videos(LIST, Access()) == [
        Video(f"{PAGE}a", "First", 61),
        Video(f"{PAGE}d", "", None),
    ]
    assert len(site.videos(LIST, Access(), limit=1)) == 1


def test_a_list_that_breaks_off_is_an_error(site, monkeypatch):
    listed(monkeypatch, entry(f"{PAGE}a"), ValueError("page 2 is gone"))
    with pytest.raises(StreamError, match="page 2"):
        site.videos(LIST, Access())


def test_the_generic_extractor_is_off(site):
    with pytest.raises(StreamError, match="No suitable extractor"):
        site.videos("https://videos.example/video.mp4", Access())
    with pytest.raises(StreamError, match="https"):
        site.videos("http://127.0.0.1:1/video.mp4", Access())


def test_a_video_is_saved_whole(site, media, folder):
    seen = []
    assert site.download(f"{PAGE}a", folder, DownloadOptions(), seen.append) == 2
    assert [path.name for path in folder.iterdir()] == ["download.mp4"]
    assert seen[-1] == 1


def test_the_size_is_known_without_a_download(site, media, monkeypatch):
    size = {"format_id": "1", "ext": "mp4", "url": SiteIE.media}
    wide = {"formats": [size | {"width": 1920, "height": 800}]}
    monkeypatch.setattr(SiteIE, "extra", wide)
    assert site.lines(f"{PAGE}a", DownloadOptions()) == 1080
    monkeypatch.setattr(SiteIE, "extra", {"formats": [size]})
    with pytest.raises(StreamError, match="how large"):
        site.lines(f"{PAGE}a", DownloadOptions("best"))
    monkeypatch.setattr(SiteIE, "extra", {"live_status": "is_live"})
    with pytest.raises(StreamError, match="live stream"):
        site.lines(f"{PAGE}a", DownloadOptions())
    with pytest.raises(StreamError, match="allowed site"):
        site.lines("https://elsewhere.example/watch?v=a", DownloadOptions())


def test_a_download_can_be_stopped(site, media, folder):
    def stop(_fraction):
        raise StoppedError

    with pytest.raises(StoppedError):
        site.download(f"{PAGE}a", folder, DownloadOptions(), stop)


@pytest.mark.parametrize(
    ("url", "extra", "reason"),
    [
        (f"{PAGE}a", {"live_status": "is_live"}, "live stream"),
        (f"{PAGE}a", {"webpage_url": "https://elsewhere.example/a"}, "not an allowed site"),
        (LIST, {}, "not a single video"),
    ],
)
def test_other_things_are_not_saved(site, media, folder, monkeypatch, url, extra, reason):
    monkeypatch.setattr(SiteIE, "extra", extra)
    listed(monkeypatch)
    with pytest.raises(StreamError, match=reason):
        site.download(url, folder, DownloadOptions(), lambda _: None)
    assert list(folder.iterdir()) == []


def fails(site, video, message):
    with pytest.raises(StreamError, match=message):
        site.videos(f"{PAGE}{video}", Access())


def test_it_backs_off_when_told_to_slow_down(site, clock, monkeypatch, media, folder):
    listed(monkeypatch, entry(f"{PAGE}a"))
    for minutes in (15, 30, 60, 60):
        fails(site, "limited", "429")
        assert site.paused_for() == minutes * 60
        fails(site, "a", f"Try again in {minutes}|{minutes + 1} minutes")
        clock[0] += minutes * 60
    # Reading a list proves little. Only a download that works ends the growing.
    assert site.videos(LIST, Access())
    fails(site, "limited", "429")
    assert site.paused_for() == 3600
    clock[0] += 3600
    site.download(f"{PAGE}a", folder, DownloadOptions(), lambda _: None)
    fails(site, "limited", "429")
    assert site.paused_for() == 900


@pytest.mark.parametrize(
    ("options", "pauses"),
    [
        (SiteOptions(rate_limit_sleep=100, backoff_multiplier=3, backoff_max=500), [100, 300, 500]),
        (SiteOptions(rate_limit_sleep=100, exponential_backoff=False), [100, 100, 100]),
        (SiteOptions(rate_limit_sleep=0), [0, 0, 0]),
    ],
)
def test_the_pause_can_be_changed(site, clock, options, pauses):
    site._site_options = lambda: options
    for pause in pauses:
        fails(site, "limited", "429")
        assert site.paused_for() == pause
        clock[0] += pause


def test_three_refusals_in_a_row_pause_everything(site, media):
    for video in ("forbidden", "forbidden", "a", "forbidden", "forbidden"):
        if video == "a":
            site.videos(f"{PAGE}a", Access())
        else:
            fails(site, video, "403")
    assert site.paused_for() == 0
    fails(site, "forbidden", "403")
    assert site.paused_for() == 900


def test_options_reach_yt_dlp_and_logins_stay_out_of_messages(site):
    site._site_options = lambda: SiteOptions(sleep_requests=3)
    access = Access(username="harbor-user", password="hunter2-secret")
    options = site._options(access)
    assert options["sleep_interval_requests"] == 3
    assert (options["username"], options["password"]) == ("harbor-user", "hunter2-secret")
    assert "username" not in site._options(Access(username="alone"))
    assert "hunter2" not in repr(access) + repr(DownloadOptions(access=access))
    with pytest.raises(StreamError) as caught:
        site.videos(f"{PAGE}leaky", access)
    assert "hunter2" not in str(caught.value)
    assert "harbor-user" not in str(caught.value)


def test_failed_subtitles_do_not_cost_the_video(site, media, folder, monkeypatch):
    missing = SiteIE.media.replace("one.mp4", "none.vtt")
    subtitles = {"en": [{"url": missing, "ext": "vtt"}]}
    monkeypatch.setattr(SiteIE, "extra", {"subtitles": subtitles})
    site.download(f"{PAGE}a", folder, DownloadOptions(subtitles=("en",)), lambda _: None)
    assert "download.mp4" in [path.name for path in folder.iterdir()]


def test_cookies_come_from_their_folder_and_are_not_written_back(site, tmp_path, monkeypatch):
    listed(monkeypatch, entry(f"{PAGE}a"))
    text = "# Netscape HTTP Cookie File\n.videos.example\tTRUE\t/\tTRUE\t0\tkey\tvalue\n"
    (tmp_path / "cookies" / "mine.txt").write_text(text)
    (tmp_path / "outside.txt").write_text(text)
    (tmp_path / "cookies" / "link.txt").symlink_to(tmp_path / "outside.txt")
    assert site.videos(LIST, Access("mine.txt"))
    assert (tmp_path / "cookies" / "mine.txt").read_text() == text
    for name in ("../outside.txt", "link.txt", "none.txt"):
        with pytest.raises(StreamError, match="cookies"):
            site.videos(LIST, Access(name))


@pytest.mark.parametrize(
    "url",
    [
        "http://www.youtube.com/@show",
        "https://youtube.com.evil.example/@show",
        "https://notyoutube.com/@show",
        "https://user:pass@youtube.com/@show",
        "https://youtube.com:8443/@show",
        "https://127.0.0.1/",
        "file:///etc/passwd",
        "ytsearch:low tide",
        "",
        # The host some HTTP clients read is evil.example.
        "https://evil.example\\.youtube.com/@show",
        # urlsplit drops these before checking, but they would be passed on.
        "https://www.you\ttube.com/@show",
        "https://www.youtube.com/@sh\now",
        "https://www.youtube.com/@show two",
        "https://www.youtube.com/@show\x00",
    ],
)
def test_other_addresses_are_refused(url):
    with pytest.raises(ValueError, match=r"\w"):
        check_url(url, ["youtube.com", "youtu.be"])


def test_addresses_formats_and_names():
    assert check_url(" https://www.youtube.com/@show ", ["youtube.com"])
    assert check_format("bestvideo[height<=720]+bestaudio/best")
    with pytest.raises(ValueError, match="format"):
        check_format("best[")
    assert file_name("Show: A/B - S01E02 - ../What?. ") == "Show A B - S01E02 - .. What"
    assert len(file_name("é" * 300).encode()) <= 180
