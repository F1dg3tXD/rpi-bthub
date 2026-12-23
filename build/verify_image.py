#!/usr/bin/env python3
"""Check a finished bthidhub image without mounting it.

Verifies the partition table, the boot-partition wpa_supplicant.conf, a clean
root filesystem, the installed bthidhub tree with its local patches (web
unlock, default HID capture, hotkeys and pairing mode), the modified BlueZ
daemon, all services, Wi-Fi configuration and account settings, Raspberry Pi
Imager customisation support (including the network/SSH shim and FAT initramfs
fixup), and that no old rpi400-btkbd files remain.
"""


import argparse
import gzip
import hashlib
import lzma
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile

FAILURES = []


def check(name, condition, detail=""):
    status = "ok" if condition else "FAIL"
    print("%-52s %-5s %s" % (name, status, detail))
    if not condition:
        FAILURES.append(name)
    return condition


def partitions(path):
    with open(path, "rb") as fh:
        mbr = fh.read(512)
    if len(mbr) < 512 or struct.unpack_from("<H", mbr, 510)[0] != 0xAA55:
        raise SystemExit("%s has no MBR signature" % path)
    out = []
    for index in range(4):
        entry = mbr[446 + 16 * index:446 + 16 * (index + 1)]
        if entry[4] == 0:
            continue
        start, count = struct.unpack_from("<II", entry, 8)
        out.append({"index": index, "type": entry[4],
                    "offset": start * 512, "length": count * 512})
    return out


def extract(source, offset, length, dest):
    subprocess.run(["dd", "if=" + source, "of=" + dest, "bs=8M",
                    "iflag=skip_bytes,count_bytes", "skip=%d" % offset,
                    "count=%d" % length, "status=none"], check=True)


def debugfs_cat(image, path):
    result = subprocess.run(["debugfs", "-R", "cat %s" % path, image],
                            capture_output=True)
    return result.stdout if result.returncode == 0 else b""


def debugfs_stat(image, path):
    return subprocess.run(["debugfs", "-R", "stat %s" % path, image],
                          capture_output=True, text=True).stdout


def debugfs_exists(image, path):
    return "Inode:" in debugfs_stat(image, path)


def debugfs_mode(image, path):
    out = debugfs_stat(image, path)
    if "Mode:" not in out:
        return None
    return out.split("Mode:", 1)[1].split()[0]


def debugfs_owner(image, path):
    out = debugfs_stat(image, path)
    user = group = None
    for line in out.splitlines():
        if line.strip().startswith("User:"):
            parts = line.split()
            user, group = int(parts[1]), int(parts[3])
    return user, group


def debugfs_link_target(image, path):
    out = debugfs_stat(image, path)
    for line in out.splitlines():
        if "Fast link dest:" in line:
            return line.split("Fast link dest:", 1)[1].strip().strip('"')
    return None


def boot_file(image, offset, name):
    with tempfile.TemporaryDirectory(prefix="bthidhub-boot-") as directory:
        target = os.path.join(directory, name)
        result = subprocess.run(
            ["mcopy", "-n", "-i", "%s@@%d" % (image, offset),
             "::/%s" % name, target], capture_output=True)
        if result.returncode != 0:
            return None
        with open(target, "rb") as handle:
            return handle.read()


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    with open(path, "rb") as handle:
        return sha256_bytes(handle.read())


