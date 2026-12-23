"""Streams set to automatic, which is how Stream Harvestarr worked."""

import fcntl
import threading
from datetime import timedelta

import pytest
from sqlalchemy import select, update
from test_streaming import STREAM, Setup, app, setup  # noqa: F401

from harvestarr.actions import Searcher
from harvestarr.core.time import utcnow
from harvestarr.database.models import (
    Action,
    Application,
    Download,
    Exclusion,
    Finding,
    Stream,
    StreamOptions,
)
from harvestarr.streaming.automatic import Automatic, too_short
from harvestarr.streaming.downloads import RefusedError
from harvestarr.streaming.site import StreamError, Video
from harvestarr.streaming.videos import Videos

LOW_TIDE = "https://www.youtube.com/watch?v=demo1"
TRAILER = "https://www.youtube.com/watch?v=demo5"


class Auto:
    def __init__(self, given: Setup):
        self.setup, self.sessions = given, given.sessions
        self.lists: dict[str, list[Video] | StreamError] = {}
        self.asked: list[str] = []
        given.site.videos = self.videos
        self.stream(automatic=True, require="harbor", strict_parts=True)
        self.automatic = Automatic(
            given.sessions, Videos(given.site, lambda: len(self.asked) * 1000), given.downloader
        )

    def videos(self, url, access, limit=None):
        self.asked.append(url)
        found = self.lists.get(url, [Video(LOW_TIDE, "Harbor Lights: Low Tide", 2700)])
        if isinstance(found, StreamError):
            raise found
        return found

    def stream(self, **values):
        with self.sessions.begin() as session:
            session.execute(
                update(Stream).where(Stream.id == self.setup.stream_id).values(**values)
            )

    def add_stream(self, url):
        with self.sessions.begin() as session:
            first = session.get(Stream, self.setup.stream_id)
            names = ("application_id", "series_key", "series_title", "require", "automatic")
            session.add(Stream(url=url, **{name: getattr(first, name) for name in names}))

    def finding(self, **values):
        with self.sessions.begin() as session:
            session.execute(update(Finding).where(Finding.title == "Low Tide").values(**values))

    def check(self):
        return self.automatic.check(self.setup.server.id)

    def rows(self):
        with self.sessions() as session:
            return session.scalars(select(Download).order_by(Download.id)).all()

    def age(self, hours):
        """Let time pass since the last attempt."""
        with self.sessions.begin() as session:
            for row in session.scalars(select(Download)):
                row.finished_at -= timedelta(hours=hours)


@pytest.fixture
def auto(setup):  # noqa: F811
    return Auto(setup)


def test_a_missing_episode_is_downloaded_without_a_click(auto):
    assert auto.check() == 1
    assert auto.check() == 0  # it is already on its way
    auto.setup.downloader.work()
    [row] = auto.rows()
    assert (row.status, row.automatic, row.title) == (
        "imported",
        True,
        "Harbor Lights - S02E05 - Low Tide",
    )
    with auto.sessions() as session:
        [action] = session.scalars(select(Action))
        assert (action.kind, action.status, action.automatic) == ("import", "sent", True)
        assert session.get(Stream, auto.setup.stream_id).checked_at


@pytest.mark.parametrize(
    "values", [{"automatic": False}, {"enabled": False}, {"offset_minutes": 525_600 * 90}]
)
def test_only_streams_that_ask_for_it_and_only_when_due(auto, values):
    auto.stream(**values)
    assert auto.check() == 0


@pytest.mark.parametrize(
    "values",
    [
        {"monitored": False},
        {"acquisition": "queued"},
        {"acquisition": "unknown"},
        {"availability": "unreleased"},
        {"resolved_at": utcnow()},
        {"release_date": utcnow() + timedelta(days=1)},
    ],
)
def test_only_wanted_episodes(auto, values):
    auto.finding(**values)
    assert auto.check() == 0


@pytest.mark.parametrize("what", ["episode", "series"])
def test_what_was_unmonitored_since_the_scan_is_left_alone(auto, what):
    assert auto.check() == 1
    library = auto.setup.server.state.library
    rows = library["series"] if what == "series" else sum(library["episodes"].values(), [])
    for row in rows:
        row["monitored"] = False
    auto.setup.downloader.work()
    assert (auto.rows()[0].status, auto.rows()[0].message) == (
        "failed",
        "It is no longer monitored",
    )
    assert auto.setup.writes == []
    # The user can still pick it.
    row = auto.setup.start()
    auto.setup.downloader.work()
    assert auto.setup.get(row).status == "imported"


