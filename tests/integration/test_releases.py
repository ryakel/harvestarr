"""Interactive search and handing a release over."""

import time

import httpx2
import pytest
from fastapi.testclient import TestClient
from test_api import LOGIN, add, make

from harvestarr.integrations.client import UpstreamError
from harvestarr.integrations.search import SearchClient
from harvestarr.releases import Offers


def wait_for_findings(client, kind):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if client.get(f"/api/v1/wanted/{kind}").json()["records"]:
            return
        time.sleep(0.05)
    raise AssertionError(f"no {kind} was found")


@pytest.fixture
def app(tmp_path, upstream):
    """Harvestarr with everything connected and allowed."""
    with TestClient(make(tmp_path)) as client:
        client.post("/api/v1/auth/setup", json=LOGIN)
        client.servers = {kind: upstream(kind) for kind in ("radarr", "sonarr", "prowlarr")}
        for kind in ("radarr", "sonarr"):
            row = add(client, client.servers[kind], kind)
            body = {
                "kind": kind,
                "name": kind.capitalize(),
                "baseUrl": client.servers[kind].url,
                "allowSearch": True,
            }
            assert client.put(f"/api/v1/application/{row['id']}", json=body).status_code == 200
        source = {
            "name": "Prowlarr",
            "baseUrl": client.servers["prowlarr"].url,
            "apiKey": "demo",
        }
        client.source_id = client.post("/api/v1/source", json=source).json()["id"]
        # Not a number of scans: saving an application starts another scan of the same one.
        for kind in ("movie", "episode"):
            wait_for_findings(client, kind)
        yield client


def find(client, title, **params):
    for kind in ("movie", "episode"):
        path = f"/api/v1/wanted/{kind}"
        rows = client.get(path, params={"filter": "all", "query": title, **params}).json()
        for row in rows["records"]:
            if row["title"] == title:
                return row["id"]
    raise AssertionError(title)


def releases(client, title):
    response = client.get("/api/v1/release", params={"findingId": find(client, title)})
    assert response.status_code == 200, response.text
    return response


def test_a_picked_release_is_handed_over(app):
    response = releases(app, "Low Tide")
    assert "apikey" not in response.text and "download?" not in response.text
    body = response.json()
    assert [(r["title"], r["id"] is not None) for r in body["releases"]] == [
        ("Harbor.Lights.S02E05.1080p.WEB-DL.x264-DEMO", True),
        ("Harbor.Lights.S02E05.720p.WEB-DL.x264-DEMO", True),
        ("Harbor.Lights.S02.1080p.WEB-DL.x264-DEMO", False),  # the whole season
    ]
    assert body["unrelated"] == 1
    assert body["problems"] == []

    picked = body["releases"][1]
    action = app.post("/api/v1/release", json={"releaseId": picked["id"]}).json()
    assert (action["status"], action["kind"]) == ("sent", "grab")
    assert action["releaseTitle"] == picked["title"]
    [pushed] = app.servers["sonarr"].state.pushed
    assert pushed["title"] == picked["title"]
    assert pushed["downloadUrl"].startswith(app.servers["prowlarr"].url)

    other = body["releases"][0]["id"]
    assert app.post("/api/v1/release", json={"releaseId": other}).json()["status"] == "refused"
    assert len(app.servers["sonarr"].state.pushed) == 1
    assert "apikey" not in app.get("/api/v1/history").text


def test_movies_too(app):
    first = releases(app, "Glass Harbor").json()["releases"][0]
    assert first["title"] == "Glass.Harbor.2024.1080p.WEB-DL.x264-DEMO"
    assert app.post("/api/v1/release", json={"releaseId": first["id"]}).json()["status"] == "sent"


def test_an_unmonitored_item_is_declined_and_stays_unmonitored(app):
    offer = releases(app, "A Field Guide to Ghosts").json()["releases"][0]["id"]
    action = app.post("/api/v1/release", json={"releaseId": offer}).json()
    assert action["status"] == "refused"
    assert "not monitored" in action["message"]


