"""Finding a movie among a stream's videos. Many videos contain a word that is also a title."""

import pytest

from harvestarr.streaming.config import StreamConfig
from harvestarr.streaming.site import Video
from harvestarr.streaming.videos import Movie, pick, plausible

HOUR = 3600


def found(movie, title, duration=None, **settings):
    stream = StreamConfig("https://www.youtube.com/@films", **settings)
    return bool(pick(stream, movie, [Video("https://youtu.be/1", title, duration)]))


@pytest.mark.parametrize(
    ("movie", "title", "expected"),
    [
        (Movie("Glass Harbor", 2024), "Glass Harbor (2024) | Full Movie", True),
        (Movie("Glass Harbor", 2024), "GLASS HARBOR - full movie, restored in 2025", True),
        (Movie("Glass Harbor", 2024), "Glass Harbor", True),
        (Movie("Glass Harbor", 2024), "Glass Harbor (2025)", True),  # sources differ by a year
        (Movie("Glass Harbor", 2024), "Glass Harbor (1961)", False),
        (Movie("Glass Harbor", None), "Glass Harbor (1961)", True),
        (Movie("Up", 2009), "Uplift 2009", False),
        (Movie("Up", 2009), "Setup (2009)", False),
        (Movie("Up", 2009), "Up (2009)", True),
        (Movie("Harbor 2049", 2017), "Harbor 2049 (2017)", True),
        (Movie("Harbor 2049", 2017), "Harbor 2049", True),
        (Movie("Harbor", 1982), "Harbor 2049", False),
        (Movie("1917", 2019), "1917 | Full Movie", True),
        (Movie("Salt & Tide", 1999), "Salt and Tide (1999)", True),
        (Movie("Milo's Ladder", 1999), "Milo\u2019s Ladder (1999)", True),
        (Movie("Harbor", 1999), "Harbor in 1080p", True),
        (Movie(" ", 1999), "Anything", False),
    ],
)
def test_which_titles_match(movie, title, expected):
    assert found(movie, title) is expected


def test_a_trailer_or_a_compilation_is_not_the_movie():
    movie = Movie("Glass Harbor", 2024, runtime=100)
    assert not found(movie, "Glass Harbor (2024)", 150)
    assert not found(movie, "Glass Harbor (2024)", 5 * HOUR)
    assert found(movie, "Glass Harbor (2024)", 96 * 60)
    assert found(movie, "Glass Harbor (2024)", None)  # checked once it is downloaded
    assert plausible(150, None)


def test_the_rules_of_the_stream_apply():
    movie = Movie("Glass Harbor", 2024)
    assert not found(movie, "Glass Harbor", require="full movie")
    assert found(movie, "Glass Harbor FULL MOVIE", require="full movie")
    assert not found(movie, "Glass Harbor (Part 1/5)", strict_parts=True)
    assert found(movie, "Glas Harbour", site_match="Glas Harbour", site_replace="Glass Harbor")
    assert found(movie, "The Harbor", sonarr_match="^Glass", sonarr_replace="The")
    assert not found(movie, "Anything", sonarr_match=".*")
