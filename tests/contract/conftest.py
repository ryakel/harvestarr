"""Disposable, real Sonarr, Radarr, Prowlarr and Seerr containers.

Nothing is mounted from the host except the two stubs and an empty staging folder, and every
container and network is removed afterwards. Titles are well-known public ones; their metadata comes
from the same online services the applications always use.
"""

import os
import secrets
import subprocess
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import httpx2
import pytest

IMAGES = {
    "sonarr": os.environ.get("SONARR_IMAGE", "linuxserver/sonarr:4.0.20"),
    "radarr": os.environ.get("RADARR_IMAGE", "linuxserver/radarr:7.0.3"),
    "prowlarr": os.environ.get("PROWLARR_IMAGE", "linuxserver/prowlarr:3.2.1"),
    "seerr": os.environ.get("SEERR_IMAGE", "seerr/seerr:latest"),
}
PORTS = {"sonarr": 8989, "radarr": 7878}
STUB = Path(__file__).with_name("sab_stub.py")
INDEXER_STUB = Path(__file__).with_name("newznab_stub.py")
SEERR_SEED = Path(__file__).with_name("seerr_seed.js")

FIREFLY = 78874  # TVDB. Ended in 2002, so it does not change
BACK_TO_THE_FUTURE = (105, 165, 196)  # TMDB. A finished trilogy
AVATAR_5 = 393209  # TMDB. Not due until 2031
LOOSE_MOVIE = 19185  # TMDB. Night of the Living Dead (1990), in no collection
CASABLANCA = 289  # TMDB. The 1942 film. Added and removed by one test
NOSFERATU = 653  # TMDB. The 1922 film. Likewise


def docker(*args: str) -> str:
    result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=600)  # noqa: S603, S607
    if result.returncode:
        raise RuntimeError(f"docker {args[0]}: {result.stderr.strip()}")
    return result.stdout.strip()


def wait_until(check, what: str, seconds: float = 90):
    deadline = time.monotonic() + seconds
    while True:
        try:
            if result := check():
                return result
        except httpx2.HTTPError, KeyError:
            pass
        if time.monotonic() > deadline:
            raise AssertionError(f"Timed out waiting for {what}")
        time.sleep(1)


class RealApp:
    """A running application, with the write access tests need to set it up."""

    def __init__(
        self,
        kind: str,
        network: str,
        run: str,
        jobs: tuple[str, str, str],
        staging: Path | None = None,
        writable: bool = False,
    ):
        self.kind = kind
        self.api_key = secrets.token_hex(16)
        self.name = f"hv-{run}-{kind}"
        self.stub = f"hv-{run}-{kind}-sab"
        base = f"/{kind}"
        prefix = kind.upper()
        docker(
            "run", "-d", "--name", self.stub, "--network", network,
            "-v", f"{STUB}:/stub.py:ro", "python:3.15-alpine",
            "python", "/stub.py", kind, *jobs,
        )  # fmt: skip
        docker(
            "run", "-d", "--name", self.name, "--network", network,
            "-p", f"127.0.0.1::{PORTS[kind]}",
            "--add-host", "host.docker.internal:host-gateway",
            "-e", f"{prefix}__AUTH__APIKEY={self.api_key}",
            "-e", f"{prefix}__AUTH__METHOD=External",
            "-e", f"{prefix}__SERVER__URLBASE={base}",
            *(["-v", f"{staging}:/staging{'' if writable else ':ro'}"] if staging else []),
            IMAGES[kind],
        )  # fmt: skip
        self.root = f"http://{docker('port', self.name, str(PORTS[kind])).splitlines()[0]}"
        self.url = self.root + base
        self.http = httpx2.Client(
            base_url=f"{self.url}/api/v3/", headers={"X-Api-Key": self.api_key}, timeout=60
        )
        wait_until(lambda: self.http.get("system/status").status_code == 200, f"{kind} to start")

    def call(self, method: str, path: str, **kwargs):
        response = self.http.request(method, path, **kwargs)
        assert response.is_success, f"{method} {path}: {response.status_code} {response.text}"
        return response.json() if response.content else None

    def get(self, path: str, **params):
        return self.call("GET", path, params=params)

    def command(self, name: str, **body) -> None:
        job = self.call("POST", "command", json={"name": name, **body})["id"]
        wait_until(lambda: self.get(f"command/{job}")["status"] == "completed", name)

    def settle(self) -> None:
        """Wait for the refresh that adding something starts. A rescan during it can be lost."""
        busy = ("queued", "started")
        wait_until(
            lambda: not any(c["status"] in busy for c in self.get("command")),
            f"{self.kind} to settle",
        )

    def make_file(self, path: str) -> None:
        folder = path.rsplit("/", 1)[0]
        script = 'mkdir -p "$1" && head -c 2000000 /dev/urandom > "$2" && chmod -R a+rwX "$1"'
        docker("exec", self.name, "sh", "-c", script, "sh", folder, path)

    def add_download_client(self) -> None:
        schema = next(
            item
            for item in self.get("downloadclient/schema")
            if item["implementation"] == "Sabnzbd"
        )
        values = {
            "host": self.stub,
            "port": 8080,
            "apiKey": "stub",
            "tvCategory": self.kind,
            "movieCategory": self.kind,
        }
        for field in schema["fields"]:
            if field["name"] in values:
                field["value"] = values[field["name"]]
        self.call("POST", "downloadclient", json=schema | {"name": "Stub", "enable": True})
        self.command("RefreshMonitoredDownloads")
        wait_until(lambda: self.get("queue")["totalRecords"] == 3, "the queue to fill")


