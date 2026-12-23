import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "build"))

import image_tree  # noqa: E402


class SnapshotTests(unittest.TestCase):
    def test_changed_detects_files_dirs_links_and_removals(self):
        with tempfile.TemporaryDirectory() as temp:
            root = os.path.join(temp, "root")
            os.makedirs(os.path.join(root, "etc/app"))
            os.makedirs(os.path.join(root, "var/cache/apt"))
            with open(os.path.join(root, "etc/app/a.conf"), "w",
                      encoding="utf-8") as f:
                f.write("one\n")
            with open(os.path.join(root, "etc/remove-me"), "w",
                      encoding="utf-8") as f:
                f.write("bye\n")
            with open(os.path.join(root, "var/cache/apt/junk"), "w",
                      encoding="utf-8") as f:
                f.write("ignored\n")
            os.symlink("/dev/null", os.path.join(root, "etc/mask"))
            before = image_tree.snapshot(root)

            with open(os.path.join(root, "etc/app/a.conf"), "w",
                      encoding="utf-8") as f:
                f.write("two\n")
            os.unlink(os.path.join(root, "etc/remove-me"))
            os.makedirs(os.path.join(root, "etc/newdir"))
            with open(os.path.join(root, "etc/newdir/new.conf"), "w",
                      encoding="utf-8") as f:
                f.write("new\n")
            os.symlink("/etc/app/a.conf", os.path.join(root, "etc/link"))
            os.unlink(os.path.join(root, "etc/mask"))
            with open(os.path.join(root, "var/cache/apt/other"), "w",
                      encoding="utf-8") as f:
                f.write("ignored\n")
            after = image_tree.snapshot(root)

            dirs, files, links, removed = image_tree.changed(before, after)
            self.assertEqual(dirs, ["etc/newdir"])
            self.assertEqual(sorted(files),
                             ["etc/app/a.conf", "etc/newdir/new.conf"])
            self.assertEqual(sorted(links), ["etc/link"])
            self.assertEqual(removed, ["etc/mask", "etc/remove-me"])
            self.assertNotIn("var/cache/apt/junk", before)
            self.assertNotIn("var/cache/apt/junk", after)

    def test_owner_for_home_pi(self):
        self.assertEqual(image_tree.owner_for("home/pi/bthidhub/web.py"),
                         (1000, 1000))
        self.assertEqual(image_tree.owner_for("home/pi"), (1000, 1000))
        self.assertEqual(image_tree.owner_for("home/pizza"), (0, 0))
        self.assertEqual(image_tree.owner_for("etc/shadow"), (0, 0))

    def test_debugfs_escape_quotes_whitespace(self):
        self.assertEqual(image_tree.Debugfs._escape("/etc/hosts"),
                         "/etc/hosts")
        self.assertEqual(
            image_tree.Debugfs._escape("/etc/a b/c (d).tmpl"),
            '"/etc/a b/c (d).tmpl"')

    def test_snapshot_roundtrip_json(self):
        with tempfile.TemporaryDirectory() as temp:
            root = os.path.join(temp, "root")
            os.makedirs(os.path.join(root, "etc"))
            with open(os.path.join(root, "etc/x"), "w", encoding="utf-8") as f:
                f.write("x")
            out = os.path.join(temp, "snap.json")
            self.assertGreaterEqual(image_tree.save_snapshot(root, out), 2)
            data = json.load(open(out, encoding="utf-8"))
            self.assertIn("etc/x", data)
            self.assertEqual(data["etc/x"]["type"], "f")


if __name__ == "__main__":
    unittest.main()
