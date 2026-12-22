"""Matching decides exactly what Stream Harvestarr decided."""

import json
import re
from pathlib import Path

import pytest

from harvestarr.streaming.matching import (
    Rules,
    is_single_video,
    matches,
    names_a_part,
    search_url,
    title_pattern,
    videos_url,
)

RECORDED = json.loads(
    (Path(__file__).parents[1] / "fixtures/stream_harvestarr_matching.json").read_text()
)


def rules(recorded: dict) -> Rules:
    site, require = recorded.get("site"), recorded.get("require")
    return Rules(
        site=(re.compile(site[0]), site[1]) if site else None,
        require=re.compile(require, re.IGNORECASE) if require else None,
        allow_parts=recorded.get("allow_parts", True),
    )


@pytest.mark.parametrize("name", RECORDED["rules"])
def test_titles_match_as_before(name):
    for wanted, expected in RECORDED["matches"][name].items():
        found = [
            title
            for title in RECORDED["sites"]
            if matches(title, title_pattern(wanted), rules(RECORDED["rules"][name]))
        ]
        assert found == expected, wanted


def test_parts_and_urls_are_read_as_before():
    assert [t for t in RECORDED["sites"] if names_a_part(t)] == RECORDED["part_marker"]
    for entry, expected in RECORDED["single_video"]:
        assert is_single_video(entry) is expected, entry
    for url, expected in RECORDED["videos_url"]:
        assert videos_url(url) == expected
    for url, expected in RECORDED["search_url"]:
        assert search_url(url, "Low Tide & 'x'") == expected


def test_an_untitled_video_never_matches():
    assert not matches(None, title_pattern("Low Tide"), Rules())
    assert not matches("", "", Rules())