@pytest.fixture(scope="session")
def docker_run():
    run = uuid.uuid4().hex[:8]
    network = f"hv-{run}"
    docker("network", "create", network)
    try:
        yield run, network
    finally:
        names = docker("ps", "-aq", "--filter", f"name=hv-{run}-").split()
        if names:
            docker("rm", "-f", "-v", *names)
        docker("network", "rm", network)


@pytest.fixture(scope="session")
def real_radarr(docker_run, tmp_path_factory):
    run, network = docker_run
    staging = tmp_path_factory.mktemp("staging").resolve()
    staging.chmod(0o755)
    app = RealApp(
        "radarr", network, run,
        (
            "Back.to.the.Future.Part.II.1989.1080p.BluRay.x264-TEST",
            "Avatar.5.2031.1080p.BluRay.x264-TEST",
            "Night.of.the.Living.Dead.1990.1080p.BluRay.x264-TEST",
        ),
        staging,
    )  # fmt: skip
    app.staging = staging
    docker("exec", app.name, "sh", "-c", "mkdir -p /movies && chmod 777 /movies")
    app.call("POST", "rootfolder", json={"path": "/movies"})
    profile = app.get("qualityprofile")[0]["id"]

    def add(tmdb_id: int, monitored: bool = True) -> dict:
        movie = app.get("movie/lookup/tmdb", tmdbId=tmdb_id)
        return app.call(
            "POST", "movie",
            json=movie | {
                "qualityProfileId": profile,
                "rootFolderPath": "/movies",
                "monitored": monitored,
                "minimumAvailability": "announced",
                "addOptions": {"searchForMovie": False, "monitor": "movieOnly"},
            },
        )  # fmt: skip

    owned = add(BACK_TO_THE_FUTURE[0])
    app.settle()
    app.make_file(f"{owned['path']}/Back to the Future (1985) Bluray-1080p.mkv")
    app.command("RescanMovie", movieId=owned["id"])
    wait_until(lambda: app.get(f"movie/{owned['id']}")["hasFile"], "the movie file")
    add(BACK_TO_THE_FUTURE[1])
    add(AVATAR_5)
    add(LOOSE_MOVIE, monitored=False)
    wait_until(
        lambda: any(len(c["movies"]) >= 3 for c in app.get("collection")), "collection members"
    )
    app.add_download_client()
    app.add_movie = add
    return app


