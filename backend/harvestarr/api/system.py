from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import __version__
from ..core.auth import get_auth
from ..core.time import utcnow
from ..database.models import Application, Download, Notification, ScanRun, Seerr, Stream
from ..database.session import is_current
from .deps import ApiModel, Config, Db

router = APIRouter(tags=["system"])
probes = APIRouter(tags=["probes"])


@probes.get("/ping")
@probes.get("/healthz")
def alive() -> dict[str, str]:
    return {"status": "OK"}


@probes.get("/readyz")
def ready(request: Request, response: Response) -> dict[str, str]:
    state = request.app.state
    problems = []
    try:
        if not is_current(state.engine):
            problems.append("database schema is out of date")
    except Exception:
        problems.append("database is unavailable")
    if not state.scheduler.alive:
        problems.append("scheduler is not running")
    if not state.downloader.alive:
        problems.append("downloads are not running")
    if not state.automatic.alive:
        problems.append("automatic downloads are not running")
    if not state.notifier.alive:
        problems.append("notifications are not running")
    if problems:
        response.status_code = 503
        return {"status": "; ".join(problems)}
    return {"status": "OK"}


class StatusOut(ApiModel):
    app_name: str = "Harvestarr"
    version: str
    demo: bool
    url_base: str
    config_directory: str
    staging_directory: str | None
    import_series: list[str]  # empty means no limit


class HealthOut(ApiModel):
    source: str
    type: Literal["notice", "warning", "error"]
    message: str
    application_id: int | None = None
    empty_library_held: bool = False


class TaskOut(ApiModel):
    application_id: int
    name: str
    interval_minutes: int
    running: bool
    last_execution: datetime | None
    last_duration_seconds: float | None
    last_status: str | None
    next_execution: datetime | None


class RunOut(ApiModel):
    id: int
    application_name: str
    trigger: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    added: int
    resolved: int
    open_findings: int
    message: str | None


class CommandIn(ApiModel):
    name: Literal["DiscoveryScan"]
    application_id: int | None = None
    accept_empty_library: bool = False


class ApiKeyOut(ApiModel):
    api_key: str


def _is_stale(application: Application, interval: timedelta) -> bool:
    last = application.last_success_at
    return last is None or utcnow() - last > 2 * interval


@router.get("/system/status")
def status(config: Config) -> StatusOut:
    return StatusOut(
        version=__version__,
        demo=config.demo,
        url_base=config.url_base,
        config_directory=str(config.config_dir),
        staging_directory=str(config.staging_dir) if config.staging_dir else None,
        import_series=sorted(config.import_series_set),
    )


@router.get("/system/apikey")
def api_key(db: Db) -> ApiKeyOut:
    return ApiKeyOut(api_key=get_auth(db).api_key)


@router.get("/health")
def health(request: Request, db: Db) -> list[HealthOut]:
    interval = request.app.state.scheduler.interval
    applications = db.scalars(select(Application).where(Application.enabled)).all()
    if not applications:
        return [
            HealthOut(
                source="Applications",
                type="warning",
                message="No applications are connected. Add Sonarr or Radarr to start discovery",
            )
        ]
    checks = []
    for app in applications:
        if app.last_error:
            since = (
                f"Results are from {app.last_success_at:%Y-%m-%d %H:%M} UTC"
                if app.last_success_at
                else "It has never been scanned successfully"
            )
            checks.append(
                HealthOut(
                    source="Discovery",
                    type="error",
                    message=f"{app.name}: {app.last_error}. {since}",
                    application_id=app.id,
                    empty_library_held=app.empty_library_held,
                )
            )
        elif app.last_success_at and _is_stale(app, interval):
            checks.append(
                HealthOut(
                    source="Discovery",
                    type="warning",
                    message=f"{app.name} was last scanned {app.last_success_at:%Y-%m-%d %H:%M} UTC",
                    application_id=app.id,
                )
            )
    return checks + _stream_health(request, db) + _notification_health(db) + _seerr_health(db)


