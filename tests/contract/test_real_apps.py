"""Harvestarr's adapters against the real applications. Run with `make contract`."""

import pytest

from conftest import AVATAR_5, BACK_TO_THE_FUTURE, FIREFLY, LOOSE_MOVIE, docker, wait_until
from harvestarr.integrations import client as client_module
from harvestarr.integrations import discover
from harvestarr.integrations.client import ArrClient, UpstreamError
from harvestarr.integrations.search import (
    SearchClient,
    open_for_search,
    search_result,
    still_missing,
)


def scan(app, kind=None, url=None, api_key=None):
    with ArrClient(url or app.url, api_key or app.api_key, attempts=1) as client:
        return discover(kind or app.kind, client, lambda: False)[1]


def by_key(result):
    found = {finding.key: finding for finding in result.findings}
    assert len(found) == len(result.findings), "keys must be unique"
    return found


def test_radarr_discovery(real_radarr):
    result = scan(real_radarr)
    found = by_key(result)
    owned, tracked, untracked = (f"tmdb:{tmdb_id}" for tmdb_id in BACK_TO_THE_FUTURE)

    assert result.library_size == 4
    assert owned not in found
    assert (found[tracked].reason, found[tracked].monitored) == ("missingFile", True)
    assert found[tracked].availability == "available"
    assert (found[untracked].reason, found[untracked].monitored) == ("notInLibrary", False)
    assert found[untracked].group_key == found[tracked].group_key
    assert found[tracked].page == f"movie/{BACK_TO_THE_FUTURE[1]}"

    # Radarr calls this available, because its minimum availability is "announced".
    assert found[f"tmdb:{AVATAR_5}"].availability == "unreleased"

    loose = found[f"tmdb:{LOOSE_MOVIE}"]
    assert (loose.monitored, loose.group_key) == (False, None)

    trilogy = next(g for g in result.groups if g.key == found[tracked].group_key)
    assert (trilogy.owned, trilogy.total) == (1, 3)


def test_radarr_finds_an_untracked_movie_by_our_link(real_radarr):
    page = by_key(scan(real_radarr))[f"tmdb:{BACK_TO_THE_FUTURE[2]}"].page
    path, term = page.split("?term=")
    assert path == "add/new"
    # Its page for adding movies passes the term on to this.
    [movie] = real_radarr.get("movie/lookup", term=term)
    assert movie["tmdbId"] == BACK_TO_THE_FUTURE[2]


def test_sonarr_discovery(real_sonarr):
    result = scan(real_sonarr)
    found = {(f.season, f.episode): f for f in by_key(result).values()}

    assert (1, 1) not in found
    assert found[1, 2].monitored is False
    assert found[1, 3].monitored is True
    assert found[1, 3].availability == "available"
    assert found[1, 3].identity_confirmed
    assert found[1, 3].release_date.isoformat() == "2002-10-04T04:00:00+00:00"
    assert found[1, 3].page == "series/firefly"
    assert (0, 1) in found, "specials are reported too"

    [series] = result.groups
    assert (series.key, series.owned, series.total) == (f"tvdb-series:{FIREFLY}", 1, 14)


def test_radarr_queue(real_radarr):
    found = by_key(scan(real_radarr))
    assert found[f"tmdb:{BACK_TO_THE_FUTURE[1]}"].acquisition == "queued"
    assert found[f"tmdb:{AVATAR_5}"].acquisition == "downloadFailed"
    assert found[f"tmdb:{LOOSE_MOVIE}"].acquisition == "importFailed"


def test_sonarr_queue(real_sonarr):
    found = {(f.season, f.episode): f.acquisition for f in scan(real_sonarr).findings}
    assert [found[1, n] for n in (2, 3, 4, 5)] == [
        "none",
        "queued",
        "downloadFailed",
        "importFailed",
    ]


@pytest.fixture(params=["sonarr", "radarr"])
def app(request):
    return request.getfixturevalue(f"real_{request.param}")


