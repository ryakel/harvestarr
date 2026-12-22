import threading
import time
from types import SimpleNamespace

import pytest
import uvicorn

from devarr.__main__ import create
from harvestarr.database.models import Application
from harvestarr.database.session import make_engine, make_sessions, migrate
from harvestarr.discovery.scan import Scanner
from harvestarr.integrations.client import ArrClient


@pytest.fixture
def serve():
    """Run ASGI applications on real sockets."""
    servers = []

    def start(app) -> str:
        server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        while not server.started:
            assert time.monotonic() < deadline, "server did not start"
            time.sleep(0.01)
        servers.append((server, thread))
        port = server.servers[0].sockets[0].getsockname()[1]
        return f"http://127.0.0.1:{port}"

    yield start
    for server, thread in servers:
        server.should_exit = True
        thread.join(5)


@pytest.fixture
def upstream(serve, tmp_path):
    """Start synthetic applications."""

    def start(kind: str) -> SimpleNamespace:
        app = create(kind, root=str(tmp_path))
        return SimpleNamespace(state=app.state, url=serve(app))

    return start


@pytest.fixture
def sessions(tmp_path):
    engine = make_engine(tmp_path / "test.db")
    migrate(engine)
    yield make_sessions(engine)
    engine.dispose()


@pytest.fixture
def scanner(sessions):
    return Scanner(sessions, lambda app: ArrClient(app.base_url, app.api_key, backoff=0))


@pytest.fixture
def connect(upstream, sessions):
    """Start a synthetic application and register it."""

    def _connect(kind: str):
        server = upstream(kind)
        with sessions.begin() as session:
            app = Application(kind=kind, name=kind, base_url=server.url, api_key="demo")
            session.add(app)
            session.flush()
            server.id = app.id
        return server

    return _connect