def _seerr_health(db: Db) -> list[HealthOut]:
    seerr = db.get(Seerr, 1)
    if seerr is None or not seerr.last_error:
        return []
    last = seerr.last_success_at
    since = f"Requests are from {last:%Y-%m-%d %H:%M} UTC" if last else "No requests were read yet"
    return [
        HealthOut(source="Seerr", type="warning", message=f"Seerr: {seerr.last_error}. {since}")
    ]


def _notification_health(db: Db) -> list[HealthOut]:
    failing = select(Notification).where(Notification.enabled, Notification.last_error.is_not(None))
    return [
        HealthOut(
            source="Notifications",
            type="warning",
            message=f"{row.name}: {row.last_error}. The last message was lost",
        )
        for row in db.scalars(failing.order_by(Notification.name))
    ]


def _stream_health(request: Request, db: Db) -> list[HealthOut]:
    checks = []
    if seconds := request.app.state.site.paused_for():
        checks.append(
            HealthOut(
                source="Streams",
                type="notice",
                message=f"A site asked to slow down. Downloads go on in {int(seconds // 60) + 1} "
                "minutes",
            )
        )
    failing = select(Stream).where(Stream.enabled, Stream.automatic, Stream.last_error.is_not(None))
    checks += [
        HealthOut(
            source="Streams", type="warning", message=f"{stream.series_title}: {stream.last_error}"
        )
        for stream in db.scalars(failing.order_by(Stream.series_title, Stream.id))
    ]
    if kept := db.scalar(select(func.count()).select_from(Download).where(Download.kept)):
        checks.append(
            HealthOut(
                source="Streams",
                type="warning",
                message=f"{kept} downloaded videos were not imported. See Activity > Queue",
            )
        )
    return checks


@router.get("/health/discovery")
def discovery_freshness(request: Request, response: Response, db: Db) -> dict[str, object]:
    """For monitors: 503 when any application's results are out of date."""
    interval = request.app.state.scheduler.interval
    applications = db.scalars(select(Application).where(Application.enabled)).all()
    stale = [app.name for app in applications if _is_stale(app, interval)]
    if stale or not applications:
        response.status_code = 503
    return {"fresh": bool(applications) and not stale, "stale": stale}


def _last_finished(db: Session, application_id: int) -> ScanRun | None:
    return db.scalar(
        select(ScanRun)
        .where(ScanRun.application_id == application_id, ScanRun.finished_at.is_not(None))
        .order_by(ScanRun.id.desc())
        .limit(1)
    )


@router.get("/system/task")
def tasks(request: Request, db: Db) -> list[TaskOut]:
    scheduler = request.app.state.scheduler
    busy = scheduler.busy
    result = []
    for app in db.scalars(
        select(Application).where(Application.enabled).order_by(Application.name)
    ):
        last = _last_finished(db, app.id)
        result.append(
            TaskOut(
                application_id=app.id,
                name=f"Scan {app.name}",
                interval_minutes=int(scheduler.interval.total_seconds() // 60),
                running=app.id in busy,
                last_execution=last.started_at if last else None,
                last_duration_seconds=(
                    (last.finished_at - last.started_at).total_seconds() if last else None
                ),
                last_status=last.status if last else None,
                next_execution=scheduler.next_run(db, app),
            )
        )
    return result


@router.get("/system/event")
def events(db: Db) -> list[RunOut]:
    rows = db.execute(
        select(ScanRun, Application.name).join(Application).order_by(ScanRun.id.desc()).limit(100)
    )
    return [
        RunOut(
            application_name=name,
            **{
                column.name: getattr(run, column.name)
                for column in ScanRun.__table__.columns
                if column.name != "application_id"
            },
        )
        for run, name in rows
    ]


@router.post("/command", status_code=202)
def command(body: CommandIn, request: Request, db: Db) -> None:
    statement = select(Application.id).where(Application.enabled)
    if body.application_id is not None:
        statement = statement.where(Application.id == body.application_id)
    ids = list(db.scalars(statement))
    if body.application_id is not None and not ids:
        raise HTTPException(404, "No such enabled application")
    if body.accept_empty_library and body.application_id is None:
        raise HTTPException(400, "Accept an empty library for one application at a time")
    if body.application_id is None:
        request.app.state.requests.request()
    request.app.state.scheduler.request(ids, body.accept_empty_library)
