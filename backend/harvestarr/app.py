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
from .api import actions, applications, auth, releases, sources, system, wanted
from .api.deps import require_auth
from .core.auth import get_auth
from .core.ratelimit import AttemptLimiter
from .core.settings import Settings, get_settings
from .database.models import Application, Source
from .database.session import make_engine, make_sessions, migrate
from .discovery.scan import Scanner
from .releases import Offers
from .scheduler import Scheduler

logger = logging.getLogger(__name__)
DEFAULT_STATIC = Path(__file__).parents[2] / "frontend" / "dist"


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
        source = session.scalar(select(Source))
        if source is None:
            source = Source(kind="prowlarr", name="Prowlarr (demo)", api_key="demo", base_url="")
            session.add(source)
        source.base_url = settings.demo_prowlarr_url


def create_app(settings: Settings | None = None) -> FastAPI:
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
        searcher = Searcher(sessions)
        searcher.recover_interrupted()
        scheduler = Scheduler(sessions, scanner, timedelta(minutes=settings.scan_interval_minutes))
        app.state.engine = engine
        app.state.sessions = sessions
        app.state.scheduler = scheduler
        app.state.searcher = searcher
        scheduler.start()
        yield
        scheduler.stop()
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
    app.state.settings = settings
    app.state.login_limiter = AttemptLimiter()
    app.state.offers = Offers()

    api = APIRouter(prefix="/api/v1")
    api.include_router(auth.router)
    protected = APIRouter(dependencies=[Depends(require_auth)])
    protected.include_router(applications.router)
    protected.include_router(wanted.router)
    protected.include_router(actions.router)
    protected.include_router(sources.router)
    protected.include_router(releases.router)
    protected.include_router(system.router)
    api.include_router(protected)

    @api.get("/{path:path}", include_in_schema=False)
    def unknown_api(path: str) -> None:
        raise HTTPException(404, "No such endpoint")

    app.include_router(system.probes, prefix=base)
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
