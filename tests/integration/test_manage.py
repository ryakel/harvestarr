"""Adding movies and series, and removing them."""

import pytest
from test_library import library, titled
from test_requests import add_apps, eventually
from test_requests import api as api  # noqa: PLC0414  the fixture

ADD = {"profileId": 4, "folder": "/media"}


@pytest.fixture
def servers(api, upstream):
    servers = add_apps(api, upstream)
    for app in api.get("/api/v1/application").json():
        servers[app["kind"]].id = app["id"]
        servers[app["kind"]].body = {
            "kind": app["kind"],
            "name": app["name"],
            "baseUrl": app["baseUrl"],
            "allowManage": True,
        }
        allow(api, servers[app["kind"]])
    eventually(lambda: not any(task["running"] for task in api.get("/api/v1/system/task").json()))
    for server in (servers["radarr"], servers["sonarr"]):
        server.state.requests.clear()
    return servers


def allow(api, server, **changes):
    response = api.put(f"/api/v1/application/{server.id}", json=server.body | changes)
    assert response.status_code == 200, response.text


def writes(server):
    return [(method, path) for method, path in server.state.requests if method != "GET"]


def add(api, server, external_id, **changes):
    body = {"applicationId": server.id, "externalId": external_id} | ADD | changes
    response = api.post("/api/v1/library", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def remove(api, item, **body):
    response = api.post(f"/api/v1/library/{item['id']}/remove", json=body)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize(
    ("kind", "media", "external_id", "title"),
    [
        ("radarr", "movie", 80001, "The Lantern Keeper"),
        ("sonarr", "series", 480001, "Marlowe & Finch"),
    ],
)
def test_find_and_add(api, servers, kind, media, external_id, title):
    server = servers[kind]
    params = {"applicationId": server.id, "term": title[:7]}
    found = api.get("/api/v1/library/lookup", params=params).json()
    assert [row["externalId"] for row in found][0] == external_id and len(found) == 2
    assert not any(row["inLibrary"] for row in found)
    choices = api.get("/api/v1/library/choices", params={"applicationId": server.id}).json()
    assert choices["folders"] == ["/media"] and choices["folder"] == "/media"
    assert choices["profileId"] is None and choices["monitor"] == "all"

    action = add(api, server, external_id, monitor="none")
    assert (action["status"], action["kind"]) == ("sent", "add")
    assert title in action["title"] and "searching" not in action["message"]
    assert writes(server) == [("POST", f"/api/v3/{media}")]
    [body] = server.state.added
    assert body["monitored"] is False and body["qualityProfileId"] == 4
    eventually(lambda: any(row["title"] == title for row in library(api, media)))
    choices = api.get("/api/v1/library/choices", params={"applicationId": server.id}).json()
    assert (choices["profileId"], choices["monitor"]) == (4, "none")
    found = api.get("/api/v1/library/lookup", params=params).json()
    assert found[0]["inLibrary"]

    again = add(api, server, external_id)
    assert again["status"] == "refused" and "already in" in again["message"]
    assert len(writes(server)) == 1


def test_adding_the_rest_of_a_collection(api, servers):
    rows = api.get("/api/v1/wanted/collection").json()
    movie = next(m for row in rows for m in row["missing"] if m["reason"] == "notInLibrary")
    assert add(api, servers["radarr"], movie["externalIds"]["tmdb"])["status"] == "sent"

    def tracked():
        rows = api.get("/api/v1/wanted/collection").json()
        found = [m for row in rows for m in row["missing"] if m["title"] == movie["title"]]
        return found and found[0]["reason"] == "missingFile"

    eventually(tracked)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"profileId": 99}, "quality profile"),
        ({"folder": "/etc"}, "folder"),
        ({"folder": "/gone"}, "folder"),
        ({"search": True}, "Searches are turned off"),
        ({"externalId": 123}, "can't find it"),
    ],
)
def test_a_choice_that_makes_no_sense_changes_nothing(api, servers, changes, message):
    action = add(api, servers["radarr"], 80001, **changes)
    assert action["status"] in ("refused", "failed") and message in action["message"]
    assert writes(servers["radarr"]) == []


def test_a_search_can_come_with_it(api, servers):
    allow(api, servers["radarr"], allowSearch=True)
    assert "searching" in add(api, servers["radarr"], 80001, search=True)["message"]
    assert servers["radarr"].state.added[0]["addOptions"]["searchForMovie"] is True


@pytest.mark.parametrize(
    ("kind", "media", "title"),
    [("radarr", "movie", "Eleven Kinds of Rain"), ("sonarr", "series", "Old Quarry Road")],
)
@pytest.mark.parametrize("block", [True, False])
def test_removing(api, servers, kind, media, title, block):
    server = servers[kind]
    item = titled(library(api, media), title)
    action = remove(api, item, block=block)
    assert (action["status"], action["kind"]) == ("sent", "remove"), action
    assert "kept its files" in action["message"]
    assert all(row["title"] != title for row in library(api, media))  # at once
    assert [method for method, _ in writes(server)] == ["DELETE"]
    assert [row["title"] for row in server.state.excluded if "title" in row] == (
        [title] if block else []
    )
    if kind == "sonarr":  # and what it lacked is no longer missing
        page = {"filter": "all", "pageSize": 500}
        rows = lambda: api.get("/api/v1/wanted/episode", params=page).json()["records"]  # noqa: E731
        eventually(lambda: all(row["groupTitle"] != title for row in rows()))
    response = api.post(f"/api/v1/library/{item['id']}/remove", json={})
    assert response.status_code == 404
    assert api.get("/api/v1/history").json()[0]["kind"] == "remove"


@pytest.mark.parametrize(
    ("kind", "media", "title"),
    [("radarr", "movie", "The Long Way to Marrow"), ("sonarr", "series", "Harbor Lights")],
)
def test_what_is_being_downloaded_stays(api, servers, kind, media, title):
    action = remove(api, titled(library(api, media), title))
    assert action["status"] == "refused" and "download first" in action["message"]
    assert writes(servers[kind]) == []


@pytest.mark.parametrize("mode", ["offline", "unauthorized", "client-lost", "truncated-queue"])
def test_nothing_is_changed_without_a_clear_view(api, servers, mode):
    server = servers["radarr"]
    item = titled(library(api, "movie"), "Eleven Kinds of Rain")
    server.state.mode = mode
    assert remove(api, item)["status"] in ("refused", "failed")
    if mode in ("offline", "unauthorized"):
        assert add(api, server, 80001)["status"] == "failed"
    assert writes(server) == []


def test_another_movie_with_the_same_id_stays(api, servers):
    server = servers["radarr"]
    item = titled(library(api, "movie"), "Eleven Kinds of Rain")
    movies = server.state.library["movies"]
    next(row for row in movies if row["title"] == item["title"])["tmdbId"] = 99999
    action = remove(api, item)
    assert action["status"] == "refused" and "changed since" in action["message"]
    assert writes(server) == []


def test_it_is_off_until_allowed(api, servers):
    server = servers["radarr"]
    item = library(api, "movie")[0]
    allow(api, server, allowManage=False, allowSearch=True, allowImport=True)
    server.state.requests.clear()
    assert "turned off" in remove(api, item)["message"]
    assert "turned off" in add(api, server, 80001)["message"]
    for path in ("lookup?term=lantern&", "choices?"):
        response = api.get(f"/api/v1/library/{path}applicationId={server.id}")
        assert response.status_code == 403
    assert writes(server) == []
