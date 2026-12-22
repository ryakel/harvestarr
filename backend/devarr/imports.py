"""How a synthetic Sonarr looks at folders and imports files. It reads them, and keeps nothing."""

import re
from pathlib import Path

from fastapi import FastAPI, HTTPException


def add_import_routes(app: FastAPI, library: dict) -> None:
    app.state.imported = []  # the files of accepted imports
    app.state.rejections = []  # what to hold against every file
    app.state.import_works = True
    files: dict[int, dict] = {}

    def episodes_of(name: str) -> tuple[dict | None, list[dict]]:
        parsed = re.match(r"(.+) - S(\d+)E(\d+) ", name)
        for series in library["series"]:
            if parsed and series["title"] == parsed[1]:
                place = (int(parsed[2]), int(parsed[3]))
                rows = library["episodes"][series["id"]]
                return series, [
                    row for row in rows if (row["seasonNumber"], row["episodeNumber"]) == place
                ]
        return None, []

    @app.get("/api/v3/filesystem")
    def filesystem(path: str) -> dict:
        folder = Path(path)
        inside = sorted(folder.iterdir()) if folder.is_dir() else []
        rows = [{"name": p.name, "path": f"{p}/", "type": "folder"} for p in inside if p.is_dir()]
        return {"directories": rows, "files": []}

    @app.get("/api/v3/manualimport")
    def candidates(folder: str) -> list:
        rows = []
        for path in sorted(Path(folder).glob("*.*")):
            series, episodes = episodes_of(path.name)
            row = {
                "path": str(path),
                "size": path.stat().st_size,
                "episodes": episodes,
                "quality": {"quality": {"id": 3, "name": "WEBDL-1080p"}},
                "languages": [{"id": 1, "name": "English"}],
                "indexerFlags": 0,
                "releaseType": "singleEpisode",
                "rejections": [{"reason": text} for text in app.state.rejections],
            }
            rows.append(row | ({"series": series} if series else {}))
        return rows

    def run_import(body: dict) -> dict:
        [file] = body["files"]
        app.state.imported.append(file)
        if app.state.import_works:
            for rows in library["episodes"].values():
                for row in rows:
                    if row["id"] in file["episodeIds"]:
                        row["hasFile"], row["episodeFileId"] = True, row["id"]
                        files[row["id"]] = {
                            "id": row["id"],
                            "size": Path(file["path"]).stat().st_size,
                        }
        return {"id": 77, "name": "ManualImport", "status": "queued"}

    app.state.run_import = run_import

    @app.get("/api/v3/command/{command_id}")
    def command_status(command_id: int) -> dict:
        return {"id": command_id, "name": "ManualImport", "status": "completed"}

    @app.get("/api/v3/episodefile/{file_id}")
    def episode_file(file_id: int) -> dict:
        if file_id not in files:
            raise HTTPException(404)
        return files[file_id]
