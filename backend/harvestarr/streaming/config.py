"""What a stream's settings come to, once those it takes from a service are filled in."""

import urllib.parse
from dataclasses import dataclass

from ..database.models import Stream, StreamService

# What a stream can take from its service. Each group goes as a whole.
GROUPS = {
    "login": ("username", "password"),
    "cookies": ("cookies_file",),
    "format": ("format",),
    "order": ("oldest_first",),
    "offset": ("offset_minutes",),
    "subtitles": ("subtitles", "auto_subtitles"),
    "matching": ("sonarr_match", "sonarr_replace", "site_match", "site_replace", "require"),
    "parts": ("strict_parts",),
    "search": ("channel_search",),
}
SECRET_GROUPS = ("login", "cookies")


@dataclass(frozen=True)
class Access:
    """What a site needs to let us in."""

    cookies_file: str | None = None
    username: str | None = None
    password: str | None = None

    def __repr__(self) -> str:
        return "Access(...)"


@dataclass(frozen=True)
class StreamConfig:
    url: str
    access: Access = Access()
    format: str | None = None
    oldest_first: bool = True
    offset_minutes: int = 0
    subtitles: tuple[str, ...] = ()
    auto_subtitles: bool = False
    sonarr_match: str | None = None
    sonarr_replace: str = ""
    site_match: str | None = None
    site_replace: str = ""
    require: str | None = None
    strict_parts: bool = False
    channel_search: bool = False


def origin(url: str) -> tuple[str, str, int] | None:
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    return parts.scheme, parts.hostname, port or (443 if parts.scheme == "https" else 80)


def full_url(url: str, service_url: str | None) -> str:
    """A stream's address can be only the part that follows its service's address."""
    if not service_url:
        return url
    if not url:
        return service_url
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    if parts.scheme or parts.netloc:
        return url
    return urllib.parse.urljoin(service_url.rstrip("/") + "/", url.lstrip("/"))


def resolve(stream: Stream, service: StreamService | None) -> StreamConfig:
    url = full_url(stream.url, service.url if service else None)
    same_site = service is not None and origin(url) in {origin(service.url or "")} - {None}
    values = {}
    for group, names in GROUPS.items():
        inherited = service is not None and group in stream.inherit
        if inherited and group in SECRET_GROUPS and not same_site:
            continue  # a login is only for the site it was entered for
        for name in names:
            values[name] = getattr(service if inherited else stream, name)
    access = Access(
        values.pop("cookies_file", None),
        values.pop("username", None),
        values.pop("password", None),
    )
    return StreamConfig(
        url=url, access=access, **values | {"subtitles": tuple(values["subtitles"])}
    )
