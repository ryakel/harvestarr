"""Reading requests from a real Seerr, Overseerr or Jellyseerr."""

import pytest

from conftest import BACK_TO_THE_FUTURE, CASABLANCA, FIREFLY
from harvestarr.integrations.client import UpstreamError
from harvestarr.integrations.seerr import SeerrClient, check_seerr, read_requests, read_title

FIREFLY_TMDB = 1437


@pytest.fixture
def seerr(real_seerr):
    with SeerrClient(real_seerr.url, real_seerr.api_key) as client:
        yield client


def test_a_wrong_key_is_noticed(seerr, real_seerr):
    assert check_seerr(seerr)
    with (
        SeerrClient(real_seerr.url, "wrong") as client,
        pytest.raises(UpstreamError, match="rejected"),
    ):
        check_seerr(client)


def test_requests(seerr, monkeypatch):
    monkeypatch.setattr("harvestarr.integrations.seerr.PAGE", 2)  # so that paging is tested too
    requests = sorted(read_requests(seerr), key=lambda request: request.id)
    assert [
        (r.kind, r.tmdb_id, r.tvdb_id, r.status, r.settled, r.is_4k, r.seasons, r.requested_by)
        for r in requests
    ] == [
        ("movie", BACK_TO_THE_FUTURE[0], None, "approved", False, False, [], "admin"),
        ("movie", BACK_TO_THE_FUTURE[0], None, "pending", False, False, [], "robin"),
        ("movie", CASABLANCA, None, "approved", False, True, [], "admin"),
        ("tv", FIREFLY_TMDB, FIREFLY, "approved", False, False, [1], "robin"),
        ("movie", 653, None, "declined", True, False, [], "robin"),
    ]
    assert f"{requests[0].requested_at:%Y-%m-%d %H:%M %Z}" == "2026-03-01 10:00 UTC"


def test_titles(seerr):
    movie = read_title(seerr, "movie", BACK_TO_THE_FUTURE[0])
    assert (movie.title, movie.year) == ("Back to the Future", 1985)
    series = read_title(seerr, "tv", FIREFLY_TMDB)
    assert (series.title, series.year, series.tvdb_id) == ("Firefly", 2002, FIREFLY)
    with pytest.raises(UpstreamError):
        read_title(seerr, "movie", 999_999_999)