def test_a_video_sonarr_would_decline_as_a_sample_is_not_downloaded(auto):
    url = "https://www.youtube.com/@demo"
    short = Video(TRAILER, "Harbor Lights: Low Tide", 599)
    auto.lists[url] = [short]
    assert auto.check() == 0
    with auto.sessions() as session:
        assert "too short" in session.get(Stream, auto.setup.stream_id).last_error
    auto.asked.append("later")  # moves the clock, so the list is read again
    auto.lists[url] = [short, Video(LOW_TIDE, "Harbor Lights: Low Tide", 600)]
    assert auto.check() == 1
    assert auto.rows()[0].url == LOW_TIDE


@pytest.mark.parametrize(
    ("runtime", "season", "seconds", "short"),
    [
        (3, 1, 14, True),
        (3, 1, 15, False),
        (10, 1, 89, True),
        (30, 1, 299, True),
        (30, 1, 300, False),
        (31, 1, 599, True),
        (80, 0, 5, False),  # Sonarr doesn't check specials
        (None, 1, 5, False),
        (80, 1, None, False),
    ],
)
def test_too_short(runtime, season, seconds, short):
    assert too_short(Video("", "", seconds), Finding(runtime=runtime, season=season)) == short


def test_an_episode_without_a_date_counts_as_out(auto):
    auto.finding(release_date=None, availability="unknown")
    assert auto.check() == 1


@pytest.mark.parametrize("scope", ["item", "group"])
def test_exclusions_hold(auto, scope):
    finding = auto.setup.finding()
    key = finding.key if scope == "item" else finding.group_key
    with auto.sessions.begin() as session:
        session.add(
            Exclusion(
                application_id=auto.setup.server.id,
                scope=scope,
                key=key,
                title="x",
                created_at=utcnow(),
            )
        )
    assert auto.check() == 0


@pytest.mark.parametrize(("hours", "started"), [(1, 0), (-1, 1)])
def test_a_snooze_holds_until_it_ends(auto, hours, started):
    with auto.sessions.begin() as session:
        session.add(
            Exclusion(
                application_id=auto.setup.server.id,
                scope="group",
                key=auto.setup.finding().group_key,
                title="x",
                created_at=utcnow(),
                until=utcnow() + timedelta(hours=hours),
            )
        )
    assert auto.check() == started


def test_imports_turned_off(auto):
    auto.setup.allow(False)
    assert auto.check() == 0
    assert auto.asked == []


def test_a_failed_download_is_tried_again_ever_less_often(auto, monkeypatch):
    def fail(*_):
        raise StreamError("Video unavailable")

    monkeypatch.setattr(auto.setup.site, "download", fail)
    for wait in (1, 2, 4, 8, 16, 24, 24):
        assert auto.check() == 1
        auto.setup.downloader.work()
        auto.age(wait - 0.1)
        assert auto.check() == 0
        auto.age(0.2)
    assert [(row.status, row.attempts) for row in auto.rows()] == [("failed", 7)]


def test_what_sonarr_declined_waits_for_the_user(auto):
    auto.setup.server.state.rejections = ["Sample"]
    auto.check()
    auto.setup.downloader.work()
    [row] = auto.rows()
    assert (row.status, row.kept) == ("failed", True)
    auto.age(1000)
    assert auto.check() == 0
    assert auto.setup.downloader.remove(row.id)
    assert auto.check() == 1


def test_a_cancelled_download_stays_cancelled(auto):
    auto.check()
    [row] = auto.rows()
    auto.setup.downloader.cancel(row.id)
    auto.age(1000)
    assert auto.check() == 0


def test_streams_are_tried_in_order(auto):
    second, first_url = "https://www.youtube.com/@second", "https://www.youtube.com/@demo"
    auto.add_stream(second)
    auto.lists[first_url] = []
    auto.lists[second] = [Video(TRAILER, "Harbor Lights: Low Tide", 2700)]
    assert auto.check() == 1
    assert auto.rows()[0].url == TRAILER


