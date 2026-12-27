"""Offline domain name contracts for the site allowlist."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from harvestarr.streaming.site import DownloadOptions, StreamError, YtDlp, check_url


class DomainLabels(TestCase):
    def test_valid_names_keep_the_original_url(self):
        longest = ".".join(["a" * 63] * 3 + ["b" * 53, "example"])
        self.assertEqual(len(longest), 253)
        for name in ("example", "a.example", "web-2.example", "WWW.EXAMPLE", longest):
            with self.subTest(name=name):
                url = f"https://{name}/watch?q=Summer"
                self.assertEqual(check_url(f" {url} ", ["example"]), url)

    def test_invalid_labels_and_length(self):
        too_long = ".".join(["a" * 63] * 3 + ["b" * 54, "example"])
        self.assertEqual(len(too_long), 254)
        for name in (
            ".example",
            "team..example",
            "-news.example",
            "news-.example",
            "a" * 64 + ".example",
            too_long,
        ):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "plain domain"):
                check_url(f"https://{name}/", ["example"])

    def test_unlisted_domain_is_still_refused(self):
        with self.assertRaisesRegex(ValueError, "not an allowed site"):
            check_url("https://other.example/", ["news.example"])

    def test_plain_domain_forms(self):
        for host in ("news.example.", "news_feed.example", "café.example", "[2001:db8::1]"):
            with self.subTest(host=host), self.assertRaisesRegex(ValueError, "plain domain"):
                check_url(f"https://{host}/watch", ["example"])

        # An ASCII IDNA label is a plain label, still subject to the configured allowlist.
        url = "https://xn--caf-dma.example/watch"
        self.assertEqual(check_url(url, ["example"]), url)
        with self.assertRaisesRegex(ValueError, "not an allowed site"):
            check_url(url, ["news.example"])


class DownloadDestination(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.folder = Path(root)
        self.site = YtDlp(["videos.example"], self.folder / "cookies", self.folder / "cache")
        self.downloader = self.enterContext(patch("harvestarr.streaming.site.yt_dlp.YoutubeDL"))

    def test_refused_address_never_opens_the_downloader(self):
        for host in ("news_feed.videos.example", "other.example", "[v1.videos.example]"):
            with self.subTest(host=host):
                with self.assertRaises(StreamError):
                    self.site.download(
                        f"https://{host}/watch", self.folder, DownloadOptions(), lambda _: None
                    )
                self.downloader.assert_not_called()

    def test_downloader_receives_the_exact_allowed_address(self):
        url = "https://clips.videos.example/watch?v=Sample"
        client = self.downloader.return_value.__enter__.return_value
        client.extract_info.return_value = {"duration": 12}
        duration = self.site.download(url, self.folder, DownloadOptions(), lambda _: None)
        self.assertEqual(duration, 12)
        self.downloader.assert_called_once()
        client.extract_info.assert_called_once_with(url, download=True)