def wpa_is_open_ap(text, ssid="pi400kb"):
    """Return True for an open AP network block, ignoring comment lines."""
    lines = [line.strip() for line in text.splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    return ('ssid="%s"' % ssid in lines and "mode=2" in lines
            and "key_mgmt=NONE" in lines
            and not any(line.startswith("psk=") for line in lines))


def decompress_initramfs(data):
    """Decompress a Pi OS initramfs image, or return None on failure."""
    if data[:4] == b"\x28\xb5\x2f\xfd":
        try:
            from compression import zstd as zstd_module
            return zstd_module.decompress(data)
        except ImportError:
            tool = shutil.which("zstd")
            if tool is None:
                return None
            result = subprocess.run([tool, "-dc"], input=data,
                                    capture_output=True)
            return result.stdout if result.returncode == 0 else None
        except Exception:
            return None
    if data[:2] == b"\x1f\x8b":
        try:
            return gzip.decompress(data)
        except OSError:
            return None
    if data[:6] == b"\xfd7zXZ\x00":
        try:
            return lzma.decompress(data)
        except lzma.LZMAError:
            return None
    return data


def initramfs_has_imager_fixup(data):
    """Return whether an initramfs archive contains scripts/local-bottom/imager_fixup."""
    uncompressed = decompress_initramfs(data)
    if uncompressed is None:
        return None
    return b"scripts/local-bottom/imager_fixup" in uncompressed


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(here)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", help="finished .img file")
    parser.add_argument("payload", help="payload tree (image/root)")
    parser.add_argument("--vendor", default=os.path.join(root, "vendor/bthidhub"))
    args = parser.parse_args()
    vendor = os.path.abspath(args.vendor)

    work = tempfile.mkdtemp(prefix="bthidhub-verify-")
    try:
        parts = partitions(args.image)
        check("partition table", len(parts) == 2,
              ", ".join("0x%02x" % p["type"] for p in parts))
        boot = next((p for p in parts if p["type"] in (0x0C, 0x0E)), None)
        root_part = next((p for p in parts if p["type"] == 0x83), None)
        if boot is None or root_part is None:
            raise SystemExit("unexpected partition layout")

        # --- boot partition -------------------------------------------------
        wpa_src = os.path.join(args.payload, "etc/wpa_supplicant/"
                                                "wpa_supplicant.conf")
        boot_wpa = boot_file(args.image, boot["offset"], "wpa_supplicant.conf")
        check("boot partition has wpa_supplicant.conf",
              boot_wpa is not None and boot_wpa == open(wpa_src, "rb").read(),
              "%d bytes" % (len(boot_wpa) if boot_wpa else 0))
        text = (boot_wpa or b"").decode("utf-8", "replace")
        check("wpa_supplicant.conf is the open pi400kb AP",
              wpa_is_open_ap(text))
        check("boot partition has no ssh enable file",
              boot_file(args.image, boot["offset"], "ssh") is None)
        cmdline = (boot_file(args.image, boot["offset"], "cmdline.txt") or b"").decode(
            "utf-8", "replace")
        check("boot cmdline uses the Pi OS firstboot init hook",
              "init=/usr/lib/raspberrypi-sys-mods/firstboot" in cmdline)
        check("boot partition has no pre-applied Imager customisation",
              all(boot_file(args.image, boot["offset"], name) is None
                  for name in ("firstrun.sh", "custom.toml", "userconf.txt")))
        initramfs_names = ("initramfs", "initramfs7", "initramfs7l",
                           "initramfs8")
        initramfs_problems = []
        for name in initramfs_names:
            data = boot_file(args.image, boot["offset"], name)
            if data is None:
                initramfs_problems.append(name + " missing")
                continue
            has_fixup = initramfs_has_imager_fixup(data)
            if has_fixup is None:
                initramfs_problems.append(name + " cannot decompress")
            elif not has_fixup:
                initramfs_problems.append(name + " has no imager_fixup")
        check("boot initramfs images include Imager path fixup",
              not initramfs_problems,
              ", ".join(initramfs_problems) or " ".join(initramfs_names))

        # --- root filesystem ------------------------------------------------
        rootfs = os.path.join(work, "root.ext4")
        extract(args.image, root_part["offset"], root_part["length"], rootfs)
        fsck = subprocess.run(["e2fsck", "-fn", rootfs],
                              capture_output=True, text=True)
        check("root filesystem is clean", fsck.returncode == 0,
              "e2fsck exit %d" % fsck.returncode)
        check("SSH units are not enabled",
              not any(debugfs_exists(rootfs, p) for p in (
                  "/etc/systemd/system/multi-user.target.wants/ssh.service",
                  "/etc/systemd/system/sockets.target.wants/ssh.socket",
                  "/etc/systemd/system/ssh.service",
                  "/etc/systemd/system/ssh.socket")))
        imager_files = (
            "/usr/lib/raspberrypi-sys-mods/imager_custom",
            "/usr/lib/raspberrypi-sys-mods/init_config",
            "/usr/share/initramfs-tools/scripts/local-bottom/imager_fixup",
            "/usr/lib/userconf-pi/userconf",
            "/usr/bin/raspi-config",
            "/usr/bin/whiptail",
            "/usr/lib/python3/dist-packages/toml/__init__.py",
        )
        missing_imager = [p for p in imager_files
                          if not debugfs_exists(rootfs, p)]
        check("Raspberry Pi Imager customisation support present",
              not missing_imager, ", ".join(missing_imager)
              or "firstrun helpers, init_config, imager_fixup, userconf")
        shim = debugfs_cat(
            rootfs,
            "/usr/lib/raspberrypi-sys-mods/imager_custom").decode(
                "utf-8", "replace")
        check("Imager network and SSH customisation shim installed",
              debugfs_mode(rootfs, "/usr/lib/raspberrypi-sys-mods/imager_custom")
              == "0755"
              and debugfs_exists(rootfs, "/usr/lib/raspberrypi-sys-mods/"
                                         "imager_custom.orig")
              and "set_wlan_country" in shim
              and "enable_ssh|import_ssh_id" in shim
              and "preconfigured.nmconnection" not in shim)
        tools = ("wpa_supplicant", "dnsmasq", "rfkill")
        missing_tools = [t for t in tools
                         if not debugfs_exists(rootfs, "/usr/sbin/" + t)]
        if not debugfs_exists(rootfs, "/usr/bin/ip"):
            missing_tools.append("ip")
        check("Wi-Fi gate tools installed", not missing_tools,
              ", ".join(missing_tools) or "wpa_supplicant dnsmasq rfkill ip")

        # --- payload files --------------------------------------------------
        problems = []
        count = 0
        for current, dirs, files in os.walk(args.payload):
            dirs[:] = sorted(d for d in dirs if d not in
                             ("__pycache__", ".git"))
            for name in sorted(files):
                if name.endswith(".pyc"):
                    continue
                host = os.path.join(current, name)
                relative = os.path.relpath(host, args.payload).replace(
                    os.sep, "/")
                target = "/" + relative
                count += 1
                data = debugfs_cat(rootfs, target)
                if not data:
                    problems.append("missing %s" % target)
                    continue
                if hashlib.sha256(data).hexdigest() != sha256_file(host):
                    problems.append("differs %s" % target)
                expected_mode = 0o600 if relative.endswith(
                    "wpa_supplicant/wpa_supplicant.conf") else \
                    stat.S_IMODE(os.stat(host).st_mode)
                if debugfs_mode(rootfs, target) != "%04o" % expected_mode:
                    problems.append("mode %s" % target)
        check("payload files present, identical and with right mode",
              not problems, "%d files%s" % (count, "" if not problems
                                            else ": " + ", ".join(problems[:3])))

        # --- installed bthidhub tree ---------------------------------------
        patched_tree = os.path.join(work, "bthidhub")
        shutil.copytree(vendor, patched_tree,
                        ignore=shutil.ignore_patterns("__pycache__", ".git"))
        patch_dir = os.path.join(here, "patches")
        patch_files = sorted(name for name in os.listdir(patch_dir)
                             if name.endswith(".patch"))
        for patch_name in patch_files:
            apply = subprocess.run(
                ["patch", "-p1", "--batch", "-i",
                 os.path.join(patch_dir, patch_name)],
                cwd=patched_tree, capture_output=True, text=True)
            if apply.returncode != 0:
                raise SystemExit("could not apply %s: %s"
                                 % (patch_name, apply.stdout + apply.stderr))
        expected_web = open(os.path.join(patched_tree, "web.py"),
                            "rb").read()
        image_web = debugfs_cat(rootfs, "/home/pi/bthidhub/web.py")
        check("bthidhub web interface is unlocked",
              image_web == expected_web and b"return PI_USER" in image_web
              and b"return True" in image_web
              and b"class PiIdentityPolicy(SessionIdentityPolicy):"
                  in image_web
              and b"policy = PiIdentityPolicy()" in image_web)
        expected_hid = open(os.path.join(patched_tree, "hid_devices.py"),
                            "rb").read()
        expected_adapter = open(os.path.join(patched_tree, "adapter.py"),
                                "rb").read()
        expected_agent = open(os.path.join(patched_tree, "agent.py"),
                              "rb").read()
        expected_remapper = open(os.path.join(patched_tree, "remapper.py"),
                                 "rb").read()
        expected_compat = open(
            os.path.join(patched_tree, "compatibility_device.py"),
            "rb").read()
        image_hid = debugfs_cat(rootfs, "/home/pi/bthidhub/hid_devices.py")
        image_adapter = debugfs_cat(rootfs, "/home/pi/bthidhub/adapter.py")
        image_agent = debugfs_cat(rootfs, "/home/pi/bthidhub/agent.py")
        image_remapper = debugfs_cat(rootfs, "/home/pi/bthidhub/remapper.py")
        image_compat = debugfs_cat(
            rootfs, "/home/pi/bthidhub/compatibility_device.py")
        image_controls = debugfs_cat(
            rootfs, "/home/pi/bthidhub/local_controls.py")
        check("bthidhub captures HID devices by default",
              image_hid == expected_hid
              and b"__is_configured_capturing_device" in image_hid
              and b'config.get(CAPTURE_ELEMENT, True)' in image_hid)
        check("bthidhub local hotkeys and pairing mode installed",
              image_controls == open(
                  os.path.join(patched_tree, "local_controls.py"),
                  "rb").read()
              and b"class KeyboardReportGate" in image_controls
              and b"class HotkeyDetector" in image_controls
              and b"KEY_LEFTMETA = 125" in image_controls
              and b"class PowerLed" in image_controls
              and b"def toggle_wifi" in image_controls
              and image_hid == expected_hid
              and b"__start_hotkeys" in image_hid
              and b"local_controls.handle_key(" in image_hid
              and image_compat == expected_compat
              and b"local_controls.handle_key(" in image_compat
              and image_adapter == expected_adapter
              and b"auto_confirm_pairing" in image_adapter
              and b"def start_discoverable(self, auto_confirm: bool = False)"
                  in image_adapter
              and image_agent == expected_agent
              and b"set_auto_confirm" in image_agent
              and image_remapper == expected_remapper
              and b"LocalControls(adapter, loop)" in image_remapper)
        missing = []
        changed = []
        for current, dirs, files in os.walk(patched_tree):
            dirs[:] = sorted(d for d in dirs if d not in
                             ("__pycache__", ".git"))
            for name in sorted(files):
                if name.endswith(".pyc") or name == ".gitignore":
                    continue
                host = os.path.join(current, name)
                relative = os.path.relpath(host, patched_tree).replace(
                    os.sep, "/")
                target = "/home/pi/bthidhub/" + relative
                if not debugfs_exists(rootfs, target):
                    missing.append(relative)
                elif hashlib.sha256(debugfs_cat(rootfs, target)).hexdigest() \
                        != sha256_file(host):
                    changed.append(relative)
        check("bthidhub tree matches vendored source plus local patches",
              not missing and not changed,
              "missing %s changed %s" % (missing[:2], changed[:2]))
        check("bthidhub files owned by pi",
              debugfs_owner(rootfs, "/home/pi/bthidhub/web.py") == (1000, 1000))
        check("remapper.py is present",
              debugfs_exists(rootfs, "/home/pi/bthidhub/remapper.py"))

        # --- Python packages -------------------------------------------------
        site = "/usr/local/lib/python3.11/dist-packages"
        packages = ("aiohttp", "dasbus", "evdev", "gi", "pyudev", "watchfiles")
        missing_pkgs = [p for p in packages
                        if not debugfs_exists(rootfs, "%s/%s" % (site, p))]
        check("bthidhub Python packages installed", not missing_pkgs,
              ", ".join(missing_pkgs) or "aiohttp dasbus evdev gi pyudev watchfiles")
        check("mypy installed", debugfs_exists(rootfs, site + "/mypy")
              or debugfs_exists(rootfs, "/usr/local/bin/mypyc"))

        # --- modified BlueZ -------------------------------------------------
        bluez = debugfs_cat(rootfs, "/usr/libexec/bluetooth/bluetoothd")
        is_elf = len(bluez) > 64 and bluez[:4] == b"\x7fELF"
        check("bluetoothd is a 32-bit ARM executable",
              is_elf and bluez[4] == 1
              and struct.unpack_from("<H", bluez, 18)[0] == 40,
              "%d bytes" % len(bluez))
        check("bluetoothd is the modified BlueZ fork", b"Hacked" in bluez)
        check("bluetoothd is executable",
              debugfs_mode(rootfs, "/usr/libexec/bluetooth/bluetoothd") == "0755")
        service = debugfs_cat(rootfs, "/lib/systemd/system/bluetooth.service"
                                      ).decode("utf-8", "replace")
        check("bluetoothd runs with bthidhub plugins",
              "ExecStart=/usr/libexec/bluetooth/bluetoothd -p "
              "time,input,hog,autopair,policy,scanparam,deviceinfo\n"
              in service and "deviceinfoNotifyAccess" not in service
              and "\nNotifyAccess=main" in service)
        check("bluetooth.service lockdown relaxed",
              "\n#ProtectSystem=" in service and "\n#PrivateTmp=" in service)
        check("bluetooth.service restarts after a crash",
              "\nRestart=on-failure\nRestartSec=2\n" in service)
        remapper = debugfs_cat(rootfs,
                               "/lib/systemd/system/remapper.service").decode(
                                   "utf-8", "replace")
        check("remapper.service uses user-independent launcher",
              "ExecStart=/usr/local/bin/bthidhub-remapper" in remapper
              and "WorkingDirectory=/" in remapper
              and "/home/pi/bthidhub" not in remapper)
        check("remapper.service has no boot ordering cycle",
              "After=multi-user.target" not in remapper
              and "After=local-fs.target" in remapper)
        check("remapper.service LED and restart steps are safe",
              "ExecStartPost=-/usr/bin/bash" in remapper
              and "ExecStopPost=-/usr/bin/bash" in remapper
              and "Restart=always" in remapper
              and "RestartSec=2" in remapper)
        check("remapper launcher present and executable",
              debugfs_mode(rootfs, "/usr/local/bin/bthidhub-remapper") == "0755")
        check("remapper.service mode", debugfs_mode(
            rootfs, "/lib/systemd/system/remapper.service") == "0644")
        link = "/etc/systemd/system/multi-user.target.wants/remapper.service"
        check("remapper.service is enabled", debugfs_exists(rootfs, link))
        check("bluetooth.service is enabled",
              debugfs_exists(rootfs,
                             "/etc/systemd/system/bluetooth.target.wants/"
                             "bluetooth.service")
              or debugfs_exists(rootfs,
                                "/etc/systemd/system/dbus-org.bluez.service"))

        # --- Bluetooth configuration ----------------------------------------
        main_conf = debugfs_cat(rootfs, "/etc/bluetooth/main.conf").decode(
            "utf-8", "replace")
        check("main.conf name", "Name =Bluetooth HID Hub - RPi" in main_conf)
        check("main.conf class", "Class = 0x0005C0" in main_conf)
        check("main.conf AutoEnable", "AutoEnable=true" in main_conf)
        input_conf = debugfs_cat(rootfs, "/etc/bluetooth/input.conf").decode(
            "utf-8", "replace")
        check("input.conf enables the input device profile",
              "InputDeviceProfileEnabled = true" in input_conf
              and "InputDeviceProfileSDPRecordPath = /etc/bluetooth/"
                  "sdp_record.xml" in input_conf)
        sdp = debugfs_cat(rootfs, "/etc/bluetooth/sdp_record.xml")
        check("SDP record installed without placeholder",
              b"<record>" in sdp and b"{}" not in sdp, "%d bytes" % len(sdp))

        # --- pairing Wi-Fi --------------------------------------------------
        wifi_config = debugfs_cat(rootfs, "/etc/systemd/system/"
                                         "bthidhub-wifi-config.service").decode(
                                             "utf-8", "replace")
        check("wifi config service applies Imager Wi-Fi country",
              "ExecStart=/usr/bin/python3 /usr/local/lib/bthidhub-wifi/"
              "wifi_config.py" in wifi_config
              and "ConditionPathExists=/boot/firmware/"
                  "wpa_supplicant.conf" in wifi_config
              and "RemainAfterExit=yes" in wifi_config)
        wifi_gate_unit = debugfs_cat(rootfs, "/etc/systemd/system/"
                                            "bthidhub-wifi.service").decode(
                                                "utf-8", "replace")
        wifi_gate_after = [line for line in wifi_gate_unit.splitlines()
                           if line.startswith("After=")]
        check("wifi gate service does not wait for Bluetooth",
              wifi_gate_after == ["After=local-fs.target"]
              and "Restart=always" in wifi_gate_unit
              and "Fn+Super+Tab" in wifi_gate_unit)
        wifi_gate = debugfs_cat(
            rootfs, "/usr/local/lib/bthidhub-wifi/wifi_gate.py").decode(
                "utf-8", "replace")
        check("wifi gate is toggled by SIGUSR1, not Bluetooth hosts",
              "SIGUSR1" in wifi_gate
              and "gate.request_toggle()" in wifi_gate
              and "InputHost1" not in wifi_gate
              and "Bluetooth" not in wifi_gate)
        wpa = "/etc/wpa_supplicant/wpa_supplicant.conf"
        check("wpa_supplicant.conf mode", debugfs_mode(rootfs, wpa) == "0600")
        wpa_text = debugfs_cat(rootfs, wpa).decode("utf-8", "replace")
        check("wpa_supplicant.conf is the open pi400kb AP",
              wpa_is_open_ap(wpa_text))
        check("no Imager client Wi-Fi connection profile",
              not debugfs_exists(
                  rootfs, "/etc/NetworkManager/system-connections/"
                          "preconfigured.nmconnection"))
        for unit in ("bthidhub-wifi-config.service", "bthidhub-wifi.service"):
            link = "/etc/systemd/system/multi-user.target.wants/" + unit
            check("%s is enabled" % unit,
                  debugfs_exists(rootfs, link)
                  and debugfs_link_target(rootfs, link)
                  == "/etc/systemd/system/" + unit)
        for unit in ("userconfig.service", "systemd-firstboot.service",
                     "NetworkManager-wait-online.service",
                     "wpa_supplicant.service"):
            mask = "/etc/systemd/system/" + unit
            check("%s is masked" % unit,
                  debugfs_link_target(rootfs, mask) == "/dev/null")
        check("no enabled userconfig link",
              not debugfs_exists(rootfs, "/etc/systemd/system/"
                                         "multi-user.target.wants/"
                                         "userconfig.service"))
        check("no enabled wpa_supplicant.service link",
              not debugfs_exists(rootfs, "/etc/systemd/system/"
                                         "multi-user.target.wants/"
                                         "wpa_supplicant.service"))
        check("no wpa_supplicant D-Bus alias",
              not debugfs_exists(rootfs, "/etc/systemd/system/"
                                         "dbus-fi.w1.wpa_supplicant1.service"))
        nm = debugfs_cat(rootfs, "/etc/NetworkManager/conf.d/"
                                 "99-bthidhub-wifi.conf").decode(
                                     "utf-8", "replace")
        check("NetworkManager leaves wlan0 unmanaged",
              "unmanaged-devices=interface-name:wlan0" in nm)

        # --- account and host name ------------------------------------------
        shadow = debugfs_cat(rootfs, "/etc/shadow").decode("utf-8", "replace")
        pi_line = next((line for line in shadow.splitlines()
                        if line.startswith("pi:")), "")
        vendor_hash = open(os.path.join(vendor, "install", "userconf"),
                           encoding="utf-8").read().strip().split(":", 1)[1]
        check("pi account password set from upstream userconf",
              pi_line.split(":")[1] == vendor_hash if pi_line else False)
        passwd = debugfs_cat(rootfs, "/etc/passwd").decode("utf-8", "replace")
        pi_passwd = next((line for line in passwd.splitlines()
                          if line.startswith("pi:")), "")
        check("pi account has a shell", pi_passwd.endswith("/bin/bash"))
        hostname = debugfs_cat(rootfs, "/etc/hostname").decode().strip()
        check("hostname is bthidhub", hostname == "bthidhub", hostname)
        hosts = debugfs_cat(rootfs, "/etc/hosts").decode("utf-8", "replace")
        check("/etc/hosts has bthidhub", "127.0.1.1\tbthidhub" in hosts
              or "127.0.1.1 bthidhub" in hosts)

        # --- old work removed ------------------------------------------------
        old_paths = (
            "/usr/local/lib/rpi400_bt",
            "/etc/rpi400-btkbd",
            "/usr/local/bin/pi400kb",
            "/etc/systemd/system/rpi400-btkbd.service",
            "/etc/systemd/system/pi400kb.service",
            "/etc/NetworkManager/system-connections/RP400_BT.nmconnection",
            "/etc/NetworkManager/dnsmasq-shared.d/rpi400-btkbd.conf",
            "/etc/modules-load.d/pi400kb.conf",
        )
        leftover = [p for p in old_paths if debugfs_exists(rootfs, p)]
        check("old rpi400-btkbd work is gone", not leftover,
              ", ".join(leftover))

        marker = debugfs_cat(rootfs, "/etc/bthidhub-image").decode(
            "utf-8", "replace")
        check("build marker", "bthidhub:" in marker,
              marker.splitlines()[0] if marker else "")
        check("build marker pins bthidhub commit",
              "1390d45b0a89345b7603956e18ea7bd38d0c4e92" in marker)
    finally:
        subprocess.run(["rm", "-rf", work])

    if FAILURES:
        print("\n%d check(s) failed: %s" % (len(FAILURES), ", ".join(FAILURES)))
        return 1
    print("\nall checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
