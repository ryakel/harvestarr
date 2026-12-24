"""Parts of the v3 API that Sonarr and Radarr share."""

import hashlib
from datetime import datetime, timedelta
from typing import Annotated, Any
from urllib.parse import quote

from pydantic import BaseModel, BeforeValidator, ConfigDict, TypeAdapter, ValidationError
from pydantic.alias_generators import to_camel

from ..core.time import utcnow
from ..discovery.types import Acquisition, Evidence
from .client import ArrClient, UpstreamError


def _aware(value: Any) -> Any:
    """Read zone-less upstream timestamps as the UTC they are."""
    if isinstance(value, str) and "T" in value and not value.endswith("Z") and "+" not in value:
        return value + "Z"
    return value


UtcDate = Annotated[datetime, BeforeValidator(_aware)]


class ArrModel(BaseModel):
    """Upstream omits null fields, so only optional fields may be absent.

    Fields declared without a default are load-bearing: if one is missing the
    scan must fail rather than guess.
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")


def page_of(kind: str, slug: str | None) -> str | None:
    return f"{kind}/{quote(slug, safe='')}" if slug else None


def parse_list[M: ArrModel](model: type[M], rows: list[dict], what: str) -> list[M]:
    try:
        return TypeAdapter(list[model]).validate_python(rows)
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise UpstreamError(f"Unexpected {what} data at {where}: {first['msg']}") from error


class Image(ArrModel):
    cover_type: str = ""
    url: str | None = None


def poster_version(images: list[Image]) -> str | None:
    """Something that changes when the poster does. The address has it, but also the URL base."""
    for image in images:
        if image.cover_type == "poster" and image.url:
            return hashlib.sha256(image.url.encode()).hexdigest()[:12]
    return None


class StatusMessage(ArrModel):
    title: str | None = None
    messages: list[str] = []


class QueueItem(ArrModel):
    id: int
    status: str = "unknown"
    tracked_download_status: str = "ok"
    tracked_download_state: str | None = None
    status_messages: list[StatusMessage] = []
    error_message: str | None = None
    # One of these is present, depending on the application.
    episode_id: int | None = None
    movie_id: int | None = None
    series_id: int | None = None  # besides episode_id

    @property
    def acquisition(self) -> Acquisition:
        state = self.tracked_download_state
        troubled = self.tracked_download_status in ("warning", "error")
        if state in ("failedPending", "failed") or self.status == "failed":
            return "downloadFailed"
        if state == "importBlocked" or (state == "importPending" and troubled):
            return "importFailed"
        if state in ("importPending", "importing", "imported"):
            return "importPending"
        return "queued"

    @property
    def detail(self) -> str | None:
        parts = [self.error_message] if self.error_message else []
        for message in self.status_messages:
            parts.extend(message.messages or ([message.title] if message.title else []))
        return "; ".join(parts) or None


# When one item has several queue entries, report the one needing attention.
_URGENCY = ["none", "queued", "importPending", "downloadFailed", "importFailed"]

ACQUISITION_TEXT: dict[Acquisition, tuple[str, str]] = {
    "none": ("Nothing in the queue", "info"),
    "queued": ("Already in the queue", "ok"),
    "importPending": ("Downloaded, waiting to import", "ok"),
    "importFailed": ("Downloaded, but the import needs attention", "warning"),
    "downloadFailed": ("The last download failed", "warning"),
    "unknown": ("Unknown: a download client could not be read", "warning"),
}


class QueueView:
    """Answers "is this already on its way?" for one scan."""

    def __init__(self, items: list[QueueItem], id_field: str, reliable: bool):
        self._reliable = reliable
        self._best: dict[int, QueueItem] = {}
        for item in items:
            media_id = getattr(item, id_field)
            if media_id is None:
                continue
            current = self._best.get(media_id)
            if current is None or _URGENCY.index(item.acquisition) > _URGENCY.index(
                current.acquisition
            ):
                self._best[media_id] = item

    def lookup(self, media_id: int | None) -> tuple[Acquisition, Evidence]:
        item = self._best.get(media_id) if media_id is not None else None
        if item is not None:
            acquisition = item.acquisition
        elif media_id is None or self._reliable:
            acquisition = "none"
        else:
            acquisition = "unknown"
        text, verdict = ACQUISITION_TEXT[acquisition]
        if item is not None and item.detail:
            text = f"{text}: {item.detail}"
        return acquisition, Evidence("Queue", text, verdict)


def check_identity(client: ArrClient, expected: str, api: str = "v3") -> str:
    """Confirm we are talking to the right kind of application; return its version."""
    status = client.get(f"api/{api}/system/status")
    if not isinstance(status, dict) or "appName" not in status:
        raise UpstreamError("This does not look like a Sonarr, Radarr or Prowlarr API")
    if str(status["appName"]).lower() != expected:
        raise UpstreamError(f"Expected {expected.capitalize()} but found {status['appName']}")
    return str(status.get("version", "unknown"))


class LogRecord(ArrModel):
    time: UtcDate
    logger: str = ""


class LogPage(ArrModel):
    records: list[LogRecord]


# Longer than the five and a half minutes health takes to notice.
_CLIENT_FAILURE_WINDOW = timedelta(minutes=10)


def _health_reports_lost_client(client: ArrClient) -> bool:
    return any(
        check.get("source") == "DownloadClientStatusCheck"
        or (check.get("source") == "DownloadClientCheck" and check.get("type") == "error")
        for check in client.get_list("api/v3/health")
    )


def _log_reports_lost_client(client: ArrClient) -> bool:
    """Whether a download client recently could not be read.

    Health stays quiet for the first minutes of an outage, but each failed read is logged.
    """
    body = client.get(
        "api/v3/log", pageSize=250, sortKey="time", sortDirection="descending", level="warn"
    )
    [page] = parse_list(LogPage, [body], "log")
    since = utcnow() - _CLIENT_FAILURE_WINDOW
    return any(
        record.logger == "DownloadMonitoringService" and record.time >= since
        for record in page.records
    )


def read_queue(client: ArrClient, id_field: str) -> QueueView:
    rows = client.get_paged("api/v3/queue")
    # The queue silently drops items whose download client cannot be reached. Look for
    # that after reading the queue, so a client lost in between is still noticed.
    lost = _health_reports_lost_client(client) or _log_reports_lost_client(client)
    return QueueView(parse_list(QueueItem, rows, "queue"), id_field, reliable=not lost)


def released_evidence(label: str, date: datetime | None) -> Evidence:
    if date is None:
        return Evidence(label, "No date known", "warning")
    past = date <= utcnow()
    return Evidence(label, f"{date:%Y-%m-%d}", "ok" if past else "info")
