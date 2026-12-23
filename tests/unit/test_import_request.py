"""Only an import of one file for one item may leave the process."""

import httpx2
import pytest

from harvestarr.integrations.search import _is_import

FILE = {"path": "/s/a.mkv", "quality": {}, "languages": [], "releaseGroup": None, "indexerFlags": 0}
EPISODE = FILE | {"seriesId": 1, "episodeIds": [2], "releaseType": "singleEpisode"}
MOVIE = FILE | {"movieId": 3}


def allowed(files, **changes):
    body = {"name": "ManualImport", "importMode": "copy", "files": files} | changes
    return _is_import(httpx2.Request("POST", "http://app/api/v3/command", json=body))


@pytest.mark.parametrize("file", [EPISODE, MOVIE])
def test_one_file_for_one_item(file):
    assert allowed([file])
    assert not allowed([file], importMode="move")
    assert not allowed([file], extra=True)
    assert not allowed([file, file])
    assert not allowed([])


@pytest.mark.parametrize(
    "file",
    [
        FILE,
        "a",
        MOVIE | {"movieId": "3"},
        MOVIE | {"movieId": True},
        MOVIE | {"movieId": [3]},
        MOVIE | {"movieFileId": 9},
        MOVIE | {"episodeIds": [2]},
        EPISODE | {"movieId": 3},
        EPISODE | {"episodeIds": [2, 3]},
        EPISODE | {"episodeFileId": 9},
    ],
)
def test_anything_else_is_refused(file):
    assert not allowed([file])
