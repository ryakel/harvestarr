"""Is this video the episode? Rules ported unchanged from Stream Harvestarr v1.11.0.

`tests/fixtures/stream_harvestarr_matching.json` records what the original decided. Libraries were
built on those decisions, so a difference is a bug even where it looks like an improvement.
"""

import re
import urllib.parse
from dataclasses import dataclass

# "Part N", in the shapes uploaders use. Broad on purpose: a false positive leaves one episode
# missing, a false negative files a fragment as the whole episode.
_PART = re.compile(
    r"""
    \(\s*(?:part|pt\.?)?\s*\d+\s*(?:[/⧸]\s*\d+)?\s*\)      # (Part 1/5) (Part 1) (1/5)
  | \b(?:part|pt\.?)\s*\d+\s*(?:[/⧸]|\s+o[fr]\s+)\s*\d+    # Part 1 of 2, Pt. 1/17, "1 or 3"
  | \b\d+\s+of\s+\d+\b                                      # 1 of 4
  | \b(?:part|pt\.?)\s*\d+\b                                # Part 2
""",
    re.IGNORECASE | re.VERBOSE,
)

# A collection must never reach the downloader: it would save its first video as the episode.
_COLLECTION_TYPES = ("playlist", "multi_video")
# Checked first, so that watch?v=ID&list=ID still counts as a video.
_VIDEO_URL = re.compile(r"(?:/watch\b|[?&]v=|/shorts/|youtu\.be/|/embed/)", re.IGNORECASE)
_COLLECTION_URL = re.compile(
    r"(?:/playlist\b|[?&]list=|/@[^/]+/|/channel/|/user/|/c/|/results\b|/search\b)", re.IGNORECASE
)
_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}
_TIKTOK_HOSTS = {"tiktok.com", "www.tiktok.com", "m.tiktok.com"}
_CHANNEL_PATH = re.compile(r"/(?:@[^/]+|channel/[^/]+|user/[^/]+|c/[^/]+)")


def _straight_quotes(text: str) -> str:
    return text.translate(str.maketrans("’‘“”", "''\"\""))


def title_pattern(title: str) -> str:
    """A pattern for an episode title that forgives how people type punctuation.

    Only punctuation is optional, never the words inside brackets: otherwise every part of a
    split episode would match the same videos. Numbers are fenced, so "Part 1" isn't "Part 10".
    """
    text = re.escape(re.sub(" +", " ", _straight_quotes(title.upper())))
    text = text.replace("\\ ", "[\\ ]*").replace("\\(", "[\\(]?").replace("\\)", "[\\)]?")
    for mark in ("'", ",", "!", ":"):
        text = text.replace(mark, f"([{mark}]?)")
    text = text.replace("\\.", "([\\.]?)").replace("\\?", "([\\?]?)")
    text = re.sub(r"S\\", r"([']?)S\\\\", text)
    return re.sub(r"(?<![0-9])([0-9]+)", r"(?<![0-9])\1(?![0-9])", text)


def names_a_part(title: str | None) -> bool:
    return bool(title) and _PART.search(title) is not None


@dataclass(frozen=True)
class Rules:
    site: tuple[re.Pattern[str], str] | None = None  # rewrites the site's title first
    require: re.Pattern[str] | None = None  # the site's title must contain this
    allow_parts: bool = True


def matches(site_title: str | None, pattern: str, rules: Rules) -> bool:
    """The only definition of "is this the episode"."""
    if not site_title:
        return False  # can't be verified. A missing episode is better than a wrong one
    # These two read the title as it is, because a rewrite often removes what they look for.
    if rules.require is not None and not rules.require.search(site_title):
        return False
    if not rules.allow_parts and names_a_part(site_title):
        return False
    if rules.site is not None:
        site_title = rules.site[0].sub(rules.site[1], site_title)
    return re.search(pattern, site_title, re.IGNORECASE) is not None


def page_url(entry: dict) -> str | None:
    """The page, not a media stream: options such as the format only apply to a page."""
    return entry.get("webpage_url") or entry.get("url")


def is_single_video(entry: dict) -> bool:
    if entry.get("_type") in _COLLECTION_TYPES or entry.get("entries") is not None:
        return False
    url = page_url(entry) or ""
    if _VIDEO_URL.search(url):
        return True
    parts = _split(url)
    if parts and parts.hostname in _TIKTOK_HOSTS and re.search(r"/video/\d+", parts.path):
        return True
    return not _COLLECTION_URL.search(url)


def is_short(url: str) -> bool:
    return "/shorts/" in url.lower()


def _split(url: str) -> urllib.parse.SplitResult | None:
    try:
        return urllib.parse.urlsplit(url)
    except ValueError:
        return None


def _youtube(url: str) -> urllib.parse.SplitResult | None:
    parts = _split(url)
    if parts and parts.scheme in ("http", "https") and parts.hostname in _YOUTUBE_HOSTS:
        return parts
    return None


def videos_url(url: str) -> str:
    """A bare YouTube channel means its videos tab."""
    parts = _youtube(url)
    path = parts.path.rstrip("/") if parts else ""
    if not _CHANNEL_PATH.fullmatch(path):
        return url
    return parts._replace(path=f"{path}/videos", query="", fragment="").geturl()


def search_url(url: str, query: str) -> str | None:
    """The search page of a YouTube channel, or None for anything else."""
    parts = _youtube(url)
    path = parts.path.rstrip("/").removesuffix("/videos").rstrip("/") if parts else ""
    if not _CHANNEL_PATH.fullmatch(path):
        return None
    encoded = urllib.parse.urlencode({"query": query})
    return parts._replace(path=f"{path}/search", query=encoded, fragment="").geturl()
