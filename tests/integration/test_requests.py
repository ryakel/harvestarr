"""Who asked for what in Seerr, and what became of it."""

import time

import pytest
from fastapi.testclient import TestClient

from harvestarr.app import create_app
from harvestarr.core.settings import Settings
from harvestarr.core.time import utcnow
from harvestarr.database.models import Application, Finding, MediaRequest, Seerr
from harvestarr.database.session import make_engine, make_sessions


def eventually(check, seconds=15):
    deadline = time.monotonic() + seconds
    while not (result := check()):
        assert time.monotonic() < deadline, "it did not happen"
        time.sleep(0.05)
    return result


@pytest.fixture
def api(tmp_path):
    with TestClient(create_app(Settings(config_dir=tmp_path / "config"))) as client:
        login = {"username": "owner", "password": "correct horse"}
        assert client.post("/api/v1/auth/setup", json=login).status_code == 204
        engine = make_engine(tmp_path / "config" / "harvestarr.db")
        client.sessions = make_sessions(engine)
        yield client
        engine.dispose()


def add_apps(api, upstream):
    servers = {}
    for kind in ("radarr", "sonarr"):
        servers[kind] = upstream(kind)
        body = {"kind": kind, "name": kind.capitalize(), "apiKey": "demo"}
        body["baseUrl"] = servers[kind].url
        assert api.post("/api/v1/application", json=body).status_code == 201

    def scanned():
        return all(app["lastSuccessAt"] for app in api.get("/api/v1/application").json())

    eventually(scanned)
    return servers


def connect(api, server, key="demo"):
    body = {"baseUrl": server.url, "apiKey": key}
    assert api.put("/api/v1/seerr", json=body).status_code == 200


def connected(api, server):
    connect(api, server)

    def done():
        rows = asked(api, "all")
        return rows and all(row["title"] for row in rows)

    eventually(done)


def asked(api, filter="waiting"):
    response = api.get("/api/v1/request", params={"filter": filter, "pageSize": 500})
    assert response.status_code == 200, response.text
    return response.json()["records"]


def read_again(api, seerr_failed):
    api.post("/api/v1/command", json={"name": "DiscoveryScan"})
    eventually(lambda: bool(api.get("/api/v1/seerr").json()["lastError"]) == seerr_failed)


@pytest.fixture
def everything(api, upstream):
    servers = add_apps(api, upstream)
    servers["seerr"] = upstream("seerr")
    connected(api, servers["seerr"])
    return servers


def test_what_became_of_each_request(api, everything):
    states = {(row["title"], row["is4K"]): row for row in asked(api)}
    assert {key: row["state"] for key, row in states.items()} == {
        ("Glass Harbor", False): "missing",
        ("The Winter Ferry", False): "untracked",
        ("Orbital Decay: Reentry", False): "upcoming",
        ("The Cartographer", True): "unclear",
        ("Paper Moons", False): "pending",
        ("Harbor Lights", False): "missing",
        ("Lighthouse Year", False): "failed",
    }
    assert "Radarr doesn't have the movie" in states["The Winter Ferry", False]["explanation"]
    series = states["Harbor Lights", False]
    assert series["missing"] == 2 and series["seasons"] == [2, 3]
    assert "2 released episodes missing" in series["explanation"]
    finding = states["Glass Harbor", False]["finding"]
    assert finding["title"] == "Glass Harbor"
    link = states["Glass Harbor", False]["link"]
    assert link == f"{everything['seerr'].url}/movie/50003"
    assert api.get("/api/v1/request/summary").json() == {"waiting": 8}


def test_all_includes_what_arrived_but_not_what_was_declined(api, everything):
    rows = {row["title"]: row for row in asked(api, "all")}
    assert rows["Copper Canyon"]["state"] == rows["Kettle & Crumb"]["state"] == "arrived"
    assert "Seerr hasn't noticed" in rows["Eleven Kinds of Rain"]["explanation"]
    assert "Bad Idea: The Movie" not in rows


def test_missing_items_say_who_asked(api, everything):
    def names(kind, title):
        page = api.get(f"/api/v1/wanted/{kind}", params={"filter": "all", "pageSize": 500}).json()
        return [row["requestedBy"] for row in page["records"] if title in row["title"]]

    assert names("movie", "Glass Harbor") == [["june", "mira"]]
    assert names("movie", "Return to Saltmarsh") == [[]]
    page = api.get("/api/v1/wanted/episode", params={"filter": "all", "pageSize": 500}).json()
    lights = [row for row in page["records"] if row["groupTitle"] == "Harbor Lights"]
    assert lights and all(row["requestedBy"] == ["mira"] for row in lights)
    assert not any(r["requestedBy"] for r in page["records"] if r["groupTitle"] != "Harbor Lights")


def test_seerr_is_only_read_and_no_address_or_key_leaves(api, everything):
    assert {method for method, _ in everything["seerr"].state.requests} == {"GET"}
    for path in ("request?filter=all", "seerr", "wanted/movie?filter=all"):
        text = api.get(f"/api/v1/{path}").text
        assert "example.com" not in text and "apiKey" not in text
    with api.sessions() as session:
        assert not any("@" in row.requested_by for row in session.query(MediaRequest))


