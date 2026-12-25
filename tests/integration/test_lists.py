"""Import lists, and what they may not add."""

import pytest
from test_manage import allow, writes
from test_manage import servers as servers  # noqa: PLC0414  the fixture
from test_requests import api as api  # noqa: PLC0414  the fixture


def read(api, server):
    response = api.get("/api/v1/list")
    assert response.status_code == 200 and "list-secret" not in response.text
    return next(row for row in response.json() if row["applicationId"] == server.id)


def switch(api, server, **body):
    response = api.post(f"/api/v1/list/{server.id}/switch", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_reading(api, servers):
    radarr = read(api, servers["radarr"])
    assert [(row["name"], row["on"], row["onlySuggests"]) for row in radarr["lists"]] == [
        ("Everything Popular", False, False),
        ("Festival Winners", True, False),
        ("Maybe Someday", True, True),
    ]
    assert [row["name"] for row in radarr["blocked"]] == ["The Beige Room (2020)"]
    assert radarr["canChange"] and radarr["syncLevel"] == "disabled"
    [watchlist] = read(api, servers["sonarr"])["lists"]
    assert watchlist["on"] and watchlist["source"] == "Plex Watchlist"
    assert writes(servers["radarr"]) == writes(servers["sonarr"]) == []


@pytest.mark.parametrize(
    ("kind", "name"), [("radarr", "Festival Winners"), ("sonarr", "Family Watchlist")]
)
def test_a_list_goes_off_and_on(api, servers, kind, name):
    server = servers[kind]
    before = [dict(row) for row in server.state.lists]
    for on in (False, True):
        action = switch(api, server, listId=1, name=name, on=on)
        assert (action["status"], action["kind"], action["title"]) == ("sent", "list", name)
        rows = {row["name"]: row["on"] for row in read(api, server)["lists"]}
        assert rows[name] is on
    assert server.state.lists == before
    assert writes(server) == [("PUT", "/api/v3/importlist/bulk")] * 2


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"listId": 1, "name": "Festival Winners", "on": True}, "already on"),
        ({"listId": 1, "name": "Another", "on": False}, "changed or is gone"),
        ({"listId": 9, "name": "Festival Winners", "on": False}, "changed or is gone"),
    ],
)
def test_a_list_that_is_not_as_the_user_saw_it_stays(api, servers, body, message):
    action = switch(api, servers["radarr"], **body)
    assert action["status"] == "refused" and message in action["message"]
    assert writes(servers["radarr"]) == []


def test_unblocking(api, servers):
    server = servers["radarr"]
    path = f"/api/v1/list/{server.id}/unblock"
    wrong = api.post(path, json={"id": 1, "externalId": 5}).json()
    assert wrong["status"] == "refused" and writes(server) == []
    action = api.post(path, json={"id": 1, "externalId": 79001}).json()
    assert action["status"] == "sent" and "The Beige Room (2020)" in action["message"]
    assert read(api, server)["blocked"] == []
    assert api.post("/api/v1/list/999/unblock", json={"id": 1, "externalId": 5}).status_code == 404


def test_without_permission_they_can_only_be_read(api, servers):
    server = servers["radarr"]
    allow(api, server, allowManage=False)
    server.state.requests.clear()
    row = read(api, server)
    assert row["lists"] and not row["canChange"]
    action = switch(api, server, listId=1, name="Festival Winners", on=False)
    assert action["status"] == "refused" and writes(server) == []


def test_one_that_cannot_be_read_does_not_hide_the_other(api, servers):
    servers["radarr"].state.mode = "offline"
    row = read(api, servers["radarr"])
    assert row["error"] and row["lists"] == []
    assert read(api, servers["sonarr"])["lists"]
    action = switch(api, servers["radarr"], listId=1, name="Festival Winners", on=False)
    assert action["status"] == "failed"
