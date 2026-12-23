#!/usr/bin/env python3
"""Install wpa_supplicant.conf from the boot partition and apply Imager country.

The access point configuration lives on the FAT boot partition so it can be
edited from any computer.  Raspberry Pi Imager writes the Wi-Fi country chosen
during OS customisation to the kernel command line as
cfg80211.ieee80211_regdom=XX.  This service copies the boot file to /etc on
boot and uses that country in the copy when one is present.
"""

import os
import re
import shutil
import sys

BOOT_CONF = "/boot/firmware/wpa_supplicant.conf"
DEST_CONF = "/etc/wpa_supplicant/wpa_supplicant.conf"
CMDLINE = "/proc/cmdline"

COUNTRY_RE = re.compile(r"^\s*country\s*=")
REGDOM_PREFIX = "cfg80211.ieee80211_regdom="


def country_from_cmdline(text):
    """Return the two-letter Wi-Fi country from a kernel command line or None."""
    for token in text.split():
        if token.startswith(REGDOM_PREFIX):
            code = token[len(REGDOM_PREFIX):].strip()
            if re.fullmatch(r"[A-Za-z]{2}", code):
                return code.upper()
    return None


def with_country(text, country):
    """Return wpa_supplicant.conf text with its country= line set."""
    lines = []
    replaced = False
    for line in text.splitlines():
        if COUNTRY_RE.match(line):
            if not replaced:
                lines.append("country=%s" % country)
                replaced = True
            continue
        lines.append(line)
    if not replaced:
        lines.insert(0, "country=%s" % country)
    return "\n".join(lines) + "\n"


def apply(boot_conf=BOOT_CONF, dest_conf=DEST_CONF, cmdline_path=CMDLINE):
    """Copy boot_conf to dest_conf and apply any country from cmdline_path."""
    if not os.path.exists(boot_conf):
        return False
    os.makedirs(os.path.dirname(dest_conf), exist_ok=True)
    shutil.copyfile(boot_conf, dest_conf)
    os.chmod(dest_conf, 0o600)

    country = None
    try:
        with open(cmdline_path, encoding="utf-8", errors="replace") as handle:
            country = country_from_cmdline(handle.read())
    except OSError:
        pass

    if country:
        with open(dest_conf, encoding="utf-8") as handle:
            text = handle.read()
        with open(dest_conf, "w", encoding="utf-8") as handle:
            handle.write(with_country(text, country))
        os.chmod(dest_conf, 0o600)
    return True


def main():
    if not apply():
        print("bthidhub-wifi: %s not found, keeping existing config" % BOOT_CONF,
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
