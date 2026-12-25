"""Application factory."""

import html
import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from sqlalchemy import select

from . import __version__
from .actions import Searcher
from .api import (
    actions,
    applications,
    auth,
    connect,
    cookies,
    downloads,
    general,
    legacy,
    library,
    lists,
    notifications,
    releases,
    requests,
    sources,
    stream_settings,
    streams,
    system,
    videos,
    wanted,
)
from .api.deps import require_auth
from .core.auth import get_auth
from .core.ratelimit import AttemptLimiter
from .core.settings import Settings, get_settings
from .database.models import ALL_MOVIES, Application, Seerr, Source, Stream
from .database.session import make_engine, make_sessions, migrate
from .discovery.scan import Scanner
from .library import Librarian
from .notifications import Notifier
from .releases import Offers
from .requests import RequestReader
from .scheduler import Scheduler
from .streaming.automatic import Automatic
from .streaming.demo import DemoSite
from .streaming.downloads import Downloader
from .streaming.site import YtDlp
from .streaming.videos import Videos

logger = logging.getLogger(__name__)
DEFAULT_STATIC = Path(__file__).parents[2] / "frontend" / "dist"


def _yt_dlp(settings: Settings, sessions) -> YtDlp:
    return YtDlp(
        settings.stream_domain_list,
        settings.config_dir / "cookies",
        settings.config_dir / "cache",
        site_options=lambda: stream_settings.site_options(sessions),
    )


def _seed_demo(sessions, settings: Settings) -> None:
    with sessions.begin() as session:
        for kind, url in (
            ("radarr", settings.demo_radarr_url),
            ("sonarr", settings.demo_sonarr_url),
        ):
            row = session.scalar(select(Application).where(Application.kind == kind))
            if row is None:
                row = Application(
                    kind=kind, name=f"{kind.capitalize()} (demo)", api_key="demo", base_url=url
                )
                session.add(row)
            row.base_url = url
            row.allow_search = True
            row.allow_manage = True
            row.allow_import = settings.staging_dir is not None
            if row.allow_import:
                _seed_demo_stream(session, row)
        source = session.scalar(select(Source))
        if source is None:
            source = Source(kind="prowlarr", name="Prowlarr (demo)", api_key="demo", base_url="")
            session.add(source)
        source.base_url = settings.demo_prowlarr_url
        seerr = session.get(Seerr, 1)
        if seerr is None:
            seerr = Seerr(id=1, api_key="demo", base_url="")
            session.add(seerr)
        seerr.base_url = settings.demo_seerr_url


def _seed_demo_stream(session, app: Application) -> None:
    session.flush()
    if session.scalar(select(Stream).where(Stream.application_id == app.id)) is not None:
        return
    if app.kind == "radarr":
        stream = Stream(
            series_key=ALL_MOVIES,
            series_title="All Movies",
            url="https://www.youtube.com/@films-demo",
        )
    else:
        stream = Stream(
            series_key="tvdb-series:400001",
            series_title="Harbor Lights",
            url="https://www.youtube.com/@harborlights-demo",
            require="Harbor Lights",
        )
    stream.application_id = app.id
    session.add(stream)


