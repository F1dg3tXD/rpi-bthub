import ast
import asyncio
import importlib.util
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAYLOAD = os.path.join(ROOT, "image/root")
VENDOR = os.path.join(ROOT, "vendor/bthidhub")
PATCH = os.path.join(ROOT, "build/patches/unlock-web.patch")
INSTALL_SCRIPT = os.path.join(ROOT, "build/install-bthidhub.sh")
APPLY_SCRIPT = os.path.join(ROOT, "build/apply_payload.py")
IMAGER_SHIM = os.path.join(PAYLOAD, "usr", "lib",
                           "raspberrypi-sys-mods", "imager_custom")


def payload_path(*parts):
    return os.path.join(PAYLOAD, *parts)


class ConfigFilesTests(unittest.TestCase):
    def test_wpa_supplicant_is_open_access_point(self):
        path = payload_path("etc", "wpa_supplicant", "wpa_supplicant.conf")
        text = open(path, encoding="utf-8").read()
        lines = [line.strip() for line in text.splitlines()
                 if line.strip() and not line.lstrip().startswith("#")]
        self.assertIn('ssid="pi400kb"', lines)
        self.assertIn("mode=2", lines)
        self.assertIn("key_mgmt=NONE", lines)
        self.assertFalse(any(line.startswith("psk=") for line in lines))
        self.assertTrue(any(line.lstrip().startswith("# psk=")
                            for line in text.splitlines()))
        self.assertIn("ctrl_interface=", text)
        self.assertTrue(any(line.startswith("country=") for line in lines))

    def test_dnsmasq_config_matches_access_point(self):
        path = payload_path("etc", "bthidhub-wifi", "dnsmasq.conf")
        text = open(path, encoding="utf-8").read()
        self.assertIn("interface=wlan0", text)
        self.assertIn("bind-dynamic", text)
        self.assertIn("dhcp-range=10.42.0.10,10.42.0.100,255.255.255.0",
                      text)
        self.assertIn("dhcp-option=option:router,10.42.0.1", text)

    def test_networkmanager_leaves_wlan0_alone(self):
        path = payload_path("etc", "NetworkManager", "conf.d",
                            "99-bthidhub-wifi.conf")
        text = open(path, encoding="utf-8").read()
        self.assertIn("unmanaged-devices=interface-name:wlan0", text)

    def test_wifi_gate_service(self):
        path = payload_path("etc", "systemd", "system",
                            "bthidhub-wifi.service")
        text = open(path, encoding="utf-8").read()
        self.assertIn(
            "ExecStart=/usr/bin/python3 /usr/local/lib/bthidhub-wifi/wifi_gate.py",
            text)
        self.assertIn("Fn+Super+Tab", text)
        self.assertIn("After=local-fs.target\n", text)
        self.assertNotIn("bluetooth.service", text)
        self.assertNotIn("After=multi-user.target", text)
        self.assertIn("Restart=always", text)
        self.assertIn("WantedBy=multi-user.target", text)
        self.assertTrue(os.path.isfile(payload_path(
            "usr", "local", "lib", "bthidhub-wifi", "wifi_gate.py")))

    def test_wifi_config_service_uses_wifi_config_helper(self):
        path = payload_path("etc", "systemd", "system",
                            "bthidhub-wifi-config.service")
        text = open(path, encoding="utf-8").read()
        self.assertIn("ConditionPathExists=/boot/firmware/wpa_supplicant.conf",
                      text)
        self.assertIn("Before=bthidhub-wifi.service", text)
        self.assertIn("RemainAfterExit=yes", text)
        self.assertIn("ExecStart=/usr/bin/python3 /usr/local/lib/bthidhub-wifi/"
                      "wifi_config.py", text)
        self.assertTrue(os.path.isfile(payload_path(
            "usr", "local", "lib", "bthidhub-wifi", "wifi_config.py")))

    def test_remapper_launcher_payload(self):
        path = payload_path("usr", "local", "bin", "bthidhub-remapper")
        self.assertTrue(os.path.isfile(path))
        self.assertTrue(os.access(path, os.X_OK))
        text = open(path, encoding="utf-8").read()
        self.assertIn("getent passwd 1000", text)
        self.assertIn('cd "$HOMEDIR/bthidhub"', text)
        self.assertIn("exec /usr/bin/python3 remapper.py", text)

    def test_adapted_remapper_unit_payload(self):
        path = payload_path("lib", "systemd", "system", "remapper.service")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o644)
        text = open(path, encoding="utf-8").read()
        self.assertIn("ExecStart=/usr/local/bin/bthidhub-remapper", text)
        self.assertIn("WorkingDirectory=/", text)
        self.assertIn("After=local-fs.target\n", text)
        self.assertNotIn("After=multi-user.target", text)
        self.assertIn(
            "ExecStartPost=-/usr/bin/bash -c 'if [ -e "
            "/sys/class/leds/ACT/trigger ]; then echo none > "
            "/sys/class/leds/ACT/trigger; fi'", text)
        self.assertIn(
            "ExecStopPost=-/usr/bin/bash -c 'if [ -e "
            "/sys/class/leds/ACT/trigger ]; then echo heartbeat > "
            "/sys/class/leds/ACT/trigger; fi'", text)
        self.assertIn("Restart=always", text)
        self.assertIn("RestartSec=2", text)
        self.assertNotIn("/home/pi", text)

    def test_payload_ships_no_pre_applied_imager_files(self):
        names = set()
        for _current, _dirs, files in os.walk(PAYLOAD):
            names.update(files)
        for name in ("firstrun.sh", "custom.toml", "userconf.txt"):
            self.assertNotIn(name, names)


