"""Adapters that turn an external application into discovery results."""

from collections.abc import Callable

from ..discovery.types import DiscoveryResult
from .arr import check_identity
from .client import ArrClient
from .radarr import discover_radarr
from .sonarr import discover_sonarr

ADAPTERS: dict[str, Callable[[ArrClient, Callable[[], bool]], DiscoveryResult]] = {
    "radarr": discover_radarr,
    "sonarr": discover_sonarr,
}


def discover(
    kind: str, client: ArrClient, cancelled: Callable[[], bool]
) -> tuple[str, DiscoveryResult]:
    """Return the application's version and everything it is missing."""
    version = check_identity(client, kind)
    return version, ADAPTERS[kind](client, cancelled)
