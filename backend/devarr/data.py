"""Synthetic Sonarr and Radarr libraries.

Every title is invented. Dates are relative to now so "upcoming" stays upcoming.
Each entry exists to exercise a specific discovery case, named in its comment.
"""

from datetime import UTC, datetime, timedelta


def _iso(days: float) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _images(number: int, blank: bool) -> list:
    """What the applications say about a poster. Some items have none."""
    url = f"/MediaCover/{number}/poster.jpg?lastWrite=1"
    return [] if blank else [{"coverType": "poster", "url": url}]


# (title, year, status, state) where state is:
#   have | missing (tracked, no file) | absent (not in Radarr) | excluded
_COLLECTIONS = [
    # complete
    (
        "Lantern Street Collection",
        True,
        [
            ("Lantern Street", 2009, "released", "have"),
            ("Lantern Street: Afterglow", 2012, "released", "have"),
        ],
    ),
    # monitored trilogy, third film not in Radarr
    (
        "The Cartographer Collection",
        True,
        [
            ("The Cartographer", 2011, "released", "have"),
            ("The Cartographer: Uncharted Waters", 2014, "released", "have"),
            ("The Cartographer: Edge of the Map", 2018, "released", "absent"),
        ],
    ),
    # tracked without a file, plus one in the queue
    (
        "Saltmarsh Collection",
        True,
        [
            ("Saltmarsh", 2003, "released", "have"),
            ("Return to Saltmarsh", 2006, "released", "missing"),
            ("Saltmarsh Rising", 2010, "released", "missing"),
        ],
    ),
    # next entry in cinemas, later one only announced
    (
        "Orbital Decay Collection",
        True,
        [
            ("Orbital Decay", 2019, "released", "have"),
            ("Orbital Decay: Perigee", 2022, "released", "have"),
            ("Orbital Decay: Reentry", 2026, "inCinemas", "missing"),
            ("Orbital Decay: Splashdown", 2028, "announced", "absent"),
        ],
    ),
    # unmonitored
    (
        "Midnight Bakery Collection",
        False,
        [
            ("Midnight Bakery", 1998, "released", "have"),
            ("Midnight Bakery 2: Proof", 2000, "released", "absent"),
            ("Midnight Bakery 3: Rise", 2002, "released", "absent"),
            ("Midnight Bakery 4: Stale", 2005, "released", "absent"),
        ],
    ),
    # one member on Radarr's exclusion list
    (
        "Iron Orchard Collection",
        True,
        [
            ("Iron Orchard", 1987, "released", "have"),
            ("Iron Orchard II", 1990, "released", "have"),
            ("Iron Orchard: The Reboot", 2016, "released", "excluded"),
        ],
    ),
    # missing prequel
    (
        "Copper Canyon Collection",
        True,
        [
            ("Copper Canyon: Origins", 1971, "released", "absent"),
            ("Copper Canyon", 1974, "released", "have"),
            ("Return to Copper Canyon", 1977, "released", "have"),
        ],
    ),
    # nothing owned, so not "incomplete"
    (
        "Paper Tigers Collection",
        False,
        [
            ("Paper Tigers", 2015, "released", "missing-unmonitored"),
            ("Paper Tigers 2", 2017, "released", "absent"),
        ],
    ),
    (
        "The Quiet Signal Collection",
        False,
        [
            ("The Quiet Signal", 2013, "released", "have"),
            ("The Quiet Signal: Static", 2016, "released", "absent"),
        ],
    ),
]
_LOOSE_MOVIES = [
    ("Eleven Kinds of Rain", 2021, "released", "have"),
    ("The Long Way to Marrow", 2017, "released", "missing"),  # import failed, see queue
    ("Glass Harbor", 2024, "released", "missing"),
    ("A Field Guide to Ghosts", 1994, "released", "missing-unmonitored"),
    ("Untitled Tidewater Project", 0, "tba", "missing"),
]