def test_after_a_failure_another_stream_gets_its_turn(auto, monkeypatch):
    def fail(*_):
        raise StreamError("Video unavailable")

    second = "https://www.youtube.com/@second"
    auto.add_stream(second)
    auto.lists[second] = [Video(TRAILER, "Harbor Lights: Low Tide", 2700)]
    monkeypatch.setattr(auto.setup.site, "download", fail)
    tried = []
    for _ in range(3):
        assert auto.check() == 1
        tried.append(auto.rows()[0].url)
        auto.setup.downloader.work()
        auto.age(1000)
    assert tried == [LOW_TIDE, TRAILER, LOW_TIDE]


def test_a_stream_that_cannot_be_read_is_reported_and_left_alone(auto):
    url = "https://www.youtube.com/@demo"
    auto.lists[url] = StreamError("offline")
    assert auto.check() == 0
    assert auto.asked == [url]  # not once for every episode
    with auto.sessions() as session:
        assert session.get(Stream, auto.setup.stream_id).last_error == "offline"
    del auto.lists[url]
    assert auto.check() == 1
    with auto.sessions() as session:
        assert session.get(Stream, auto.setup.stream_id).last_error is None


def test_what_the_user_picked_goes_first(auto):
    auto.check()
    [row] = auto.rows()
    with auto.sessions.begin() as session:
        other = Download(
            application_name="x",
            title="Picked",
            video_title="",
            url="",
            folder="harvestarr-x",
            status="queued",
            created_at=utcnow(),
        )
        session.add(other)
    auto.setup.downloader.work()
    assert [r.status for r in auto.rows()] == ["queued", "failed"]
    assert row.status == "queued"


def test_downloads_wait_while_a_site_wants_quiet(auto):
    auto.check()
    auto.setup.site.paused_for = lambda: 60
    assert not auto.setup.downloader.work()
    assert auto.rows()[0].status == "queued"


@pytest.mark.parametrize(
    ("series", "allowed"), [("tvdb-series:400001", True), ("tvdb-series:400002", False)]
)
def test_the_administrators_limit(auto, series, allowed):
    searcher = auto.setup.searcher
    searcher._import_series = frozenset({series})
    assert auto.check() == allowed
    if not allowed:
        with pytest.raises(RefusedError, match="HARVESTARR_IMPORT_SERIES"):
            auto.setup.start()
        # Nor does it help to have been queued before the limit was set.
        searcher._import_series = frozenset()
        row = auto.setup.start()
        searcher._import_series = frozenset({series})
        auto.setup.downloader.work()
        assert "HARVESTARR_IMPORT_SERIES" in auto.setup.get(row).message
        assert auto.setup.writes == []


def test_no_limit_by_default(sessions):
    assert Searcher(sessions)._import_series == frozenset()


def test_a_deployment_can_hold_downloads_back(auto, tmp_path):
    downloader, lock = auto.setup.downloader, tmp_path / "deploy.lock"
    downloader._lock_file, downloader._pause = lock, (0, 0)
    with pytest.raises(FileNotFoundError), downloader._turn():
        pass
    (tmp_path / "real").touch()
    lock.symlink_to(tmp_path / "real")
    with pytest.raises(OSError), downloader._turn():  # noqa: PT011
        pass
    lock.unlink()
    lock.touch()
    auto.check()
    done = threading.Event()
    auto.setup.site.before = lambda _folder: done.set()
    with lock.open("r+") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        downloader.run()
        assert not done.wait(1.5)
        assert auto.rows()[0].status == "queued"
    assert done.wait(10)
    downloader.stop()


def test_the_extra_delay(auto):
    assert auto.setup.downloader._delay() == 0
    with auto.sessions.begin() as session:
        session.add(StreamOptions(download_delay=7))
    assert auto.setup.downloader._delay() == 7


# Through the HTTP API


