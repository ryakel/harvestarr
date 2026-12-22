"""Finding an episode among a stream's videos."""

import pytest

from harvestarr.streaming.config import StreamConfig
from harvestarr.streaming.site import StreamError, Video
from harvestarr.streaming.videos import Videos, pick


class Site:
    def __init__(self, **lists):
        self.lists = lists
        self.asked = []

    def videos(self, url, access, limit=None):
        self.asked.append((url.rsplit("/", 1)[-1], limit))
        found = self.lists["search" if "query=" in url else "all"]
        if isinstance(found, Exception):
            raise found
        return [Video(f"https://youtu.be/{title}", title) for title in found][:limit]


def stream(**values):
    return StreamConfig("https://www.youtube.com/@show", **values)


def titles(found):
    return [video.title for video in found.videos]


def test_a_list_is_reused_for_a_while():
    now = [0]
    site = Site(all=["Low Tide", "High Tide"])
    videos = Videos(site, lambda: now[0])
    assert titles(videos.find(stream(), "Low Tide")) == ["Low Tide"]
    assert titles(videos.find(stream(), "High Tide")) == ["High Tide"]
    assert len(site.asked) == 1

    now[0] = 1000
    site.lists["all"] = StreamError("offline")
    found = videos.find(stream(), "Low Tide")
    assert titles(found) == ["Low Tide"]
    assert "offline" in found.problem


def test_the_first_failure_is_not_an_empty_list():
    with pytest.raises(StreamError):
        Videos(Site(all=StreamError("offline"))).find(stream(), "Low Tide")


def test_a_channel_search_widens_until_something_matches():
    noise = [f"Noise {number}" for number in range(25)]
    site = Site(search=[*noise, "Low Tide"], all=["Low Tide again"])
    assert titles(Videos(site).find(stream(channel_search=True), "Low Tide")) == ["Low Tide"]
    assert site.asked == [("search?query=Low+Tide", 20), ("search?query=Low+Tide", None)]

    site = Site(search=noise, all=["Low Tide again"])
    found = Videos(site).find(stream(channel_search=True), "Low Tide")
    assert (titles(found), found.checked) == (["Low Tide again"], 25)


def test_rules():
    videos = [Video("https://youtu.be/1", title) for title in ("Show: 5 - Tide (Part 1)", "Tide")]

    def found(title, **rules):
        return [video.title for video in pick(stream(**rules), title, videos)]

    assert len(found("Tide")) == 2
    assert found("Tide", require="show") == ["Show: 5 - Tide (Part 1)"]
    assert found("Tide", strict_parts=True) == ["Tide"]
    assert found("Tide (1)", strict_parts=True, sonarr_match=r"\((\d)\)", sonarr_replace=r"(Part \1)") == ["Show: 5 - Tide (Part 1)"]  # fmt: skip # noqa: E501
    assert found("Show 5", site_match=r": (\d).*", site_replace=r" \1") == [
        "Show: 5 - Tide (Part 1)"
    ]
    assert found("Tide", sonarr_match=".*") == []


def test_the_order_of_a_list_but_not_of_a_search():
    site = Site(all=["Tide 3 new", "Tide 3 old"], search=["Tide 3 best", "Tide 3 worst"])
    videos = Videos(site)
    assert titles(videos.find(stream(), "Tide 3")) == ["Tide 3 old", "Tide 3 new"]
    newest = stream(oldest_first=False)
    assert titles(videos.find(newest, "Tide 3")) == ["Tide 3 new", "Tide 3 old"]
    searched = stream(channel_search=True)
    assert titles(videos.find(searched, "Tide 3")) == ["Tide 3 best", "Tide 3 worst"]
