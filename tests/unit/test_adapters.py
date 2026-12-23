"""Classification rules, against hand-written upstream payloads."""

from datetime import UTC, datetime, timedelta

import httpx2
import pytest

from harvestarr.integrations.client import ArrClient, UpstreamError
from harvestarr.integrations.radarr import discover_radarr
from harvestarr.integrations.sonarr import discover_sonarr


def iso(**delta):
    return (datetime.now(UTC) + timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


def run(discover, queue=(), health=(), log=(), **routes):
    def handler(request):
        path = request.url.path.rsplit("/", 1)[-1]
        if path == "queue":
            return httpx2.Response(200, json={"totalRecords": len(queue), "records": list(queue)})
        if path == "health":
            return httpx2.Response(200, json=list(health))
        if path == "log":
            return httpx2.Response(200, json={"totalRecords": len(log), "records": list(log)})
        return httpx2.Response(200, json=routes[path])

    transport = httpx2.MockTransport(handler)
    with ArrClient("http://arr.test", "k", transport=transport, backoff=0) as client:
        return discover(client, lambda: False)


def movie(**changes):
    return {
        "id": 1,
        "title": "M",
        "tmdbId": 10,
        "monitored": True,
        "status": "released",
        "isAvailable": True,
        "hasFile": False,
        "movieFileId": 0,
    } | changes


def one_movie(queue=(), health=(), collection=(), log=(), **changes):
    result = run(
        discover_radarr, queue, health, log, movie=[movie(**changes)], collection=list(collection)
    )
    return result.findings[0] if result.findings else None


@pytest.mark.parametrize(
    "changes, expected",
    [
        ({}, "available"),
        ({"isAvailable": False}, "unreleased"),  # held back by minimum availability
        # Minimum availability "announced" makes isAvailable true for anything.
        ({"status": "announced", "isAvailable": True}, "unreleased"),
        ({"status": "inCinemas", "isAvailable": True}, "inCinemas"),
        ({"status": "deleted"}, "unknown"),
    ],
)
def test_movie_availability(changes, expected):
    assert one_movie(**changes).availability == expected


def test_null_has_file_falls_back_to_the_file_id():
    without = {k: v for k, v in movie(movieFileId=7).items() if k != "hasFile"}
    assert run(discover_radarr, movie=[without], collection=[]).findings == []


@pytest.mark.parametrize("field", ["monitored", "status", "tmdbId"])
def test_missing_required_movie_field_fails_the_scan(field):
    broken = {k: v for k, v in movie().items() if k != field}
    with pytest.raises(UpstreamError, match="Unexpected movie data"):
        run(discover_radarr, movie=[broken], collection=[])


def test_no_file_information_fails_rather_than_guessing():
    broken = {k: v for k, v in movie().items() if k not in ("hasFile", "movieFileId")}
    with pytest.raises(UpstreamError, match="whether M has a file"):
        run(discover_radarr, movie=[broken], collection=[])


@pytest.mark.parametrize(
    "item, expected",
    [
        ({"status": "delay"}, "queued"),  # delayed releases carry no tracked state
        ({"trackedDownloadState": "downloading"}, "queued"),
        ({"trackedDownloadState": "importPending"}, "importPending"),
        (
            {"trackedDownloadState": "importPending", "trackedDownloadStatus": "warning"},
            "importFailed",
        ),
        ({"trackedDownloadState": "importBlocked"}, "importFailed"),
        ({"trackedDownloadState": "failedPending"}, "downloadFailed"),
    ],
)
def test_queue_states(item, expected):
    assert one_movie(queue=[{"id": 1, "movieId": 1} | item]).acquisition == expected


@pytest.mark.parametrize(
    "check, expected",
    [
        ({"source": "DownloadClientCheck", "type": "error"}, "unknown"),
        ({"source": "DownloadClientStatusCheck", "type": "warning"}, "unknown"),
        ({"source": "DownloadClientCheck", "type": "warning"}, "none"),  # none configured
        ({"source": "IndexerStatusCheck", "type": "error"}, "none"),
    ],
)
def test_empty_queue_is_not_trusted_while_a_client_is_down(check, expected):
    assert one_movie(health=[check]).acquisition == expected


@pytest.mark.parametrize(
    "logger, minutes_ago, expected",
    [
        ("DownloadMonitoringService", 1, "unknown"),
        ("DownloadMonitoringService", 6, "unknown"),  # when health is about to take over
        ("DownloadMonitoringService", 30, "none"),
        ("DiskScanService", 1, "none"),
    ],
)
def test_a_lost_client_is_noticed_before_health_reports_it(logger, minutes_ago, expected):
    record = {"time": iso(minutes=-minutes_ago), "logger": logger}
    assert one_movie(log=[record]).acquisition == expected


def test_collection_joins_library_files_not_just_presence():
    members = [{"tmdbId": n, "title": f"M{n}", "status": "released"} for n in (10, 11, 12)]
    collection = {"title": "C", "tmdbId": 5, "monitored": True, "movies": members}
    result = run(
        discover_radarr,
        movie=[movie(id=1, tmdbId=10, hasFile=True, movieFileId=3), movie(id=2, tmdbId=11)],
        collection=[collection],
    )
    group = result.groups[0]
    assert (group.owned, group.total) == (1, 3)
    assert {f.key: f.reason for f in result.findings} == {
        "tmdb:11": "missingFile",
        "tmdb:12": "notInLibrary",
    }


def series(**changes):
    return {
        "id": 1,
        "title": "S",
        "monitored": True,
        "tvdbId": 9,
        "runtime": 60,
        "statistics": {"totalEpisodeCount": 1},
    } | changes


def episode(**changes):
    return {
        "id": 1,
        "seasonNumber": 1,
        "episodeNumber": 2,
        "hasFile": False,
        "monitored": True,
        "title": "E",
        "tvdbId": 77,
        "airDateUtc": iso(days=-3),
    } | changes


def one_episode(show=None, **changes):
    row = {k: v for k, v in episode(**changes).items() if v is not None}
    return run(discover_sonarr, series=[show or series()], episode=[row]).findings[0]


def test_episode_availability():
    assert one_episode().availability == "available"
    assert one_episode(airDateUtc=iso(days=3)).availability == "unreleased"
    assert one_episode(airDateUtc=iso(minutes=-30)).availability == "unreleased"  # still airing
    assert one_episode(airDateUtc=None).availability == "unknown"


def test_unmonitored_series_overrides_its_episodes():
    assert one_episode().monitored
    assert not one_episode(series(monitored=False)).monitored
    assert not one_episode(monitored=False).monitored


def test_episode_without_tvdb_id_is_flagged_and_keyed_by_number():
    finding = one_episode(tvdbId=0)
    assert finding.key == "tvdb-series:9:S01E02"
    assert not finding.identity_confirmed


def test_series_that_lost_its_episodes_fails_the_scan():
    with pytest.raises(UpstreamError, match="returned no episodes for S"):
        run(discover_sonarr, series=[series()], episode=[])


def test_missing_has_file_is_never_read_as_missing_media():
    broken = {k: v for k, v in episode().items() if k != "hasFile"}
    with pytest.raises(UpstreamError):
        run(discover_sonarr, series=[series()], episode=[broken])
