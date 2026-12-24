"""Adding to a synthetic library and removing from it, as Sonarr and Radarr do it."""

from fastapi import FastAPI, HTTPException

FOLDER = "/media"
# What the catalogue has beyond the libraries: (id, title, year)
_CATALOGUE = {
    "radarr": [
        (80001, "The Lantern Keeper", 2019),
        (80002, "The Lantern Keeper's Daughter", 2022),
        (80003, "Slow Boat to Verity", 0),
    ],
    "sonarr": [(480001, "Marlowe & Finch", 2020), (480002, "Marlowe Point", 2011)],
}


def _list(number: int, name: str, source: str, **switches) -> dict:
    # Sonarr shows what is in the fields, so nothing may pass them on.
    fields = [{"name": "accessToken", "value": "list-secret"}]
    return {"id": number, "name": name, "implementationName": source, "rootFolderPath": FOLDER,
            "fields": fields, **switches}  # fmt: skip


def add_manage_routes(app: FastAPI, kind: str, library: dict) -> None:
    movie = kind == "radarr"
    path, rows, id_name, prefix, block, excluded = (
        ("movie", library["movies"], "tmdbId", "tmdb", "addImportExclusion", "exclusions")
        if movie
        else (
            "series",
            library["series"],
            "tvdbId",
            "tvdb",
            "addImportListExclusion",
            "importlistexclusion",
        )
    )
    app.state.excluded = []
    app.state.added = []  # the requests, as they came
    app.state.sync_level = "disabled"
    if movie:
        app.state.excluded.append(
            {"id": 1, "tmdbId": 79001, "movieTitle": "The Beige Room", "movieYear": 2020}
        )
        app.state.lists = [
            _list(1, "Festival Winners", "Trakt List", enabled=True, enableAuto=True),
            _list(2, "Maybe Someday", "TMDb List", enabled=True, enableAuto=False),
            _list(3, "Everything Popular", "Trakt Popular List", enabled=False, enableAuto=True),
        ]
    else:
        app.state.lists = [_list(1, "Family Watchlist", "Plex Watchlist", enableAutomaticAdd=True)]

    def catalogue() -> list[dict]:
        known = [
            {id_name: number, "title": title, "year": year, "overview": f"About {title}."}
            for number, title, year in _CATALOGUE[kind]
        ]
        for collection in library.get("collections", []):
            known += [
                {id_name: row["tmdbId"], "title": row["title"], "year": row["year"]}
                for row in collection["movies"]
            ]
        mine = {row[id_name]: row for row in rows}
        known = [row | {"id": mine[row[id_name]]["id"]} if row[id_name] in mine else row
                 for row in known]  # fmt: skip
        seen = {row[id_name] for row in known}
        return known + [row for row in rows if row[id_name] not in seen]

    @app.get(f"/api/v3/{path}/lookup")
    def lookup(term: str) -> list:
        if term.startswith(f"{prefix}:"):
            return [row for row in catalogue() if str(row[id_name]) == term.partition(":")[2]]
        return [row for row in catalogue() if term.lower() in row["title"].lower()]

    @app.get("/api/v3/qualityprofile")
    def profiles() -> list:
        return [{"id": 1, "name": "Any"}, {"id": 4, "name": "HD-1080p"}]

    @app.get("/api/v3/rootfolder")
    def folders() -> list:
        return [
            {"id": 1, "path": FOLDER, "accessible": True},
            {"id": 2, "path": "/gone", "accessible": False},
        ]

    @app.get(f"/api/v3/{excluded}")
    def exclusions() -> list:
        return app.state.excluded

    @app.delete(f"/api/v3/{excluded}/{{exclusion_id}}")
    def unblock(exclusion_id: int) -> dict:
        app.state.excluded = [row for row in app.state.excluded if row["id"] != exclusion_id]
        return {}

    @app.get("/api/v3/importlist")
    def lists() -> list:
        return app.state.lists

    @app.get("/api/v3/config/importlist")
    def list_options() -> dict:
        return {"id": 1, "listSyncLevel": app.state.sync_level}

    @app.put("/api/v3/importlist/bulk", status_code=202)
    def change_lists(body: dict) -> list:
        ids = body.pop("ids")
        for row in app.state.lists:
            if row["id"] in ids:
                row.update(body)
        return app.state.lists

    @app.post(f"/api/v3/{path}", status_code=201)
    def add(body: dict) -> dict:
        found = next((row for row in catalogue() if row[id_name] == body[id_name]), None)
        if found is None or found.get("id"):
            raise HTTPException(400, "This has already been added")
        app.state.added.append(body)
        row = {
            "id": max((row["id"] for row in rows), default=0) + 1,
            "title": found["title"],
            "sortTitle": found["title"].lower(),
            id_name: found[id_name],
            "titleSlug": str(found[id_name]),
            "year": found["year"],
            "monitored": body["monitored"],
            "status": "released" if movie else "continuing",
            "images": [],
        }
        if movie:
            row |= {"isAvailable": True, "hasFile": False, "movieFileId": 0}
        else:
            row |= {"seriesType": "standard", "statistics": {"totalEpisodeCount": 0}}
        rows.append(row)
        return row

    @app.delete(f"/api/v3/{path}/{{item_id}}")
    def remove(item_id: int, deleteFiles: bool, addImportExclusion: bool = False,  # noqa: N803
               addImportListExclusion: bool = False) -> dict:  # fmt: skip  # noqa: N803
        found = next((row for row in rows if row["id"] == item_id), None)
        if found is None:
            raise HTTPException(404)
        if deleteFiles:
            raise HTTPException(500, "Harvestarr must never ask for this")
        if addImportExclusion if block == "addImportExclusion" else addImportListExclusion:
            number = max((row["id"] for row in app.state.excluded), default=0) + 1
            app.state.excluded.append(
                {"id": number, id_name: found[id_name], "title": found["title"]}
            )
        rows.remove(found)
        return {}
