import asyncio
import importlib.util
import os
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENDOR = os.path.join(ROOT, "vendor/bthidhub")
PATCH_DIR = os.path.join(ROOT, "build/patches")


def patch_paths():
    return [os.path.join(PATCH_DIR, name)
            for name in sorted(os.listdir(PATCH_DIR))
            if name.endswith(".patch")]


def copy_and_patch(dest):
    import shutil
    shutil.copytree(VENDOR, dest, dirs_exist_ok=True)
    for path in patch_paths():
        result = subprocess.run(
            ["patch", "-p1", "--batch", "-i", path], cwd=dest,
            capture_output=True, text=True)
        if result.returncode != 0:
            raise AssertionError("patch %s failed: %s%s"
                                 % (path, result.stdout, result.stderr))


def load_module(name, path, stubs=None):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, stubs or {}):
        spec.loader.exec_module(module)
    return module


class HotkeyDetectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        copy_and_patch(cls.temp.name)
        cls.local = load_module(
            "patched_local_controls_test",
            os.path.join(cls.temp.name, "local_controls.py"))

    def make(self, requires_fn=False):
        return self.local.HotkeyDetector(requires_fn)

    def test_super_tab_toggles_wifi_without_fn(self):
        detector = self.make(requires_fn=False)
        self.assertEqual(detector.feed(self.local.KEY_LEFTMETA, 1), [])
        self.assertEqual(
            detector.feed(self.local.KEY_TAB, 1), ["toggle_wifi"])
        self.assertEqual(detector.feed(self.local.KEY_TAB, 2), [])
        self.assertEqual(detector.feed(self.local.KEY_TAB, 0), [])
        self.assertEqual(detector.feed(self.local.KEY_LEFTMETA, 0), [])
        self.assertEqual(detector.feed(self.local.KEY_LEFTMETA, 1), [])
        self.assertEqual(
            detector.feed(self.local.KEY_TAB, 1), ["toggle_wifi"])

    def test_fn_is_required_when_keyboard_reports_it(self):
        detector = self.make(requires_fn=True)
        detector.feed(self.local.KEY_LEFTMETA, 1)
        self.assertEqual(detector.feed(self.local.KEY_TAB, 1), [])
        self.assertEqual(detector.feed(self.local.KEY_FN, 1),
                         ["toggle_wifi"])
        detector.feed(self.local.KEY_TAB, 0)
        detector.feed(self.local.KEY_FN, 0)
        detector.feed(self.local.KEY_FN, 1)
        self.assertEqual(detector.feed(self.local.KEY_TAB, 1),
                         ["toggle_wifi"])

    def test_fn_super_shift_toggles_pairing_on_release(self):
        detector = self.make(requires_fn=False)
        detector.feed(self.local.KEY_LEFTMETA, 1)
        self.assertEqual(detector.feed(self.local.KEY_LEFTSHIFT, 1), [])
        self.assertEqual(detector.feed(self.local.KEY_LEFTSHIFT, 0),
                         ["toggle_pairing"])
        detector.feed(self.local.KEY_LEFTMETA, 0)
        self.assertEqual(detector.feed(self.local.KEY_RIGHTMETA, 1), [])
        self.assertEqual(detector.feed(self.local.KEY_RIGHTSHIFT, 1), [])
        self.assertEqual(detector.feed(self.local.KEY_RIGHTMETA, 0),
                         ["toggle_pairing"])

    def test_pairing_requires_fn_when_keyboard_reports_it(self):
        detector = self.make(requires_fn=True)
        detector.feed(self.local.KEY_LEFTMETA, 1)
        detector.feed(self.local.KEY_LEFTSHIFT, 1)
        self.assertEqual(detector.feed(self.local.KEY_LEFTSHIFT, 0), [])
        detector.feed(self.local.KEY_FN, 1)
        detector.feed(self.local.KEY_LEFTSHIFT, 1)
        self.assertEqual(detector.feed(self.local.KEY_FN, 0),
                         ["toggle_pairing"])

    def test_super_shift_with_another_key_does_not_toggle_pairing(self):
        detector = self.make(requires_fn=False)
        detector.feed(self.local.KEY_LEFTMETA, 1)
        detector.feed(self.local.KEY_LEFTSHIFT, 1)
        self.assertEqual(detector.feed(4, 1), [])  # KEY_A
        self.assertEqual(detector.feed(4, 0), [])
        self.assertEqual(detector.feed(self.local.KEY_LEFTSHIFT, 0), [])
        self.assertEqual(detector.feed(self.local.KEY_LEFTMETA, 0), [])

    def test_super_shift_tab_is_not_a_hotkey(self):
        detector = self.make(requires_fn=False)
        detector.feed(self.local.KEY_LEFTMETA, 1)
        detector.feed(self.local.KEY_LEFTSHIFT, 1)
        self.assertEqual(detector.feed(self.local.KEY_TAB, 1), [])
        detector.feed(self.local.KEY_TAB, 0)
        self.assertEqual(detector.feed(self.local.KEY_LEFTSHIFT, 0), [])
        self.assertEqual(detector.feed(self.local.KEY_LEFTMETA, 0), [])

    def test_other_modifiers_block_wifi_and_pairing(self):
        detector = self.make(requires_fn=False)
        detector.feed(self.local.KEY_LEFTCTRL, 1)
        detector.feed(self.local.KEY_LEFTMETA, 1)
        self.assertEqual(detector.feed(self.local.KEY_TAB, 1), [])
        detector.feed(self.local.KEY_TAB, 0)
        detector.feed(self.local.KEY_LEFTSHIFT, 1)
        self.assertEqual(detector.feed(self.local.KEY_LEFTSHIFT, 0), [])
        detector.feed(self.local.KEY_LEFTCTRL, 0)
        detector.feed(self.local.KEY_LEFTMETA, 0)
        detector.feed(self.local.KEY_LEFTALT, 1)
        detector.feed(self.local.KEY_LEFTMETA, 1)
        self.assertEqual(detector.feed(self.local.KEY_TAB, 1), [])
        detector.feed(self.local.KEY_TAB, 0)
        detector.feed(self.local.KEY_LEFTSHIFT, 1)
        self.assertEqual(detector.feed(self.local.KEY_LEFTSHIFT, 0), [])
        detector.feed(self.local.KEY_LEFTALT, 0)
        detector.feed(self.local.KEY_LEFTMETA, 0)

    def test_ctrl_during_pairing_chord_blocks_toggle(self):
        detector = self.make(requires_fn=False)
        detector.feed(self.local.KEY_LEFTMETA, 1)
        detector.feed(self.local.KEY_LEFTSHIFT, 1)
        self.assertEqual(detector.feed(self.local.KEY_LEFTCTRL, 1), [])
        detector.feed(self.local.KEY_LEFTCTRL, 0)
        self.assertEqual(detector.feed(self.local.KEY_LEFTSHIFT, 0), [])
        detector.feed(self.local.KEY_LEFTMETA, 0)
        detector.feed(self.local.KEY_LEFTMETA, 1)
        detector.feed(self.local.KEY_LEFTSHIFT, 1)
        self.assertEqual(detector.feed(self.local.KEY_LEFTSHIFT, 0),
                         ["toggle_pairing"])

    def test_key_held_before_pairing_chord_blocks_toggle(self):
        detector = self.make(requires_fn=False)
        detector.feed(4, 1)  # KEY_A held first
        detector.feed(self.local.KEY_LEFTMETA, 1)
        detector.feed(self.local.KEY_LEFTSHIFT, 1)
        self.assertEqual(detector.feed(self.local.KEY_LEFTSHIFT, 0), [])
        detector.feed(self.local.KEY_LEFTMETA, 0)
        detector.feed(4, 0)
        detector.feed(self.local.KEY_LEFTMETA, 1)
        detector.feed(self.local.KEY_LEFTSHIFT, 1)
        self.assertEqual(detector.feed(self.local.KEY_LEFTMETA, 0),
                         ["toggle_pairing"])
        detector.feed(self.local.KEY_LEFTSHIFT, 0)

    def test_alt_held_before_pairing_chord_blocks_toggle(self):
        detector = self.make(requires_fn=True)
        detector.feed(self.local.KEY_LEFTALT, 1)
        detector.feed(self.local.KEY_LEFTMETA, 1)
        detector.feed(self.local.KEY_LEFTSHIFT, 1)
        detector.feed(self.local.KEY_FN, 1)
        self.assertEqual(detector.feed(self.local.KEY_FN, 0), [])
        detector.feed(self.local.KEY_LEFTSHIFT, 0)
        detector.feed(self.local.KEY_LEFTMETA, 0)
        detector.feed(self.local.KEY_LEFTALT, 0)

    def test_empty_chord_is_safe(self):
        detector = self.make(requires_fn=False)
        self.assertEqual(detector.feed(0, 0), [])
        self.assertEqual(detector.feed(15, 1), [])


class KeyboardReportGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        copy_and_patch(cls.temp.name)
        cls.local = load_module(
            "patched_local_controls_gate_test",
            os.path.join(cls.temp.name, "local_controls.py"))

    @staticmethod
    def report(mods=0, keys=()):
        slots = [0] * 6
        for index, key in enumerate(keys):
            slots[index] = key
        return bytes([mods, 0] + slots)

    def test_super_tab_hotkey_is_swallowed(self):
        gate = self.local.KeyboardReportGate()
        gui = 0x08
        tab = self.local.HID_KEY_TAB
        self.assertEqual(gate.process(self.report(gui)), [])
        self.assertEqual(gate.process(self.report(gui, [tab])), [])
        self.assertEqual(gate.process(self.report(gui)), [])
        self.assertEqual(gate.process(self.report(0)), [])
        self.assertEqual(gate.process(self.report(0, [4])),
                         [self.report(0, [4])])

    def test_pairing_chord_is_swallowed(self):
        gate = self.local.KeyboardReportGate()
        gui, shift = 0x08, 0x02
        self.assertEqual(gate.process(self.report(gui)), [])
        self.assertEqual(gate.process(self.report(gui | shift)), [])
        self.assertEqual(gate.process(self.report(gui)), [])
        self.assertEqual(gate.process(self.report(0)), [])
        self.assertEqual(gate.process(self.report(0, [4])),
                         [self.report(0, [4])])

    def test_super_shift_letter_is_forwarded_whole(self):
        gate = self.local.KeyboardReportGate()
        gui, shift = 0x08, 0x02
        super_down = self.report(gui)
        both_down = self.report(gui | shift)
        three_down = self.report(gui | shift, [0x20])
        self.assertEqual(gate.process(super_down), [])
        self.assertEqual(gate.process(both_down), [])
        self.assertEqual(gate.process(three_down),
                         [super_down, both_down, three_down])
        three_up = self.report(gui | shift)
        shift_up = self.report(gui)
        super_up = self.report(0)
        self.assertEqual(gate.process(three_up), [three_up])
        self.assertEqual(gate.process(shift_up), [shift_up])
        self.assertEqual(gate.process(super_up), [super_up])

    def test_shift_letter_is_forwarded_unchanged(self):
        gate = self.local.KeyboardReportGate()
        shift, a_key = 0x02, 0x04
        shift_down = self.report(shift)
        a_down = self.report(shift, [a_key])
        a_up = self.report(shift)
        shift_up = self.report(0)
        self.assertEqual(gate.process(shift_down), [])
        self.assertEqual(gate.process(a_down), [shift_down, a_down])
        self.assertEqual(gate.process(a_up), [a_up])
        self.assertEqual(gate.process(shift_up), [shift_up])

    def test_super_tap_is_forwarded(self):
        gate = self.local.KeyboardReportGate()
        super_down = self.report(0x08)
        super_up = self.report(0)
        self.assertEqual(gate.process(super_down), [])
        self.assertEqual(gate.process(super_up), [super_down, super_up])

    def test_super_shift_tab_is_forwarded(self):
        gate = self.local.KeyboardReportGate()
        gui, shift = 0x08, 0x02
        tab = self.local.HID_KEY_TAB
        super_down = self.report(gui)
        both_down = self.report(gui | shift)
        tab_down = self.report(gui | shift, [tab])
        self.assertEqual(gate.process(super_down), [])
        self.assertEqual(gate.process(both_down), [])
        self.assertEqual(gate.process(tab_down),
                         [super_down, both_down, tab_down])
        self.assertEqual(gate.process(self.report(gui | shift)),
                         [self.report(gui | shift)])
        self.assertEqual(gate.process(self.report(gui)),
                         [self.report(gui)])
        self.assertEqual(gate.process(self.report(0)),
                         [self.report(0)])

    def test_ctrl_combo_is_forwarded(self):
        gate = self.local.KeyboardReportGate()
        ctrl, gui, tab = 0x01, 0x08, self.local.HID_KEY_TAB
        self.assertEqual(gate.process(self.report(ctrl)),
                         [self.report(ctrl)])
        self.assertEqual(gate.process(self.report(ctrl | gui)),
                         [self.report(ctrl | gui)])
        self.assertEqual(gate.process(self.report(ctrl | gui, [tab])),
                         [self.report(ctrl | gui, [tab])])

    def test_non_boot_report_flushes_buffer(self):
        gate = self.local.KeyboardReportGate()
        super_down = self.report(0x08)
        other = bytes([2, 0x80])
        self.assertEqual(gate.process(super_down), [])
        self.assertEqual(gate.process(other), [super_down, other])

    def test_report_id_one_hotkey_is_swallowed(self):
        gate = self.local.KeyboardReportGate()
        gui = 0x08
        tab = self.local.HID_KEY_TAB
        super_down = b"\x01" + self.report(gui)
        tab_down = b"\x01" + self.report(gui, [tab])
        self.assertEqual(gate.process(super_down), [])
        self.assertEqual(gate.process(tab_down), [])
        self.assertEqual(gate.process(b"\x01" + self.report(gui)), [])
        self.assertEqual(gate.process(b"\x01" + self.report(0)), [])
        normal = b"\x01" + self.report(0, [4])
        self.assertEqual(gate.process(normal), [normal])

    def test_report_id_one_letter_is_forwarded(self):
        gate = self.local.KeyboardReportGate()
        shift_down = b"\x01" + self.report(0x02)
        a_down = b"\x01" + self.report(0x02, [4])
        self.assertEqual(gate.process(shift_down), [])
        self.assertEqual(gate.process(a_down), [shift_down, a_down])


class PowerLedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        copy_and_patch(cls.temp.name)
        cls.local = load_module(
            "patched_local_controls_led_test",
            os.path.join(cls.temp.name, "local_controls.py"))

    def make_led(self, name="ACT", trigger="[none] timer heartbeat",
                 brightness="1", max_brightness="1"):
        root = tempfile.mkdtemp(dir=self.temp.name)
        path = os.path.join(root, name)
        os.makedirs(path)
        files = {
            "trigger": trigger + "\n",
            "brightness": brightness + "\n",
            "max_brightness": max_brightness + "\n",
            "delay_on": "0\n",
            "delay_off": "0\n",
        }
        for filename, text in files.items():
            with open(os.path.join(path, filename), "w",
                      encoding="utf-8") as handle:
                handle.write(text)
        return self.local.PowerLed(root=root), path

    def read(self, path, name):
        with open(os.path.join(path, name), encoding="utf-8") as handle:
            return handle.read().strip()

    def test_blink_uses_timer_trigger_and_restores(self):
        led, path = self.make_led()
        self.assertFalse(led.active)
        self.assertTrue(led.blink())
        self.assertTrue(led.active)
        self.assertEqual(self.read(path, "trigger"), "timer")
        self.assertEqual(self.read(path, "delay_on"), "250")
        self.assertEqual(self.read(path, "delay_off"), "250")
        self.assertEqual(self.read(path, "brightness"), "1")
        self.assertTrue(led.blink())
        led.restore()
        self.assertFalse(led.active)
        self.assertEqual(self.read(path, "trigger"), "none")
        self.assertEqual(self.read(path, "brightness"), "1")

    def test_blink_restores_previous_trigger(self):
        led, path = self.make_led(trigger="none [default-on] timer")
        led.blink()
        self.assertEqual(self.read(path, "trigger"), "timer")
        led.restore()
        self.assertEqual(self.read(path, "trigger"), "default-on")

    def test_pwr_led_is_preferred_over_act(self):
        root = tempfile.mkdtemp(dir=self.temp.name)
        for name in ("ACT", "PWR"):
            os.makedirs(os.path.join(root, name))
            with open(os.path.join(root, name, "trigger"), "w",
                      encoding="utf-8") as handle:
                handle.write("[none] timer\n")
        led = self.local.PowerLed(root=root)
        self.assertEqual(led.path.name, "PWR")

    def test_missing_led_is_ignored(self):
        root = tempfile.mkdtemp(dir=self.temp.name)
        led = self.local.PowerLed(root=root)
        self.assertIsNone(led.path)
        self.assertFalse(led.blink())
        led.restore()
        self.assertFalse(led.active)


class LocalControlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        copy_and_patch(cls.temp.name)
        cls.local = load_module(
            "patched_local_controls_actions_test",
            os.path.join(cls.temp.name, "local_controls.py"))

    class FakeAdapter:
        def __init__(self):
            self.discoverable = False
            self.calls = []

        def start_discoverable(self, auto_confirm=False):
            self.calls.append(("start", auto_confirm))
            self.discoverable = True

        def stop_discoverable(self):
            self.calls.append(("stop",))
            self.discoverable = False

    class FakeLed:
        def __init__(self):
            self.active = False
            self.blinks = 0
            self.restores = 0

        def blink(self):
            self.active = True
            self.blinks += 1
            return True

        def restore(self):
            self.active = False
            self.restores += 1

    def make_controls(self):
        adapter = self.FakeAdapter()
        led = self.FakeLed()
        toggles = []
        controls = self.local.LocalControls(
            adapter, None, led=led,
            wifi_toggler=lambda: toggles.append("wifi"))
        return controls, adapter, led, toggles

    def test_wifi_hotkey_calls_toggler(self):
        controls, _adapter, _led, toggles = self.make_controls()
        controls.feed("dev", self.local.KEY_LEFTMETA, 1, False)
        controls.feed("dev", self.local.KEY_TAB, 1, False)
        controls.feed("dev", self.local.KEY_TAB, 0, False)
        controls.feed("dev", self.local.KEY_LEFTMETA, 0, False)
        self.assertEqual(toggles, ["wifi"])

    def test_pairing_hotkey_starts_and_stops_pairing_mode(self):
        controls, adapter, led, _toggles = self.make_controls()
        controls.feed("dev", self.local.KEY_LEFTMETA, 1, False)
        controls.feed("dev", self.local.KEY_LEFTSHIFT, 1, False)
        controls.feed("dev", self.local.KEY_LEFTSHIFT, 0, False)
        controls.feed("dev", self.local.KEY_LEFTMETA, 0, False)
        self.assertEqual(adapter.calls, [("start", True)])
        self.assertEqual(led.blinks, 1)
        self.assertTrue(led.active)

        controls.feed("dev", self.local.KEY_LEFTMETA, 1, False)
        controls.feed("dev", self.local.KEY_LEFTSHIFT, 1, False)
        controls.feed("dev", self.local.KEY_LEFTMETA, 0, False)
        controls.feed("dev", self.local.KEY_LEFTSHIFT, 0, False)
        self.assertEqual(adapter.calls, [("start", True), ("stop",)])
        self.assertEqual(led.restores, 1)
        self.assertFalse(led.active)

    def test_led_stops_when_discoverable_timeout_ends(self):
        controls, adapter, led, _toggles = self.make_controls()
        adapter.start_discoverable(auto_confirm=True)
        self.assertTrue(controls.sync_led())
        self.assertEqual(led.blinks, 1)
        self.assertTrue(controls.sync_led())
        self.assertEqual(led.blinks, 1)
        adapter.discoverable = False
        self.assertFalse(controls.sync_led())
        self.assertEqual(led.restores, 1)
        self.assertFalse(led.active)

    def test_hotkeys_are_separate_for_each_device(self):
        controls, adapter, _led, toggles = self.make_controls()
        controls.feed("a", self.local.KEY_LEFTMETA, 1, False)
        controls.feed("b", self.local.KEY_TAB, 1, False)
        self.assertEqual(toggles, [])
        controls.feed("a", self.local.KEY_TAB, 1, False)
        self.assertEqual(toggles, ["wifi"])
        self.assertEqual(adapter.calls, [])

    def test_missing_adapter_is_ignored(self):
        controls = self.local.LocalControls(None, None, led=self.FakeLed())
        self.assertFalse(controls.toggle_pairing())
        self.assertFalse(controls.sync_led())

    def test_handle_key_uses_installed_controls(self):
        controls, _adapter, _led, toggles = self.make_controls()
        self.local.set_controls(controls)
        try:
            self.local.handle_key("dev", self.local.KEY_LEFTMETA, 1, False)
            self.local.handle_key("dev", self.local.KEY_TAB, 1, False)
        finally:
            self.local.set_controls(None)
        self.assertEqual(toggles, ["wifi"])

    def test_toggle_wifi_signals_service(self):
        controls = self.local.LocalControls(None, None, led=self.FakeLed())
        with mock.patch.object(self.local.subprocess, "Popen") as popen:
            self.local.toggle_wifi()
        popen.assert_called_once()
        args = popen.call_args[0][0]
        self.assertEqual(args[:2], ["systemctl", "kill"])
        self.assertIn("--kill-whom=main", args)
        self.assertIn("--signal=SIGUSR1", args)
        self.assertEqual(args[-1], self.local.WIFI_SERVICE)

    def test_toggle_wifi_handles_missing_systemctl(self):
        with mock.patch.object(self.local.subprocess, "Popen",
                               side_effect=OSError("no systemctl")):
            self.local.toggle_wifi()


class PatchedBthidhubTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        copy_and_patch(cls.temp.name)

    def read(self, name):
        with open(os.path.join(self.temp.name, name),
                  encoding="utf-8") as handle:
            return handle.read()

    def test_all_patches_apply_and_changed_files_compile(self):
        for name in ("adapter.py", "agent.py", "compatibility_device.py",
                     "hid_devices.py", "local_controls.py", "remapper.py",
                     "web.py"):
            path = os.path.join(self.temp.name, name)
            with self.subTest(name=name):
                compile(self.read(name), path, "exec")

    def test_auto_capture_defaults_to_true(self):
        source = self.read("hid_devices.py")
        self.assertIn("return True", source)
        self.assertNotIn(
            '.get(CAPTURE_ELEMENT, False)', source)
        hid_stub = types.ModuleType("watchfiles")
        async def awatch(*args, **kwargs):
            if False:
                yield set()
        hid_stub.awatch = awatch
        bt_stub = types.ModuleType("bluetooth_devices")
        bt_stub.BluetoothDeviceRegistry = type("BluetoothDeviceRegistry", (), {})
        compat_stub = types.ModuleType("compatibility_device")
        compat_stub.CompatibilityModeDevice = type("CompatibilityModeDevice", (), {})
        local_stub = types.ModuleType("local_controls")
        local_stub.KEY_FN = 464
        local_stub.handle_key = lambda *args: None
        evdev_stub = types.ModuleType("evdev")
        evdev_stub.ecodes = types.SimpleNamespace(
            EV_KEY=1, KEY_FN=464, KEY_TAB=15)
        evdev_stub.InputDevice = type("InputDevice", (), {})
        stubs = {
            "watchfiles": hid_stub,
            "bluetooth_devices": bt_stub,
            "compatibility_device": compat_stub,
            "local_controls": local_stub,
            "evdev": evdev_stub,
        }
        module = load_module(
            "patched_hid_devices_test",
            os.path.join(self.temp.name, "hid_devices.py"), stubs)
        registry = object.__new__(module.HIDDeviceRegistry)
        registry.devices_config = {}
        self.assertTrue(registry._HIDDeviceRegistry__is_configured_capturing_device(
            "0003:04D9:0007.0001"))
        registry.devices_config = {"0003:04D9:0007.0001": {"capture": False}}
        self.assertFalse(registry._HIDDeviceRegistry__is_configured_capturing_device(
            "0003:04D9:0007.0001"))
        registry.devices_config = {"0003:04D9:0007.0001": {"capture": True}}
        self.assertTrue(registry._HIDDeviceRegistry__is_configured_capturing_device(
            "0003:04D9:0007.0001"))
        registry.devices = [
            {"id": "0003:04D9:0007.0001", "instance": "a", "name": "Keyboard",
             "hidraw": "hidraw0", "events": [], "compatibility_mode": False},
            {"id": "0003:093A:2510.0002", "instance": "b", "name": "Mouse",
             "hidraw": "hidraw1", "events": [], "compatibility_mode": False},
        ]
        registry.devices_config = {
            "0003:04D9:0007.0001": {"capture": False},
            "0003:093A:2510.0002": {"filter": "no_filter"},
        }
        registry.input_devices = []
        result = registry.get_hid_devices_with_config()
        self.assertFalse(result["devices"][0]["capture"])
        self.assertTrue(result["devices"][1]["capture"])
        self.assertEqual(result["devices"][1]["filter"], "no_filter")

    def test_hotkey_wiring_in_patched_files(self):
        hid = self.read("hid_devices.py")
        self.assertIn("VIRTUAL_KEYBOARD_NAME", hid)
        self.assertIn("self.__start_hotkeys()", hid)
        self.assertIn("event_device.async_read_loop()", hid)
        self.assertIn("local_controls.handle_key(", hid)
        self.assertIn("self.hotkey_gate = local_controls.KeyboardReportGate()",
                      hid)
        self.assertIn("self.hotkey_gate.process(msg)", hid)
        self.assertIn("task.cancel()", hid)
        local = self.read("local_controls.py")
        self.assertIn("class KeyboardReportGate", local)
        compat = self.read("compatibility_device.py")
        self.assertIn("local_controls.handle_key(", compat)
        self.assertIn("KEY_FN", compat)
        remapper = self.read("remapper.py")
        self.assertIn("LocalControls(adapter, loop)", remapper)
        self.assertIn("set_controls(controls)", remapper)
        self.assertIn("controls.start()", remapper)

    def test_adapter_pairing_mode_auto_confirms(self):
        adapter = self.read("adapter.py")
        self.assertIn("self.auto_confirm_pairing = False", adapter)
        self.assertIn("def start_discoverable(self, auto_confirm: bool = False)", adapter)
        self.assertIn("self.auto_confirm_pairing = auto_confirm", adapter)
        self.assertIn("self.agent.set_auto_confirm(auto_confirm)", adapter)
        self.assertIn("self.pairable = True", adapter)
        self.assertIn("self.pairable = False", adapter)
        self.assertIn("self.stop_discoverable()", adapter)
        self.assertIn(
            "self.auto_confirm_pairing = False\n"
            "            if self.agent is not None:\n"
            "                self.agent.set_auto_confirm(False)\n"
            "            self.adapter = None", adapter)
        self.assertIn(
            "if self.discoverable:\n"
            "            # Do not leave stale discoverable/pairable state",
            adapter)
        agent = self.read("agent.py")
        self.assertIn("self.auto_confirm = False", agent)
        self.assertIn("def set_auto_confirm(self, value: bool)", agent)
        self.assertIn('return "0000"', agent)
        self.assertIn("dt.UInt32(0)", agent)
        self.assertIn("if self.auto_confirm:", agent)

    def test_adapter_start_and_stop_discoverable(self):
        class FakeProxy:
            def __init__(self):
                self.Discoverable = False
                self.DiscoverableTimeout = 180
                self.Pairable = False
                self.PairableTimeout = 0

        dasbus = types.ModuleType("dasbus")
        typing_stub = types.ModuleType("dasbus.typing")
        typing_stub.ObjPath = str
        typing_stub.Str = str
        typing_stub.UInt16 = int
        typing_stub.UInt32 = int
        connection = types.ModuleType("dasbus.connection")
        connection.InterfaceProxy = type("InterfaceProxy", (), {})
        connection.SystemMessageBus = type("SystemMessageBus", (), {})
        dasbus.typing = typing_stub
        dasbus.connection = connection
        agent_stub = types.ModuleType("agent")
        agent_stub.Action = dict
        agent_stub.Agent = type("Agent", (), {})
        bt_stub = types.ModuleType("bluetooth_devices")
        bt_stub.BluetoothDeviceRegistry = type("BluetoothDeviceRegistry", (), {})
        bt_stub.INPUT_DEVICE_INTERFACE = "org.bluez.Input1"
        bt_stub.INPUT_HOST_INTERFACE = "org.bluez.InputHost1"
        hid_stub = types.ModuleType("hid_devices")
        hid_stub.HIDDeviceRegistry = type("HIDDeviceRegistry", (), {})
        stubs = {
            "dasbus": dasbus,
            "dasbus.typing": typing_stub,
            "dasbus.connection": connection,
            "agent": agent_stub,
            "bluetooth_devices": bt_stub,
            "hid_devices": hid_stub,
        }
        module = load_module(
            "patched_adapter_test",
            os.path.join(self.temp.name, "adapter.py"), stubs)
        adapter = object.__new__(module.BluetoothAdapter)
        adapter.adapter = FakeProxy()
        adapter.loop = mock.Mock()
        adapter.discoverable_start_time = None
        adapter.auto_confirm_pairing = False
        adapter.agent = mock.Mock()
        with mock.patch.object(module.asyncio, "run_coroutine_threadsafe") as run:
            def close(coro, loop=None):
                coro.close()
                return mock.Mock()
            run.side_effect = close
            adapter.start_discoverable(auto_confirm=True)
            self.assertTrue(adapter.adapter.Discoverable)
            self.assertTrue(adapter.adapter.Pairable)
            self.assertEqual(adapter.adapter.DiscoverableTimeout, 0)
            self.assertEqual(adapter.adapter.PairableTimeout, 0)
            adapter.agent.set_auto_confirm.assert_called_with(True)
            adapter.stop_discoverable()
            self.assertFalse(adapter.adapter.Discoverable)
            self.assertFalse(adapter.adapter.Pairable)
            adapter.agent.set_auto_confirm.assert_called_with(False)

    def test_agent_auto_confirms_when_enabled(self):
        class FakeDevice:
            def __init__(self):
                self.Trusted = False

        fake_device = FakeDevice()

        class FakeBus:
            def get_proxy(self, **kwargs):
                return fake_device

        dasbus = types.ModuleType("dasbus")
        typing_stub = types.ModuleType("dasbus.typing")
        typing_stub.ObjPath = str
        typing_stub.Str = str
        typing_stub.UInt16 = int
        typing_stub.UInt32 = int
        connection = types.ModuleType("dasbus.connection")
        connection.SystemMessageBus = lambda: FakeBus()
        server = types.ModuleType("dasbus.server")
        interface = types.ModuleType("dasbus.server.interface")
        interface.dbus_interface = lambda *args, **kwargs: (lambda cls: cls)
        dasbus.typing = typing_stub
        dasbus.connection = connection
        dasbus.server = server
        server.interface = interface
        stubs = {
            "dasbus": dasbus,
            "dasbus.typing": typing_stub,
            "dasbus.connection": connection,
            "dasbus.server": server,
            "dasbus.server.interface": interface,
        }
        module = load_module(
            "patched_agent_test",
            os.path.join(self.temp.name, "agent.py"), stubs)
        agent = module.Agent()
        actions = []
        agent.set_on_agent_action_handler(actions.append)
        agent.set_auto_confirm(True)
        agent.RequestConfirmation("/org/bluez/hci0/dev_AA", 123456)
        self.assertTrue(fake_device.Trusted)
        self.assertEqual(actions[-1]["action"], "service_autorised")
        self.assertEqual([a for a in actions
                          if a["action"] == "confirm_passkey"], [])
        self.assertEqual(agent.RequestPinCode("/org/bluez/hci0/dev_AA"),
                         "0000")
        self.assertEqual(agent.RequestPasskey("/org/bluez/hci0/dev_AA"), 0)
        agent.RequestAuthorization("/org/bluez/hci0/dev_AA")
        agent.set_auto_confirm(False)
        fake_device.Trusted = False
        agent.RequestConfirmation("/org/bluez/hci0/dev_AA", 123456)
        self.assertFalse(fake_device.Trusted)
        self.assertEqual(actions[-1]["action"], "confirm_passkey")
        self.assertEqual(actions[-1]["passkey"], "123456")


if __name__ == "__main__":
    unittest.main()
