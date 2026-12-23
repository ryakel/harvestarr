"""Finding a release in a real Prowlarr and handing it to a real Sonarr or Radarr.

Sorted before test_real_apps.py on purpose: that one ends by breaking the download client.
"""

import json

import httpx2
import pytest

from conftest import CASABLANCA, FIREFLY, LOOSE_MOVIE, docker
from harvestarr.core.time import utcnow
from harvestarr.integrations.arr import check_identity
from harvestarr.integrations.client import ArrClient, UpstreamError
from harvestarr.integrations.prowlarr import search_prowlarr, unavailable_indexers
from harvestarr.integrations.releases import Wanted, identify
from harvestarr.integrations.search import SearchClient, search_running

EPISODE = Wanted("episode", "Firefly", season=1, episode=6, tvdb_id=FIREFLY)


class ByName(httpx2.HTTPTransport):
    """Reach a container by its network name, so that its links work for other containers."""

    def __init__(self, address: str):
        super().__init__()
        self._address = httpx2.URL(address)

    def handle_request(self, request):
        request.url = request.url.copy_with(host=self._address.host, port=self._address.port)
        return super().handle_request(request)


@pytest.fixture
def prowlarr(real_prowlarr):
    transport = ByName(real_prowlarr.root)
    with ArrClient(real_prowlarr.url, real_prowlarr.api_key, transport=transport) as client:
        yield client


def find(prowlarr, wanted):
    return {release.title: release for release in search_prowlarr(prowlarr, wanted)}


def fetched(real_prowlarr):
    script = "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8080/fetched').read().decode())"
    return json.loads(docker("exec", real_prowlarr.indexer, "python", "-c", script))


def test_prowlarr_is_recognised(prowlarr, real_sonarr):
    assert check_identity(prowlarr, "prowlarr", api="v1")
    assert unavailable_indexers(prowlarr, utcnow()) == []
    with (
        ArrClient(real_sonarr.url, real_sonarr.api_key, attempts=1) as client,
        pytest.raises(UpstreamError),
    ):
        check_identity(client, "prowlarr", api="v1")


def test_an_episode_is_found_and_handed_over(prowlarr, real_prowlarr, real_sonarr):
    app = real_sonarr
    series = app.get("series")[0]["id"]
    rows = app.get("episode", seriesId=series)
    ids = {e["episodeNumber"]: e["id"] for e in rows if e["seasonNumber"] == 1}
    monitoring = {e["id"]: e["monitored"] for e in rows}
    releases = find(prowlarr, EPISODE)
    single = releases["Firefly.S01E06.1080p.BluRay.x264-TEST"]
    unmonitored = releases["Firefly.S01E02.1080p.BluRay.x264-TEST"]

    with SearchClient(app.url, app.api_key) as client:
        assert identify(client, "sonarr", single.title, ids[6]) == ("exact", "Bluray-1080p")
        pack = "Firefly.S01.1080p.BluRay.x264-TEST"
        assert identify(client, "sonarr", pack, ids[6])[0] == "more"
        other = "Some.Other.Show.S01E06.1080p.WEB.x264-TEST"
        assert identify(client, "sonarr", other, ids[6])[0] == "different"
        assert not search_running(client, "sonarr", ids[6])

        assert client.push_release(single) == (True, "Accepted for download")
        assert client.push_release(unmonitored) == (False, "Declined: Episode is not monitored")

    assert fetched(real_prowlarr).count(single.title) == 1
    assert unmonitored.title not in fetched(real_prowlarr)
    grabbed = [r["episodeId"] for r in app.get("history", pageSize=50, eventType=1)["records"]]
    assert grabbed == [ids[6]]
    after = {e["id"]: e["monitored"] for e in app.get("episode", seriesId=series)}
    assert after == monitoring


def test_a_movie_is_found_and_handed_over(prowlarr, real_prowlarr, real_radarr):
    app = real_radarr
    movie = app.add_movie(CASABLANCA)
    loose = next(m for m in app.get("movie") if m["tmdbId"] == LOOSE_MOVIE)
    try:
        releases = find(prowlarr, Wanted("movie", "Casablanca", year=1942, tmdb_id=CASABLANCA))
        release = releases["Casablanca.1942.1080p.BluRay.x264-TEST"]
        other = releases["Night.of.the.Living.Dead.1990.1080p.BluRay.x264-TEST"]
        with SearchClient(app.url, app.api_key) as client:
            assert identify(client, "radarr", release.title, movie["id"])[0] == "exact"
            assert identify(client, "radarr", other.title, movie["id"])[0] == "different"
            assert client.push_release(release) == (True, "Accepted for download")
            taken, message = client.push_release(other)
            assert not taken and "Movie is not monitored" in message
        assert release.title in fetched(real_prowlarr)
        assert app.get(f"movie/{loose['id']}")["monitored"] is False
    finally:
        app.call("DELETE", f"movie/{movie['id']}")