def test_saving_an_automatic_stream_starts_it(app):  # noqa: F811
    body = STREAM | {"applicationId": app.application_id, "automatic": True, "require": "harbor"}
    assert app.post("/api/v1/stream", json=body).status_code == 201
    for _ in range(200):
        rows = app.get("/api/v1/download").json()
        if rows and rows[0]["status"] == "imported":
            break
        threading.Event().wait(0.1)
    assert (rows[0]["status"], rows[0]["automatic"]) == ("imported", True)
    assert app.get("/api/v1/history").json()[0]["automatic"] is True
    assert app.get("/readyz").json() == {"status": "OK"}


def test_shared_settings(app):  # noqa: F811
    login = {"username": "me", "password": "hunter2-secret"}
    body = {"title": "Members", "url": "https://www.youtube.com/", "offsetMinutes": 60} | login
    service = app.post("/api/v1/stream/service", json=body).json()
    assert service["hasPassword"]
    assert "hunter2" not in str(service)
    path = f"/api/v1/stream/service/{service['id']}"

    stream = STREAM | {"applicationId": app.application_id, "url": "@demo"}
    stream |= {"serviceId": service["id"], "inherit": ["login", "offset"]}
    saved = app.post("/api/v1/stream", json=stream).json()
    assert (saved["fullUrl"], saved["hasPassword"]) == ("https://www.youtube.com/@demo", False)
    assert app.delete(path).status_code == 409

    # The password is kept for the same user and site, and must be given again for another.
    del body["password"]
    assert app.put(path, json=body).json()["hasPassword"]
    for change in ({"url": "https://youtu.be/"}, {"username": "you"}):
        response = app.put(path, json=body | change)
        assert (response.status_code, "password" in response.text) == (400, True)
    # An address that would lead a stream elsewhere is refused.
    for url in (None, "https://elsewhere.example/"):
        assert app.put(path, json=body | {"url": url}).status_code == 400

    app.delete(f"/api/v1/stream/{saved['id']}")
    assert app.delete(path).status_code == 204
    assert app.get("/api/v1/stream/service").json() == []


def test_options(app):  # noqa: F811
    options = app.get("/api/v1/stream/options").json()
    assert (options["container"], options["rateLimitSleep"]) == ("mkv", 900)
    changed = options | {"container": "mp4", "downloadDelay": 5}
    assert app.put("/api/v1/stream/options", json=changed).json() == changed
    assert app.get("/api/v1/stream/options").json() == changed
    for bad in ({"container": "exe"}, {"sleepRequests": -1}, {"defaultFormat": "best["}):
        assert app.put("/api/v1/stream/options", json=changed | bad).status_code == 422


# Precedence between indexers, which are Sonarr's, and streams


def prefer(auto, value, hours=24, search=False):
    with auto.sessions.begin() as session:
        session.merge(StreamOptions(id=1, prefer=value, head_start_hours=hours, auto_search=search))
        session.get(Application, auto.setup.server.id).allow_search = search


def test_streams_go_first_unless_told_otherwise(auto):
    auto.finding(first_seen_at=utcnow())
    assert auto.check() == 1


def test_with_indexers_first_sonarr_gets_a_head_start(auto):
    prefer(auto, "indexers")
    # Out for ages, but only just found missing.
    auto.finding(first_seen_at=utcnow() - timedelta(hours=23))
    assert auto.check() == 0
    assert auto.asked == []
    # Known for ages, but only just out.
    auto.finding(
        first_seen_at=utcnow() - timedelta(days=99), release_date=utcnow() - timedelta(hours=23)
    )
    assert auto.check() == 0
    auto.finding(release_date=utcnow() - timedelta(hours=25))
    assert auto.check() == 1


@pytest.mark.parametrize(
    ("everywhere", "here", "queued"), [("indexers", "streams", 1), ("streams", "indexers", 0)]
)
def test_a_stream_can_differ(auto, everywhere, here, queued):
    prefer(auto, everywhere)
    auto.stream(prefer=here)
    auto.finding(first_seen_at=utcnow())
    assert auto.check() == queued


def test_a_click_does_not_wait(auto):
    prefer(auto, "indexers")
    auto.finding(first_seen_at=utcnow())
    auto.setup.start()
    assert auto.rows()[0].status == "queued"


def test_nothing_is_downloaded_once_sonarr_has_it_coming(auto):
    prefer(auto, "indexers", hours=1)
    auto.finding(first_seen_at=utcnow() - timedelta(hours=2), acquisition="queued")
    assert auto.check() == 0


