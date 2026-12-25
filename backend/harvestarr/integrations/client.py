"""A GET-only HTTP client for *arr applications.

Two promises live here so nothing above has to remember them:

* No request can change upstream state. ``ReadOnlyTransport`` refuses anything
  but GET, whatever the caller does. The exceptions are in
  ``search.py`` and ``manage.py``.
* Anything short of a well-formed answer raises ``UpstreamError``. A caller
  never sees an empty list that really meant "the request failed".
"""

import time
from typing import Any
from urllib.parse import urlsplit

import httpx2

from ..core.redaction import redact

RETRY_STATUSES = {429, 502, 503, 504}
PAGE_SIZE = 250
MAX_PAGES = 1000
IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}  # not SVG, which can hold scripts
MAX_IMAGE = 2_000_000


class UpstreamError(Exception):
    """The application could not be read completely."""


class NotFoundError(UpstreamError):
    """The application answered, and has no such thing."""


class ReadOnlyTransport(httpx2.BaseTransport):
    def __init__(self, inner: httpx2.BaseTransport):
        self._inner = inner

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        if request.method != "GET":
            raise UpstreamError(
                f"Refused {request.method} {request.url.path}: not a permitted action"
            )
        return self._inner.handle_request(request)

    def close(self) -> None:
        self._inner.close()


def validate_base_url(url: str) -> str:
    """Return a normalized http(s) base URL or raise ValueError."""
    url = url.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Enter a full URL such as http://sonarr:8989")
    if parts.username or parts.password:
        raise ValueError("Put the API key in its own field, not in the URL")
    if parts.query or parts.fragment:
        raise ValueError("The URL must not contain a query string or fragment")
    _ = parts.port  # raises ValueError when out of range
    return url


class ArrClient:
    guard: type[ReadOnlyTransport] = ReadOnlyTransport
    rejections = frozenset({401})  # how it answers a wrong key

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        transport: httpx2.BaseTransport | None = None,
        attempts: int = 3,
        backoff: float = 0.5,
        timeout: float = 60,
    ):
        self.base_url = validate_base_url(base_url)
        self._attempts = attempts
        self._backoff = backoff
        self._http = httpx2.Client(
            base_url=self.base_url + "/",
            headers={"X-Api-Key": api_key, "Accept": "application/json"},
            timeout=httpx2.Timeout(timeout, connect=10),
            # A redirect here means a wrong URL base or a login page.
            follow_redirects=False,
            transport=self.guard(transport or httpx2.HTTPTransport()),
        )

    def __enter__(self) -> ArrClient:
        return self

    def __exit__(self, *_exc) -> None:
        self._http.close()

    def get(self, path: str, /, **params: Any) -> Any:
        response = self._send(path, params)
        if response.is_redirect:
            raise UpstreamError(
                f"{path} redirected to {redact(response.headers.get('location', '?'))}. "
                "Check the URL, including any URL base"
            )
        if response.status_code in self.rejections:
            raise UpstreamError("The API key was rejected")
        if response.status_code == 404:
            raise NotFoundError(f"{path} returned HTTP 404")
        if response.status_code != 200:
            raise UpstreamError(f"{path} returned HTTP {response.status_code}")
        try:
            return response.json()
        except ValueError as error:
            raise UpstreamError(f"{path} did not return JSON. Check the URL") from error

    def get_list(self, path: str, /, **params: Any) -> list[dict]:
        body = self.get(path, **params)
        if not isinstance(body, list):
            raise UpstreamError(f"{path} returned {type(body).__name__} instead of a list")
        return body

    def get_image(self, path: str, /) -> tuple[str, bytes]:
        """An image and its type."""
        try:
            with self._http.stream("GET", path) as response:
                if response.status_code == 404:
                    raise NotFoundError(f"{path} returned HTTP 404")
                if response.status_code != 200:
                    raise UpstreamError(f"{path} returned HTTP {response.status_code}")
                kind = response.headers.get("content-type", "").partition(";")[0].strip().lower()
                if kind not in IMAGE_TYPES:
                    raise UpstreamError(f"{path} is not an image")
                content = b""
                for chunk in response.iter_bytes():
                    content += chunk
                    if len(content) > MAX_IMAGE:
                        raise UpstreamError(f"{path} is too large")
        except httpx2.HTTPError as error:
            raise UpstreamError(f"Could not connect: {type(error).__name__}") from error
        return kind, content

    def get_paged(self, path: str, /, **params: Any) -> list[dict]:
        """Read every page and prove that nothing was missed.

        Sonarr and Radarr answer a page past the end of the queue with an
        earlier page, so progress is judged by new ids, not by an empty page.
        """
        records: dict[Any, dict] = {}
        for page in range(1, MAX_PAGES + 1):
            body = self.get(path, page=page, pageSize=PAGE_SIZE, **params)
            before = len(records)
            try:
                total = body["totalRecords"]
                records.update((record["id"], record) for record in body["records"])
            except (KeyError, TypeError) as error:
                raise UpstreamError(f"{path} returned a malformed page") from error
            if len(records) >= total:
                return list(records.values())
            if len(records) == before:
                break
        raise UpstreamError(f"{path} was incomplete: read {len(records)} of {total} records")

    def _send(self, path: str, params: dict) -> httpx2.Response:
        for attempt in range(1, self._attempts + 1):
            last = attempt == self._attempts
            try:
                response = self._http.get(path.lstrip("/"), params=params)
            except httpx2.HTTPError as error:
                if last:
                    detail = redact(error) or type(error).__name__
                    raise UpstreamError(f"Could not connect: {detail}") from error
            else:
                if last or response.status_code not in RETRY_STATUSES:
                    return response
            time.sleep(self._backoff * 2 ** (attempt - 1))
        raise AssertionError("unreachable")
