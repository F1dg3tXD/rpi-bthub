#!/usr/bin/env python3
"""Toggle the pairing Wi-Fi access point with the Fn+Super+Tab hotkey.

bthidhub's local hotkey handler sends SIGUSR1 to bthidhub-wifi.service.  Each
signal toggles the access point.  Starting it runs wpa_supplicant in access
point mode on wlan0 with /etc/wpa_supplicant/wpa_supplicant.conf, gives wlan0
the static address 10.42.0.1/24 and runs dnsmasq as DHCP server.  Stopping it
stops dnsmasq and wpa_supplicant, removes the address and takes wlan0 and the
radio down.  The access point starts off.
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
POLL_SECONDS = 0.2


def log(message):
    print("bthidhub-wifi: %s" % message, flush=True)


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
        log("starting access point on %s" % INTERFACE)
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


class Gate:
    """Turn SIGUSR1 toggle requests into access point start/stop actions."""

    def __init__(self, ap):
        self.ap = ap
        self.toggle_requests = 0

    def request_toggle(self):
        self.toggle_requests += 1

    def step(self):
        if self.toggle_requests > 0:
            self.toggle_requests -= 1
            if self.ap.up:
                self.ap.stop()
            else:
                self.ap.start()
            return
        if self.ap.up:
            self.ap.check()


def main():
    stopping = False

    def handle_stop(signum, frame):
        nonlocal stopping
        stopping = True

    gate = Gate(AccessPoint())

    def handle_toggle(signum, frame):
        gate.request_toggle()

    signal.signal(signal.SIGTERM, handle_stop)
    signal.signal(signal.SIGINT, handle_stop)
    signal.signal(signal.SIGUSR1, handle_toggle)
    try:
        while not stopping:
            gate.step()
            time.sleep(POLL_SECONDS)
    finally:
        gate.ap.stop()


if __name__ == "__main__":
    main()