def searches(auto):
    with auto.sessions() as session:
        return session.scalars(select(Action).where(Action.kind == "search")).all()


def test_with_indexers_first_sonarr_is_asked_before_the_stream(auto):
    prefer(auto, "indexers", search=True)
    assert auto.check() == 0
    found = searches(auto)
    [asked] = [row for row in found if "Low Tide" in row.title]
    assert (asked.status, asked.automatic) == ("sent", True)
    assert {request[0] for request in auto.setup.writes} == {"POST"}
    assert auto.check() == 0  # give the search time
    assert len(searches(auto)) == len(found)  # and don't repeat it
    with auto.sessions.begin() as session:
        session.execute(update(Action).values(requested_at=utcnow() - timedelta(hours=2)))
    assert auto.check() == 1
    assert len(searches(auto)) == len(found)


def test_a_new_episode_is_left_to_sonarr_before_it_is_asked(auto):
    prefer(auto, "indexers", search=True)
    auto.finding(release_date=utcnow() - timedelta(hours=23))
    auto.check()
    assert not [row for row in searches(auto) if "Low Tide" in row.title]


def test_with_streams_first_sonarr_is_asked_if_no_video_matches(auto):
    prefer(auto, "streams", search=True)
    assert auto.check() == 1
    titles = [row.title for row in searches(auto)]
    assert titles  # Harbor Lights has another missing episode, without a video
    assert not [title for title in titles if "Low Tide" in title]


def test_a_stream_that_cannot_be_read_is_not_an_answer(auto):
    prefer(auto, "streams", search=True)
    auto.lists["https://www.youtube.com/@demo"] = StreamError("offline")
    auto.check()
    assert searches(auto) == []


def test_after_a_failed_download_sonarr_is_asked(auto, monkeypatch):
    def fail(*_):
        raise StreamError("Video unavailable")

    prefer(auto, "streams", search=True)
    monkeypatch.setattr(auto.setup.site, "download", fail)
    auto.check()
    auto.setup.downloader.work()
    auto.check()
    assert [row for row in searches(auto) if "Low Tide" in row.title]


@pytest.mark.parametrize("off", ["option", "application"])
def test_searching_by_itself_takes_both_switches(auto, off):
    prefer(auto, "indexers", search=True)
    with auto.sessions.begin() as session:
        if off == "option":
            session.get(StreamOptions, 1).auto_search = False
        else:
            session.get(Application, auto.setup.server.id).allow_search = False
    auto.check()
    assert searches(auto) == []
    assert auto.setup.writes == []


def test_only_a_few_searches_in_one_pass(auto):
    prefer(auto, "indexers", search=True)
    with auto.sessions.begin() as session:
        for number in range(9):
            row = {"application_id": auto.setup.server.id, "group_key": "tvdb-series:400001"}
            session.add(
                Finding(
                    **row,
                    key=f"extra-{number}",
                    kind="episode",
                    title=f"Extra {number}",
                    sort_title="a",
                    season=9,
                    episode=number,
                    reason="missingFile",
                    explanation="",
                    monitored=True,
                    availability="available",
                    acquisition="none",
                    identity_confirmed=True,
                    evidence=[],
                    external_ids={},
                    upstream_id=90_000 + number,
                    first_seen_at=utcnow(),
                    last_seen_at=utcnow(),
                )
            )
    auto.check()
    assert len(searches(auto)) == 5


def test_no_automatic_search_outside_the_administrators_limit(auto):
    prefer(auto, "indexers", search=True)
    auto.setup.searcher._import_series = frozenset({"tvdb-series:1"})
    auto.check()
    assert searches(auto) == []


def test_an_unreadable_stream_does_not_stop_the_others(auto):
    """Also for the second episode of a pass, when the stream is already known to be down."""
    prefer(auto, "streams", search=True)
    auto.lists["https://www.youtube.com/@demo"] = StreamError("offline")
    auto.add_stream("https://www.youtube.com/@second")
    with auto.sessions.begin() as session:
        # Make Low Tide the last one looked at.
        for row in session.scalars(select(Finding)):
            row.sort_title = "z" if row.title == "Low Tide" else "a"
    assert auto.check() == 1
    assert searches(auto) == []