def radarr_library() -> dict:
    movies: list[dict] = []
    collections: list[dict] = []

    def add_movie(title, year, status, state, tmdb_id, collection=None):
        movie = {
            "id": len(movies) + 1,
            "title": title,
            "sortTitle": title.lower().removeprefix("the ").removeprefix("a "),
            "tmdbId": tmdb_id,
            "titleSlug": str(tmdb_id),
            "imdbId": f"tt9{tmdb_id:06}",
            "year": year,
            "monitored": state != "missing-unmonitored",
            "status": status,
            "minimumAvailability": "released",
            "isAvailable": status == "released",
            "hasFile": state == "have",
            "movieFileId": tmdb_id if state == "have" else 0,
            "added": _iso(-len(movies) * 9 - 3),
            "images": _images(len(movies) + 1, blank=title == "Saltmarsh"),
        }
        if status == "released":
            movie["inCinemas"] = f"{year}-03-14T00:00:00Z"
            movie["digitalRelease"] = f"{year}-07-01T00:00:00Z"
        elif status == "inCinemas":
            movie["inCinemas"] = _iso(-12)
            movie["digitalRelease"] = _iso(48)
        if collection:
            movie["collection"] = collection
        movies.append(movie)

    for number, (title, monitored, members) in enumerate(_COLLECTIONS, start=1):
        collection_id = 900000 + number
        ref = {"title": title, "tmdbId": collection_id}
        rows = []
        for position, (name, year, status, state) in enumerate(members, start=1):
            tmdb_id = number * 1000 + position
            tracked = state not in ("absent", "excluded")
            rows.append(
                {
                    "tmdbId": tmdb_id,
                    "imdbId": f"tt9{tmdb_id:06}",
                    "title": name,
                    "sortTitle": name.lower().removeprefix("the "),
                    "year": year,
                    "status": status,
                    "isExisting": tracked,
                    "isExcluded": state == "excluded",
                }
            )
            if tracked:
                add_movie(name, year, status, state, tmdb_id, ref)
        collections.append(
            {
                "id": number,
                "title": title,
                "sortTitle": title.lower().removeprefix("the "),
                "tmdbId": collection_id,
                "monitored": monitored,
                "missingMovies": sum(not r["isExisting"] and not r["isExcluded"] for r in rows),
                "movies": rows,
            }
        )
    for position, (title, year, status, state) in enumerate(_LOOSE_MOVIES, start=1):
        add_movie(title, year, status, state, 50000 + position)

    ids = {movie["title"]: movie["id"] for movie in movies}
    queue = [
        {
            "id": 1,
            "movieId": ids["Saltmarsh Rising"],
            "status": "downloading",
            "trackedDownloadStatus": "ok",
            "trackedDownloadState": "downloading",
        },
        {
            "id": 2,
            "movieId": ids["The Long Way to Marrow"],
            "status": "completed",
            "trackedDownloadStatus": "warning",
            "trackedDownloadState": "importBlocked",
            "statusMessages": [
                {
                    "title": "The.Long.Way.to.Marrow.2017",
                    "messages": ["Movie title mismatch, manual import required"],
                }
            ],
        },
    ]
    return {"movies": movies, "collections": collections, "queue": queue}


