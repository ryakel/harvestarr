"""The HTTP API, end to end, with the real scheduler."""

import sqlite3
import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from harvestarr.app import create_app
from harvestarr.core.settings import Settings

LOGIN = {"username": "owner", "password": "correct horse"}


def make(tmp_path, **settings):
    static = tmp_path / "dist"
    (static / "assets").mkdir(parents=True, exist_ok=True)
    (static / "index.html").write_text("<html><head></head><body>app</body></html>")
    (static / "assets" / "a.js").write_text("js")
    (tmp_path / "secret.txt").write_text("secret")
    return create_app(Settings(config_dir=tmp_path / "config", static_dir=static, **settings))


@pytest.fixture
def api(tmp_path):
    with TestClient(make(tmp_path)) as client:
        assert client.post("/api/v1/auth/setup", json=LOGIN).status_code == 204
        yield client


def wait_for_scan(client, count=1):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        done = [e for e in client.get("/api/v1/system/event").json() if e["finishedAt"]]
        if len(done) >= count:
            return done
        time.sleep(0.05)
    raise AssertionError("scan did not finish")


def add(client, server, kind):
    body = {"kind": kind, "name": kind.capitalize(), "baseUrl": server.url, "apiKey": "demo"}
    response = client.post("/api/v1/application", json=body)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def library(api, upstream):
    api.radarr, api.sonarr = upstream("radarr"), upstream("sonarr")
    api.radarr_id = add(api, api.radarr, "radarr")["id"]
    api.sonarr_id = add(api, api.sonarr, "sonarr")["id"]
    wait_for_scan(api, 2)
    return api


def titles(client, path, **params):
    body = client.get(path, params={"pageSize": 500, **params}).json()
    assert body["totalRecords"] == len(body["records"])
    return {record["title"] for record in body["records"]}


def test_everything_needs_a_login(tmp_path):
    with TestClient(make(tmp_path)) as client:
        for path in (
            "wanted/movie",
            "wanted/episode",
            "wanted/collection",
            "wanted/summary",
            "calendar",
            "application",
            "health",
            "system/status",
            "system/apikey",
            "system/event",
            "system/task",
            "health/discovery",
            "history",
            "source",
            "release?findingId=1",
        ):
            assert client.get(f"/api/v1/{path}").status_code == 401, path
        assert client.post("/api/v1/command", json={"name": "DiscoveryScan"}).status_code == 401
        assert client.post("/api/v1/exclusion", json={}).status_code == 401
        assert client.post("/api/v1/search", json={"findingIds": [1]}).status_code == 401
        for path in ("/ping", "/healthz", "/readyz"):
            assert client.get(path).status_code == 200


def test_login_lifecycle(api, tmp_path):
    assert api.post("/api/v1/auth/setup", json=LOGIN).status_code == 409
    key = api.get("/api/v1/system/apikey").json()["apiKey"]
    api.post("/api/v1/auth/logout")
    assert api.get("/api/v1/health").status_code == 401
    assert api.get("/api/v1/health", headers={"X-Api-Key": key}).status_code == 200
    assert api.get("/api/v1/health", headers={"X-Api-Key": "nope"}).status_code == 401
    forged = {"Cookie": "harvestarr_session=9999999999.abc"}
    assert api.get("/api/v1/health", headers=forged).status_code == 401
    wrong = LOGIN | {"password": "wrong password"}
    assert api.post("/api/v1/auth/login", json=wrong).status_code == 401
    assert api.post("/api/v1/auth/login", json=LOGIN).status_code == 204
    assert api.get("/api/v1/health").status_code == 200


def test_password_guessing_is_limited(api):
    key = api.get("/api/v1/system/apikey").json()["apiKey"]
    wrong = LOGIN | {"password": "wrong password"}
    codes = [api.post("/api/v1/auth/login", json=wrong).status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]
    refused = api.post("/api/v1/auth/login", json=LOGIN)  # even the right one must wait
    assert refused.status_code == 429
    assert 0 < int(refused.headers["Retry-After"]) <= 900
    # A guesser cannot lock out a session or a script.
    assert api.get("/api/v1/health").status_code == 200
    api.post("/api/v1/auth/logout")
    assert api.get("/api/v1/health", headers={"X-Api-Key": key}).status_code == 200