class RealProwlarr:
    """Prowlarr with one stub indexer. `url` is how other containers reach it."""

    def __init__(self, network: str, run: str, titles: tuple[str, ...]):
        self.api_key = secrets.token_hex(16)
        self.name = f"hv-{run}-prowlarr"
        self.indexer = f"hv-{run}-indexer"
        docker(
            "run", "-d", "--name", self.indexer, "--network", network,
            "-v", f"{INDEXER_STUB}:/stub.py:ro", "python:3.15-alpine",
            "python", "/stub.py", f"{self.indexer}:8080", *titles,
        )  # fmt: skip
        docker(
            "run", "-d", "--name", self.name, "--network", network,
            "-p", "127.0.0.1::9696",
            "-e", f"PROWLARR__AUTH__APIKEY={self.api_key}",
            "-e", "PROWLARR__AUTH__METHOD=External",
            IMAGES["prowlarr"],
        )  # fmt: skip
        self.url = f"http://{self.name}:9696"
        self.root = f"http://{docker('port', self.name, '9696').splitlines()[0]}"
        http = httpx2.Client(
            base_url=f"{self.root}/api/v1/", headers={"X-Api-Key": self.api_key}, timeout=60
        )
        wait_until(lambda: http.get("system/status").status_code == 200, "prowlarr to start")
        schemas = http.get("indexer/schema").json()
        schema = next(item for item in schemas if item["name"] == "Generic Newznab")
        for field in schema["fields"]:
            if field["name"] == "baseUrl":
                field["value"] = f"http://{self.indexer}:8080"
        profile = http.get("appprofile").json()[0]["id"]
        body = schema | {"name": "Stub", "enable": True, "appProfileId": profile}
        response = http.post("indexer", json=body)
        assert response.is_success, response.text


@pytest.fixture(scope="session")
def real_prowlarr(docker_run):
    run, network = docker_run
    return RealProwlarr(
        network, run,
        (
            "Firefly.S01E06.1080p.BluRay.x264-TEST",
            "Firefly.S01E02.1080p.BluRay.x264-TEST",
            "Casablanca.1942.1080p.BluRay.x264-TEST",
            "Night.of.the.Living.Dead.1990.1080p.BluRay.x264-TEST",
        ),
    )  # fmt: skip


@pytest.fixture(scope="session")
def real_seerr(docker_run):
    """Seerr with a few people and requests. `url` and `api_key` reach it."""
    run, network = docker_run
    name = f"hv-{run}-seerr"
    docker(
        "run", "-d", "--name", name, "--network", network, "-p", "127.0.0.1::5055", IMAGES["seerr"]
    )
    url = f"http://{docker('port', name, '5055').splitlines()[0]}"
    wait_until(lambda: httpx2.get(f"{url}/api/v1/status").status_code == 200, "seerr to start")
    docker("exec", name, "node", "-e", SEERR_SEED.read_text())
    key = "JSON.parse(require('fs').readFileSync('/app/config/settings.json')).main.apiKey"
    return SimpleNamespace(url=url, api_key=docker("exec", name, "node", "-p", key))


@pytest.fixture(scope="session")
def real_sonarr(docker_run, tmp_path_factory):
    run, network = docker_run
    staging = tmp_path_factory.mktemp("staging").resolve()
    staging.chmod(0o755)
    app = RealApp(
        "sonarr", network, run,
        (
            "Firefly.S01E03.1080p.BluRay.x264-TEST",
            "Firefly.S01E04.1080p.BluRay.x264-TEST",
            "Firefly.S01E05.1080p.BluRay.x264-TEST",
        ),
        staging,
    )  # fmt: skip
    app.staging = staging
    docker("exec", app.name, "sh", "-c", "mkdir -p /tv && chmod 777 /tv")
    app.call("POST", "rootfolder", json={"path": "/tv"})
    show = app.get("series/lookup", term=f"tvdb:{FIREFLY}")[0]
    show = app.call(
        "POST", "series",
        json=show | {
            "qualityProfileId": app.get("qualityprofile")[0]["id"],
            "rootFolderPath": "/tv",
            "monitored": True,
            "seasonFolder": True,
            "addOptions": {"monitor": "all", "searchForMissingEpisodes": False},
        },
    )  # fmt: skip
    wait_until(lambda: len(app.get("episode", seriesId=show["id"])) >= 14, "episodes")
    app.settle()
    app.make_file(f"{show['path']}/Season 1/Firefly - S01E01 - Bluray-1080p.mkv")
    app.command("RescanSeries", seriesId=show["id"])

    def episode(number: int) -> dict:
        rows = app.get("episode", seriesId=show["id"])
        return next(e for e in rows if (e["seasonNumber"], e["episodeNumber"]) == (1, number))

    wait_until(lambda: episode(1)["hasFile"], "the episode file")
    unmonitor = {"episodeIds": [episode(2)["id"]], "monitored": False}
    app.call("PUT", "episode/monitor", json=unmonitor)
    app.add_download_client()
    return app