@pytest.mark.parametrize("mode", ["offline", "unauthorized", "truncated-queue"])
def test_a_failed_read_keeps_the_requests(api, everything, mode):
    def told():
        rows = asked(api, "all")
        return [(row["id"], row["title"], row["state"], row["requestedBy"]) for row in rows]

    before = told()
    everything["seerr"].state.mode = mode
    read_again(api, seerr_failed=True)
    assert len(before) == 11 and told() == before
    checks = [check for check in api.get("/api/v1/health").json() if check["source"] == "Seerr"]
    assert len(checks) == 1 and "Requests are from" in checks[0]["message"]
    everything["seerr"].state.mode = "none"
    read_again(api, seerr_failed=False)


def test_a_request_that_is_withdrawn_disappears(api, everything):
    requests = everything["seerr"].state.library["requests"]
    requests[:] = [row for row in requests if row["media"]["tmdbId"] != 50003]
    api.post("/api/v1/command", json={"name": "DiscoveryScan"})
    eventually(lambda: "Glass Harbor" not in {row["title"] for row in asked(api)})


def test_a_title_that_cannot_be_found_stops_nothing(api, upstream):
    seerr = upstream("seerr")
    del seerr.state.library["titles"]["movie", 70002]
    connect(api, seerr)
    eventually(lambda: sum(row["title"] is None for row in asked(api, "all")) == 1)
    [row] = [row for row in asked(api, "all") if row["title"] is None]
    assert row["tmdbId"] == 70002 and api.get("/api/v1/seerr").json()["lastError"] is None


def test_nothing_is_claimed_without_a_scan_that_could_tell(api, everything):
    def state():
        [row] = [row for row in asked(api) if row["title"] == "The Winter Ferry"]
        return row["state"]

    assert state() == "untracked"
    with api.sessions.begin() as session:  # as after an update from an older version
        session.query(Application).filter_by(kind="radarr").one().library_size = None
    assert state() == "unknown"
    with api.sessions.begin() as session:  # approved since the last scan
        session.query(Application).filter_by(kind="radarr").one().library_size = 1
        session.query(MediaRequest).filter_by(tmdb_id=70001).one().updated_at = utcnow()
    assert state() == "unknown"


def test_without_the_applications_nothing_is_called_missing(api, upstream):
    connected(api, upstream("seerr"))
    states = {row["title"]: row["state"] for row in asked(api)}
    assert states["Glass Harbor"] == states["Harbor Lights"] == "unknown"
    assert states["Paper Moons"] == "pending"


def test_a_season_that_sonarr_does_not_know_has_not_arrived(api, everything):
    with api.sessions.begin() as session:
        row = session.query(MediaRequest).filter_by(tmdb_id=80001).one()
        row.seasons = [1, 9]
    [row] = [row for row in asked(api) if row["title"] == "Harbor Lights"]
    assert row["state"] == "upcoming" and "season 9" in row["explanation"]
    with api.sessions.begin() as session:
        session.query(MediaRequest).filter_by(tmdb_id=80001).one().seasons = [1]
    assert "Harbor Lights" not in {row["title"] for row in asked(api)}


def test_two_radarrs(api, everything):
    """One copy answers an ordinary request. A 4K one needs its own."""
    with api.sessions.begin() as session:
        second = Application(
            kind="radarr", name="Radarr 4K", base_url="http://127.0.0.1:9", api_key="x"
        )
        second.enabled = False  # so that no scan replaces this
        session.add(second)
        session.flush()
        for key, title in (("tmdb:2001", "The Cartographer"), ("tmdb:50001", "Eleven Kinds")):
            session.add(
                Finding(
                    application_id=second.id, key=key, kind="movie", title=title, sort_title=title,
                    reason="missingFile", explanation="", monitored=True, availability="available",
                    acquisition="none", identity_confirmed=True, evidence=[], external_ids={},
                    first_seen_at=utcnow(), last_seen_at=utcnow(),
                )
            )  # fmt: skip
    rows = {row["title"]: row for row in asked(api)}
    assert rows["The Cartographer"]["state"] == "missing"
    assert rows["The Cartographer"]["finding"]["applicationName"] == "Radarr 4K"
    assert "Eleven Kinds of Rain" not in rows


def test_the_stored_key_goes_nowhere_else(api, everything, upstream):
    other = {"baseUrl": "http://127.0.0.1:9"}
    for method, path in (("PUT", "seerr"), ("POST", "seerr/test")):
        response = api.request(method, f"/api/v1/{path}", json=other)
        assert response.status_code == 400 and "again" in response.json()["detail"]
    same = {"baseUrl": everything["seerr"].url, "externalUrl": "https://seerr.example.com"}
    assert api.post("/api/v1/seerr/test", json=same).json() == {"version": "3.5.2"}
    assert api.put("/api/v1/seerr", json=same).status_code == 200
    assert asked(api)[0]["link"].startswith("https://seerr.example.com/")


def test_connecting_checks_what_is_there(api, everything):
    def problem(url, key):
        body = {"baseUrl": url, "apiKey": key}
        response = api.post("/api/v1/seerr/test", json=body)
        assert response.status_code == 400
        return response.json()["detail"]

    assert "rejected" in problem(everything["seerr"].url, "wrong")
    assert "404" in problem(everything["radarr"].url, "demo")


def test_disconnecting_forgets_the_requests(api, everything):
    assert api.delete("/api/v1/seerr").status_code == 204
    assert api.get("/api/v1/seerr").json() is None
    assert asked(api, "all") == []
    with api.sessions() as session:
        assert session.get(Seerr, 1) is None


def test_another_server_starts_afresh(api, everything, upstream):
    other = upstream("seerr")
    other.state.library["requests"] = other.state.library["requests"][:1]
    connect(api, other)
    eventually(lambda: [row["title"] for row in asked(api, "all")] == ["Copper Canyon"])
