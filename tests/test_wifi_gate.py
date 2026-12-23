import importlib.util
import os
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATE_PATH = os.path.join(
    ROOT, "image/root/usr/local/lib/bthidhub-wifi/wifi_gate.py")
SPEC = importlib.util.spec_from_file_location("wifi_gate", GATE_PATH)
GATE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(GATE)


class FakeProcess:
    def __init__(self, returncode=None):
        self.returncode = returncode
        self.terminated = False
        self.killed = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


class AccessPointTests(unittest.TestCase):
    def make_ap(self):
        calls = []
        processes = []

        class FakePopen(FakeProcess):
            def __init__(self, args, **kwargs):
                super().__init__()
                calls.append(("popen", args))
                processes.append(self)

        patches = [
            mock.patch.object(GATE.shutil, "which", side_effect=lambda name: "/" + name),
            mock.patch.object(GATE.os, "makedirs"),
            mock.patch.object(GATE.os.path, "exists", return_value=True),
            mock.patch.object(GATE.time, "sleep"),
            mock.patch.object(GATE, "run",
                              side_effect=lambda args: calls.append(("run", args)) or True),
            mock.patch.object(GATE.subprocess, "Popen", FakePopen),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        return GATE.AccessPoint(), calls, processes

    def test_start_brings_up_access_point(self):
        ap, calls, processes = self.make_ap()
        ap.start()
        self.assertTrue(ap.up)
        self.assertEqual(len(processes), 2)
        runs = [c[1] for c in calls if c[0] == "run"]
        popens = [c[1] for c in calls if c[0] == "popen"]
        self.assertIn(["rfkill", "unblock", "wifi"], runs)
        self.assertIn(["ip", "link", "set", "wlan0", "up"], runs)
        self.assertIn(["ip", "addr", "replace", "10.42.0.1/24", "dev", "wlan0"],
                      runs)
        self.assertIn("-i", popens[0])
        self.assertIn("wlan0", popens[0])
        self.assertIn("-c", popens[0])
        self.assertIn(GATE.WPA_CONF, popens[0])
        self.assertIn("--conf-file=" + GATE.DNSMASQ_CONF, popens[1])

    def test_stop_terminates_processes_and_takes_interface_down(self):
        ap, calls, processes = self.make_ap()
        ap.start()
        calls.clear()
        ap.stop()
        self.assertFalse(ap.up)
        self.assertIsNone(ap.wpa)
        self.assertIsNone(ap.dnsmasq)
        for proc in processes:
            self.assertTrue(proc.terminated)
        runs = [c[1] for c in calls if c[0] == "run"]
        self.assertIn(["ip", "addr", "flush", "dev", "wlan0"], runs)
        self.assertIn(["ip", "link", "set", "wlan0", "down"], runs)
        self.assertIn(["rfkill", "block", "wifi"], runs)

    def test_dead_wpa_supplicant_stops_access_point(self):
        ap, _calls, processes = self.make_ap()
        ap.start()
        processes[0].returncode = 1
        self.assertFalse(ap.check())
        self.assertFalse(ap.up)
        self.assertTrue(processes[1].terminated)

    def test_dead_dnsmasq_stops_access_point(self):
        ap, _calls, processes = self.make_ap()
        ap.start()
        processes[1].returncode = 1
        self.assertFalse(ap.check())
        self.assertFalse(ap.up)
        self.assertTrue(processes[0].terminated)

    def test_wpa_failure_leaves_access_point_down(self):
        ap, _calls, processes = self.make_ap()
        with mock.patch.object(GATE.AccessPoint, "_start_wpa",
                               return_value=False):
            ap.start()
        self.assertFalse(ap.up)
        self.assertEqual(processes, [])

    def test_dnsmasq_start_error_stops_access_point(self):
        ap, _calls, processes = self.make_ap()
        with mock.patch.object(GATE.AccessPoint, "_start_dnsmasq",
                               side_effect=OSError("no dnsmasq")):
            ap.start()
        self.assertFalse(ap.up)
        self.assertIsNone(ap.wpa)
        self.assertTrue(processes[0].terminated)

    def test_wpa_start_error_leaves_access_point_down(self):
        ap, _calls, _processes = self.make_ap()
        with mock.patch.object(GATE.subprocess, "Popen",
                               side_effect=OSError("no wpa_supplicant")):
            ap.start()
        self.assertFalse(ap.up)
        self.assertIsNone(ap.wpa)


class GateTests(unittest.TestCase):
    def make_gate(self):
        ap = mock.MagicMock()
        ap.up = False
        return GATE.Gate(ap), ap

    def test_access_point_is_off_until_toggled(self):
        gate, ap = self.make_gate()
        for _ in range(3):
            gate.step()
        ap.start.assert_not_called()
        ap.stop.assert_not_called()
        ap.check.assert_not_called()

    def test_first_toggle_starts_and_second_toggle_stops(self):
        gate, ap = self.make_gate()

        def start():
            ap.up = True

        def stop():
            ap.up = False

        ap.start.side_effect = start
        ap.stop.side_effect = stop
        gate.request_toggle()
        gate.step()
        self.assertTrue(ap.up)
        ap.start.assert_called_once_with()

        gate.step()
        ap.stop.assert_not_called()
        gate.request_toggle()
        gate.step()
        self.assertFalse(ap.up)
        ap.stop.assert_called_once_with()

        gate.request_toggle()
        gate.step()
        self.assertTrue(ap.up)
        self.assertEqual(ap.start.call_count, 2)

    def test_next_toggle_wins_if_access_point_dies(self):
        gate, ap = self.make_gate()
        ap.start.side_effect = lambda: setattr(ap, "up", True)
        ap.stop.side_effect = lambda: setattr(ap, "up", False)
        ap.check.side_effect = lambda: setattr(ap, "up", False)
        gate.request_toggle()
        gate.step()
        gate.step()
        ap.check.assert_called_once_with()
        self.assertFalse(ap.up)
        gate.request_toggle()
        gate.step()
        self.assertTrue(ap.up)

    def test_two_quick_toggle_requests_are_kept(self):
        gate, ap = self.make_gate()
        ap.start.side_effect = lambda: setattr(ap, "up", True)
        ap.stop.side_effect = lambda: setattr(ap, "up", False)
        gate.request_toggle()
        gate.request_toggle()
        gate.step()
        self.assertTrue(ap.up)
        gate.step()
        self.assertFalse(ap.up)

    def test_sigusr1_is_the_toggle_signal(self):
        with open(GATE_PATH, encoding="utf-8") as handle:
            source = handle.read()
        self.assertIn("signal.SIGUSR1", source)
        self.assertIn("gate.request_toggle()", source)
        self.assertNotIn("Bluetooth", source)
        self.assertNotIn("InputHost1", source)


if __name__ == "__main__":
    unittest.main()