def test_default_view_shows_only_wanted_and_released(library):
    movies = titles(library, "/api/v1/wanted/movie")
    assert "The Cartographer: Edge of the Map" in movies
    assert "Midnight Bakery 2: Proof" not in movies  # unmonitored
    assert "Orbital Decay: Splashdown" not in movies  # announced
    assert "Iron Orchard: The Reboot" not in movies  # on Radarr's exclusion list
    unmonitored = titles(library, "/api/v1/wanted/movie", filter="unmonitored")
    assert "Midnight Bakery 2: Proof" in unmonitored
    assert not movies & unmonitored
    assert "Orbital Decay: Splashdown" in titles(library, "/api/v1/wanted/movie", filter="upcoming")
    assert "The Long Way to Marrow" in titles(library, "/api/v1/wanted/movie", filter="attention")


def test_collections_list_what_is_missing(library):
    rows = {c["title"]: c for c in library.get("/api/v1/wanted/collection").json()}
    assert "Lantern Street Collection" not in rows  # complete
    assert "Paper Tigers Collection" not in rows  # nothing owned
    cartographer = rows["The Cartographer Collection"]
    assert (cartographer["owned"], cartographer["total"]) == (2, 3)
    assert [m["title"] for m in cartographer["missing"]] == ["The Cartographer: Edge of the Map"]
    for row in rows.values():
        assert row["owned"] + len(row["missing"]) == row["total"]


def test_paging_sorting_search_and_specials(library):
    params = {"filter": "all", "pageSize": 7, "sortKey": "releaseDate"}
    seen, page = [], 1
    while True:
        body = library.get("/api/v1/wanted/episode", params=params | {"page": page}).json()
        if not body["records"]:
            break
        seen += body["records"]
        page += 1
    assert len({r["id"] for r in seen}) == len(seen) == body["totalRecords"]
    dates = [r["releaseDate"] for r in seen]
    assert dates[-1] is None  # unknown dates last
    known = [d for d in dates if d]
    assert known == sorted(known, reverse=True)

    path = "/api/v1/wanted/episode"
    assert titles(library, path, query="puddle") == {
        "The Great Puddle Rescue (Part 1)",
        "The Great Puddle Rescue (Part 2)",
    }
    assert titles(library, path, query="%") == set()
    special = "Winter Sing-Along Special"
    assert special in titles(library, path, filter="unmonitored")
    assert special not in titles(library, path, filter="unmonitored", specials=False)
    assert library.get(path, params={"sortKey": "nope"}).status_code == 400


def test_exclusions_persist_across_scans_and_can_be_undone(library):
    path = "/api/v1/wanted/movie"
    record = next(r for r in library.get(path).json()["records"] if r["title"] == "Glass Harbor")
    for _ in range(2):  # repeating is harmless
        body = {"findingIds": [record["id"]]}
        assert library.post("/api/v1/exclusion", json=body).status_code == 204
    group = [library.radarr_id, "tmdb-collection:900002"]
    library.post("/api/v1/exclusion", json={"groups": [group]})

    library.post("/api/v1/command", json={"name": "DiscoveryScan"})
    wait_for_scan(library, 4)
    hidden = {"Glass Harbor", "The Cartographer: Edge of the Map"}
    assert not hidden & titles(library, path)
    assert titles(library, path, filter="excluded") == hidden
    collections = library.get("/api/v1/wanted/collection").json()
    assert "The Cartographer Collection" not in {c["title"] for c in collections}

    library.post("/api/v1/exclusion/remove", json={"findingIds": [record["id"]], "groups": [group]})
    assert hidden <= titles(library, path)


def _snoozed(library, tmp_path, sql=None):
    """The end of each exclusion, straight from the database, after changing them with sql."""
    with sqlite3.connect(tmp_path / "config" / "harvestarr.db") as db:
        if sql:
            db.execute(sql)
        return [until for (until,) in db.execute("SELECT until FROM exclusions")]