def create_app(settings: Settings | None = None, site=None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine = make_engine(settings.database_path)
        migrate(engine)
        sessions = make_sessions(engine)
        with sessions() as session:
            get_auth(session)
        if settings.demo:
            logger.warning("Demo mode: synthetic data, no login")
            _seed_demo(sessions, settings)
        scanner = Scanner(sessions)
        scanner.recover_interrupted()
        searcher = Searcher(sessions, import_series=settings.import_series_set)
        searcher.recover_interrupted()
        interval = timedelta(minutes=settings.scan_interval_minutes)
        reader = RequestReader(sessions, lambda: scheduler.interval)

        def chore() -> None:
            searcher.follow_up()
            reader.run_if_due()
            librarian.scan_again()

        scheduler = Scheduler(sessions, scanner, interval, chore)
        librarian = Librarian(sessions, lambda application_id: scheduler.request([application_id]))
        app.state.librarian = librarian
        app.state.requests = reader
        app.state.engine = engine
        app.state.sessions = sessions
        app.state.scheduler = scheduler
        app.state.searcher = searcher
        notifier = Notifier(sessions)
        app.state.notifier = notifier
        streaming = site or (DemoSite() if settings.demo else _yt_dlp(settings, sessions))
        app.state.videos = Videos(streaming)
        downloader = Downloader(
            sessions,
            searcher,
            streaming,
            settings.staging_dir,
            imported=lambda application_id: scheduler.request([application_id], trigger="import"),
            lock_file=settings.lock_file,
            finished=notifier.downloaded,
        )
        downloader.recover_interrupted()
        app.state.downloader = downloader
        automatic = Automatic(sessions, app.state.videos, downloader)
        app.state.automatic = automatic
        app.state.site = streaming

        def scanned(application_id: int, trigger: str) -> None:
            notifier.scanned(application_id)
            # An import only confirms what we did. Checking after each would repeat the searches.
            if trigger != "import":
                automatic.request(application_id)

        scanner.scanned = scanned
        scanner.failed = notifier.scan_failed
        general.apply(app)
        notifier.run()
        scheduler.start()
        downloader.run()
        automatic.run()
        yield
        automatic.stop()
        downloader.stop()
        scheduler.stop()
        notifier.stop()
        engine.dispose()

    base = settings.url_base
    app = FastAPI(
        title="Harvestarr",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.environment = settings
    app.state.settings = settings  # with what the interface changed, see api/general.py
    app.state.login_limiter = AttemptLimiter()
    app.state.offers = Offers()
    app.state.video_offers = Offers()

    api = APIRouter(prefix="/api/v1")
    api.include_router(auth.router)
    protected = APIRouter(dependencies=[Depends(require_auth)])
    protected.include_router(applications.router)
    protected.include_router(wanted.router)
    protected.include_router(actions.router)
    protected.include_router(sources.router)
    protected.include_router(releases.router)
    protected.include_router(library.router)
    protected.include_router(lists.router)
    protected.include_router(requests.router)
    protected.include_router(general.router)
    protected.include_router(notifications.router)
    protected.include_router(legacy.router)
    protected.include_router(cookies.router)
    protected.include_router(stream_settings.router)
    protected.include_router(streams.router)
    protected.include_router(videos.router)
    protected.include_router(downloads.router)
    protected.include_router(system.router)
    api.include_router(protected)

    @api.get("/{path:path}", include_in_schema=False)
    def unknown_api(path: str) -> None:
        raise HTTPException(404, "No such endpoint")

    app.include_router(system.probes, prefix=base)
    app.include_router(connect.router, prefix=base)
    app.include_router(api, prefix=base)
    _serve_frontend(app, base, settings.static_dir or DEFAULT_STATIC)
    return app


def _serve_frontend(app: FastAPI, base: str, static: Path) -> None:
    index = static / "index.html"
    root = static.resolve()

    if base:

        @app.get("/", include_in_schema=False)
        @app.get(base, include_in_schema=False)
        def to_base() -> RedirectResponse:
            return RedirectResponse(f"{base}/", status_code=307)

    @app.get(f"{base}/{{path:path}}", include_in_schema=False)
    def frontend(path: str, request: Request):
        candidate = (static / path).resolve()
        if path and candidate.is_relative_to(root) and candidate.is_file():
            immutable = path.startswith("assets/")
            cache = "public, max-age=31536000, immutable" if immutable else "no-cache"
            return FileResponse(candidate, headers={"Cache-Control": cache})
        if path.startswith("assets/"):
            raise HTTPException(404)
        if not index.is_file():
            raise HTTPException(503, "The web interface has not been built. Run: make build")
        # <base> makes every relative asset URL work under any URL base.
        page = index.read_text().replace("<head>", f'<head><base href="{html.escape(base)}/">', 1)
        return HTMLResponse(
            page,
            headers={
                "Cache-Control": "no-cache",
                "Content-Security-Policy": (
                    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                    "frame-ancestors 'self'; base-uri 'self'; form-action 'self'"
                ),
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "same-origin",
            },
        )
