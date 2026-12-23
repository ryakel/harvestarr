import httpx2
import pytest

from harvestarr.integrations.client import ArrClient, UpstreamError, validate_base_url


def client(handler, **kwargs):
    return ArrClient(
        "http://arr.test/base", "k", transport=httpx2.MockTransport(handler), backoff=0, **kwargs
    )


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
def test_only_get_can_leave_the_process(method):
    sent = []
    arr = client(lambda request: sent.append(request) or httpx2.Response(200, json={}))
    with pytest.raises(UpstreamError, match="not a permitted action"):
        arr._http.request(method, "api/v3/command")
    assert sent == []


def test_url_base_and_key_header_are_sent():
    seen = []
    client(lambda r: seen.append(r) or httpx2.Response(200, json=[])).get_list("api/v3/movie")
    assert str(seen[0].url) == "http://arr.test/base/api/v3/movie"
    assert seen[0].headers["x-api-key"] == "k"


@pytest.mark.parametrize(
    "response",
    [
        httpx2.Response(307, headers={"location": "/sonarr/api"}),
        httpx2.Response(401, json={"error": "Unauthorized"}),
        httpx2.Response(400, json=[{"errorMessage": "validation errors are arrays"}]),
        httpx2.Response(500, json=[]),
        httpx2.Response(200, html="<html>login</html>"),
        httpx2.Response(200, json={"not": "a list"}),
        httpx2.Response(200, json=None),
    ],
)
def test_anything_but_a_real_list_raises(response):
    with pytest.raises(UpstreamError):
        client(lambda _: response).get_list("api/v3/series")


def test_transient_errors_are_retried_and_bounded():
    calls = []

    def flaky(_request):
        calls.append(1)
        return httpx2.Response(503) if len(calls) < 3 else httpx2.Response(200, json=[1])

    assert client(flaky).get_list("x") == [1]
    calls.clear()
    with pytest.raises(UpstreamError):
        client(lambda _: calls.append(1) or httpx2.Response(503)).get_list("x")
    assert len(calls) == 3


def test_connection_failure_raises_without_leaking_the_key():
    def refuse(_request):
        raise httpx2.ConnectError("refused apikey=supersecret")

    with pytest.raises(UpstreamError) as caught:
        client(refuse).get("x")
    assert "supersecret" not in str(caught.value)


def _paged(items, claimed_total):
    def handler(request):
        page, size = int(request.url.params["page"]), int(request.url.params["pageSize"])
        batch = items[(page - 1) * size : page * size] or items[:size]  # upstream wraps around
        return httpx2.Response(200, json={"totalRecords": claimed_total, "records": batch})

    return handler


def test_paging_reads_everything():
    items = [{"id": n} for n in range(600)]
    assert len(client(_paged(items, 600)).get_paged("q")) == 600


def test_short_paging_raises_instead_of_looping_or_truncating():
    items = [{"id": n} for n in range(300)]
    with pytest.raises(UpstreamError, match="300 of 301"):
        client(_paged(items, 301)).get_paged("q")


@pytest.mark.parametrize(
    "url",
    [
        "",
        "sonarr:8989",
        "ftp://x",
        "file:///etc/passwd",
        "http://u:p@x",
        "http://x?a=1",
        "http://x:99999",
    ],
)
def test_bad_base_urls_are_refused(url):
    with pytest.raises(ValueError):
        validate_base_url(url)
