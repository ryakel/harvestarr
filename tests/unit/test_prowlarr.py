import httpx2
import pytest

from harvestarr.core.time import utcnow
from harvestarr.integrations.client import ArrClient, UpstreamError
from harvestarr.integrations.prowlarr import search_prowlarr, unavailable_indexers
from harvestarr.integrations.releases import Wanted

EPISODE = Wanted("episode", "Max & Ruby's World", season=2, episode=5, tvdb_id=9)


def release(**changes):
    return {
        "guid": "g",
        "title": "T",
        "protocol": "usenet",
        "indexer": "I",
        "publishDate": "2026-01-01T00:00:00Z",
        "downloadUrl": "http://prowlarr.test:9696/1/download?apikey=SECRET",
    } | changes


def search(rows, wanted=EPISODE):
    asked = []

    def handler(request):
        asked.append(request.url.params)
        return httpx2.Response(200, json=rows)

    transport = httpx2.MockTransport(handler)
    with ArrClient("http://prowlarr.test:9696", "k", transport=transport) as client:
        return search_prowlarr(client, wanted), asked


def test_asks_by_id_and_by_name_and_merges_the_answers():
    found, asked = search([release()])
    assert [(q["type"], q["query"]) for q in asked] == [
        ("tvsearch", "{TvdbId:9} {Season:2} {Episode:5}"),
        ("search", "Max Rubys World S02E05"),
    ]
    assert len(found) == 1
    _, asked = search([], Wanted("movie", "Glass Harbor", year=2024, tmdb_id=7))
    assert [q["query"] for q in asked] == ["{TmdbId:7}", "Glass Harbor 2024"]


@pytest.mark.parametrize(
    "links, expected",
    [
        ({"downloadUrl": "http://prowlarr.test:9696/1/download"}, "downloadUrl"),
        ({"downloadUrl": None, "magnetUrl": "magnet:?xt=urn:btih:abc"}, "magnetUrl"),
        ({"downloadUrl": None, "magnetUrl": "http://prowlarr.test:9696/2/download"}, "magnetUrl"),
        # An indexer must not get Sonarr to fetch an address of its choosing.
        ({"downloadUrl": "http://192.168.1.1/admin"}, None),
        ({"downloadUrl": "http://prowlarr.test:9696@evil.test/x"}, None),
        ({"downloadUrl": "file:///etc/passwd"}, None),
        ({"downloadUrl": "http://prowlarr.test:bad/x"}, None),
        ({"downloadUrl": "magnet:?xt=urn:btih:abc"}, None),
        ({"downloadUrl": None}, None),
    ],
)
def test_only_links_we_can_vouch_for_are_kept(links, expected):
    found, _ = search([release(**links)])
    assert [list(r.link) for r in found] == ([[expected]] if expected else [])


def test_links_stay_out_of_text():
    [found], _ = search([release()])
    assert "SECRET" not in repr(found)


def test_malformed_results_are_an_error_not_an_empty_list():
    with pytest.raises(UpstreamError, match="release data"):
        search([release(publishDate=None)])


def test_paused_indexers_are_named():
    def handler(request):
        if request.url.path.endswith("indexerstatus"):
            rows = [
                {"indexerId": 1, "disabledTill": "2999-01-01T00:00:00Z"},
                {"indexerId": 2, "disabledTill": "2001-01-01T00:00:00Z"},
                {"indexerId": 3},
            ]
        else:
            rows = [{"id": i, "name": f"I{i}", "enable": True} for i in (1, 2, 3)]
        return httpx2.Response(200, json=rows)

    with ArrClient("http://p.test", "k", transport=httpx2.MockTransport(handler)) as client:
        assert unavailable_indexers(client, utcnow()) == ["I1"]
