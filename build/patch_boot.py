#!/usr/bin/env python3
"""Put wpa_supplicant.conf on the FAT boot partition without mounting it.

The file is the same one shipped in /etc/wpa_supplicant/wpa_supplicant.conf.
It can be edited on the boot drive of the SD card; at boot
bthidhub-wifi-config.service copies it back into /etc.
"""

import argparse
import os
import struct
import subprocess
import sys
import tempfile

BOOT_NAME = "wpa_supplicant.conf"


def partitions(path):
    with open(path, "rb") as handle:
        mbr = handle.read(512)
    if len(mbr) < 512 or struct.unpack_from("<H", mbr, 510)[0] != 0xAA55:
        raise SystemExit("%s has no MBR signature" % path)
    out = []
    for index in range(4):
        entry = mbr[446 + 16 * index:446 + 16 * (index + 1)]
        if entry[4] == 0:
            continue
        start, count = struct.unpack_from("<II", entry, 8)
        out.append({"type": entry[4], "offset": start * 512,
                    "length": count * 512})
    return out


def boot_partition(path):
    for entry in partitions(path):
        if entry["type"] in (0x0C, 0x0E):
            return entry
    raise SystemExit("%s has no FAT boot partition" % path)


def mcopy_write(image, offset, name, data):
    with tempfile.TemporaryDirectory(prefix="bthidhub-boot-") as directory:
        source = os.path.join(directory, name)
        with open(source, "wb") as handle:
            handle.write(data)
        result = subprocess.run(
            ["mcopy", "-o", "-i", "%s@@%d" % (image, offset),
             source, "::/%s" % name], capture_output=True, text=True)
        if result.returncode != 0:
            raise SystemExit("mcopy failed: %s" % result.stderr)


def mcopy_read(image, offset, name):
    with tempfile.TemporaryDirectory(prefix="bthidhub-boot-") as directory:
        target = os.path.join(directory, name)
        result = subprocess.run(
            ["mcopy", "-n", "-i", "%s@@%d" % (image, offset),
             "::/%s" % name, target], capture_output=True)
        if result.returncode != 0:
            return None
        with open(target, "rb") as handle:
            return handle.read()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", help="finished .img file")
    parser.add_argument("wpa_conf", help="wpa_supplicant.conf to put on boot")
    args = parser.parse_args()

    with open(args.wpa_conf, "rb") as handle:
        data = handle.read()
    boot = boot_partition(args.image)
    mcopy_write(args.image, boot["offset"], BOOT_NAME, data)
    back = mcopy_read(args.image, boot["offset"], BOOT_NAME)
    if back != data:
        raise SystemExit("boot partition %s did not read back identical"
                         % BOOT_NAME)
    print("boot partition: wrote and verified %s (%d bytes)"
          % (BOOT_NAME, len(data)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
