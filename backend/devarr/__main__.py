"""Serve synthetic Sonarr, Radarr, Prowlarr and Seerr APIs for development and tests.

    python -m devarr

Radarr is on 17878, Sonarr on 18989, Prowlarr on 19696 and Seerr on 15055.

Break one on purpose to see how Harvestarr copes:

    curl -X POST 'http://127.0.0.1:17878/_fault?mode=offline'

Modes: none, offline, unauthorized, empty, truncated-queue, client-lost, client-down,
indexer-paused.

When a download client dies the queue empties at once (client-lost), but health only says so
minutes later (client-down).
"""

import argparse
import os
import threading
from datetime import UTC, datetime

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from .data import radarr_library, sonarr_library
from .imports import add_import_routes
from .manage import add_manage_routes
from .posters import draw
from .releases import add_prowlarr, add_release_routes
from .seerr import add_seerr, seerr_library

MODES = (
    "none",
    "offline",
    "unauthorized",
    "empty",
    "truncated-queue",
    "client-lost",
    "client-down",
    "indexer-paused",
)


def create(kind: str, api_key: str = "demo", root: str = "/staging") -> FastAPI:
    """`root` holds the files that can be imported."""
    library = {"radarr": radarr_library, "sonarr": sonarr_library, "seerr": seerr_library}.get(
        kind, dict
    )()
    app = FastAPI(title=f"devarr {kind}")
    app.state.library = library
    app.state.mode = "none"
    app.state.pushed = []  # releases handed over
    app.state.commands = []
    app.state.searches = {}
    app.state.finds = 1  # releases per search
    app.state.requests = []  # (method, path), so tests can prove nothing was written

    @app.middleware("http")
    async def simulate(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/"):
            app.state.requests.append((request.method, path))
            if app.state.mode == "offline":
                return JSONResponse({"errorMessage": "Starting up"}, 503)
            if path == "/api/v1/status":  # Seerr's, which needs no key
                return await call_next(request)
            if app.state.mode == "unauthorized" or request.headers.get("x-api-key") != api_key:
                return JSONResponse({"error": "Unauthorized"}, 403 if kind == "seerr" else 401)
        return await call_next(request)

    @app.post("/_fault")
    def fault(mode: str) -> dict:
        if mode not in MODES:
            raise HTTPException(400, f"Use one of: {', '.join(MODES)}")
        app.state.mode = mode
        return {"mode": mode}

    def rows(name: str) -> list:
        return [] if app.state.mode == "empty" else library[name]

    @app.get("/ping")
    def ping() -> dict:
        return {"status": "OK"}

    if kind == "prowlarr":
        add_prowlarr(app)
        return app
    if kind == "seerr":
        add_seerr(app, library)
        return app

    @app.get("/series/{slug}")
    @app.get("/movie/{slug}")
    @app.get("/add/new")
    def page() -> HTMLResponse:
        return HTMLResponse(f"<title>Demo</title><p>The demo has no {kind.capitalize()} pages.")

    add_release_routes(app, kind, library)
    add_import_routes(app, library, root)
    add_manage_routes(app, kind, library)

    @app.get("/api/v3/system/status")
    def status() -> dict:
        version = "7.1.2.11103" if kind == "radarr" else "4.0.20.3014"
        return {"appName": kind.capitalize(), "version": version, "urlBase": ""}

    @app.get("/api/v3/mediacover/{item_id}/{name}")
    def poster(item_id: int, name: str) -> Response:
        if name != "poster-250.jpg":
            raise HTTPException(404)
        return Response(draw(item_id), media_type="image/png")

    @app.get("/api/v3/health")
    def health() -> list:
        if app.state.mode == "client-down":
            return [
                {
                    "source": "DownloadClientCheck",
                    "type": "error",
                    "message": "Unable to communicate with demo-client",
                }
            ]
        return []

    @app.get("/api/v3/log")
    def log() -> dict:
        lost = app.state.mode == "client-lost"
        record = {
            "id": 1,
            "time": f"{datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ}",
            "level": "warn",
            "logger": "DownloadMonitoringService",
            "message": "Unable to retrieve queue and history items from demo-client",
        }
        return {"totalRecords": int(lost), "records": [record] if lost else []}

    @app.get("/api/v3/queue")
    def queue(page: int = 1, pageSize: int = 10) -> dict:  # noqa: N803
        items = [] if app.state.mode in ("client-lost", "client-down") else library["queue"]
        start = (page - 1) * pageSize
        # Past the end, the real applications repeat an earlier page.
        records = items[start : start + pageSize] or items[:pageSize]
        total = len(items) + (5 if app.state.mode == "truncated-queue" else 0)
        return {"page": page, "pageSize": pageSize, "totalRecords": total, "records": records}

    def item(rows: list, item_id: int) -> dict:
        found = next((row for row in rows if row["id"] == item_id), None)
        if found is None:
            raise HTTPException(404)
        return found

    @app.post("/api/v3/command", status_code=201)
    def command(body: dict) -> dict:
        """Accept a search and pretend it found something at once, or import a file."""
        if body.get("name") == "ManualImport":
            return app.state.run_import(body)
        name, field, key = (
            ("MoviesSearch", "movieIds", "movieId")
            if kind == "radarr"
            else ("EpisodeSearch", "episodeIds", "episodeId")
        )
        if body.get("name") != name:
            raise HTTPException(400, "devarr only knows searches")
        for item_id in body[field] if app.state.finds else ():
            next_id = max((entry["id"] for entry in library["queue"]), default=0) + 1
            library["queue"].append({"id": next_id, key: item_id, "status": "downloading"})
        command_id = 1000 + len(app.state.searches)
        said = "Completed search for 1 movies." if kind == "radarr" else "Episode search completed."
        app.state.searches[command_id] = {
            "id": command_id,
            "name": name,
            "status": "completed",
            "message": f"{said} {app.state.finds} reports downloaded.",
        }
        return {"id": command_id, "name": name, "status": "queued"}

    @app.get("/api/v3/command/{command_id}")
    def command_status(command_id: int) -> dict:
        if command_id == 77:  # see imports.py
            return {"id": command_id, "name": "ManualImport", "status": "completed"}
        if command_id not in app.state.searches:
            raise HTTPException(404)
        return app.state.searches[command_id]

    if kind == "radarr":

        @app.get("/api/v3/movie/{movie_id}")
        def movie(movie_id: int) -> dict:
            return item(library["movies"], movie_id)

        @app.get("/api/v3/movie")
        def movies() -> list:
            return rows("movies")

        @app.get("/api/v3/collection")
        def collections() -> list:
            return rows("collections")

    else:

        @app.get("/api/v3/episode/{episode_id}")
        def episode(episode_id: int) -> dict:
            return item([row for rows in library["episodes"].values() for row in rows], episode_id)

        @app.get("/api/v3/series")
        def series() -> list:
            return rows("series")

        @app.get("/api/v3/series/{series_id}")
        def one_series(series_id: int) -> dict:
            return item(library["series"], series_id)

        @app.get("/api/v3/episode")
        def episodes(seriesId: int) -> list:  # noqa: N803
            return library["episodes"].get(seriesId, [])

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--radarr-port", type=int, default=17878)
    parser.add_argument("--sonarr-port", type=int, default=18989)
    parser.add_argument("--prowlarr-port", type=int, default=19696)
    parser.add_argument("--seerr-port", type=int, default=15055)
    args = parser.parse_args()
    root = os.environ.get("HARVESTARR_STAGING_DIR", "/staging")
    others = {
        "sonarr": args.sonarr_port,
        "prowlarr": args.prowlarr_port,
        "seerr": args.seerr_port,
    }
    for kind, port in others.items():
        config = uvicorn.Config(
            create(kind, root=root), host=args.host, port=port, log_level="warning"
        )
        threading.Thread(target=uvicorn.Server(config).run, daemon=True).start()
    uvicorn.run(
        create("radarr", root=root), host=args.host, port=args.radarr_port, log_level="warning"
    )


if __name__ == "__main__":
    main()
