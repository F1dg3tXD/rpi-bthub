# rpi400-btkbd

This project builds an SD card image for a Raspberry Pi 400 (or another
Raspberry Pi) with [Dreamsorcerer/bthidhub](https://github.com/Dreamsorcerer/bthidhub)
installed on **Raspberry Pi OS Lite (32-bit, Bookworm)**. The image follows
bthidhub's own README install steps, adapted so that everything is done at
image build time instead of over SSH.

bthidhub turns a Raspberry Pi into a Bluetooth HID hub: it forwards input
devices to paired host computers. The upstream project has a web control
panel on port 8080 with a login form. This image applies local patches to
bthidhub at build time:

* The web interface is not locked (upstream's optional `mypyc` compilation
  step is skipped), so it opens without a login session.
* Plugged-in USB HID devices are captured and forwarded to the connected host
  by default. Their **Capture** setting starts enabled in the web interface;
  an explicit `capture: false` setting in the configuration is still
  respected.
* **`Fn+Super+Tab`** toggles the `pi400kb` Wi-Fi access point on and off.
* **`Fn+Super+Shift`** toggles Bluetooth pairing mode without the web
  interface and blinks the power LED while pairing mode is active. Pairing
  requests are accepted automatically during pairing mode.

The Pi publishes an **open** access point (`pi400kb`) with its own
`wpa_supplicant` and `wpa_supplicant.conf`. The access point starts **off** at
boot; press `Fn+Super+Tab` to turn it on and press it again to turn it off. It
does not follow Bluetooth host connections. An optional AP password can be set
in `wpa_supplicant.conf`.

The Raspberry Pi 400 internal keyboard does not report the Fn key to Linux.
On a keyboard whose evdev device does not advertise `KEY_FN`, `Super+Tab` and
`Super+Shift` act as the two shortcuts directly (that is what `Fn+Super+Tab`
and `Fn+Super+Shift` produce on the Pi 400). On a keyboard that reports
`KEY_FN`, hold Fn as well. On keyboards without `KEY_FN`, the hub buffers and
swallows the shortcut reports so the connected host does not receive them.

The rest of the bthidhub runtime files are upstream at commit
`1390d45b0a89345b7603956e18ea7bd38d0c4e92`, plus its required modified BlueZ
fork (`Dreamsorcerer/bluez` at commit `ff0a347c5e0e340cb3fc29419b1640a58d039b6c`).
The image also adds the Wi-Fi gate payload, skips the interactive on-device
first-boot setup by masking `userconfig.service` and
`systemd-firstboot.service`, masks `NetworkManager-wait-online.service` and the
distribution `wpa_supplicant.service`, and supports configuration from
**Raspberry Pi Imager** (user, host name, keyboard layout, timezone and Wi-Fi
country) so no display is needed for setup. Imager's Wi-Fi network and SSH
(Remote access) settings are ignored so they cannot replace the pairing
access point or enable SSH. The image installs a small `VENDOR.md` note next
to bthidhub.

## What is in the image

* **Raspberry Pi OS Lite 32-bit, Bookworm** (release 2025-05-13, the last
  Bookworm 32-bit Lite image; bthidhub's install script targets Bookworm).
* **bthidhub** in `/home/pi/bthidhub`, installed with the same packages,
  Python requirements, BlueZ fork, configuration files and `remapper.service`
  as upstream's `on_pi_setup.sh`, plus the local patches in
  `build/patches/` (unlocked web interface, default HID capture, local
  hotkeys and pairing mode).
  Its web interface runs on **http://10.42.0.1:8080/** and has **no login**.
  Plugged-in USB HID devices start captured and forwarded by default.
* **Wi-Fi access point `pi400kb`** (open by default), configured in
  `/etc/wpa_supplicant/wpa_supplicant.conf` and in
  `/boot/firmware/wpa_supplicant.conf` on the boot partition. Change `ssid`
  and optionally uncomment `psk` for a password; see
  [Editing the Wi-Fi configuration](#editing-the-wi-fi-configuration).
* **`bthidhub-wifi.service`**, which runs `wifi_gate.py` and keeps the access
  point **off** at boot until the **`Fn+Super+Tab`** shortcut sends `SIGUSR1`
  to it. Each `SIGUSR1` toggles between off and on:
  * On: `rfkill` unblocks Wi-Fi, `wlan0` goes up, `wpa_supplicant` starts in
    access point mode, `wlan0` gets `10.42.0.1/24`, and `dnsmasq` serves DHCP
    (`10.42.0.10`-`10.42.0.100`).
  * Off: `dnsmasq` and `wpa_supplicant` stop, the address is removed, `wlan0`
    goes down and `rfkill` blocks Wi-Fi.
  * It does not watch BlueZ or host connections. If access point startup
    fails, the gate logs the error and stays ready for the next toggle.
* **Local hotkeys and pairing mode** in bthidhub's patched
  `local_controls.py`:
  * `Fn+Super+Tab` signals `bthidhub-wifi.service` with `SIGUSR1` to toggle
    the access point.
  * `Fn+Super+Shift` toggles pairing mode: the Bluetooth adapter becomes
    discoverable and pairable for 120 s, pairing requests are accepted
    automatically (no web interface or PIN prompt), and the power LED blinks
    (250 ms on/off) while the adapter is discoverable. Press the shortcut
    again to stop pairing mode; it also stops when a host connects or the
    120 s timeout ends. The LED's previous trigger and brightness are
    restored afterwards.

The image does not contain the earlier custom work (the `rpi400_bt` daemon,
the `pi400kb` USB forwarder, the NetworkManager access point, the HDMI status
screen or the old captive portal). It is bthidhub as upstream ships it.

## Configuring with Raspberry Pi Imager

The image can be configured in Raspberry Pi Imager's **OS customisation**
wizard before flashing, so the Pi does not need a display or keyboard for a
first-boot setup wizard. These Imager settings are applied on first boot by
Raspberry Pi OS's own firstboot helpers (the image keeps them installed):

* user name and password (the default `pi` user is renamed and its home
  directory, including bthidhub, is moved to `/home/<name>`);
* host name;
* timezone and keyboard layout (from Imager's **Localisation** step);
* Wi-Fi country (from the capital city/country in **Localisation**).

Imager also offers **Wi-Fi** (SSID and password) and **Remote access** (SSH)
settings. This image ignores both of them: it does not create a client
NetworkManager Wi-Fi connection and does not enable SSH. `wlan0` stays the
pairing access point, which is configured in
`/boot/firmware/wpa_supplicant.conf` on the boot partition (see
[Editing the Wi-Fi configuration](#editing-the-wi-fi-configuration)). SSH
stays off unless you enable it on the device. The Wi-Fi country from Imager
is kept: Imager writes `cfg80211.ieee80211_regdom=XX` to the boot command
line, and `wifi_config.py` puts that country into the effective
`/etc/wpa_supplicant/wpa_supplicant.conf` copy on boot (the boot-partition
file itself is not changed).

**Imager 1.x:** choose **Use custom** and select
`rpi400-btkbd-<date>.img.xz`; Imager detects the Bookworm `systemd` format and
shows the OS customisation tab directly.

**Imager 2.x:** a custom image needs a manifest before Imager offers OS
customisation (otherwise it writes the image without applying the wizard).
Use the hosted manifest published by the GitHub Actions release workflow (see
[Hosted image and manifest](#hosted-image-and-manifest-github-actions)). In
Imager select **App Options → Content Repository → Edit → Use custom URL**,
paste

```
https://github.com/<owner>/<repo>/releases/download/rpi-bthub-latest/rpi-bthub-latest.rpi-imager-manifest
```

and choose **Apply & Restart**. Replace `<owner>/<repo>` with the GitHub
repository that ran the workflow. Then choose the **bthidhub** OS entry and a
Raspberry Pi 4 (which covers the Pi 400). The hosted manifest points directly
at the release image and icon, so Imager downloads the image and icon and
verifies the image size and SHA-256 before writing.

For a local image built on this machine, the build also writes
`build/out/rpi400-btkbd-<date>.rpi-imager-manifest` next to the image (or
`rpi-bthub-latest.rpi-imager-manifest` when `IMAGE_NAME=rpi-bthub-latest`).
Open that manifest directly (double-click it or pass it to `rpi-imager`), or
select it under **Use custom file**. The local manifest uses `file://` URIs,
so if you move the image or manifest, regenerate it:

```sh
python3 build/make_imager_manifest.py --image /path/to/rpi400-btkbd-<date>.img.xz
```

This writes the `.rpi-imager-manifest` and copies `rpi400-btkbd-icon.png` into
the image's directory.

**Boot layout note (`systemd` format):** this Bookworm image uses the
`/boot/firmware` boot mount, not `/boot`. The manifest still declares
`"init_format": "systemd"`, because that is the format Raspberry Pi OS
Bookworm itself uses. In the pinned base image, the FAT initramfs contains
`scripts/local-bottom/imager_fixup`: when Imager writes
`systemd.run=/boot/firstrun.sh` to `cmdline.txt`, the initramfs rewrites that
path to `/boot/firmware/firstrun.sh` and removes the hook after first boot.
`build/verify_image.py` checks this fixup in all four boot initramfs images
(`initramfs`, `initramfs7`, `initramfs7l` and `initramfs8`) and checks the
firstboot cmdline hook. If you replace the base image or remove that support,
do not advertise `systemd` without adding equivalent handling (or switching
the image and manifest to Cloud-init / `rpi-preseed`).

After flashing, the first boot runs the non-interactive firstboot and Imager
steps (it can reboot more than once) and then boots normally. If you skip
Imager customisation, the image falls back to **`pi` / `raspberry`**, host
name **`bthidhub`**, SSH **off**, the default keyboard layout/timezone from
the base image, and `country=GB`.

### Hosted image and manifest (GitHub Actions)

The workflow in `.github/workflows/rpi-bthub-latest.yml` builds the image and
publishes it with the manifest on GitHub Releases. It runs on every push to
`main` and can be started manually with **Actions → Build rpi-bthub-latest →
Run workflow**.

It does the following:

1. Runs `make check` on the GitHub runner.
2. Builds the image with `IMAGE_NAME=rpi-bthub-latest` (the normal local build
   output is `rpi400-btkbd-<date>`; the workflow overrides that name).
3. Re-writes `rpi-bthub-latest.rpi-imager-manifest` with absolute URLs for the
   release assets
   `https://github.com/<owner>/<repo>/releases/download/rpi-bthub-latest/rpi-bthub-latest.img.xz`
   and
   `https://github.com/<owner>/<repo>/releases/download/rpi-bthub-latest/rpi400-btkbd-icon.png`.
   It then checks the manifest hashes against the newly built local image.
4. Creates or updates the rolling GitHub release tagged
   **`rpi-bthub-latest`** and uploads the image, checksum, remote manifest,
   icon and `BUILD-INFO.txt` (older assets with the same names are replaced).

The workflow uses `permissions: contents: write` for `GITHUB_TOKEN`; enable
GitHub Actions for the repository, and allow workflow write permission if your
repository or organization policy restricts it. It also prints the manifest
URL in the workflow summary.

To publish from this local repository, create an empty GitHub repository and
push `main`:

```sh
git remote add origin https://github.com/<owner>/<repo>.git
git push -u origin main
```

After the workflow finishes, load the manifest in Imager 2.x with **App
Options → Content Repository → Edit → Use custom URL** and paste:

```
https://github.com/<owner>/<repo>/releases/download/rpi-bthub-latest/rpi-bthub-latest.rpi-imager-manifest
```

The workflow generates the manifest for the repository that runs it, so there
is no repository URL hard-coded. The image, checksum, icon and manifest are
available at the stable `rpi-bthub-latest` release URLs.

## Using the image

1. Flash `build/out/rpi400-btkbd-<date>.img.xz` to an SD card with Raspberry
   Pi Imager (see above; use the companion manifest with Imager 2.x) or
   `dd`, and boot the Pi. First boot is non-interactive and reboots itself; no
   display or on-device setup is needed.
2. The access point is **off** at boot. Press **`Fn+Super+Tab`** to turn on
   the Wi-Fi network **`pi400kb`** (open by default), then join it from a
   phone or laptop. If you set a password in
   `/boot/firmware/wpa_supplicant.conf`, use that password. Press
   `Fn+Super+Tab` again to turn the access point off.
3. Open **http://10.42.0.1:8080/** in a browser. The bthidhub interface opens
   directly; there is no login page.
4. Use the bthidhub interface as its README describes:
   * **Bluetooth devices** tab: make the Pi discoverable and pair the host
     (laptop, phone, another PC) and/or any Bluetooth input devices. You can
     also press **`Fn+Super+Shift`** to enter pairing mode without a browser:
     the power LED blinks while pairing mode is active, and pairing requests
     are accepted automatically for up to 120 s.
   * **HID devices** tab: plugged-in USB HID devices are already captured and
     forwarded by default (including the Pi 400's built-in keyboard and
     mouse). Clear **Capture** if you want to stop forwarding a device.
5. A Bluetooth host connection does not change Wi-Fi. Press **`Fn+Super+Tab`**
   at any time to turn the `pi400kb` access point on or off. The pairing mode
   shortcut still works while a host is connected; it stops automatically when
   a new host connects.

If you do not use Imager customisation, the default login is **`pi`** with
password **`raspberry`** (the hash from upstream's `install/userconf`), and
SSH is off. Imager's SSH (Remote access) setting is ignored; to enable SSH,
create an empty file named `ssh` on the boot partition. If you set a user in
Imager, log in over SSH at `10.42.0.1` as that user while the `pi400kb`
access point is up. The bthidhub web interface itself remains without login.

### Editing the Wi-Fi configuration

The boot partition of the SD card contains **`wpa_supplicant.conf`**. Edit it
on any computer (it is also present as
`/etc/wpa_supplicant/wpa_supplicant.conf` inside the root filesystem). At
boot `bthidhub-wifi-config.service` runs
`/usr/local/lib/bthidhub-wifi/wifi_config.py`, which copies the boot-partition
file over the `/etc` copy, so the boot-partition file is the one that takes
effect. If a Wi-Fi country was selected in Raspberry Pi Imager, that country
replaces the `country=` line in the `/etc` copy; otherwise the `country=` line
in the boot file is used. The same script removes any client Wi-Fi profile
that Imager may have written (`preconfigured.nmconnection`).

The shipped file creates the open access point, with an optional password
line commented out:

```
country=GB
ctrl_interface=DIR=/var/run/wpa_supplicant GROUP=netdev
update_config=1

network={
    ssid="pi400kb"
    mode=2
    key_mgmt=NONE
    # psk="change-me-now"
    frequency=2412
}
```

* `mode=2` selects access point mode. Keep it when editing the file: a bare
  `network={ ssid="pi400kb" }` would put `wpa_supplicant` in client (station)
  mode and would not create the access point.
* Change `ssid` to rename the network and `frequency` to pick another 2.4 GHz
  channel (2412 = channel 1).
* The network is open while `key_mgmt=NONE` is set and `psk` is not set. To
  use a password, uncomment the `psk` line and set a password of 8 to 63
  characters. On boot `wifi_config.py` changes `key_mgmt` to `WPA-PSK` and
  adds `proto=RSN` in the `/etc` copy, so the access point uses WPA2-PSK.
* Change `country` to your region's two-letter code (or select a country in
  Raspberry Pi Imager). An access point can refuse to start on the world
  regulatory domain, so set the country correctly.
* `dnsmasq` (started by the same service) hands out IP addresses in
  `10.42.0.10`-`10.42.0.100`. The Pi itself is always `10.42.0.1`.

NetworkManager is configured to leave `wlan0` unmanaged
(`/etc/NetworkManager/conf.d/99-bthidhub-wifi.conf`), and the distribution
`wpa_supplicant.service` is masked; `bthidhub-wifi.service` runs its own
`wpa_supplicant` instance on `wlan0`. The
`/usr/lib/raspberrypi-sys-mods/imager_custom` shim keeps Imager's host name,
user, keyboard, timezone and Wi-Fi country settings, but ignores Imager's
client Wi-Fi and SSH settings.

### Checking it on the device

```sh
systemctl status remapper bthidhub-wifi
systemctl --failed
journalctl -u remapper -u bthidhub-wifi -b
cat /etc/bluetooth/main.conf
```

## Building the image

Only a normal Linux host is needed; no root, loop device or container is used.
Requirements: `bash`, `curl`, `xz`, `e2fsprogs` (`debugfs`, `e2fsck`,
`resize2fs`, `dumpe2fs`), `mtools` (`mcopy`), `python3` (3.9+), `patch`, `git`,
`qemu-arm` (`qemu-user` package), `make` and network access for the first
build. Python 3.14+ (with the standard `compression.zstd` module) or the
`zstd` command is used to check the FAT boot initramfs. The build downloads a
static `proot` binary (pinned and SHA-256-verified) into `build/cache/`.

```sh
make image      # download base + install bthidhub + build and verify image
make check      # compile-check Python and run the host tests
```

Set `IMAGE_NAME` to override the local output prefix, for example
`IMAGE_NAME=rpi-bthub-latest make image`. The GitHub Action uses that name.

`build/build-image.sh` does the following:

1. Downloads the official **2025-05-13 Raspberry Pi OS Lite 32-bit Bookworm**
   image and verifies its SHA-256
   (`a73d68b618c3ca40190c1aa04005a4dafcf32bc861c36c0d1fc6ddc48a370b6e`).
2. Extracts the ext4 root filesystem with `debugfs` and records its contents.
3. Copies the vendored bthidhub (`vendor/bthidhub`, commit `1390d45b...`) to
   `/home/pi/bthidhub` and applies every `build/patches/*.patch` in name order:
   `auto-capture.patch` (HID capture defaults to on), `local-controls.patch`
   (hotkeys, pairing mode and LED) and `unlock-web.patch` (web interface
   without login).
4. Fetches the pinned `Dreamsorcerer/bluez` fork (commit `ff0a347c...`) into
   `build/cache/`.
5. Refreshes the apt package lists and resolves the package URIs inside the
   emulated rootfs with `proot + qemu-arm`. apt's HTTP method can stall under
   emulation when a mirror closes a connection, so `build/fetch_apt_packages.py`
   downloads the `.deb` files on the host (with checksum checks), and the
   installer uses `apt-get install --no-download` from that cache.
6. Runs `build/install-bthidhub.sh` inside the 32-bit ARM root filesystem with
   `proot -0 -r ... -q qemu-arm`. It installs the same apt packages as
   `on_pi_setup.sh`, runs `pip3 install -r requirements.txt
   --break-system-packages`, builds and installs the BlueZ fork with the same
   `./configure` options, installs `sdp_record.xml`, `input.conf`, `main.conf`
   and `remapper.service` (through `bthidhub-remapper`), enables the services
   and sets the host name to `bthidhub`.
7. Applies the image payload (`image/root`): the default open
   `wpa_supplicant.conf`, `dnsmasq` config, `bthidhub-wifi.service`,
   `bthidhub-wifi-config.service`, NetworkManager drop-in, `wifi_gate.py`,
   `wifi_config.py`, the `bthidhub-remapper` launcher and the Imager
   customisation shim (`imager_custom`); masks the interactive first-boot
   units, `NetworkManager-wait-online.service` and `wpa_supplicant.service`;
   sets the `pi` password from upstream's `install/userconf`.
   `remapper.service` uses the launcher so bthidhub still starts if Imager
   renames `pi` and moves `/home/pi`.
8. Copies only the new and changed files into the real ext4 image with
   `debugfs`, growing the root partition if necessary, and runs `e2fsck`.
9. Writes `wpa_supplicant.conf` to the FAT boot partition, verifies the
   finished image with `build/verify_image.py`, compresses it with `xz`, and
   writes the SHA-256 checksum.
10. Writes and checks the local Raspberry Pi Imager manifest
    (`rpi400-btkbd-<date>.rpi-imager-manifest`), with the icon and image hashes,
    and writes `BUILD-INFO.txt`. The GitHub Actions workflow then regenerates
    the manifest with hosted release URLs and publishes it with the image.

Output in `build/out/`:

| File | Purpose |
| --- | --- |
| `rpi400-btkbd-<date>.img.xz` | The image to flash |
| `rpi400-btkbd-<date>.img.xz.sha256` | Checksum |
| `rpi400-btkbd-<date>.rpi-imager-manifest` | Local Raspberry Pi Imager manifest (needed for OS customisation in Imager 2.x) |
| `rpi400-btkbd-icon.png` | Icon copied beside the manifest |
| `BUILD-INFO.txt` | Base image, bthidhub and BlueZ commits, build details |

When `IMAGE_NAME=rpi-bthub-latest`, the image, checksum and manifest are named
`rpi-bthub-latest.*`; the icon stays `rpi400-btkbd-icon.png` and
`BUILD-INFO.txt` keeps its name. The GitHub Action publishes these files as
release assets and replaces the local manifest with the hosted manifest whose
image and icon URLs point at that release.

Flash it like any Raspberry Pi OS image:

```sh
xz -dc build/out/rpi400-btkbd-*.img.xz | dd of=/dev/sdX bs=4M conv=fsync
```

or use Raspberry Pi Imager with the OS customisation described above.
Raspberry Pi OS expands the root filesystem to fill the card on first boot.

## Tests

```sh
make check
```

The host tests (119 tests) cover:

* the manual Wi-Fi gate: the access point is off until a toggle, `SIGUSR1`
  toggles it on/off, queued toggles, recovery after access point failure, and
  the start/stop sequence of `wpa_supplicant`, `dnsmasq`, `ip` and `rfkill`
  (`tests/test_wifi_gate.py`);
* hotkeys, pairing mode and default capture: shortcut detection with and
  without a reported Fn key (including blocking pairing when another key or
  Ctrl/Alt is held), swallowing shortcut reports on keyboards without Fn and
  on compatibility mode's virtual keyboard, power LED timer trigger and
  restore, Wi-Fi signal command, discoverable and pairable pairing mode with
  auto-confirm, patch application and Python compilation, and capture defaults
  (`tests/test_hotkeys.py`);
* the shipped files and units: default open `wpa_supplicant.conf` with the
  optional password example, DHCP range, NetworkManager unmanaged device,
  service ordering without boot cycles, payload application in a fake root
  (masks, enable links, `shadow`, hostname, Imager helper backup), the Imager
  customisation shim ignoring client Wi-Fi and SSH while keeping country, the
  remapper launcher, the multi-patch build step, and that the unlock patch
  supplies the `pi` identity without a session, so the web interface opens
  without a login (`tests/test_payload.py`);
* Raspberry Pi Imager support: Wi-Fi country parsing/override and optional
  password security in `wifi_config.py`, local and hosted manifest
  creation/checking, URL and date validation, icon and release workflow checks
  (`tests/test_imager_support.py`);
* host-side apt package fetching: URI parsing, checksum checks and cached
  files (`tests/test_fetch_apt.py`);
* the build helper's tree snapshot/diff logic (`tests/test_image_tree.py`);
* `build/install-bthidhub.sh` syntax and the upstream install steps it runs;
  the image builder restores a newline that upstream's `config_replacer.py`
  drops in `bluetooth.service` (`deviceinfoNotifyAccess=main`).

`build/verify_image.py` checks the completed image without mounting it: the
boot-partition `wpa_supplicant.conf`, a clean root filesystem, every payload
file and mode, the installed bthidhub tree against the vendored files with all
patches applied (unlocked web interface, default capture, hotkey/pairing/LED
support), the manual `SIGUSR1` Wi-Fi gate, the 32-bit ARM modified `bluetoothd`
with bthidhub's plugins and relaxed service settings, Bluetooth configs,
installed Python packages, Raspberry Pi Imager support files, firstboot cmdline
hook and FAT initramfs `imager_fixup` hook, Wi-Fi service/units/masks, remapper
launcher, account, host name, build marker and that none of the old
`rpi400-btkbd` files remain.

## Layout

| Path | Contents |
| --- | --- |
| `vendor/bthidhub/` | Runtime files from upstream bthidhub at commit `1390d45b...` (MIT) and the install inputs used by the build |
| `vendor/bthidhub/VENDOR.md` | Upstream source and local patch notes |
| `build/build-image.sh` | Image build entry point |
| `build/apt-common.sh` | Shared apt package list and options for the build
| `build/apt-prepare.sh` | Refreshes apt lists and prints package URIs inside the emulated rootfs |
| `build/fetch_apt_packages.py` | Downloads resolved apt packages on the host (avoids qemu/proot apt HTTP stalls) |
| `build/install-bthidhub.sh` | Non-interactive version of bthidhub's `setup.sh` / `on_pi_setup.sh`, run inside the emulated ARM rootfs |
| `build/patches/auto-capture.patch` | Captures and forwards USB HID devices by default |
| `build/patches/local-controls.patch` | Adds Wi-Fi and pairing shortcuts, auto-confirm pairing and power LED blink |
| `build/patches/unlock-web.patch` | Unlocks bthidhub's web interface |
| `build/apply_payload.py` | Copies the payload and appliance configuration into the extracted rootfs |
| `build/image_tree.py` | Snapshots the rootfs tree and copies changes into the ext4 image |
| `build/patch_boot.py` | Writes `wpa_supplicant.conf` to the FAT boot partition |
| `build/make_imager_manifest.py` | Writes and checks local or hosted Raspberry Pi Imager manifests |
| `build/rpi400-btkbd-icon.png` | Icon for the Imager manifest |
| `build/verify_image.py` | Checks the finished image |
| `.github/workflows/rpi-bthub-latest.yml` | Builds and publishes the rolling `rpi-bthub-latest` release with the hosted Imager manifest |
| `image/root/` | Files added to the root filesystem |
| `image/root/etc/wpa_supplicant/wpa_supplicant.conf` | Default open `pi400kb` access point configuration (SSID and optional password editable) |
| `image/root/usr/lib/raspberrypi-sys-mods/imager_custom` | Imager customisation shim: keeps local settings and country, ignores Imager network and SSH settings |
| `image/root/usr/local/lib/bthidhub-wifi/wifi_gate.py` | Keeps the access point off until `Fn+Super+Tab` signals `SIGUSR1`, then toggles it on/off |
| `image/root/usr/local/lib/bthidhub-wifi/wifi_config.py` | Copies the boot Wi-Fi config, applies Imager Wi-Fi country and optional-password security |
| `image/root/usr/local/bin/bthidhub-remapper` | Starts bthidhub from the renamed user's home directory |
| `image/root/lib/systemd/system/remapper.service` | Adapted remapper unit using the launcher |
| `image/root/etc/systemd/system/bthidhub-wifi*.service` | Wi-Fi gate and boot-partition config copy units |
| `tests/` | Host unit tests |

## Notes and limitations

* `remapper.service` is wanted by `multi-user.target` but is not ordered after
  it, so it cannot create a systemd ordering cycle or block boot. Its optional
  ACT LED trigger writes ignore a missing LED, and it restarts if bthidhub
  exits. `bthidhub-wifi.service` starts with Wi-Fi off and does not depend on
  Bluetooth, so a delayed or failed Bluetooth service cannot affect the access
  point. The hotkey uses `systemctl kill --signal=SIGUSR1`; if the service has
  not started yet, that signal fails harmlessly, and the gate logs errors and
  stays ready for the next toggle.
* `bluetooth.service` restarts if `bluetoothd` crashes. The Wi-Fi config
  service logs an error and keeps the existing `/etc` configuration if it
  cannot copy the boot file; the Wi-Fi gate logs access-point start errors and
  keeps running so the next shortcut press can try again.
* The build runs bthidhub's installer under `proot` + `qemu-arm`; it takes a
  while because the BlueZ fork is compiled under emulation. apt may upgrade
  packages that the new development packages depend on; the kernel and the
  FAT boot files are not changed (initramfs regeneration is skipped because
  the real boot initrd lives on the boot partition).
* `make image` skips upstream's optional `mypyc` step: upstream notes the
  project works without it, and the pinned mypy 2.3.0 reports type errors in
  upstream `hid_devices.py`. bthidhub is therefore left as plain Python.
* bthidhub's own `setup.sh` also runs `apt-get upgrade -y` on the Pi. The
  image build runs `apt-get update` and installs only the development packages
  bthidhub needs, without a full upgrade, so the kernel and boot partition stay
  at the pinned Raspberry Pi OS release. apt package downloads are resolved in
  the emulated rootfs but fetched on the host with checksum checks, because
  apt's HTTP method can stall under `proot` + `qemu-arm` when a mirror closes
  the connection.
* The pairing network is open by default and the web interface has no login,
  as intended. The access point starts off and stays on after `Fn+Super+Tab`
  until you turn it off with the same shortcut or the service stops/reboots.
  Anyone in range can use the web interface while the access point is on. Do
  not leave it on in an untrusted place. Set a password in
  `/boot/firmware/wpa_supplicant.conf` to secure the access point.
* The access point can be toggled at any time with `Fn+Super+Tab`, including
  while a Bluetooth host is connected; a host connection does not turn it off.
* Hotkeys use the captured keyboard (the Pi 400 internal keyboard, or a USB
  keyboard that bthidhub captures). On the Pi 400 the Fn key is handled inside
  the keyboard and is not visible to Linux, so `Super+Tab` and `Super+Shift`
  work directly. Keyboards that report `KEY_FN` must hold Fn as well. The
  shortcut reports are swallowed only on keyboards that do not report
  `KEY_FN`; if `/sys/class/leds` has no `PWR` or `ACT` LED, pairing mode still
  works but the LED cannot blink.
* Pairing mode lasts up to 120 s and accepts pairing requests automatically
  while it is active. Press `Fn+Super+Shift` again to cancel it, or let a host
  connection or the timeout stop it and restore the LED state.
* The image is 32-bit Bookworm because bthidhub's install script is written for
  Bookworm. The default `country=GB` and channel 1 are only defaults; change
  them in `wpa_supplicant.conf` if needed, or set the Wi-Fi country in
  Raspberry Pi Imager.
* Raspberry Pi Imager's Wi-Fi SSID/password and SSH (Remote access) settings
  are ignored on this image: `wlan0` is reserved for the pairing access point
  and SSH stays off by default. Only the Imager Wi-Fi country is applied. Set
  the access point SSID and optional password in
  `/boot/firmware/wpa_supplicant.conf`.
* The Imager customisation step relies on the Raspberry Pi OS firstboot files
  and the FAT initramfs `imager_fixup` hook that are already in the pinned
  base image; `build/verify_image.py` checks those files and the cmdline hook
  are present in all four boot initramfs images. The local manifest uses
  `file://` URIs, so regenerate it if you move local files. The GitHub Actions
  manifest uses absolute release asset URLs instead.
* This project no longer provides pi400kb USB gadget mode, the custom BLE
  HOGP daemon, the HDMI status screen, the old NetworkManager captive portal
  or its old pairing key combination.