def test_a_snoozed_item_comes_back(library, tmp_path):
    path = "/api/v1/wanted/movie"
    record = next(r for r in library.get(path).json()["records"] if r["title"] == "Glass Harbor")
    body = {"findingIds": [record["id"]]}
    for days in (90, 1):  # the last choice counts
        assert library.post("/api/v1/exclusion", json=body | {"days": days}).status_code == 204
    assert "Glass Harbor" not in titles(library, path)
    (hidden,) = library.get(path, params={"filter": "excluded"}).json()["records"]
    left = datetime.fromisoformat(hidden["snoozedUntil"]) - datetime.now(UTC)
    assert hidden["excluded"] and timedelta(hours=23) < left <= timedelta(days=1)

    _snoozed(library, tmp_path, "UPDATE exclusions SET until = '2020-01-01 00:00:00.000000'")
    assert "Glass Harbor" in titles(library, path)
    (back,) = library.get(path, params={"query": "Glass Harbor"}).json()["records"]
    assert (back["excluded"], back["snoozedUntil"]) == (False, None)

    library.post("/api/v1/exclusion", json=body)  # now for good, and a snooze doesn't shorten it
    library.post("/api/v1/exclusion", json=body | {"days": 1})
    assert _snoozed(library, tmp_path) == [None]
    for days in (0, 366):
        assert library.post("/api/v1/exclusion", json=body | {"days": days}).status_code == 422


def test_a_snoozed_collection_comes_back(library, tmp_path):
    def cartographer(filter):
        rows = library.get("/api/v1/wanted/collection", params={"filter": filter}).json()
        return next((c for c in rows if c["title"] == "The Cartographer Collection"), None)

    group = [library.radarr_id, "tmdb-collection:900002"]
    library.post("/api/v1/exclusion", json={"groups": [group], "days": 7})
    assert cartographer("all") is None
    assert cartographer("excluded")["snoozedUntil"]
    # Its movie is hidden with it. Excluded for good by itself, it no longer has an end.
    path = "/api/v1/wanted/movie"
    (movie,) = library.get(path, params={"filter": "excluded"}).json()["records"]
    assert movie["snoozedUntil"] == cartographer("excluded")["snoozedUntil"]
    library.post("/api/v1/exclusion", json={"findingIds": [movie["id"]]})
    (movie,) = library.get(path, params={"filter": "excluded"}).json()["records"]
    assert movie["excluded"] and movie["snoozedUntil"] is None

    _snoozed(library, tmp_path, "UPDATE exclusions SET until = '2020-01-01' WHERE until NOT NULL")
    assert cartographer("all")["snoozedUntil"] is None
    assert movie["title"] not in titles(library, path)


def test_summary_matches_the_pages(library):
    summary = library.get("/api/v1/wanted/summary").json()
    assert summary["movies"] == len(titles(library, "/api/v1/wanted/movie"))
    assert summary["episodes"] == len(titles(library, "/api/v1/wanted/episode"))
    assert summary["collections"] == len(library.get("/api/v1/wanted/collection").json())


def test_outage_is_reported_and_results_survive(library):
    before = titles(library, "/api/v1/wanted/movie")
    assert library.get("/api/v1/health").json() == []
    assert library.get("/api/v1/health/discovery").json() == {"fresh": True, "stale": []}
    library.radarr.state.mode = "empty"
    command = {"name": "DiscoveryScan", "applicationId": library.radarr_id}
    library.post("/api/v1/command", json=command)
    wait_for_scan(library, 3)
    assert titles(library, "/api/v1/wanted/movie") == before
    [check] = library.get("/api/v1/health").json()
    assert check["type"] == "error" and check["emptyLibraryHeld"]
    assert library.get("/readyz").status_code == 200  # the app itself is fine


def test_searching_from_the_api(library):
    path = "/api/v1/wanted/movie"

    def glass():
        records = library.get(path).json()["records"]
        return next(r for r in records if r["title"] == "Glass Harbor")

    assert glass()["canSearch"] is False  # off until allowed
    body = {"kind": "radarr", "name": "Radarr", "baseUrl": library.radarr.url, "allowSearch": True}
    assert library.put(f"/api/v1/application/{library.radarr_id}", json=body).status_code == 200
    assert glass()["canSearch"] is True
    [result] = library.post("/api/v1/search", json={"findingIds": [glass()["id"]]}).json()
    assert result["status"] == "sent"
    assert library.get("/api/v1/history").json() == [result]
    too_many = {"findingIds": list(range(21))}
    assert library.post("/api/v1/search", json=too_many).status_code == 422


