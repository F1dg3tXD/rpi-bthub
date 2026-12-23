import hashlib
import importlib.util
import io
import json
import lzma
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


WIFI_CONFIG = load_module(
    "wifi_config",
    os.path.join(ROOT, "image/root/usr/local/lib/bthidhub-wifi/wifi_config.py"))
MANIFEST = load_module(
    "make_imager_manifest",
    os.path.join(ROOT, "build/make_imager_manifest.py"))
VERIFY = load_module(
    "verify_image", os.path.join(ROOT, "build/verify_image.py"))

BOOT_CONF = """country=GB
ctrl_interface=DIR=/var/run/wpa_supplicant GROUP=netdev
update_config=1

network={
    ssid="pi400kb"
    mode=2
    key_mgmt=NONE
    frequency=2412
}
"""

SECURE_CONF = """country=GB
ctrl_interface=DIR=/var/run/wpa_supplicant GROUP=netdev
update_config=1

network={
    ssid="pi400kb"
    mode=2
    key_mgmt=NONE
    psk="secret-pass"
    frequency=2412
}
"""


class WifiConfigTests(unittest.TestCase):
    def test_country_from_cmdline(self):
        self.assertEqual(
            WIFI_CONFIG.country_from_cmdline(
                "console=tty1 root=/dev/mmcblk0p2 "
                "cfg80211.ieee80211_regdom=DE quiet"),
            "DE")
        self.assertEqual(
            WIFI_CONFIG.country_from_cmdline(
                "cfg80211.ieee80211_regdom=us"), "US")
        self.assertIsNone(WIFI_CONFIG.country_from_cmdline("quiet root=/dev/sda2"))
        self.assertIsNone(
            WIFI_CONFIG.country_from_cmdline("cfg80211.ieee80211_regdom=USA"))
        self.assertIsNone(
            WIFI_CONFIG.country_from_cmdline("cfg80211.ieee80211_regdom="))
        self.assertIsNone(
            WIFI_CONFIG.country_from_cmdline("cfg80211.ieee80211_regdom=1A"))

    def test_with_country_replaces_existing_line(self):
        result = WIFI_CONFIG.with_country(BOOT_CONF, "FR")
        self.assertIn("country=FR\n", result)
        self.assertNotIn("country=GB", result)
        self.assertEqual(result.count("country="), 1)
        self.assertIn('ssid="pi400kb"', result)
        self.assertTrue(result.endswith("\n"))

    def test_with_country_adds_missing_line(self):
        result = WIFI_CONFIG.with_country('ssid="pi400kb"\nmode=2\n', "NL")
        self.assertTrue(result.startswith("country=NL\n"))
        self.assertIn('ssid="pi400kb"', result)

    def test_with_country_removes_duplicate_lines(self):
        text = "country=GB\nnetwork={\n    country=GB\n}\n"
        result = WIFI_CONFIG.with_country(text, "DE")
        self.assertEqual(result.count("country="), 1)
        self.assertIn("country=DE\n", result)

    def test_with_ap_security_keeps_open_network(self):
        self.assertEqual(WIFI_CONFIG.with_ap_security(BOOT_CONF), BOOT_CONF)

    def test_with_ap_security_sets_wpa2_when_psk_active(self):
        result = WIFI_CONFIG.with_ap_security(SECURE_CONF)
        self.assertIn("    key_mgmt=WPA-PSK\n", result)
        self.assertNotIn("key_mgmt=NONE", result)
        self.assertIn("    proto=RSN\n", result)
        self.assertIn('    psk="secret-pass"\n', result)
        self.assertEqual(result.count("proto=RSN"), 1)

    def test_with_ap_security_ignores_commented_psk(self):
        text = BOOT_CONF.replace(
            "    key_mgmt=NONE\n",
            "    key_mgmt=NONE\n    # psk=\"hidden\"\n")
        self.assertEqual(WIFI_CONFIG.with_ap_security(text), text)

    def test_with_ap_security_ignores_empty_psk(self):
        text = SECURE_CONF.replace('psk="secret-pass"', 'psk=""')
        result = WIFI_CONFIG.with_ap_security(text)
        self.assertNotIn("psk=", result)
        self.assertIn("key_mgmt=NONE", result)
        self.assertNotIn("WPA-PSK", result)

    def test_with_ap_security_keeps_existing_wpa2_settings(self):
        text = SECURE_CONF.replace(
            "    key_mgmt=NONE\n",
            "    key_mgmt=WPA-PSK\n    proto=RSN\n")
        self.assertEqual(WIFI_CONFIG.with_ap_security(text), text)

    def test_apply_sets_wpa2_security_from_boot_psk(self):
        with tempfile.TemporaryDirectory() as temp:
            boot = os.path.join(temp, "boot.conf")
            dest = os.path.join(temp, "wpa_supplicant.conf")
            cmdline = os.path.join(temp, "cmdline")
            with open(boot, "w", encoding="utf-8") as handle:
                handle.write(SECURE_CONF)
            with open(cmdline, "w", encoding="utf-8") as handle:
                handle.write("cfg80211.ieee80211_regdom=de\n")
            self.assertTrue(WIFI_CONFIG.apply(boot, dest, cmdline))
            text = open(dest, encoding="utf-8").read()
            self.assertIn("key_mgmt=WPA-PSK\n", text)
            self.assertIn("proto=RSN\n", text)
            self.assertIn('psk="secret-pass"\n', text)
            self.assertIn("country=DE\n", text)
            self.assertNotIn("key_mgmt=NONE", text)
            self.assertEqual(stat.S_IMODE(os.stat(dest).st_mode), 0o600)
            self.assertEqual(open(boot, encoding="utf-8").read(), SECURE_CONF)

    def test_apply_failed_replace_keeps_existing_config(self):
        with tempfile.TemporaryDirectory() as temp:
            boot = os.path.join(temp, "boot.conf")
            dest = os.path.join(temp, "wpa_supplicant.conf")
            with open(boot, "w", encoding="utf-8") as handle:
                handle.write(BOOT_CONF)
            with open(dest, "w", encoding="utf-8") as handle:
                handle.write("old config\n")
            with mock.patch.object(WIFI_CONFIG.os, "replace",
                                   side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    WIFI_CONFIG.apply(boot, dest,
                                      os.path.join(temp, "cmdline"))
            self.assertEqual(open(dest, encoding="utf-8").read(),
                             "old config\n")
            self.assertEqual(sorted(os.listdir(temp)),
                             ["boot.conf", "wpa_supplicant.conf"])

    def test_main_logs_and_returns_zero_on_apply_error(self):
        with mock.patch.object(WIFI_CONFIG, "remove_imager_network_connection",
                               return_value=False), \
                mock.patch.object(WIFI_CONFIG, "apply",
                                  side_effect=OSError("read-only")), \
                mock.patch.object(WIFI_CONFIG.sys, "stderr",
                                  new_callable=io.StringIO) as err:
            self.assertEqual(WIFI_CONFIG.main(), 0)
        self.assertIn("cannot apply", err.getvalue())

    def test_main_logs_when_boot_file_is_missing(self):
        with mock.patch.object(WIFI_CONFIG, "remove_imager_network_connection",
                               return_value=False), \
                mock.patch.object(WIFI_CONFIG, "apply", return_value=False), \
                mock.patch.object(WIFI_CONFIG.sys, "stderr",
                                  new_callable=io.StringIO) as err:
            self.assertEqual(WIFI_CONFIG.main(), 0)
        self.assertIn("not found", err.getvalue())

    def test_remove_imager_network_connection(self):
        with tempfile.TemporaryDirectory() as temp:
            path = os.path.join(temp, "preconfigured.nmconnection")
            self.assertFalse(WIFI_CONFIG.remove_imager_network_connection(path))
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("[connection]\n")
            self.assertTrue(WIFI_CONFIG.remove_imager_network_connection(path))
            self.assertFalse(os.path.exists(path))

    def test_wpa_is_open_ap_check(self):
        self.assertTrue(VERIFY.wpa_is_open_ap(BOOT_CONF))
        self.assertFalse(VERIFY.wpa_is_open_ap(SECURE_CONF))

    def test_apply_copies_boot_file_and_uses_cmdline_country(self):
        with tempfile.TemporaryDirectory() as temp:
            boot = os.path.join(temp, "boot.conf")
            dest = os.path.join(temp, "etc", "wpa_supplicant.conf")
            cmdline = os.path.join(temp, "cmdline")
            with open(boot, "w", encoding="utf-8") as handle:
                handle.write(BOOT_CONF)
            with open(cmdline, "w", encoding="utf-8") as handle:
                handle.write("console=tty1 cfg80211.ieee80211_regdom=de quiet\n")
            self.assertTrue(WIFI_CONFIG.apply(boot, dest, cmdline))
            text = open(dest, encoding="utf-8").read()
            self.assertIn("country=DE\n", text)
            self.assertNotIn("country=GB", text)
            self.assertIn('ssid="pi400kb"', text)
            self.assertEqual(stat.S_IMODE(os.stat(dest).st_mode), 0o600)
            self.assertEqual(open(boot, encoding="utf-8").read(), BOOT_CONF)

    def test_apply_without_cmdline_country_keeps_boot_country(self):
        with tempfile.TemporaryDirectory() as temp:
            boot = os.path.join(temp, "boot.conf")
            dest = os.path.join(temp, "wpa_supplicant.conf")
            cmdline = os.path.join(temp, "cmdline")
            with open(boot, "w", encoding="utf-8") as handle:
                handle.write(BOOT_CONF)
            with open(cmdline, "w", encoding="utf-8") as handle:
                handle.write("console=tty1 quiet\n")
            self.assertTrue(WIFI_CONFIG.apply(boot, dest, cmdline))
            self.assertIn("country=GB\n", open(dest, encoding="utf-8").read())
            self.assertEqual(stat.S_IMODE(os.stat(dest).st_mode), 0o600)

    def test_apply_missing_cmdline_is_not_an_error(self):
        with tempfile.TemporaryDirectory() as temp:
            boot = os.path.join(temp, "boot.conf")
            dest = os.path.join(temp, "wpa_supplicant.conf")
            with open(boot, "w", encoding="utf-8") as handle:
                handle.write(BOOT_CONF)
            self.assertTrue(WIFI_CONFIG.apply(
                boot, dest, os.path.join(temp, "missing-cmdline")))
            self.assertIn("country=GB\n", open(dest, encoding="utf-8").read())

    def test_apply_missing_boot_file_returns_false(self):
        with tempfile.TemporaryDirectory() as temp:
            dest = os.path.join(temp, "wpa_supplicant.conf")
            self.assertFalse(WIFI_CONFIG.apply(
                os.path.join(temp, "missing.conf"), dest,
                os.path.join(temp, "missing-cmdline")))
            self.assertFalse(os.path.exists(dest))

    def test_apply_invalid_country_keeps_boot_country(self):
        with tempfile.TemporaryDirectory() as temp:
            boot = os.path.join(temp, "boot.conf")
            dest = os.path.join(temp, "wpa_supplicant.conf")
            cmdline = os.path.join(temp, "cmdline")
            with open(boot, "w", encoding="utf-8") as handle:
                handle.write(BOOT_CONF)
            with open(cmdline, "w", encoding="utf-8") as handle:
                handle.write("cfg80211.ieee80211_regdom=INVALID\n")
            self.assertTrue(WIFI_CONFIG.apply(boot, dest, cmdline))
            self.assertIn("country=GB\n", open(dest, encoding="utf-8").read())


class ImagerManifestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = b"test disk image content\n" * 1000
        self.image = os.path.join(
            self.temp.name, "rpi400-btkbd-2026-12-22.img")
        with open(self.image, "wb") as handle:
            handle.write(self.data)
        self.xz = self.image + ".xz"
        with lzma.open(self.xz, "wb") as handle:
            handle.write(self.data)
        self.output = os.path.join(
            self.temp.name, "rpi400-btkbd-2026-12-22.rpi-imager-manifest")

    def test_default_output_name(self):
        self.assertEqual(MANIFEST.default_output(self.xz), self.output)
        self.assertEqual(MANIFEST.default_output(self.image), self.output)

    def test_write_manifest_fields_and_check(self):
        MANIFEST.write_manifest(self.xz, self.output)
        with open(self.output, encoding="utf-8") as handle:
            data = json.load(handle)
        entry = data["os_list"][0]
        self.assertEqual(entry["init_format"], "systemd")
        self.assertIn("pi4-32bit", entry["devices"])
        self.assertEqual(entry["url"], Path(self.xz).as_uri())
        self.assertEqual(entry["name"], MANIFEST.NAME)
        self.assertEqual(entry["extract_size"], len(self.data))
        self.assertEqual(entry["extract_sha256"],
                         hashlib.sha256(self.data).hexdigest())
        self.assertEqual(entry["image_download_size"],
                         os.path.getsize(self.xz))
        self.assertEqual(entry["release_date"], "2026-12-22")
        self.assertTrue(entry["icon"].startswith("file://"))
        self.assertTrue(os.path.isfile(os.path.join(
            self.temp.name, "rpi400-btkbd-icon.png")))
        device_tags = set()
        for device in data["imager"]["devices"]:
            device_tags.update(device["tags"])
        for tag in MANIFEST.DEVICES:
            self.assertIn(tag, device_tags)
        self.assertEqual(MANIFEST.check_manifest(self.output), [])

    def test_write_manifest_with_uncompressed_path(self):
        MANIFEST.write_manifest(self.xz, self.output, uncompressed=self.image)
        self.assertEqual(MANIFEST.check_manifest(self.output, self.image), [])

    def test_check_manifest_detects_bad_hash_and_size(self):
        MANIFEST.write_manifest(self.xz, self.output)
        with open(self.output, encoding="utf-8") as handle:
            data = json.load(handle)
        data["os_list"][0]["extract_sha256"] = "0" * 64
        data["os_list"][0]["image_download_size"] += 1
        with open(self.output, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        problems = MANIFEST.check_manifest(self.output)
        text = "\n".join(problems)
        self.assertIn("extract_sha256", text)
        self.assertIn("image_download_size", text)

    def test_check_manifest_detects_missing_image(self):
        MANIFEST.write_manifest(self.xz, self.output)
        os.unlink(self.xz)
        problems = MANIFEST.check_manifest(self.output)
        self.assertTrue(any("missing" in p for p in problems))

    def test_cli_writes_and_checks_manifest(self):
        script = os.path.join(ROOT, "build", "make_imager_manifest.py")
        write = subprocess.run(
            [sys.executable, script, "--image", self.xz, "--output",
             self.output, "--uncompressed", self.image],
            capture_output=True, text=True)
        self.assertEqual(write.returncode, 0, write.stderr)
        check = subprocess.run(
            [sys.executable, script, "--check", self.output,
             "--uncompressed", self.image],
            capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stderr)
        self.assertIn("imager manifest ok", check.stdout)
        bad = subprocess.run(
            [sys.executable, script, "--check", os.path.join(
                self.temp.name, "missing-manifest")],
            capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0)

    def test_write_hosted_manifest_and_check(self):
        image_url = ("https://github.com/example/rpi400_bt/releases/download/"
                     "rpi-bthub-latest/rpi-bthub-latest.img.xz")
        icon_url = ("https://github.com/example/rpi400_bt/releases/download/"
                    "rpi-bthub-latest/rpi400-btkbd-icon.png")
        output = os.path.join(
            self.temp.name, "hosted", "rpi-bthub-latest.rpi-imager-manifest")
        MANIFEST.write_manifest(
            self.xz, output, uncompressed=self.image,
            image_url=image_url, icon_url=icon_url,
            release_date="2026-12-23")
        with open(output, encoding="utf-8") as handle:
            entry = json.load(handle)["os_list"][0]
        self.assertEqual(entry["url"], image_url)
        self.assertEqual(entry["icon"], icon_url)
        self.assertEqual(entry["release_date"], "2026-12-23")
        self.assertEqual(entry["extract_size"], len(self.data))
        self.assertEqual(entry["extract_sha256"],
                         hashlib.sha256(self.data).hexdigest())
        self.assertEqual(entry["image_download_size"],
                         os.path.getsize(self.xz))
        self.assertFalse(os.path.exists(os.path.join(
            self.temp.name, "hosted", MANIFEST.ICON_NAME)))

        self.assertEqual(
            MANIFEST.check_manifest(output, self.image, self.xz), [])
        missing_local = MANIFEST.check_manifest(output)
        self.assertTrue(any("--local-image" in p for p in missing_local))

        with open(output, encoding="utf-8") as handle:
            data = json.load(handle)
        data["os_list"][0]["extract_sha256"] = "0" * 64
        data["os_list"][0]["image_download_size"] += 1
        with open(output, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        problems = MANIFEST.check_manifest(output, self.image, self.xz)
        text = "\n".join(problems)
        self.assertIn("extract_sha256", text)
        self.assertIn("image_download_size", text)

    def test_write_manifest_rejects_non_absolute_urls_and_bad_date(self):
        for kwargs in (
                {"image_url": "myos.img.xz"},
                {"image_url": "file:///tmp/myos.img.xz"},
                {"image_url": "https://"},
                {"icon_url": "/tmp/icon.png"},
                {"icon_url": "ftp://example.com/icon.png"},
                {"release_date": "22-12-2026"},
                {"release_date": "2026-02-30"}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    MANIFEST.write_manifest(
                        self.xz, self.output, uncompressed=self.image,
                        **kwargs)

    def test_check_manifest_rejects_relative_url_and_bad_icon(self):
        MANIFEST.write_manifest(self.xz, self.output, uncompressed=self.image)
        with open(self.output, encoding="utf-8") as handle:
            data = json.load(handle)
        data["os_list"][0]["url"] = "image.img.xz"
        data["os_list"][0]["icon"] = "rpi400-btkbd-icon.png"
        with open(self.output, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        problems = MANIFEST.check_manifest(self.output)
        text = "\n".join(problems)
        self.assertIn("url is not an absolute", text)
        self.assertIn("icon is not an absolute", text)

    def test_check_manifest_requires_valid_release_date(self):
        MANIFEST.write_manifest(self.xz, self.output, uncompressed=self.image)
        with open(self.output, encoding="utf-8") as handle:
            data = json.load(handle)
        del data["os_list"][0]["release_date"]
        with open(self.output, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        problems = MANIFEST.check_manifest(self.output)
        self.assertTrue(any("release_date is missing" in p for p in problems))

        data["os_list"][0]["release_date"] = "2026-02-30"
        with open(self.output, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        problems = MANIFEST.check_manifest(self.output)
        self.assertTrue(any("release date" in p for p in problems))

    def test_cli_writes_and_checks_hosted_manifest(self):
        script = os.path.join(ROOT, "build", "make_imager_manifest.py")
        output = os.path.join(
            self.temp.name, "rpi-bthub-latest.rpi-imager-manifest")
        image_url = ("https://github.com/example/rpi400_bt/releases/download/"
                     "rpi-bthub-latest/rpi-bthub-latest.img.xz")
        icon_url = ("https://github.com/example/rpi400_bt/releases/download/"
                    "rpi-bthub-latest/rpi400-btkbd-icon.png")
        write = subprocess.run(
            [sys.executable, script, "--image", self.xz, "--output", output,
             "--uncompressed", self.image, "--image-url", image_url,
             "--icon-url", icon_url, "--release-date", "2026-12-23"],
            capture_output=True, text=True)
        self.assertEqual(write.returncode, 0, write.stderr)
        check = subprocess.run(
            [sys.executable, script, "--check", output,
             "--uncompressed", self.image, "--local-image", self.xz],
            capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stderr)
        self.assertIn("imager manifest ok", check.stdout)
        missing_local = subprocess.run(
            [sys.executable, script, "--check", output],
            capture_output=True, text=True)
        self.assertNotEqual(missing_local.returncode, 0)
        self.assertIn("--local-image", missing_local.stderr)

    def test_icon_is_png(self):
        icon = os.path.join(ROOT, "build", "rpi400-btkbd-icon.png")
        with open(icon, "rb") as handle:
            self.assertEqual(handle.read(8), b"\x89PNG\r\n\x1a\n")

    def test_build_script_creates_and_checks_manifest(self):
        with open(os.path.join(ROOT, "build", "build-image.sh"),
                  encoding="utf-8") as handle:
            script = handle.read()
        self.assertIn("make_imager_manifest.py", script)
        self.assertIn("--check", script)
        self.assertIn(".rpi-imager-manifest", script)
        check_lines = [line for line in script.splitlines()
                       if "--check" in line]
        self.assertTrue(check_lines)
        self.assertNotIn("--uncompressed", "\n".join(check_lines))

    def test_build_script_allows_image_name_override(self):
        with open(os.path.join(ROOT, "build", "build-image.sh"),
                  encoding="utf-8") as handle:
            script = handle.read()
        self.assertIn('IMAGE_NAME="${IMAGE_NAME:-', script)
        self.assertIn('"$OUT/$IMAGE_NAME.img.xz"', script)
        self.assertIn('"$OUT/$IMAGE_NAME.rpi-imager-manifest"', script)


class ReleaseWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflow_path = os.path.join(
            ROOT, ".github", "workflows", "rpi-bthub-latest.yml")
        with open(self.workflow_path, encoding="utf-8") as handle:
            self.workflow = handle.read()

    def test_workflow_builds_and_publishes_rpi_bthub_latest(self):
        for text in (
                "name: Build rpi-bthub-latest",
                "branches: [ main ]",
                "workflow_dispatch:",
                "contents: write",
                "IMAGE_NAME: rpi-bthub-latest",
                "RELEASE_TAG: rpi-bthub-latest",
                "make check",
                "bash build/build-image.sh",
                "--image-url",
                "--icon-url",
                "--release-date",
                "--local-image",
                "gh release upload",
                "gh release create",
                "--clobber",
                "--notes-file",
                "${RELEASE_BASE}/${IMAGE_NAME}.rpi-imager-manifest",
                "${RELEASE_BASE}/${IMAGE_NAME}.img.xz",
                '"$OUT/$ICON_NAME"'):
            with self.subTest(text=text):
                self.assertIn(text, self.workflow)

    def test_workflow_manifest_points_at_release_assets(self):
        self.assertIn(
            "RELEASE_BASE=\"https://github.com/${GITHUB_REPOSITORY}/releases/"
            "download/${RELEASE_TAG}\"", self.workflow)
        self.assertIn(
            "https://github.com/${GITHUB_REPOSITORY}/releases/download/"
            "${RELEASE_TAG}/${IMAGE_NAME}.rpi-imager-manifest",
            self.workflow)
        self.assertIn("--image-url \"$RELEASE_BASE/$IMAGE_NAME.img.xz\"",
                      self.workflow)
        self.assertIn("--icon-url \"$RELEASE_BASE/$ICON_NAME\"",
                      self.workflow)

    def test_readme_documents_hosted_manifest_and_boot_firmware_support(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as handle:
            readme = handle.read()
        for text in (
                "rpi-bthub-latest",
                "rpi-bthub-latest.rpi-imager-manifest",
                "Use custom URL",
                "/boot/firmware",
                "imager_fixup",
                "GitHub Actions"):
            with self.subTest(text=text):
                self.assertIn(text, readme)

    def test_readme_documents_ignored_imager_network_ssh_and_ap_password(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as handle:
            readme = handle.read()
        for text in (
                "Imager's Wi-Fi network and SSH",
                "ignores both of them",
                "preconfigured.nmconnection",
                'psk="change-me-now"',
                "optional password",
                "WPA2-PSK",
                "proto=RSN"):
            with self.subTest(text=text):
                self.assertIn(text, readme)


class InitramfsCheckTests(unittest.TestCase):
    def test_raw_initramfs_detects_imager_fixup(self):
        self.assertTrue(VERIFY.initramfs_has_imager_fixup(
            b"070701" + b"0" * 100
            + b"scripts/local-bottom/imager_fixup\x00"))
        self.assertFalse(VERIFY.initramfs_has_imager_fixup(
            b"070701" + b"0" * 100 + b"scripts/other\x00"))

    def test_zstd_initramfs_detects_imager_fixup(self):
        try:
            from compression import zstd
        except ImportError:
            self.skipTest("compression.zstd is not available")
        payload = (b"070701" + b"0" * 100
                   + b"scripts/local-bottom/imager_fixup\x00")
        self.assertTrue(VERIFY.initramfs_has_imager_fixup(
            zstd.compress(payload)))
        self.assertFalse(VERIFY.initramfs_has_imager_fixup(
            zstd.compress(b"unrelated payload")))


if __name__ == "__main__":
    unittest.main()
