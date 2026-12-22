"""Settings shared by streams come out as they did in Stream Harvestarr."""

import json
from pathlib import Path

import pytest

from harvestarr.core.settings import Settings
from harvestarr.database.models import Stream, StreamService
from harvestarr.streaming.config import GROUPS, origin, resolve

RECORDED = json.loads(
    (Path(__file__).parents[1] / "fixtures/stream_harvestarr_services.json").read_text()
)
DEFAULTS = {
    "sonarr_replace": "",
    "site_replace": "",
    "strict_parts": False,
    "channel_search": False,
    "subtitles": [],
    "auto_subtitles": False,
    "oldest_first": True,
    "offset_minutes": 0,
}


@pytest.mark.parametrize("row", RECORDED["merged"])
def test_services_merge_like_the_original(row):
    values = {key: value for key, value in RECORDED["service"].items() if key != "url"}
    service = StreamService(**DEFAULTS, url=row["service_url"] or None, **values)
    inherit = [name for name, fields in GROUPS.items() if not set(fields) & set(row["own"])]
    config = resolve(Stream(**DEFAULTS, url=row["url"], inherit=inherit, **row["own"]), service)
    expected = row["result"]
    if origin(expected["url"]) is None:
        assert origin(config.url) is None  # of no use to either
        return
    assert config.url == expected["url"]
    assert config.format == expected["format"]
    assert config.access.username == expected["username"]
    assert config.access.password == expected["password"]
    assert config.access.cookies_file == expected["cookies_file"]


def test_without_a_service_everything_is_its_own():
    stream = Stream(**DEFAULTS | {"oldest_first": False}, url="https://a.example/", inherit=[])
    config = resolve(stream, None)
    assert (config.url, config.oldest_first, config.subtitles) == ("https://a.example/", False, ())


@pytest.mark.parametrize("value", ["harbor lights", "tvdb-series:", "tvdb-series:1;2", ","])
def test_a_limit_that_makes_no_sense_stops_the_start(value):
    with pytest.raises(ValueError, match="series"):
        Settings(import_series=value)


def test_a_limit_on_series():
    assert Settings().import_series_set == frozenset()
    found = Settings(import_series="tvdb-series:1, sonarr-series:2").import_series_set
    assert found == {"tvdb-series:1", "sonarr-series:2"}
