"""Adding to a real Radarr and Sonarr, and removing from them without losing a file."""

import pytest

from conftest import CASABLANCA, docker, wait_until
from harvestarr.integrations.arr import check_identity
from harvestarr.integrations.client import NotFoundError, UpstreamError
from harvestarr.integrations.manage import (
    KINDS,
    ManageClient,
    external_id,
    look_up,
    look_up_one,
    read_choices,
    removal_problem,
)

PRISONER = 74805  # TVDB. The 1967 series, which ended in 1968


@pytest.mark.parametrize(
    ("kind", "wanted", "title", "exclusions"),
    [
        ("radarr", CASABLANCA, "Casablanca", "exclusions"),
        ("sonarr", PRISONER, "The Prisoner", "importlistexclusion"),
    ],
)
def test_add_and_remove(kind, wanted, title, exclusions, request):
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
        assert look_up_one(client, kind, wanted).id == 0
        with pytest.raises(NotFoundError if kind == "radarr" else UpstreamError):
            removal_problem(client, kind, found.id, key)

    [blocked] = app.get(exclusions)
    assert blocked[KINDS[kind].id_name] == wanted
    app.call("DELETE", f"{exclusions}/{blocked['id']}")


@pytest.mark.parametrize("kind", ["radarr", "sonarr"])
def test_what_is_downloading_is_noticed(kind, request):
    app = request.getfixturevalue(f"real_{kind}")
    field = "movieId" if kind == "radarr" else "seriesId"
    upstream_id = next(row[field] for row in app.get("queue")["records"] if row.get(field))
    row = app.get(f"{KINDS[kind].path}/{upstream_id}")
    key = f"tmdb:{row['tmdbId']}" if kind == "radarr" else f"tvdb-series:{row['tvdbId']}"
    with ManageClient(app.url, app.api_key) as client:
        assert "download first" in removal_problem(client, kind, upstream_id, key)