def test_the_queue_is_read_across_pages(app, monkeypatch):
    monkeypatch.setattr(client_module, "PAGE_SIZE", 2)
    with ArrClient(app.url, app.api_key) as client:
        assert len(client.get_paged("api/v3/queue")) == 3


def test_a_wrong_connection_is_refused(app):
    with pytest.raises(UpstreamError, match="API key was rejected"):
        scan(app, api_key="0" * 32)
    with pytest.raises(UpstreamError, match="redirected"):
        scan(app, url=app.root)
    other = "radarr" if app.kind == "sonarr" else "sonarr"
    with pytest.raises(UpstreamError, match=f"Expected {other.capitalize()}"):
        scan(app, kind=other)


def test_a_search_is_accepted_and_changes_nothing_else(app):
    name, resource, field = (
        ("MoviesSearch", "movie", "movieIds")
        if app.kind == "radarr"
        else ("EpisodeSearch", "episode", "episodeIds")
    )
    # Unmonitored and not queued. Searching must not turn monitoring on.
    finding = next(
        f
        for f in scan(app).findings
        if f.reason == "missingFile" and not f.monitored and f.season != 0
    )
    path = f"{resource}/{finding.upstream_id}"
    before = app.get(path)
    expected = {
        "title": finding.title,
        "tmdb": finding.external_ids.get("tmdb"),
        "tvdb": finding.external_ids.get("tvdbEpisode"),
        "number": (finding.season, finding.episode),
    }
    with SearchClient(app.url, app.api_key) as client:
        open_for_search(client, app.kind)
        assert still_missing(client, app.kind, finding.upstream_id, expected) is None
        command_id = client.start_search(app.kind, finding.upstream_id)

    def finished():
        return next(
            (
                c
                for c in app.get("command")
                if c["name"] == name
                and c["body"][field] == [finding.upstream_id]
                and c["status"] == "completed"
            ),
            None,
        )

    assert wait_until(finished, "the search to finish")["trigger"] == "manual"
    with ArrClient(app.url, app.api_key) as client:  # it has no indexers, so it finds nothing
        assert search_result(client, app.kind, command_id) == (True, 0)
    after = app.get(path)
    assert (after["monitored"], after["hasFile"]) == (False, False)
    assert {k for k in before if before[k] != after.get(k)} <= {"lastSearchTime"}


def test_a_lost_download_client_makes_the_queue_unknown(app):
    """Keep this last: the warning it causes stays relevant for minutes."""
    docker("stop", "-t", "0", app.stub)
    wait_until(lambda: app.get("queue")["totalRecords"] == 0, "the queue to empty", 180)
    sources = {(check["source"], check["type"]) for check in app.get("health")}
    assert ("DownloadClientCheck", "error") not in sources
    assert "DownloadClientStatusCheck" not in {source for source, _ in sources}

    def all_unknown():
        found = [f for f in scan(app).findings if f.reason == "missingFile"]
        return found and all(f.acquisition == "unknown" for f in found)

    wait_until(all_unknown, "the outage to be noticed", 15)


@pytest.mark.parametrize("kind", ["radarr", "sonarr"])
def test_library_and_posters(kind, request):
    app = request.getfixturevalue(f"real_{kind}")
    result = scan(app)
    theirs = app.get("movie" if kind == "radarr" else "series")
    assert {item.upstream_id for item in result.items} == {row["id"] for row in theirs}
    assert all(item.added_at and item.page for item in result.items)
    item = next(item for item in result.items if item.poster)

    def poster():
        with ArrClient(app.url, app.api_key, attempts=1) as client:
            try:
                return client.get_image(f"api/v3/mediacover/{item.upstream_id}/poster-250.jpg")
            except UpstreamError:
                return None  # still being downloaded

    media_type, content = wait_until(poster, "the poster")
    assert media_type == "image/jpeg"
    assert content.startswith(b"\xff\xd8")
