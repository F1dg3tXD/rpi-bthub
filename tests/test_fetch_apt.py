import hashlib
import importlib.util
import io
import os
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FETCH_PATH = os.path.join(ROOT, "build", "fetch_apt_packages.py")
SPEC = importlib.util.spec_from_file_location("fetch_apt_packages", FETCH_PATH)
FETCH = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FETCH)

SAMPLE = (
    "Reading package lists...\n"
    "The following NEW packages will be installed:\n"
    "  git\n"
    "'http://example.test/pool/git_2.39_armhf.deb' "
    "git_2.39_armhf.deb 12345 MD5Sum:0123456789abcdef0123456789abcdef\n"
    "'http://example.test/pool/all_1_all.deb' "
    "all_1_all.deb 77 SHA256:abcdef\n"
)


class ParseTests(unittest.TestCase):
    def test_parse_uris(self):
        items = FETCH.parse_uris(SAMPLE)
        self.assertEqual(len(items), 2)
        first = items[0]
        self.assertEqual(first["uri"], "http://example.test/pool/git_2.39_armhf.deb")
        self.assertEqual(first["filename"], "git_2.39_armhf.deb")
        self.assertEqual(first["size"], 12345)
        self.assertEqual(first["hash_algo"], "md5")
        self.assertEqual(first["hash_digest"], "0123456789abcdef0123456789abcdef")
        self.assertEqual(items[1]["hash_algo"], "sha256")

    def test_parse_rejects_unsafe_filename(self):
        bad = "'http://example.test/x.deb' ../x.deb 1 MD5Sum:00\n"
        with self.assertRaises(ValueError):
            FETCH.parse_uris(bad)


class DownloadTests(unittest.TestCase):
    def sample(self, data):
        item = FETCH.parse_uris(
            "'http://example.test/pkg.deb' pkg.deb %d MD5Sum:%s\n"
            % (len(data), hashlib.md5(data).hexdigest()))[0]
        return item

    def test_file_matches_checks_size_and_hash(self):
        data = b"package-data"
        with tempfile.TemporaryDirectory() as temp:
            path = os.path.join(temp, "pkg.deb")
            with open(path, "wb") as handle:
                handle.write(data)
            item = self.sample(data)
            self.assertTrue(FETCH.file_matches(path, item))
            item["size"] += 1
            self.assertFalse(FETCH.file_matches(path, item))
            item["size"] -= 1
            item["hash_digest"] = "0" * 32
            self.assertFalse(FETCH.file_matches(path, item))

    def test_download_one_uses_existing_file(self):
        data = b"already-cached"
        item = self.sample(data)
        with tempfile.TemporaryDirectory() as temp:
            with open(os.path.join(temp, "pkg.deb"), "wb") as handle:
                handle.write(data)
            with mock.patch.object(FETCH.urllib.request, "urlopen") as urlopen:
                status, name = FETCH.download_one(item, temp)
            self.assertEqual((status, name), ("cached", "pkg.deb"))
            urlopen.assert_not_called()

    def test_download_one_downloads_and_verifies(self):
        data = b"new-package-data" * 10
        item = self.sample(data)

        class Response(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with tempfile.TemporaryDirectory() as temp:
            with mock.patch.object(FETCH.urllib.request, "urlopen",
                                   return_value=Response(data)):
                status, name = FETCH.download_one(item, temp)
            self.assertEqual((status, name), ("downloaded", "pkg.deb"))
            self.assertEqual(open(os.path.join(temp, "pkg.deb"), "rb").read(),
                             data)
            self.assertEqual(
                [n for n in os.listdir(temp) if n.endswith(".part")], [])


if __name__ == "__main__":
    unittest.main()
