#!/usr/bin/env python3
"""Install the access point config from boot and apply Imager country.

The access point configuration lives on the FAT boot partition so it can be
edited from any computer.  Raspberry Pi Imager writes the Wi-Fi country chosen
during OS customisation to the kernel command line as
cfg80211.ieee80211_regdom=XX.  This service copies the boot file to /etc on
boot, turns an active psk= line into WPA2-PSK access point security, and uses
that country in the copy when one is present.

It also removes the client Wi-Fi connection profile that Raspberry Pi Imager
can write for Bookworm.  This image does not join a client Wi-Fi network;
wlan0 is always the pairing access point.
"""

import os
import re
import sys
import tempfile

BOOT_CONF = "/boot/firmware/wpa_supplicant.conf"
DEST_CONF = "/etc/wpa_supplicant/wpa_supplicant.conf"
CMDLINE = "/proc/cmdline"
IMAGER_NM_CONNECTION = (
    "/etc/NetworkManager/system-connections/preconfigured.nmconnection")

COUNTRY_RE = re.compile(r"^\s*country\s*=")
REGDOM_PREFIX = "cfg80211.ieee80211_regdom="
NETWORK_START_RE = re.compile(r"^\s*network\s*=\s*\{\s*$")
NETWORK_END_RE = re.compile(r"^\s*\}\s*$")
PSK_RE = re.compile(r"^\s*psk\s*=")
KEY_MGMT_RE = re.compile(r"^\s*key_mgmt\s*=")
PROTO_RE = re.compile(r"^\s*proto\s*=")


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


def _psk_value(line):
    """Return the psk value without surrounding quotes and whitespace."""
    value = line.split("=", 1)[1].strip()
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        value = value[1:-1]
    return value


def _secure_network_lines(lines):
    """Return a network block that uses WPA2-PSK when a psk= line is active."""
    active = [line for line in lines
              if line.strip() and not line.lstrip().startswith("#")]
    if not any(PSK_RE.match(line) and _psk_value(line) for line in active):
        # An empty active psk= line means an open network; drop the empty key.
        return [line for line in lines
                if not (PSK_RE.match(line)
                        and not line.lstrip().startswith("#")
                        and not _psk_value(line))]

    indent = "    "
    for line in active:
        stripped = line.lstrip()
        if stripped.startswith(("key_mgmt", "psk", "proto")):
            indent = line[:len(line) - len(stripped)]
            break

    out = []
    have_key_mgmt = False
    have_proto = False
    for line in lines:
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#"):
            out.append(line)
            continue
        if KEY_MGMT_RE.match(line):
            if not have_key_mgmt:
                out.append(indent + "key_mgmt=WPA-PSK")
                have_key_mgmt = True
            continue
        if PROTO_RE.match(line):
            if not have_proto:
                out.append(line)
                have_proto = True
            continue
        out.append(line)

    if not have_key_mgmt:
        index = next((i for i, line in enumerate(out)
                      if PSK_RE.match(line)), len(out))
        out.insert(index, indent + "key_mgmt=WPA-PSK")
    if not have_proto:
        index = next((i for i, line in enumerate(out)
                      if KEY_MGMT_RE.match(line)), len(out) - 1) + 1
        out.insert(index, indent + "proto=RSN")
    return out


def with_ap_security(text):
    """Use WPA2-PSK for an access point network when a psk= line is active.

    The shipped file keeps key_mgmt=NONE and a commented psk example.  When
    the user uncomments or adds a psk line, this sets key_mgmt=WPA-PSK and adds
    proto=RSN, so no other edit is needed to protect the access point.
    """
    lines = text.splitlines()
    out = []
    block = []
    in_network = False
    for line in lines:
        if not in_network and NETWORK_START_RE.match(line):
            in_network = True
            out.append(line)
        elif in_network and NETWORK_END_RE.match(line):
            out.extend(_secure_network_lines(block))
            out.append(line)
            in_network = False
            block = []
        elif in_network:
            block.append(line)
        else:
            out.append(line)
    if in_network:
        out.extend(block)
    result = "\n".join(out)
    if text.endswith("\n"):
        result += "\n"
    return result


def remove_imager_network_connection(path=IMAGER_NM_CONNECTION):
    """Remove the client Wi-Fi profile written by Raspberry Pi Imager."""
    try:
        os.unlink(path)
        return True
    except FileNotFoundError:
        return False


def apply(boot_conf=BOOT_CONF, dest_conf=DEST_CONF, cmdline_path=CMDLINE):
    """Copy boot_conf to dest_conf, apply Imager country and AP security."""
    if not os.path.exists(boot_conf):
        return False
    with open(boot_conf, encoding="utf-8") as handle:
        text = handle.read()

    country = None
    try:
        with open(cmdline_path, encoding="utf-8", errors="replace") as handle:
            country = country_from_cmdline(handle.read())
    except OSError:
        pass

    if country:
        text = with_country(text, country)
    text = with_ap_security(text)
    if not text.endswith("\n"):
        text += "\n"

    directory = os.path.dirname(dest_conf) or "."
    os.makedirs(directory, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=directory,
                prefix=".wpa_supplicant.", delete=False) as handle:
            temp_path = handle.name
            handle.write(text)
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, dest_conf)
    except BaseException:
        if temp_path is not None:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
        raise
    return True


def main():
    try:
        remove_imager_network_connection()
    except OSError as exc:
        print("bthidhub-wifi: cannot remove Imager connection: %s" % exc,
              file=sys.stderr)
    try:
        if not apply():
            print("bthidhub-wifi: %s not found, keeping existing config"
                  % BOOT_CONF, file=sys.stderr)
    except (OSError, UnicodeError) as exc:
        print("bthidhub-wifi: cannot apply %s: %s" % (BOOT_CONF, exc),
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
