"""Drive the built interface in a real browser, against synthetic applications."""

from types import SimpleNamespace

import pytest
from playwright.sync_api import expect, sync_playwright

from harvestarr.app import DEFAULT_STATIC, create_app
from harvestarr.core.settings import Settings
from harvestarr.streaming.demo import DemoSite

LOGIN = {"username": "owner", "password": "correct horse"}


@pytest.fixture(scope="session")
def chrome():
    if not (DEFAULT_STATIC / "index.html").is_file():
        pytest.fail("Build the interface first: make build")
    expect.set_options(timeout=10_000)
    with sync_playwright() as playwright:
        # The installed Chrome, with a throwaway profile.
        browser = playwright.chromium.launch(channel="chrome")
        yield browser
        browser.close()


@pytest.fixture
def harvestarr(serve, tmp_path):
    """Start a fresh, unconfigured Harvestarr and return its address."""

    def start(**settings) -> str:
        staging = tmp_path / "staging"
        staging.mkdir()
        settings = {"config_dir": tmp_path / "config", "staging_dir": staging} | settings
        return serve(create_app(Settings(**settings), site=DemoSite()))

    return start


@pytest.fixture
def page(chrome):
    context = chrome.new_context(viewport={"width": 1280, "height": 900})
    page = context.new_page()
    problems = []
    page.on("pageerror", lambda error: problems.append(str(error)))

    def on_console(message):
        # The browser logs every refused request, which some tests cause on purpose.
        if message.type == "error" and "Failed to load resource" not in message.text:
            problems.append(message.text)

    page.on("console", on_console)
    yield page
    # A handler may still be answering a request when its test ends.
    page.unroute_all(behavior="ignoreErrors")
    context.close()
    assert problems == []


@pytest.fixture
def library(page, harvestarr, upstream):
    """A signed-in browser with both applications connected and scanned."""
    url = harvestarr()
    api = page.context.request
    assert api.post(f"{url}/api/v1/auth/setup", data=LOGIN).ok
    servers = {kind: upstream(kind) for kind in ("radarr", "sonarr")}
    for kind, server in servers.items():
        body = {"kind": kind, "name": kind.capitalize(), "baseUrl": server.url, "apiKey": "demo"}
        assert api.post(f"{url}/api/v1/application", data=body).ok
    page.goto(f"{url}/system/events")
    expect(page.get_by_text("Success", exact=True)).to_have_count(2, timeout=20_000)
    return SimpleNamespace(url=url, **servers)
