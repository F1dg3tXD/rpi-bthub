#!/usr/bin/env python3
"""Apply the image payload and image-only configuration to an extracted root.

Runs on the build host against the directory tree of the Raspberry Pi OS root
filesystem after the emulated bthidhub install.  The changes are copied into
the real ext4 image afterwards by image_tree.py.
"""

import argparse
import datetime
import os
import stat
import shutil
import sys

SKIP = {"__pycache__", ".git"}
MASKED_UNITS = (
    "userconfig.service",          # interactive first-boot user dialog
    "systemd-firstboot.service",   # interactive locale/keymap dialog
    "NetworkManager-wait-online.service",
    "wpa_supplicant.service",      # bthidhub-wifi.service runs its own instance
)
ENABLED_UNITS = (
    "bthidhub-wifi-config.service",
    "bthidhub-wifi.service",
)
SYSTEM_DIR = "/etc/systemd/system"
IMAGER_CUSTOM = "usr/lib/raspberrypi-sys-mods/imager_custom"


def preserve_imager_custom(rootdir):
    """Move the stock Imager helper aside for the payload shim."""
    original = os.path.join(rootdir, IMAGER_CUSTOM)
    backup = original + ".orig"
    if os.path.isfile(original) and not os.path.lexists(backup):
        os.rename(original, backup)


def copy_payload(payload, rootdir):
    count = 0
    for current, dirs, files in os.walk(payload):
        dirs[:] = sorted(d for d in dirs if d not in SKIP)
        relative = os.path.relpath(current, payload)
        target_dir = rootdir if relative == "." else os.path.join(rootdir, relative)
        os.makedirs(target_dir, exist_ok=True)
        # Keep directories traversable; umask must not leak into the image.
        os.chmod(target_dir, 0o755)
        for name in sorted(files):
            source = os.path.join(current, name)
            target = os.path.join(target_dir, name)
            mode = stat.S_IMODE(os.stat(source).st_mode)
            shutil.copyfile(source, target)
            os.chmod(target, mode)
            count += 1
    return count


def remove_enable_links(rootdir, unit):
    """Remove every *.wants/<unit> and alias link that points at the unit."""
    base = os.path.join(rootdir, SYSTEM_DIR.lstrip("/"))
    if not os.path.isdir(base):
        return
    for name in os.listdir(base):
        wants = os.path.join(base, name)
        if name.endswith(".wants") and os.path.isdir(wants):
            link = os.path.join(wants, unit)
            if os.path.lexists(link):
                os.unlink(link)
    if unit == "wpa_supplicant.service":
        # dbus-fi.w1.wpa_supplicant1.service is just an alias for it.
        alias = os.path.join(base, "dbus-fi.w1.wpa_supplicant1.service")
        if os.path.lexists(alias):
            os.unlink(alias)


def mask_unit(rootdir, unit):
    remove_enable_links(rootdir, unit)
    base = os.path.join(rootdir, SYSTEM_DIR.lstrip("/"))
    os.makedirs(base, exist_ok=True)
    path = os.path.join(base, unit)
    if os.path.lexists(path):
        os.unlink(path)
    os.symlink("/dev/null", path)


def enable_unit(rootdir, unit):
    wants = os.path.join(rootdir, SYSTEM_DIR.lstrip("/"),
                         "multi-user.target.wants")
    os.makedirs(wants, exist_ok=True)
    link = os.path.join(wants, unit)
    if os.path.lexists(link):
        os.unlink(link)
    os.symlink(os.path.join(SYSTEM_DIR, unit), link)


def patch_shadow(rootdir, user, password_hash):
    path = os.path.join(rootdir, "etc/shadow")
    with open(path, "r", encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    today = (datetime.date.today() - datetime.date(1970, 1, 1)).days
    out = []
    found = False
    for line in lines:
        fields = line.split(":")
        if fields[0] == user and len(fields) >= 9:
            fields[1] = password_hash
            fields[2] = str(today)
            fields[3] = "0"
            fields[4] = "99999"
            fields[5] = "7"
            line = ":".join(fields)
            found = True
        out.append(line)
    if not found:
        out.append("%s:%s:%d:0:99999:7:::" % (user, password_hash, today))
    mode = stat.S_IMODE(os.stat(path).st_mode)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(out) + "\n")
    os.chmod(path, mode)


def patch_hostname(rootdir, hostname):
    with open(os.path.join(rootdir, "etc/hostname"), "w",
              encoding="utf-8") as handle:
        handle.write(hostname + "\n")
    hosts = os.path.join(rootdir, "etc/hosts")
    with open(hosts, "r", encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    out = []
    replaced = False
    for line in lines:
        if line.split()[:1] == ["127.0.1.1"]:
            out.append("127.0.1.1\t%s" % hostname)
            replaced = True
        else:
            out.append(line)
    if not replaced:
        out.append("127.0.1.1\t%s" % hostname)
    with open(hosts, "w", encoding="utf-8") as handle:
        handle.write("\n".join(out) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rootdir")
    parser.add_argument("payload")
    parser.add_argument("--user", default="pi")
    parser.add_argument("--password-hash", required=True)
    parser.add_argument("--hostname", default="bthidhub")
    args = parser.parse_args()

    rootdir = os.path.abspath(args.rootdir)
    payload = os.path.abspath(args.payload)

    preserve_imager_custom(rootdir)
    count = copy_payload(payload, rootdir)
    wpa_conf = os.path.join(rootdir, "etc/wpa_supplicant/wpa_supplicant.conf")
    os.chmod(wpa_conf, 0o600)
    for unit in ENABLED_UNITS:
        enable_unit(rootdir, unit)
    for unit in MASKED_UNITS:
        mask_unit(rootdir, unit)
    patch_shadow(rootdir, args.user, args.password_hash)
    patch_hostname(rootdir, args.hostname)
    print("payload: %d files copied, %d units enabled, %d units masked"
          % (count, len(ENABLED_UNITS), len(MASKED_UNITS)))


if __name__ == "__main__":
    sys.exit(main())