def test_api_keys_never_come_back(library):
    text = library.get("/api/v1/application").text
    assert "apiKey" not in text and '"demo"' not in text


def test_stored_key_is_not_sent_to_a_new_address(library, upstream):
    elsewhere = upstream("radarr")
    body = {"kind": "radarr", "name": "Radarr", "baseUrl": elsewhere.url}
    path = f"/api/v1/application/{library.radarr_id}"
    assert library.put(path, json=body).status_code == 400
    test = body | {"id": library.radarr_id}
    assert library.post("/api/v1/application/test", json=test).status_code == 400
    assert elsewhere.state.requests == []
    assert library.put(path, json=body | {"baseUrl": library.radarr.url}).status_code == 200


def test_connection_test_catches_the_wrong_application(api, upstream):
    server = upstream("sonarr")
    body = {"kind": "radarr", "name": "x", "baseUrl": server.url, "apiKey": "demo"}
    response = api.post("/api/v1/application/test", json=body)
    assert response.status_code == 400
    assert "found Sonarr" in response.json()["detail"]
    good = api.post("/api/v1/application/test", json=body | {"kind": "sonarr"})
    assert good.json() == {"version": "4.0.20.3014"}


@pytest.mark.parametrize("url_base", ["", "/harvestarr"])
def test_frontend_works_under_a_url_base(tmp_path, url_base):
    with TestClient(make(tmp_path, url_base=url_base), follow_redirects=False) as client:
        for path in ("/", "/wanted/movies"):
            page = client.get(url_base + path)
            assert page.status_code == 200
            assert f'<base href="{url_base}/">' in page.text
        assert client.get(f"{url_base}/assets/a.js").text == "js"
        assert client.get(f"{url_base}/assets/missing.js").status_code == 404
        assert client.get(f"{url_base}/api/v1/nope").status_code == 404
        assert client.get(f"{url_base}/ping").status_code == 200
        assert "secret" not in client.get(f"{url_base}/%2e%2e/secret.txt").text
        if url_base:
            assert client.get("/").headers["location"] == "/harvestarr/"


def test_demo_mode_is_isolated(tmp_path, upstream):
    radarr, sonarr = upstream("radarr"), upstream("sonarr")
    app = make(tmp_path, demo=True, demo_radarr_url=radarr.url, demo_sonarr_url=sonarr.url)
    with TestClient(app) as client:
        assert client.get("/api/v1/application").status_code == 200
        body = {"kind": "sonarr", "name": "x", "baseUrl": "http://x", "apiKey": "k"}
        assert client.post("/api/v1/application", json=body).status_code == 403
        assert client.post("/api/v1/application/test", json=body).status_code == 403
    assert (tmp_path / "config" / "demo.db").exists()
    assert not (tmp_path / "config" / "harvestarr.db").exists()


def test_items_link_to_their_page(library):
    def link(kind, title):
        path = f"/api/v1/wanted/{kind}?filter=all&query={title}"
        return library.get(path).json()["records"][0]["link"]

    radarr, sonarr = library.radarr.url, library.sonarr.url
    assert link("episode", "Low Tide") == f"{sonarr}/series/harbor-lights"
    assert link("movie", "Saltmarsh Rising") == f"{radarr}/movie/3003"
    # Radarr doesn't track this one, so the link opens its page for adding it.
    assert link("movie", "Edge of the Map") == f"{radarr}/add/new?term=tmdb:2003"

    [app] = [a for a in library.get("/api/v1/application").json() if a["kind"] == "radarr"]
    path = f"/api/v1/application/{app['id']}"
    body = {"kind": "radarr", "name": "Radarr", "baseUrl": radarr}
    assert library.put(path, json=body | {"externalUrl": "javascript:alert(1)"}).status_code == 422
    changed = library.put(path, json=body | {"externalUrl": "https://example.test/radarr/"})
    assert changed.json()["externalUrl"] == "https://example.test/radarr"
    assert link("movie", "Saltmarsh Rising") == "https://example.test/radarr/movie/3003"
