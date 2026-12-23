import importlib.util
import os
import stat
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATE_PATH = os.path.join(
    ROOT, "image/root/usr/local/lib/bthidhub-wifi/wifi_gate.py")
SPEC = importlib.util.spec_from_file_location("wifi_gate", GATE_PATH)
GATE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(GATE)

HOST = "org.bluez.InputHost1"
DEVICE = "org.bluez.Device1"
INPUT = "org.bluez.Input1"


def device_object(host=True, connected=True, input_device=False):
    interfaces = {}
    if host:
        interfaces[HOST] = {"SocketPathCtrl": "/tmp/c", "SocketPathIntr": "/tmp/i"}
    if input_device:
        interfaces[INPUT] = {"SocketPathCtrl": "/tmp/c", "SocketPathIntr": "/tmp/i"}
    if connected is not None:
        interfaces[DEVICE] = {"Connected": connected, "Alias": "Laptop"}
    return interfaces


class HostConnectedTests(unittest.TestCase):
    def test_no_devices(self):
        self.assertFalse(GATE.host_connected({}))

    def test_connected_host_counts(self):
        objects = {"/org/bluez/hci0/dev_AA": device_object(connected=True)}
        self.assertTrue(GATE.host_connected(objects))

    def test_disconnected_host_does_not_count(self):
        objects = {"/org/bluez/hci0/dev_AA": device_object(connected=False)}
        self.assertFalse(GATE.host_connected(objects))

    def test_input_device_is_not_a_host(self):
        objects = {"/org/bluez/hci0/dev_AA": device_object(
            host=False, connected=True, input_device=True)}
        self.assertFalse(GATE.host_connected(objects))

    def test_host_without_device_properties_counts_as_connected(self):
        objects = {"/org/bluez/hci0/dev_AA": device_object(connected=None)}
        self.assertTrue(GATE.host_connected(objects))

    def test_one_connected_host_among_several(self):
        objects = {
            "/org/bluez/hci0/dev_AA": device_object(connected=False),
            "/org/bluez/hci0/dev_BB": device_object(connected=True),
            "/org/bluez/hci0/dev_CC": device_object(
                host=False, connected=True, input_device=True),
        }
        self.assertTrue(GATE.host_connected(objects))


class BluezHostsTests(unittest.TestCase):
    class Manager:
        def __init__(self, objects=None, error=None):
            self.objects = objects or {}
            self.error = error

        def GetManagedObjects(self):
            if self.error:
                raise self.error
            return self.objects

    class Bus:
        def __init__(self, manager):
            self.manager = manager

        def get_proxy(self, service, path, interface):
            return self.manager

    def make_watcher(self, manager):
        watcher = object.__new__(GATE.BluezHosts)
        watcher.bus = self.Bus(manager)
        return watcher

    def test_connected_reads_host_interface(self):
        objects = {"/org/bluez/hci0/dev_AA": device_object(connected=True)}
        self.assertTrue(self.make_watcher(self.Manager(objects)).connected())

    def test_disconnected_and_errors_mean_no_host(self):
        objects = {"/org/bluez/hci0/dev_AA": device_object(connected=False)}
        self.assertFalse(self.make_watcher(self.Manager(objects)).connected())
        watcher = self.make_watcher(self.Manager(error=RuntimeError("no bluez")))
        self.assertFalse(watcher.connected())

    def test_connected_connects_bus_lazily(self):
        objects = {"/org/bluez/hci0/dev_AA": device_object(connected=True)}
        watcher = object.__new__(GATE.BluezHosts)
        watcher.bus = None
        with mock.patch.object(GATE, "new_system_bus",
                               return_value=self.Bus(self.Manager(objects))):
            self.assertTrue(watcher.connected())
        self.assertIsNotNone(watcher.bus)

    def test_bus_creation_error_means_no_host(self):
        watcher = object.__new__(GATE.BluezHosts)
        watcher.bus = None
        with mock.patch.object(GATE, "new_system_bus",
                               side_effect=RuntimeError("no bus")):
            self.assertFalse(watcher.connected())
        self.assertIsNone(watcher.bus)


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


if __name__ == "__main__":
    unittest.main()
