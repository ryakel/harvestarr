"""Adding to a real Radarr and Sonarr, removing without losing a file, and their import lists.

These need a working download client. `test_real_apps.py` ends by taking that away, so this file has
to come before it in the alphabet.
"""

import pytest

from conftest import CASABLANCA, PORTS, docker, wait_until
from harvestarr.integrations.arr import check_identity
from harvestarr.integrations.client import NotFoundError, UpstreamError
from harvestarr.integrations.manage import (
    KINDS,
    ManageClient,
    external_id,
    look_up,
    look_up_one,
    read_blocked,
    read_choices,
    read_lists,
    read_sync_level,
    removal_problem,
)

PRISONER = 74805  # TVDB. The 1967 series, which ended in 1968


@pytest.mark.parametrize(
    ("kind", "wanted", "title"),
    [("radarr", CASABLANCA, "Casablanca"), ("sonarr", PRISONER, "The Prisoner")],
)
def test_add_and_remove(kind, wanted, title, request):
    app = request.getfixturevalue(f"real_{kind}")
    path = KINDS[kind].path
    with ManageClient(app.url, app.api_key) as client:
        check_identity(client, kind)
        assert wanted in [external_id(kind, found) for found in look_up(client, kind, title)]
        found = look_up_one(client, kind, wanted)
        assert found.id == 0 and found.title.startswith(title)
        profiles, [folder] = read_choices(client)
        choice = {"profile_id": profiles[-1].id, "folder": folder, "search": False}
        client.add(kind, found, monitor="all", **choice)
        found = look_up_one(client, kind, wanted)
        assert found.id > 0
        with pytest.raises(UpstreamError, match="HTTP 400"):
            client.add(kind, found, monitor="all", **choice)
        app.settle()
        row = app.get(f"{path}/{found.id}")
        assert row["monitored"] and row["qualityProfileId"] == profiles[-1].id
        if kind == "sonarr":
            wait_until(lambda: app.get("episode", seriesId=found.id), "the episodes")

        file = f"{row['path']}/keep.mkv"
        app.make_file(file)
        key = f"tmdb:{wanted}" if kind == "radarr" else f"tvdb-series:{wanted}"
        assert "changed" in removal_problem(client, kind, found.id, "tmdb:1")
        assert removal_problem(client, kind, found.id, key) is None
        client.remove(kind, found.id, block=True)
        docker("exec", app.name, "test", "-s", file)  # fails if it is gone
        docker("exec", app.name, "rm", "-r", row["path"])  # or a later test would find it
        assert look_up_one(client, kind, wanted).id == 0
        with pytest.raises(NotFoundError if kind == "radarr" else UpstreamError):
            removal_problem(client, kind, found.id, key)

        [blocked] = read_blocked(client, kind)
        assert blocked.external_id == wanted and blocked.name.startswith(title)
        client.unblock(kind, blocked.id)
        assert read_blocked(client, kind) == []


@pytest.mark.parametrize("kind", ["radarr", "sonarr"])
def test_what_is_downloading_is_noticed(kind, request):
    app = request.getfixturevalue(f"real_{kind}")
    field = "movieId" if kind == "radarr" else "seriesId"
    upstream_id = next(row[field] for row in app.get("queue")["records"] if row.get(field))
    row = app.get(f"{KINDS[kind].path}/{upstream_id}")
    key = f"tmdb:{row['tmdbId']}" if kind == "radarr" else f"tvdb-series:{row['tvdbId']}"
    with ManageClient(app.url, app.api_key) as client:
        assert "download first" in removal_problem(client, kind, upstream_id, key)


@pytest.mark.parametrize("kind", ["radarr", "sonarr"])
def test_a_list_goes_off_and_on(kind, request):
    app = request.getfixturevalue(f"real_{kind}")
    name = "RadarrImport" if kind == "radarr" else "SonarrImport"
    schema = next(row for row in app.get("importlist/schema") if row["implementation"] == name)
    port = PORTS[kind]
    values = {"baseUrl": f"http://127.0.0.1:{port}/{kind}", "apiKey": app.api_key}  # itself
    for field in schema["fields"]:
        if field["name"] in values:
            field["value"] = values[field["name"]]
    options = (
        {"enabled": True, "enableAuto": False, "minimumAvailability": "released"}
        if kind == "radarr"
        else {"enableAutomaticAdd": True, "shouldMonitor": "none", "seriesType": "standard"}
    )
    folder = app.get("rootfolder")[0]["path"]
    body = schema | options | {"name": "Mine", "qualityProfileId": 1, "rootFolderPath": folder}
    created = app.call("POST", "importlist", json=body)
    with ManageClient(app.url, app.api_key) as client:
        assert read_sync_level(client) == "disabled"
        for on in (False, True):
            client.switch_list(kind, created["id"], on)
            [found] = read_lists(client)
            assert found.on is on and found.only_suggests is (kind == "radarr")
    assert app.get(f"importlist/{created['id']}") == app.get("importlist")[0] == created
    app.call("DELETE", f"importlist/{created['id']}")
