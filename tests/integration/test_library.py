"""Everything that Sonarr and Radarr track, and its posters."""

import httpx2
import pytest
from fastapi import Response
from test_requests import add_apps, eventually
from test_requests import api as api  # noqa: PLC0414  the fixture


def library(api, kind, **params):
    response = api.get("/api/v1/library", params={"kind": kind, "pageSize": 500, **params})
    assert response.status_code == 200, response.text
    return response.json()["records"]


def titled(rows, title):
    return next(row for row in rows if row["title"] == title)


@pytest.fixture
def servers(api, upstream):
    return add_apps(api, upstream)


def rescan(api):
    runs = {app["id"]: app["lastSuccessAt"] for app in api.get("/api/v1/application").json()}
    api.post("/api/v1/command", json={"name": "DiscoveryScan"})
    eventually(
        lambda: all(
            app["lastSuccessAt"] != runs[app["id"]] for app in api.get("/api/v1/application").json()
        )
    )


def test_holds_everything_the_applications_have(api, servers):
    for kind, server in (("movie", servers["radarr"]), ("series", servers["sonarr"])):
        url = f"{server.url}/api/v3/{kind}"
        theirs = httpx2.get(url, headers={"X-Api-Key": "demo"}).json()
        rows = library(api, kind)
        assert sorted(row["title"] for row in rows) == sorted(row["title"] for row in theirs)
        assert all(row["addedAt"] for row in rows)


def test_counts_agree_with_what_is_missing(api, servers):
    rows = library(api, "series")
    for row in rows:
        details = api.get(f"/api/v1/library/{row['id']}").json()
        regular = [found for found in details["findings"] if found["season"]]
        released = [found for found in regular if found["availability"] == "available"]
        assert row["missing"] == len(released), row["title"]
        assert row["owned"] + len(regular) == row["total"], row["title"]
    movies = library(api, "movie", filter="missing")
    assert movies and all(row["owned"] == 0 for row in movies)
    movie = api.get(f"/api/v1/library/{movies[0]['id']}").json()
    assert [found["title"] for found in movie["findings"]] == [movies[0]["title"]]


def test_filters_sorts_and_searches(api, servers):
    everything = library(api, "movie")
    missing = library(api, "movie", filter="missing")
    complete = library(api, "movie", filter="complete")
    assert 0 < len(missing) + len(complete) <= len(everything)
    watched = library(api, "series", filter="monitored")
    ignored = library(api, "series", filter="unmonitored")
    assert ignored and len(watched) + len(ignored) == len(library(api, "series"))
    years = [row["year"] for row in library(api, "movie", sortKey="year")]
    known = [year for year in years if year]
    assert years == sorted(known) + [None] * (len(years) - len(known))  # unknown ones last
    newest = library(api, "movie", sortKey="added", sortDirection="descending")
    assert newest[0]["addedAt"] == max(row["addedAt"] for row in everything)
    found = library(api, "movie", query="saltmarsh")
    assert len(found) == 3
    assert library(api, "movie", query="%") == []


def test_a_rescan_keeps_ids_and_drops_what_is_gone(api, servers):
    before = {row["title"]: row["id"] for row in library(api, "series")}
    rescan(api)
    assert {row["title"]: row["id"] for row in library(api, "series")} == before
    radarr = next(a for a in api.get("/api/v1/application").json() if a["kind"] == "radarr")
    assert api.delete(f"/api/v1/application/{radarr['id']}").status_code == 204
    assert library(api, "movie") == []
    assert api.get("/api/v1/library/999999").status_code == 404


def test_posters_come_through_harvestarr(api, servers):
    row = titled(library(api, "movie"), "Return to Saltmarsh")
    assert "demo" not in row["poster"] and "http" not in row["poster"]
    response = api.get(f"/api/v1/{row['poster']}")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "private" in response.headers["cache-control"]
    blank = titled(library(api, "movie"), "Saltmarsh")
    assert blank["poster"] is None
    assert api.get(f"/api/v1/library/{blank['id']}/poster").status_code == 404

    servers["radarr"].state.mode = "offline"
    assert api.get(f"/api/v1/{row['poster']}").status_code == 502
    api.cookies.clear()
    assert api.get(f"/api/v1/{row['poster']}").status_code == 401


@pytest.mark.parametrize(
    ("kind", "content"),
    [("image/svg+xml", b"<svg/>"), ("text/html", b"<script>"), ("image/png", b"0" * 2_000_001)],
)
def test_refuses_what_is_not_a_plain_poster(api, servers, monkeypatch, kind, content):
    monkeypatch.setattr("devarr.__main__.draw", lambda number: b"")
    monkeypatch.setattr(
        "devarr.__main__.Response", lambda *args, **kwargs: Response(content, media_type=kind)
    )
    row = titled(library(api, "movie"), "Return to Saltmarsh")
    assert api.get(f"/api/v1/{row['poster']}").status_code == 502
