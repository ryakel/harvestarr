"""A synthetic Prowlarr, and how synthetic Sonarr and Radarr read release names."""

import re
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI, HTTPException, Request


def slug(title: str) -> str:
    return (
        re.sub(r"[^\w\s]", " ", title.replace("'", "")).strip().replace("  ", " ").replace(" ", ".")
    )


def parse(kind: str, library: dict, title: str) -> dict:
    quality = "WEBDL-1080p" if "1080p" in title else "WEBDL-720p"
    info = {"quality": {"quality": {"name": quality}}}
    if kind == "radarr":
        for movie in library["movies"]:
            if title.startswith(f"{slug(movie['title'])}.{movie['year']}."):
                return {"title": title, "parsedMovieInfo": info, "movie": movie}
        return {"title": title, "parsedMovieInfo": info}
    episodes = []
    for series in library["series"]:
        name = slug(series["title"]) + "."
        numbers = re.match(r"S(\d{1,4})(?:E(\d{1,4}))?\.", title.removeprefix(name))
        if numbers and title.startswith(name):
            episodes = [
                row
                for row in library["episodes"][series["id"]]
                if row["seasonNumber"] == int(numbers[1])
                and numbers[2] in (None, f"{row['episodeNumber']:02}")
            ]
    return {"title": title, "parsedEpisodeInfo": info, "episodes": episodes}


def push(kind: str, library: dict, release: dict) -> list[dict]:
    result = parse(kind, library, release["title"])
    items = [result["movie"]] if result.get("movie") else result.get("episodes", [])
    if not items:
        rejections = ["Unknown Movie" if kind == "radarr" else "Unknown Series"]
    elif not all(item["monitored"] for item in items):
        rejections = [f"{'Movie' if kind == 'radarr' else 'Episode'} is not monitored"]
    else:
        rejections = []
        for item in items:
            next_id = max((entry["id"] for entry in library["queue"]), default=0) + 1
            key = "movieId" if kind == "radarr" else "episodeId"
            library["queue"].append({"id": next_id, key: item["id"], "status": "downloading"})
    return [{"approved": not rejections, "temporarilyRejected": False, "rejections": rejections}]


def add_prowlarr(app: FastAPI) -> None:
    @app.get("/api/v1/system/status")
    def status() -> dict:
        return {"appName": "Prowlarr", "version": "3.2.1.5871"}

    @app.get("/api/v1/indexer")
    def indexers() -> list:
        return [
            {"id": 1, "name": "Demo Usenet", "enable": True},
            {"id": 2, "name": "Demo Torrents", "enable": True},
        ]

    @app.get("/api/v1/indexerstatus")
    def indexer_status() -> list:
        if app.state.mode != "indexer-paused":
            return []
        till = datetime.now(UTC) + timedelta(hours=1)
        return [{"indexerId": 2, "disabledTill": f"{till:%Y-%m-%dT%H:%M:%SZ}"}]

    @app.get("/api/v1/search")
    def search(query: str, request: Request) -> list:
        if app.state.mode == "empty" or "{" in query:  # these indexers know no ids
            return []
        words = query.replace(" ", ".")
        season = re.sub(r"E\d+$", "", words)
        titles = [f"{words}.1080p.WEB-DL.x264-DEMO", f"{words}.720p.WEB-DL.x264-DEMO"]
        titles.append(f"Not.{words}.1080p.WEB-DL.x264-DEMO")
        if season != words:
            titles.append(f"{season}.1080p.WEB-DL.x264-DEMO")
        return [_release(request, number, title) for number, title in enumerate(titles, start=1)]


def _release(request: Request, number: int, title: str) -> dict:
    torrent = number % 2 == 0
    published = datetime.now(UTC) - timedelta(days=number * 3)
    return {
        "guid": f"demo-{title}",
        "title": title,
        "indexer": "Demo Torrents" if torrent else "Demo Usenet",
        "protocol": "torrent" if torrent else "usenet",
        "publishDate": f"{published:%Y-%m-%dT%H:%M:%SZ}",
        "size": 2_400_000_000 // number,
        "downloadUrl": f"{request.base_url}1/download?apikey=demo&link={number}",
    } | ({"seeders": 14} if torrent else {})


def add_release_routes(app: FastAPI, kind: str, library: dict) -> None:
    @app.get("/api/v3/parse")
    def parse_title(title: str) -> dict:
        return parse(kind, library, title)

    @app.post("/api/v3/release/push")
    def push_release(release: dict) -> list:
        if not (release.get("downloadUrl") or release.get("magnetUrl")):
            raise HTTPException(400, "No link")
        app.state.pushed.append(release)
        return push(kind, library, release)

    @app.get("/api/v3/command")
    def commands() -> list:
        return app.state.commands