# title, monitored, status, type, runtime, seasons {number: (episodes, first aired days ago)}
_SERIES = [
    ("Harbor Lights", True, "continuing", "standard", 45, {1: (10, 760), 2: (10, 395), 3: (8, 30)}),
    ("Pocket Planet Pals", True, "ended", "standard", 12, {0: (2, 900), 1: (20, 1100)}),
    ("The Night Ledger", True, "ended", "standard", 52, {1: (6, 2200), 2: (6, 1800)}),
    ("Workshop Weekly", True, "continuing", "daily", 25, {2026: (12, 80)}),
    ("Skyforge Academy", True, "continuing", "anime", 24, {1: (24, 500), 2: (12, 60)}),
    ("Kettle & Crumb", True, "ended", "standard", 28, {1: (8, 1500)}),
    (
        "Old Quarry Road",
        False,
        "ended",
        "standard",
        42,
        {n: (22, 6500 - n * 365) for n in range(1, 6)},
    ),
    ("Field Notes from Nowhere", True, "continuing", "standard", 18, {1: (15, 300)}),
]
# (series, season, episode) without a file, beyond the ones that have not aired
_MISSING = {
    ("Pocket Planet Pals", 0, 2),
    ("Pocket Planet Pals", 1, 7),
    ("Pocket Planet Pals", 1, 13),
    ("Pocket Planet Pals", 1, 14),
    ("The Night Ledger", 2, 6),
    ("Workshop Weekly", 2026, 4),
    ("Workshop Weekly", 2026, 9),
    ("Skyforge Academy", 1, 18),
    ("Skyforge Academy", 2, 3),
    ("Harbor Lights", 2, 5),
    ("Harbor Lights", 3, 3),
    ("Field Notes from Nowhere", 1, 2),
    ("Field Notes from Nowhere", 1, 8),
    ("Field Notes from Nowhere", 1, 11),
} | {("Old Quarry Road", s, e) for s in (3, 4, 5) for e in range(1, 23)}
_UNMONITORED = {("Field Notes from Nowhere", 1, 2), ("Pocket Planet Pals", 0, 2)}
_WITHOUT_TVDB = {("Field Notes from Nowhere", 1, 11)}
_TITLES = {
    ("Pocket Planet Pals", 1, 7): "Milo and the Very Tall Ladder",
    ("Pocket Planet Pals", 1, 13): "The Great Puddle Rescue (Part 1)",
    ("Pocket Planet Pals", 1, 14): "The Great Puddle Rescue (Part 2)",
    ("Pocket Planet Pals", 0, 2): "Winter Sing-Along Special",
    ("The Night Ledger", 2, 6): "Balance Carried Forward",
    ("Workshop Weekly", 2026, 4): "Dovetails Without Tears",
    ("Workshop Weekly", 2026, 9): "Ask Us Anything About Glue",
    ("Skyforge Academy", 1, 18): "The Anvil Remembers",
    ("Skyforge Academy", 2, 3): "Trial by Thunder",
    ("Harbor Lights", 2, 5): "Low Tide",
    ("Harbor Lights", 3, 3): "The Ferryman's Daughter",
    ("Field Notes from Nowhere", 1, 2): "A Bridge to Nothing",
    ("Field Notes from Nowhere", 1, 8): "The Town That Moved",
    ("Field Notes from Nowhere", 1, 11): "Mile Marker Zero",
}


def sonarr_library() -> dict:
    series_rows, episodes, by_place = [], {}, {}
    next_id = 1
    for number, (title, monitored, status, kind, runtime, seasons) in enumerate(_SERIES, start=1):
        rows = []
        absolute = 0
        for season, (count, first_aired) in seasons.items():
            for episode in range(1, count + 1):
                place = (title, season, episode)
                aired = -first_aired + (episode - 1) * 7
                row = {
                    "id": next_id,
                    "seriesId": number,
                    "tvdbId": 0 if place in _WITHOUT_TVDB else 7_000_000 + next_id,
                    "seasonNumber": season,
                    "episodeNumber": episode,
                    "title": _TITLES.get(place, f"Chapter {episode}"),
                    "airDateUtc": _iso(aired),
                    "runtime": runtime,
                    "hasFile": aired < 0 and place not in _MISSING,
                    "monitored": monitored and place not in _UNMONITORED,
                }
                if kind == "anime" and season > 0:
                    absolute += 1
                    row["absoluteEpisodeNumber"] = absolute
                rows.append(row)
                by_place[place] = next_id
                next_id += 1
        if title == "Harbor Lights":  # announced, no date: Sonarr omits the field
            del rows[-1]["airDateUtc"]
            rows[-1]["title"] = "TBA"
        episodes[number] = rows
        series_rows.append(
            {
                "id": number,
                "title": title,
                "sortTitle": title.lower().removeprefix("the "),
                "tvdbId": 400_000 + number,
                "titleSlug": title.lower().replace(" ", "-"),
                "monitored": monitored,
                "status": status,
                "seriesType": kind,
                "year": (datetime.now(UTC) - timedelta(days=max(seasons.values())[1])).year,
                "added": _iso(-number * 20),
                "images": _images(number, blank=title == "Kettle & Crumb"),
                "runtime": runtime,
                "statistics": {"totalEpisodeCount": len(rows)},
            }
        )
    queue = [
        {
            "id": 1,
            "seriesId": 1,
            "episodeId": by_place[("Harbor Lights", 3, 3)],
            "status": "downloading",
            "trackedDownloadStatus": "ok",
            "trackedDownloadState": "downloading",
        },
        {
            "id": 2,
            "seriesId": 5,
            "episodeId": by_place[("Skyforge Academy", 2, 3)],
            "status": "failed",
            "trackedDownloadStatus": "error",
            "trackedDownloadState": "failedPending",
            "errorMessage": "Unpacking failed, archive is damaged",
        },
        {"id": 3, "status": "downloading"},  # unknown series
    ]
    return {"series": series_rows, "episodes": episodes, "queue": queue}
