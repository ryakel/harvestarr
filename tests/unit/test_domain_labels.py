"""Offline domain name contracts for the site allowlist."""

from unittest import TestCase

from harvestarr.streaming.site import check_url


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
            "café.example",
            too_long,
        ):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "plain domain"):
                check_url(f"https://{name}/", ["example"])

    def test_unlisted_domain_is_still_refused(self):
        with self.assertRaisesRegex(ValueError, "not an allowed site"):
            check_url("https://other.example/", ["news.example"])