class ImagerCustomShimTests(unittest.TestCase):
    def test_shim_ignores_network_and_ssh_while_keeping_country(self):
        with tempfile.TemporaryDirectory() as temp:
            log = os.path.join(temp, "real.log")
            real = os.path.join(temp, "imager_custom.orig")
            with open(real, "w", encoding="utf-8") as handle:
                handle.write("#!/bin/sh\n"
                             "printf '%s\\n' \"$*\" >> "
                             + shlex.quote(log) + "\n")
            os.chmod(real, 0o755)
            env = dict(os.environ)
            env["BTHIDHUB_IMAGER_CUSTOM_REAL"] = real

            def run(*args):
                return subprocess.run([IMAGER_SHIM] + list(args), env=env,
                                      capture_output=True, text=True)

            self.assertEqual(run("enable_ssh", "-k", "KEY").returncode, 0)
            self.assertEqual(run("import_ssh_id", "user").returncode, 0)
            self.assertFalse(os.path.exists(log))

            result = run("set_wlan", "-h", "-p", "MyAP", "secret", "DE")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(open(log, encoding="utf-8").read(),
                             "set_wlan_country DE\n")
            result = run("set_wlan", "MyAP", "secret", "")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(open(log, encoding="utf-8").read(),
                             "set_wlan_country DE\n")
            result = run("set_wlan", "", "", "NL")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(open(log, encoding="utf-8").read(),
                             "set_wlan_country DE\nset_wlan_country NL\n")
            self.assertNotIn("preconfigured",
                             open(log, encoding="utf-8").read())

            self.assertEqual(run("set_hostname", "hub").returncode, 0)
            self.assertIn("set_hostname hub",
                          open(log, encoding="utf-8").read())

    def test_shim_syntax_and_mode(self):
        self.assertTrue(os.access(IMAGER_SHIM, os.X_OK))
        result = subprocess.run(["sh", "-n", IMAGER_SHIM],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


class WebUnlockPatchTests(unittest.TestCase):
    def test_patch_unlocks_web_without_a_session(self):
        with tempfile.TemporaryDirectory() as temp:
            shutil.copytree(VENDOR, temp, dirs_exist_ok=True)
            result = subprocess.run(
                ["patch", "-p1", "-i", PATCH], cwd=temp,
                capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            patched = os.path.join(temp, "web.py")
            with open(patched, encoding="utf-8") as handle:
                source = handle.read()
            tree = ast.parse(source)
            classes = {node.name: node for node in tree.body
                       if isinstance(node, ast.ClassDef)}
            policy = classes["PiAuthorizationPolicy"]
            methods = {n.name: n for n in policy.body
                       if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
            auth = methods["authorized_userid"]
            returns = [n for n in ast.walk(auth) if isinstance(n, ast.Return)]
            self.assertEqual(len(returns), 1)
            self.assertIsInstance(returns[0].value, ast.Name)
            self.assertEqual(returns[0].value.id, "PI_USER")
            permits = methods["permits"]
            returns = [n for n in ast.walk(permits) if isinstance(n, ast.Return)]
            self.assertEqual(len(returns), 1)
            self.assertIsInstance(returns[0].value, ast.Constant)
            self.assertIs(returns[0].value.value, True)

            identity = classes["PiIdentityPolicy"]
            self.assertEqual([ast.unparse(base) for base in identity.bases],
                             ["SessionIdentityPolicy"])
            identify = next(
                n for n in identity.body
                if isinstance(n, ast.AsyncFunctionDef)
                and n.name == "identify")
            returns = [n for n in ast.walk(identify) if isinstance(n, ast.Return)]
            self.assertEqual(len(returns), 1)
            self.assertIsInstance(returns[0].value, ast.Name)
            self.assertEqual(returns[0].value.id, "PI_USER")
            web_calls = [n.func.id for n in ast.walk(classes["Web"])
                         if isinstance(n, ast.Call)
                         and isinstance(n.func, ast.Name)]
            self.assertIn("PiIdentityPolicy", web_calls)
            self.assertNotIn("SessionIdentityPolicy", web_calls)
            compile(source, patched, "exec")

            class FakeSessionIdentityPolicy:
                async def identify(self, request):
                    return None

                async def remember(self, request, response, identity):
                    pass

                async def forget(self, request, response):
                    pass

            aiohttp = types.ModuleType("aiohttp")
            aiohttp.web = types.SimpleNamespace()
            aiohttp.WSMessage = object()
            session = types.ModuleType("aiohttp_session")
            session.SimpleCookieStorage = object
            session.session_middleware = lambda *args, **kwargs: None
            security = types.ModuleType("aiohttp_security")
            security.check_authorized = object()
            security.is_anonymous = object()
            security.authorized_userid = object()
            security.remember = object()
            security.forget = object()
            security.setup = object()
            security.SessionIdentityPolicy = FakeSessionIdentityPolicy
            security_abc = types.ModuleType("aiohttp_security.abc")
            security_abc.AbstractAuthorizationPolicy = type(
                "AbstractAuthorizationPolicy", (), {})
            password = types.ModuleType("password")
            hid_devices = types.ModuleType("hid_devices")
            hid_devices.HIDDeviceRegistry = type("HIDDeviceRegistry", (), {})
            bluetooth_devices = types.ModuleType("bluetooth_devices")
            bluetooth_devices.BluetoothDeviceRegistry = type(
                "BluetoothDeviceRegistry", (), {})
            stubs = {
                "aiohttp": aiohttp,
                "aiohttp_security": security,
                "aiohttp_security.abc": security_abc,
                "aiohttp_session": session,
                "password": password,
                "hid_devices": hid_devices,
                "bluetooth_devices": bluetooth_devices,
            }
            spec = importlib.util.spec_from_file_location(
                "patched_bthidhub_web_test", patched)
            module = importlib.util.module_from_spec(spec)
            with mock.patch.dict(sys.modules, stubs):
                spec.loader.exec_module(module)

            async def authorise():
                policy = module.PiIdentityPolicy()
                identity = await policy.identify(None)
                self.assertEqual(identity, "pi")
                authz = module.PiAuthorizationPolicy()
                self.assertEqual(await authz.authorized_userid(identity), "pi")
                self.assertTrue(await authz.permits(identity, "use"))

            asyncio.run(authorise())

    def test_patch_rejects_modified_source(self):
        with tempfile.TemporaryDirectory() as temp:
            with open(os.path.join(temp, "web.py"), "w",
                      encoding="utf-8") as handle:
                handle.write("class PiAuthorizationPolicy:\n    pass\n")
            result = subprocess.run(
                ["patch", "-p1", "--dry-run", "-i", PATCH], cwd=temp,
                capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)


class ApplyPayloadTests(unittest.TestCase):
    def test_apply_payload_in_fake_root(self):
        with tempfile.TemporaryDirectory() as temp:
            root = os.path.join(temp, "root")
            os.makedirs(os.path.join(root, "etc/systemd/system/multi-user.target.wants"))
            os.makedirs(os.path.join(root, "etc/systemd/system/sysinit.target.wants"))
            with open(os.path.join(root, "etc/shadow"), "w", encoding="utf-8") as f:
                f.write("root:*:1:0:99999:7:::\npi:!:20000:0:99999:7:::\n")
            os.chmod(os.path.join(root, "etc/shadow"), 0o640)
            imager_custom = os.path.join(
                root, "usr/lib/raspberrypi-sys-mods/imager_custom")
            os.makedirs(os.path.dirname(imager_custom))
            with open(imager_custom, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\necho original\n")
            os.chmod(imager_custom, 0o755)
            with open(os.path.join(root, "etc/hostname"), "w", encoding="utf-8") as f:
                f.write("raspberrypi\n")
            with open(os.path.join(root, "etc/hosts"), "w", encoding="utf-8") as f:
                f.write("127.0.0.1\tlocalhost\n127.0.1.1\traspberrypi\n")
            wants = os.path.join(root, "etc/systemd/system/multi-user.target.wants")
            os.symlink("/lib/systemd/system/userconfig.service",
                       os.path.join(wants, "userconfig.service"))
            os.symlink("/lib/systemd/system/wpa_supplicant.service",
                       os.path.join(wants, "wpa_supplicant.service"))
            os.symlink("/lib/systemd/system/NetworkManager-wait-online.service",
                       os.path.join(wants, "NetworkManager-wait-online.service"))
            os.symlink("/lib/systemd/system/wpa_supplicant.service",
                       os.path.join(root, "etc/systemd/system",
                                    "dbus-fi.w1.wpa_supplicant1.service"))
            password_hash = open(os.path.join(VENDOR, "install", "userconf"),
                                 encoding="utf-8").read().strip().split(":", 1)[1]
            result = subprocess.run(
                [sys.executable, APPLY_SCRIPT, root, PAYLOAD,
                 "--password-hash", password_hash],
                capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

            wpa = os.path.join(root, "etc/wpa_supplicant/wpa_supplicant.conf")
            self.assertEqual(stat.S_IMODE(os.stat(wpa).st_mode), 0o600)
            self.assertIn('ssid="pi400kb"',
                          open(wpa, encoding="utf-8").read())
            self.assertTrue(os.path.islink(os.path.join(
                root, "usr/local/lib/bthidhub-wifi/wifi_gate.py")) is False)

            for unit in ("bthidhub-wifi.service", "bthidhub-wifi-config.service"):
                link = os.path.join(wants, unit)
                self.assertTrue(os.path.islink(link))
                self.assertEqual(os.readlink(link),
                                 "/etc/systemd/system/" + unit)
                self.assertTrue(os.path.isfile(os.path.join(
                    root, "etc/systemd/system", unit)))
            for unit in ("userconfig.service", "systemd-firstboot.service",
                         "NetworkManager-wait-online.service",
                         "wpa_supplicant.service"):
                mask = os.path.join(root, "etc/systemd/system", unit)
                self.assertTrue(os.path.islink(mask), unit)
                self.assertEqual(os.readlink(mask), "/dev/null", unit)
                self.assertFalse(os.path.lexists(os.path.join(wants, unit)))
            self.assertFalse(os.path.lexists(os.path.join(
                root, "etc/systemd/system",
                "dbus-fi.w1.wpa_supplicant1.service")))

            shadow = open(os.path.join(root, "etc/shadow"),
                          encoding="utf-8").read()
            pi_line = [l for l in shadow.splitlines() if l.startswith("pi:")][0]
            self.assertEqual(pi_line.split(":")[1], password_hash)
            self.assertEqual(stat.S_IMODE(os.stat(
                os.path.join(root, "etc/shadow")).st_mode), 0o640)
            self.assertEqual(open(os.path.join(root, "etc/hostname"),
                                  encoding="utf-8").read(), "bthidhub\n")
            self.assertIn("127.0.1.1\tbthidhub",
                          open(os.path.join(root, "etc/hosts"),
                               encoding="utf-8").read())
            self.assertEqual(open(imager_custom + ".orig",
                                  encoding="utf-8").read(),
                             "#!/bin/sh\necho original\n")
            self.assertTrue(os.access(imager_custom, os.X_OK))
            self.assertIn("enable_ssh|import_ssh_id",
                          open(imager_custom, encoding="utf-8").read())


class BuildScriptTests(unittest.TestCase):
    def test_install_script_syntax(self):
        result = subprocess.run(["bash", "-n", INSTALL_SCRIPT],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_apt_scripts_syntax(self):
        for name in ("apt-common.sh", "apt-prepare.sh"):
            path = os.path.join(ROOT, "build", name)
            result = subprocess.run(["bash", "-n", path],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, name + ": " + result.stderr)
        common = open(os.path.join(ROOT, "build", "apt-common.sh"),
                      encoding="utf-8").read()
        self.assertIn("APT_PACKAGES=", common)
        self.assertIn("APT_OPTIONS=", common)
        self.assertIn("python3-pip", common)

    def test_install_script_follows_upstream_steps(self):
        text = open(INSTALL_SCRIPT, encoding="utf-8").read()
        text += open(os.path.join(ROOT, "build", "apt-common.sh"),
                     encoding="utf-8").read()
        for expected in (
            "libcairo2-dev", "libdbus-1-dev", "libgirepository1.0-dev",
            "libglib2.0-dev", "libudev-dev", "libical-dev",
            "libreadline-dev", "autoconf", "automake", "libtool",
            "python3-pip", "--break-system-packages",
            "--disable-a2dp --disable-avrcp --disable-network --disable-manpages",
            "config_replacer.py", "sdp_record_template.xml",
            "input.conf", "main.conf", "remapper.service",
            "/mnt/apt-common.sh", "BTHIDHUB_APT_PREFETCHED", "--no-download",
            "ProtectSystem", "PrivateTmp", "Restart=on-failure",
            "127.0.1.1", "bthidhub",
        ):
            self.assertIn(expected, text)

    def test_build_script_syntax_and_pins(self):
        script = os.path.join(ROOT, "build", "build-image.sh")
        result = subprocess.run(["bash", "-n", script],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        text = open(script, encoding="utf-8").read()
        for expected in (
            "2025-05-13-raspios-bookworm-armhf-lite.img.xz",
            "a73d68b618c3ca40190c1aa04005a4dafcf32bc861c36c0d1fc6ddc48a370b6e",
            "1390d45b0a89345b7603956e18ea7bd38d0c4e92",
            "ff0a347c5e0e340cb3fc29419b1640a58d039b6c",
            "proot-v5.5.0-x86_64-static",
            "install-bthidhub.sh",
            "apply_payload.py",
            "fetch_apt_packages.py",
            "apt-prepare.sh",
            "patch_boot.py",
            "make_imager_manifest.py",
            "verify_image.py",
            'for patch_file in "$HERE"/patches/*.patch; do',
        ):
            self.assertIn(expected, text)

    def test_build_script_runs_install_with_qemu(self):
        text = open(os.path.join(ROOT, "build", "build-image.sh"),
                    encoding="utf-8").read()
        self.assertIn('"$PROOT" -0 -r "$ROOTDIR" -q', text)
        self.assertIn("qemu-arm", text)
        self.assertIn("--password-hash", text)

    def test_vendor_bthidhub_license_and_commit(self):
        vendor_doc = open(os.path.join(VENDOR, "VENDOR.md"),
                          encoding="utf-8").read()
        self.assertIn("1390d45b0a89345b7603956e18ea7bd38d0c4e92", vendor_doc)
        self.assertTrue(os.path.isfile(os.path.join(VENDOR, "LICENSE")))
        self.assertTrue(os.path.isfile(os.path.join(VENDOR, "web.py")))


if __name__ == "__main__":
    unittest.main()
