"""What the client for adding and removing lets out."""

import json

import httpx2
import pytest

from harvestarr.integrations.client import UpstreamError
from harvestarr.integrations.manage import Found, ManageClient

MOVIE = Found(title="A", tmdb_id=5)
SERIES = Found(title="B", tvdb_id=6)


@pytest.fixture
def sent():
    return []


@pytest.fixture
def client(sent):
    def answer(request):
        sent.append(request)
        return httpx2.Response(201, json={})

    with ManageClient("http://x/base", "k", transport=httpx2.MockTransport(answer)) as client:
        yield client


@pytest.mark.parametrize(("kind", "found"), [("radarr", MOVIE), ("sonarr", SERIES)])
def test_what_it_sends(client, sent, kind, found):
    client.add(kind, found, profile_id=1, folder="/m", monitor="none", search=False)
    client.remove(kind, 7, block=True)
    client.remove(kind, 7, block=False)
    add, blocked, removed = sent
    assert json.loads(add.content)["monitored"] is False
    assert add.url.path == f"/base/api/v3/{'movie' if kind == 'radarr' else 'series'}"
    for request in (blocked, removed):
        assert request.url.params["deleteFiles"] == "false"
    assert "true" in str(blocked.url) and "true" not in str(removed.url)


FULL = {
    "title": "A",
    "tmdbId": 5,
    "qualityProfileId": 1,
    "rootFolderPath": "/m",
    "monitored": True,
    "minimumAvailability": "released",
    "addOptions": {"monitor": "movieOnly", "searchForMovie": False},
}


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("DELETE", "movie/7", None),  # Radarr's default is not ours to rely on
        ("DELETE", "movie/7?deleteFiles=true&addImportExclusion=false", None),
        ("DELETE", "movie/7?deleteFiles=false&deleteFiles=true&addImportExclusion=false", None),
        ("DELETE", "movie/7?deleteFiles=false&addImportListExclusion=true", None),
        ("DELETE", "movie/editor?deleteFiles=false&addImportExclusion=false", None),
        ("DELETE", "movie/7?deleteFiles=false&addImportExclusion=false", {"movieIds": [1, 2]}),
        ("DELETE", "moviefile/7?deleteFiles=false&addImportExclusion=false", None),
        ("DELETE", "rootfolder/1", None),
        ("PUT", "movie/7", FULL),
        ("POST", "movie", [FULL]),
        ("POST", "movie/import", FULL),
        ("POST", "movie", FULL | {"path": "/elsewhere"}),
        ("POST", "movie", FULL | {"tmdbId": "5"}),
        ("POST", "movie", FULL | {"addOptions": {"monitor": "movieAndCollection"}}),
        ("POST", "series", FULL),
        ("PUT", "importlist/bulk", {"ids": [1, 2], "enabled": False}),
        ("PUT", "importlist/bulk", {"ids": [1], "enabled": False, "rootFolderPath": "/x"}),
        ("PUT", "importlist/bulk", {"ids": [1], "enableAuto": True}),
        ("PUT", "importlist/1", {"ids": [1], "enabled": False}),
        ("DELETE", "importlist/1", None),
        ("DELETE", "importlist/bulk", {"ids": [1]}),
        ("DELETE", "exclusions/bulk", {"ids": [1]}),
        ("PUT", "config/importlist", {"listSyncLevel": "removeAndDelete"}),
        ("POST", "command", {"name": "MoviesSearch", "movieIds": [1]}),
    ],
)
def test_everything_else_is_refused(client, sent, method, path, body):
    with pytest.raises(UpstreamError, match="not a permitted action"):
        client._http.request(method, f"api/v3/{path}", json=body) if body else (
            client._http.request(method, f"api/v3/{path}")
        )
    assert sent == []
