"""A synthetic Seerr. Requests refer to the synthetic libraries, or to nothing in them."""

from datetime import UTC, datetime, timedelta

from fastapi import FastAPI, HTTPException, Request

PEOPLE = {
    1: {"id": 1, "username": "mira", "email": "mira@example.com", "displayName": "mira"},
    2: {"id": 2, "username": None, "plexUsername": "theo", "email": "theo@example.com"},
    # Nobody gave this one a name, so Seerr shows the address.
    3: {"id": 3, "email": "june@example.com", "displayName": "june@example.com"},
}
PENDING, APPROVED, DECLINED, FAILED, COMPLETED = 1, 2, 3, 4, 5
PROCESSING, PARTLY, AVAILABLE = 3, 4, 5

# (title, year, TMDB id, days ago, person, request status, media status, in 4K)
_MOVIES = [
    ("Copper Canyon", 1974, 6002, 90, 1, COMPLETED, AVAILABLE, False),
    ("Eleven Kinds of Rain", 2021, 50001, 60, 2, APPROVED, PROCESSING, False),  # it is there
    ("Glass Harbor", 2024, 50003, 41, 3, APPROVED, PROCESSING, False),
    ("Glass Harbor", 2024, 50003, 40, 1, APPROVED, PROCESSING, False),
    ("The Winter Ferry", 2019, 70001, 33, 2, APPROVED, PROCESSING, False),  # not in Radarr
    ("Orbital Decay: Reentry", 2026, 4003, 12, 1, APPROVED, PROCESSING, False),
    ("The Cartographer", 2011, 2001, 9, 2, APPROVED, PROCESSING, True),
    ("Paper Moons", 2022, 70002, 2, 3, PENDING, 2, False),
    ("Bad Idea: The Movie", 2020, 70003, 2, 3, DECLINED, 1, False),
]
# (title, year, TMDB id, TVDB id, days ago, person, request status, media status, seasons)
_SERIES = [
    ("Harbor Lights", 2024, 80001, 400001, 50, 1, APPROVED, PARTLY, [2, 3]),
    ("Kettle & Crumb", 2021, 80006, 400006, 45, 1, COMPLETED, AVAILABLE, [1]),
    ("Lighthouse Year", 2023, 80100, 400900, 20, 2, FAILED, 1, [1]),
]


def _ago(days: float) -> str:
    return f"{datetime.now(UTC) - timedelta(days=days):%Y-%m-%dT%H:%M:%S.000Z}"


def _request(number: int, kind: str, days: int, person: int, status: int, media: dict) -> dict:
    return {
        "id": number,
        "status": status,
        "type": kind,
        "createdAt": _ago(days),
        "updatedAt": _ago(days),
        "is4k": False,
        "requestedBy": PEOPLE[person],
        "media": {"tvdbId": None, "status": 1, "status4k": 1} | media,
        "seasons": [],
    }


def seerr_library() -> dict:
    requests, titles = [], {}
    for title, year, tmdb_id, days, person, status, media, in_4k in _MOVIES:
        state = {"status4k" if in_4k else "status": media, "tmdbId": tmdb_id}
        row = _request(len(requests) + 1, "movie", days, person, status, state)
        requests.append(row | {"is4k": in_4k})
        titles["movie", tmdb_id] = {"title": title, "releaseDate": f"{year}-07-01"}
    for title, year, tmdb_id, tvdb_id, days, person, status, media, seasons in _SERIES:
        state = {"status": media, "tmdbId": tmdb_id, "tvdbId": tvdb_id}
        row = _request(len(requests) + 1, "tv", days, person, status, state)
        requests.append(row | {"seasons": [{"seasonNumber": season} for season in seasons]})
        titles["tv", tmdb_id] = {
            "name": title,
            "firstAirDate": f"{year}-01-10",
            "externalIds": {"tvdbId": tvdb_id},
        }
    return {"requests": requests, "titles": titles}


def add_seerr(app: FastAPI, library: dict) -> None:
    @app.get("/api/v1/status")
    def status() -> dict:
        return {"version": "3.5.2", "commitTag": "demo", "restartRequired": False}

    @app.get("/api/v1/request")
    def requests(request: Request, take: int = 10, skip: int = 0) -> dict:
        if unknown := request.query_params.keys() - {"take", "skip", "sort"}:
            raise HTTPException(400, f"Unknown query parameter {unknown}")  # as Overseerr does
        rows = [] if app.state.mode == "empty" else library["requests"]
        rows = sorted(rows, key=lambda r: (r["createdAt"], r["id"]), reverse=True)
        total = len(rows) + (5 if app.state.mode == "truncated-queue" else 0)
        info = {"pages": -(-total // take), "pageSize": take, "results": total}
        return {"pageInfo": info | {"page": skip // take + 1}, "results": rows[skip : skip + take]}

    @app.get("/api/v1/movie/{tmdb_id}")
    def movie(tmdb_id: int) -> dict:
        return title("movie", tmdb_id)

    @app.get("/api/v1/tv/{tmdb_id}")
    def series(tmdb_id: int) -> dict:
        return title("tv", tmdb_id)

    def title(kind: str, tmdb_id: int) -> dict:
        found = library["titles"].get((kind, tmdb_id))
        if found is None:
            raise HTTPException(500, f"Unable to retrieve {kind}.")
        return found
