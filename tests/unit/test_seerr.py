import httpx2
import pytest

from harvestarr.integrations.client import UpstreamError
from harvestarr.integrations.seerr import SeerrClient, read_requests


def row(number, **values):
    return {
        "id": number,
        "status": 2,
        "type": "movie",
        "createdAt": "2026-03-01T10:00:00.000Z",
        "updatedAt": "2026-03-01T10:00:00.000Z",
        "media": {"tmdbId": number, "status": 3},
        "requestedBy": {"id": 7},
    } | values


def read(rows, total=None):
    def answer(request):
        take, skip = (int(request.url.params[name]) for name in ("take", "skip"))
        info = {"results": len(rows) if total is None else total}
        return httpx2.Response(200, json={"pageInfo": info, "results": rows[skip : skip + take]})

    with SeerrClient("http://seerr", "k", transport=httpx2.MockTransport(answer)) as client:
        return read_requests(client)


def test_every_page_is_read():
    assert [draft.id for draft in read([row(n) for n in range(1, 251)])] == list(range(1, 251))
    assert read([]) == []


def test_an_incomplete_list_is_refused():
    with pytest.raises(UpstreamError, match="read 3 of 4"):
        read([row(1), row(2), row(3)], total=4)


def test_a_list_that_changes_during_the_read_is_refused():
    rows = [row(n) for n in range(1, 151)]

    def answer(request):
        skip = int(request.url.params["skip"])
        body = {"pageInfo": {"results": len(rows)}, "results": rows[skip : skip + 100]}
        rows.pop(0)  # someone withdraws a request after the first page
        return httpx2.Response(200, json=body)

    with (
        SeerrClient("http://seerr", "k", transport=httpx2.MockTransport(answer)) as client,
        pytest.raises(UpstreamError, match="changed while"),
    ):
        read_requests(client)


@pytest.mark.parametrize("missing", ["status", "media", "requestedBy", "updatedAt"])
def test_what_matters_is_not_guessed(missing):
    broken = row(1)
    del broken[missing]
    with pytest.raises(UpstreamError, match="Unexpected request data"):
        read([broken])


def test_an_unknown_status_is_refused():
    with pytest.raises(UpstreamError, match="unknown status"):
        read([row(1, status=9)])


@pytest.mark.parametrize(
    ("person", "shown"),
    [
        ({"username": "mira", "plexUsername": "p"}, "mira"),
        ({"jellyfinUsername": "jay", "displayName": "x@example.com"}, "jay"),
        ({"displayName": "june@example.com"}, "june"),
        ({}, "User 7"),
    ],
)
def test_an_email_address_is_not_passed_on(person, shown):
    assert (
        read([row(1, requestedBy={"id": 7, "email": "e@example.com"} | person)])[0].requested_by
        == shown
    )


def test_overseerr_has_no_completed_requests():
    """There, an approved request for something available is done."""
    [normal, in_4k] = read(
        [
            row(1, media={"tmdbId": 1, "status": 5}),
            row(2, is4k=True, media={"tmdbId": 1, "status": 5, "status4k": 3}),
        ]
    )
    assert normal.settled and not in_4k.settled


def test_only_get_can_leave():
    client = SeerrClient("http://seerr", "k", transport=httpx2.MockTransport(None))
    with client, pytest.raises(UpstreamError, match="not a permitted action"):
        client._http.post("api/v1/request/1/approve")
