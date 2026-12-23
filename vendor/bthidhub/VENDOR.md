# Vendored bthidhub

Source: <https://github.com/Dreamsorcerer/bthidhub>
Commit: `1390d45b0a89345b7603956e18ea7bd38d0c4e92`
License: MIT (see `LICENSE`)

Only the files needed to build and run bthidhub in the image are vendored.
Upstream documentation, screenshots, type-checking stubs, interactive and
Windows install helpers and duplicate unminified web assets are omitted. All
included upstream files are unmodified; `VENDOR.md` is a local provenance
note. The image build copies the tree to `/home/pi/bthidhub` and applies every
patch in `build/patches/` in name order:

* `auto-capture.patch` changes `hid_devices.py` so USB HID devices are captured
  by default (the web interface's Capture setting starts enabled; an explicit
  `capture: false` config value is still respected).
* `local-controls.patch` adds `local_controls.py` and wires it into
  `hid_devices.py`, `compatibility_device.py` and `remapper.py`: `Fn+Super+Tab`
  toggles the `pi400kb` access point, `Fn+Super+Shift` toggles pairing mode and
  blinks the power LED, and `adapter.py` / `agent.py` make pairing mode
  discoverable, pairable and auto-confirmed for up to 120 s. It also buffers
  boot keyboard reports so shortcut keys are swallowed on keyboards without
  `KEY_FN` (including the Pi 400 internal keyboard).
* `unlock-web.patch` adds `PiIdentityPolicy` and changes
  `PiAuthorizationPolicy` in `web.py`, so every web request is treated as the
  `pi` user without a login session.

Upstream's optional `mypyc` step is skipped because the pinned mypy 2.3.0
reports type errors in upstream `hid_devices.py`; upstream notes the project
is usable without compilation. The BlueZ service file gets one newline
restored after upstream's `config_replacer.py` (which glues
`NotifyAccess=main` onto the plugin list).

The image installs bthidhub as the upstream README describes (Raspberry Pi OS
32-bit Lite, Bookworm): apt dependencies, `requirements.txt` with
`--break-system-packages`, `Dreamsorcerer/bluez` built from source, the
`input.conf` / `main.conf` / `sdp_record.xml` files and `remapper.service`.
`remapper.service` is changed to run `/usr/local/bin/bthidhub-remapper` with
`WorkingDirectory=/`, so bthidhub still starts if Raspberry Pi Imager renames
the `pi` user and moves `/home/pi`. The install is done at image build time by
`build/install-bthidhub.sh` instead of over SSH.
