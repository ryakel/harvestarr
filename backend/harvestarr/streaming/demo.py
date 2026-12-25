"""A make-believe site for demo mode and tests. It never uses the network."""

import subprocess
from collections.abc import Callable
from pathlib import Path

from .config import Access
from .site import DownloadOptions, StreamError, Video

TITLES = (
    "Harbor Lights: Low Tide",
    "Harbor Lights: Low Tide (Part 1/3)",
    "Harbor Lights: Behind the Scenes",
    "Slow Tide Rising | Coastal Music",
    "Harbor Lights - Season 3 Trailer",
    "Glass Harbor (2024) Full Movie",
    "Return to Saltmarsh | Full Movie",
)


class DemoSite:
    seconds = 20
    listed = 45 * 60  # as long as an episode, though making one that long would take a while

    def paused_for(self) -> float:
        return 0

    def videos(self, url: str, access: Access, limit: int | None = None) -> list[Video]:
        return [
            Video(f"https://www.youtube.com/watch?v=demo{number}", title, self.listed)
            for number, title in enumerate(TITLES, start=1)
        ][:limit]

    def lines(self, url: str, options: DownloadOptions) -> int:
        return 720

    def download(
        self,
        url: str,
        folder: Path,
        options: DownloadOptions,
        progress: Callable[[float], None],
    ) -> float:
        """Make a test picture with a tone."""
        progress(0)
        command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=10"]
        command += ["-f", "lavfi", "-i", "sine=frequency=440", "-t", str(self.seconds)]
        command += ["-c:v", "mpeg4", "-c:a", "aac", str(folder / "download.mkv")]
        try:
            subprocess.run(command, check=True, capture_output=True, timeout=120)  # noqa: S603
        except (OSError, subprocess.SubprocessError) as error:
            raise StreamError("ffmpeg is needed to make the demo video") from error
        progress(1)
        return self.seconds
