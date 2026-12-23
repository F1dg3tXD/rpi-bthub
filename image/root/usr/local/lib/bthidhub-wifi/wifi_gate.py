#!/usr/bin/env python3
"""Keep the pairing Wi-Fi on only while no Bluetooth host is connected.

bthidhub's modified BlueZ publishes org.bluez.InputHost1 on the device object
of every connected host.  This service polls that D-Bus object manager once a
second.  While no host is connected it runs wpa_supplicant in access point
mode on wlan0 with /etc/wpa_supplicant/wpa_supplicant.conf, gives wlan0 the
static address 10.42.0.1/24 and runs dnsmasq as DHCP server.  As soon as a
host connects it stops dnsmasq and wpa_supplicant, removes the address and
takes wlan0 and the radio down.  When the host disconnects, the access point
comes back.
"""

import os
import shutil
import signal
import subprocess
import time

INTERFACE = "wlan0"
ADDRESS = "10.42.0.1"
PREFIX = "24"
WPA_CONF = "/etc/wpa_supplicant/wpa_supplicant.conf"
WPA_CTRL_DIR = "/run/wpa_supplicant"
DNSMASQ_CONF = "/etc/bthidhub-wifi/dnsmasq.conf"
HOST_INTERFACE = "org.bluez.InputHost1"
DEVICE_INTERFACE = "org.bluez.Device1"
POLL_SECONDS = 1.0

try:
    from dasbus.typing import unwrap_variant
except ImportError:  # the host tests import this module without dasbus
    def unwrap_variant(value):
        return value


def log(message):
    print("bthidhub-wifi: %s" % message, flush=True)


def _unwrap(value):
    """Unpack a dasbus variant, but also accept plain Python values."""
    try:
        return unwrap_variant(value)
    except Exception:
        return value


def host_connected(objects):
    """Return True when a BlueZ device has a connected InputHost1 interface."""
    for _path, interfaces in objects.items():
        if HOST_INTERFACE not in interfaces:
            continue
        properties = interfaces.get(DEVICE_INTERFACE) or {}
        if _unwrap(properties.get("Connected", True)):
            return True
    return False


def new_system_bus():
    from dasbus.connection import SystemMessageBus
    return SystemMessageBus()


class BluezHosts:
    """Read host connections from org.bluez over the system bus."""

    def __init__(self):
        self.bus = None

    def connected(self):
        try:
            if self.bus is None:
                self.bus = new_system_bus()
            manager = self.bus.get_proxy(
                "org.bluez", "/", "org.freedesktop.DBus.ObjectManager")
            return host_connected(manager.GetManagedObjects())
        except Exception:
            # D-Bus or bluetoothd is not running (yet): no connected host.
            self.bus = None
            return False


def run(args):
    try:
        return subprocess.run(args).returncode == 0
    except OSError as exc:
        log("cannot run %s: %s" % (args[0], exc))
        return False


class AccessPoint:
    def __init__(self):
        self.wpa = None
        self.dnsmasq = None
        self.up = False

    def _start_wpa(self):
        wpa = shutil.which("wpa_supplicant") or "/sbin/wpa_supplicant"
        run(["rfkill", "unblock", "wifi"])
        run(["ip", "link", "set", INTERFACE, "up"])
        os.makedirs(WPA_CTRL_DIR, exist_ok=True)
        self.wpa = subprocess.Popen([
            wpa, "-D", "nl80211", "-i", INTERFACE, "-c", WPA_CONF,
            "-C", WPA_CTRL_DIR,
        ])
        # wpa_supplicant creates the control socket once it owns the interface.
        socket_path = os.path.join(WPA_CTRL_DIR, INTERFACE)
        for _ in range(50):
            if self.wpa.poll() is not None:
                return False
            if os.path.exists(socket_path):
                break
            time.sleep(0.1)
        if self.wpa.poll() is not None:
            return False
        run(["ip", "addr", "replace", "%s/%s" % (ADDRESS, PREFIX),
             "dev", INTERFACE])
        return True

    def _start_dnsmasq(self):
        dnsmasq = shutil.which("dnsmasq") or "/usr/sbin/dnsmasq"
        self.dnsmasq = subprocess.Popen([
            dnsmasq, "--keep-in-foreground", "--conf-file=" + DNSMASQ_CONF])

    def start(self):
        if self.up:
            return
        log("no host connected: starting access point on %s" % INTERFACE)
        try:
            if not self._start_wpa():
                log("wpa_supplicant failed to start")
                self.stop()
                return
            self._start_dnsmasq()
        except OSError as exc:
            log("cannot start access point: %s" % exc)
            self.stop()
            return
        self.up = True

    def stop(self):
        was_up = self.up or self.wpa is not None or self.dnsmasq is not None
        for proc in (self.dnsmasq, self.wpa):
            if proc is None:
                continue
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        self.dnsmasq = None
        self.wpa = None
        if was_up:
            run(["ip", "addr", "flush", "dev", INTERFACE])
            run(["ip", "link", "set", INTERFACE, "down"])
            run(["rfkill", "block", "wifi"])
            log("access point down")
        self.up = False

    def check(self):
        """Return True while both access point processes are still alive."""
        if not self.up:
            return False
        if self.wpa is None or self.wpa.poll() is not None:
            log("wpa_supplicant exited")
            self.stop()
            return False
        if self.dnsmasq is None or self.dnsmasq.poll() is not None:
            log("dnsmasq exited")
            self.stop()
            return False
        return True


def main():
    stopping = False

    def handle_signal(signum, frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    watcher = BluezHosts()
    ap = AccessPoint()
    last = None
    try:
        while not stopping:
            connected = watcher.connected()
            if connected != last:
                log("Bluetooth host %s"
                    % ("connected" if connected else "not connected"))
                last = connected
            if connected:
                if ap.up or ap.wpa is not None or ap.dnsmasq is not None:
                    ap.stop()
            elif not ap.up:
                ap.start()
            else:
                ap.check()
            time.sleep(POLL_SECONDS)
    finally:
        ap.stop()


if __name__ == "__main__":
    main()