def test_a_grab_waits_for_a_running_search(app):
    offer = releases(app, "Glass Harbor").json()["releases"][0]["id"]
    radarr = app.servers["radarr"].state
    movie = next(m["id"] for m in radarr.library["movies"] if m["title"] == "Glass Harbor")
    command = {"name": "MoviesSearch", "status": "started", "body": {"movieIds": [movie]}}
    radarr.commands.append(command)
    action = app.post("/api/v1/release", json={"releaseId": offer}).json()
    assert action["status"] == "refused" and "still searching" in action["message"]
    command["status"] = "completed"
    assert app.post("/api/v1/release", json={"releaseId": offer}).json()["status"] == "sent"


def test_a_release_that_now_means_something_else_is_refused(app):
    offer = releases(app, "Glass Harbor").json()["releases"][0]["id"]
    radarr = app.servers["radarr"].state
    other = {"id": 999, "tmdbId": 1, "title": "Glass Harbor", "year": 2024}
    radarr.library["movies"].insert(0, other)
    action = app.post("/api/v1/release", json={"releaseId": offer}).json()
    assert action["status"] == "refused" and "something else" in action["message"]
    assert radarr.pushed == []


def test_source_trouble_is_reported(app):
    prowlarr = app.servers["prowlarr"].state
    prowlarr.mode = "indexer-paused"
    [problem] = releases(app, "Glass Harbor").json()["problems"]
    assert problem == "Prowlarr has paused Demo Torrents after failures"
    prowlarr.mode = "offline"
    body = releases(app, "Glass Harbor").json()
    assert body["releases"] == [] and "HTTP 503" in body["problems"][0]


def test_refused_before_asking_any_indexer(app):
    asked = app.servers["prowlarr"].state.requests
    asked.clear()
    queued = {"findingId": find(app, "Saltmarsh Rising")}
    assert app.get("/api/v1/release", params=queued).status_code == 409
    glass = {"findingId": find(app, "Glass Harbor")}
    source = {"name": "Prowlarr", "baseUrl": app.servers["prowlarr"].url, "enabled": False}
    app.put(f"/api/v1/source/{app.source_id}", json=source)
    assert "Add a source" in app.get("/api/v1/release", params=glass).json()["detail"]
    assert asked == []


def test_offers_expire_and_cannot_be_invented(app):
    assert app.post("/api/v1/release", json={"releaseId": "made-up"}).status_code == 410
    now = 0.0
    offers = Offers(clock=lambda: now)
    offer = offers.add(1, "release")
    assert offers.get(offer) == (1, "release")
    now = 1800
    assert offers.get(offer) is None


def test_source_keys_are_protected(app, upstream):
    assert "demo" not in app.get("/api/v1/source").text
    elsewhere = {"name": "Prowlarr", "baseUrl": upstream("prowlarr").url}
    assert app.put(f"/api/v1/source/{app.source_id}", json=elsewhere).status_code == 400
    wrong_kind = {"name": "x", "baseUrl": app.servers["sonarr"].url, "apiKey": "demo"}
    assert app.post("/api/v1/source/test", json=wrong_kind).status_code == 400
    right = wrong_kind | {"baseUrl": app.servers["prowlarr"].url}
    assert app.post("/api/v1/source/test", json=right).json() == {"version": "3.2.1.5871"}


PUSH = {
    "title": "T",
    "protocol": "usenet",
    "publishDate": "2026-01-01T00:00:00Z",
    "size": 1,
    "indexer": "I",
}


@pytest.mark.parametrize(
    "path, body",
    [
        ("release/push", PUSH),
        ("release/push", PUSH | {"downloadUrl": "u", "downloadClientId": 1}),
        ("release/push", PUSH | {"downloadUrl": "u", "magnetUrl": "m"}),
        ("release", PUSH | {"downloadUrl": "u"}),
    ],
)
def test_only_a_plain_release_can_be_pushed(path, body):
    def fail(request):
        raise AssertionError("must not leave the process")

    client = SearchClient("http://arr.test", "k", transport=httpx2.MockTransport(fail))
    with client, pytest.raises(UpstreamError, match="not a permitted action"):
        client._http.post(f"api/v3/{path}", json=body)
