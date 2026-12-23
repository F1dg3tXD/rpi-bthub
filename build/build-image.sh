#!/usr/bin/env bash
# Build the bthidhub SD card image on top of Raspberry Pi OS Lite (32-bit,
# Bookworm), following the upstream bthidhub install instructions.
#
# Nothing here needs root or loop devices: the armhf root filesystem is
# extracted with debugfs, bthidhub is installed inside it with proot +
# qemu-arm, and the changed files are written back with debugfs.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$HERE")"
CACHE="$ROOT/build/cache"
WORK="$ROOT/build/work"
OUT="$ROOT/build/out"

BASE_FILE="2025-05-13-raspios-bookworm-armhf-lite.img.xz"
BASE_URL="https://downloads.raspberrypi.com/raspios_lite_armhf/images/raspios_lite_armhf-2025-05-13/$BASE_FILE"
BASE_SHA="a73d68b618c3ca40190c1aa04005a4dafcf32bc861c36c0d1fc6ddc48a370b6e"

BTHIDHUB_COMMIT="1390d45b0a89345b7603956e18ea7bd38d0c4e92"
BLUEZ_REPO="https://github.com/Dreamsorcerer/bluez.git"
BLUEZ_COMMIT="ff0a347c5e0e340cb3fc29419b1640a58d039b6c"
BLUEZ_CACHE="$CACHE/bluez-ff0a347c"

PROOT_FILE="proot-v5.5.0-x86_64-static"
PROOT_URL="https://github.com/proot-me/proot/releases/download/v5.5.0/proot"
PROOT_SHA="db185300a9daabbce86aca7632d8c7fdc4249f6f153171954013b70c5f491ec0"

IMAGE_NAME="${IMAGE_NAME:-rpi400-btkbd-$(date +%Y-%m-%d)}"

log() { printf '\n==> %s\n' "$*"; }

mkdir -p "$CACHE" "$WORK" "$OUT"

for tool in curl xz dd debugfs e2fsck resize2fs dumpe2fs mcopy python3 patch \
            git qemu-arm sha256sum; do
    command -v "$tool" >/dev/null || {
        echo "$tool is required on the build host" >&2
        exit 1
    }
done

# --- 1. base image and helpers ---------------------------------------------
if [ ! -f "$CACHE/$BASE_FILE" ]; then
    log "downloading $BASE_FILE"
    curl -fL --retry 3 -o "$CACHE/$BASE_FILE.part" "$BASE_URL"
    mv "$CACHE/$BASE_FILE.part" "$CACHE/$BASE_FILE"
fi
log "verifying the base image"
echo "$BASE_SHA  $CACHE/$BASE_FILE" | sha256sum -c -

BASE_IMG="$CACHE/${BASE_FILE%.xz}"
if [ ! -f "$BASE_IMG" ]; then
    log "decompressing the base image"
    xz -dk -T0 "$CACHE/$BASE_FILE"
fi

PROOT="$CACHE/$PROOT_FILE"
if [ ! -x "$PROOT" ]; then
    log "downloading proot"
    curl -fL --retry 3 -o "$PROOT" "$PROOT_URL"
    chmod +x "$PROOT"
fi
echo "$PROOT_SHA  $PROOT" | sha256sum -c -

# --- 2. partition layout and root filesystem -------------------------------
read -r ROOT_OFF ROOT_LEN ROOT_INDEX < <(python3 - "$BASE_IMG" <<'PY'
import struct, sys
with open(sys.argv[1], "rb") as fh:
    mbr = fh.read(512)
for index in range(4):
    entry = mbr[446 + 16 * index:446 + 16 * (index + 1)]
    if entry[4] != 0x83:
        continue
    start, count = struct.unpack_from("<II", entry, 8)
    print(start * 512, count * 512, index)
    break
PY
)
BASE_ROOT_LEN="$ROOT_LEN"
log "root filesystem: offset=$ROOT_OFF bytes length=$ROOT_LEN"

ROOTFS="$WORK/root.ext4"
ROOTDIR="$WORK/rootdir"
log "extracting the root filesystem"
dd if="$BASE_IMG" of="$ROOTFS" bs=8M iflag=skip_bytes,count_bytes \
   skip="$ROOT_OFF" count="$ROOT_LEN" status=none

rm -rf "$ROOTDIR"
mkdir -p "$ROOTDIR"
debugfs -R "rdump / $ROOTDIR" "$ROOTFS" > "$WORK/rdump.log" 2>&1 || true
if [ ! -f "$ROOTDIR/etc/os-release" ]; then
    tail -30 "$WORK/rdump.log" >&2
    echo "could not extract the root filesystem" >&2
    exit 1
fi

log "recording the unmodified tree"
python3 "$HERE/image_tree.py" snapshot "$ROOTDIR" "$WORK/baseline.json"

# --- 3. put bthidhub and the pinned BlueZ fork in place --------------------
log "copying vendored bthidhub and applying local patches"
BTHIDHUB_DIR="$ROOTDIR/home/pi/bthidhub"
mkdir -p "$BTHIDHUB_DIR"
cp -a "$ROOT/vendor/bthidhub/." "$BTHIDHUB_DIR/"
rm -rf "$BTHIDHUB_DIR/.git" "$BTHIDHUB_DIR/__pycache__"
for patch_file in "$HERE"/patches/*.patch; do
    (cd "$BTHIDHUB_DIR" && patch -p1 --batch -i "$patch_file")
done

if [ ! -d "$BLUEZ_CACHE" ]; then
    log "fetching Dreamsorcerer/bluez $BLUEZ_COMMIT"
    rm -rf "$WORK/bluez-clone"
    git clone -q "$BLUEZ_REPO" "$WORK/bluez-clone"
    git -C "$WORK/bluez-clone" checkout -q "$BLUEZ_COMMIT"
    test "$(git -C "$WORK/bluez-clone" rev-parse HEAD)" = "$BLUEZ_COMMIT"
    mkdir -p "$BLUEZ_CACHE"
    git -C "$WORK/bluez-clone" archive "$BLUEZ_COMMIT" \
        | tar -x -C "$BLUEZ_CACHE"
    echo "$BLUEZ_COMMIT" > "$CACHE/bluez-ff0a347c.commit"
fi
if [ "$(cat "$CACHE/bluez-ff0a347c.commit" 2>/dev/null || true)" != "$BLUEZ_COMMIT" ]; then
    echo "cached BlueZ tree is not $BLUEZ_COMMIT (remove $BLUEZ_CACHE)" >&2
    exit 1
fi
rm -rf "$BTHIDHUB_DIR/install/on_rpi/bluez"
cp -a "$BLUEZ_CACHE" "$BTHIDHUB_DIR/install/on_rpi/bluez"

# --- 4a. resolve and fetch apt packages on the host -------------------------
# apt's HTTP method can stall under proot + qemu-arm when a mirror closes the
# connection.  Refresh the package lists and print the package URIs inside the
# rootfs, then download the .deb files on the host; apt installs them offline.
log "resolving apt package downloads (proot + qemu-arm)"
mkdir -p "$ROOTDIR/mnt"
"$PROOT" -0 -r "$ROOTDIR" -q "$(command -v qemu-arm)" \
    -b /dev -b /proc -b /sys -b /etc/resolv.conf -b "$HERE:/mnt" -w /root \
    /usr/bin/env PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    /bin/bash /mnt/apt-prepare.sh > "$WORK/apt-prepare.log" 2>&1 || {
    echo "apt package resolution failed; last lines of $WORK/apt-prepare.log:" >&2
    tail -60 "$WORK/apt-prepare.log" >&2
    exit 1
}
python3 "$HERE/fetch_apt_packages.py" \
    "$ROOTDIR/tmp/bthidhub-apt-uris.txt" "$ROOTDIR/var/cache/apt/archives"
rm -f "$ROOTDIR/tmp/bthidhub-apt-uris.txt"

# --- 4b. install bthidhub inside the emulated 32-bit ARM rootfs -------------
log "installing bthidhub with apt, pip and the BlueZ fork (proot + qemu-arm)"
env MAKE_JOBS="${MAKE_JOBS:-$(nproc)}" BTHIDHUB_APT_PREFETCHED=1 \
    "$PROOT" -0 -r "$ROOTDIR" -q "$(command -v qemu-arm)" \
    -b /dev -b /proc -b /sys -b /etc/resolv.conf -b "$HERE:/mnt" -w /root \
    /usr/bin/env PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    /bin/bash -s < "$HERE/install-bthidhub.sh" > "$WORK/install.log" 2>&1 || {
    echo "bthidhub installation failed; last lines of $WORK/install.log:" >&2
    tail -60 "$WORK/install.log" >&2
    exit 1
}
# Do not ship the packages fetched for the build.
rm -f "$ROOTDIR"/var/cache/apt/archives/*.deb \
    "$ROOTDIR"/var/cache/apt/archives/partial/*.deb 2>/dev/null || true
# proot leaves an empty host-rootfs mount point in the chroot directory.
chmod -R u+rwX "$ROOTDIR/host-rootfs" 2>/dev/null || true
rm -rf "$ROOTDIR/host-rootfs"

# --- 5. image payload and appliance configuration --------------------------
log "applying the image payload"
PASSWORD_HASH="$(cut -d: -f2 "$ROOT/vendor/bthidhub/install/userconf")"
python3 "$HERE/apply_payload.py" "$ROOTDIR" "$ROOT/image/root" \
    --password-hash "$PASSWORD_HASH"

built="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
cat > "$ROOTDIR/etc/bthidhub-image" <<INFO
bthidhub image
base:    2025-05-13-raspios-bookworm-armhf-lite
built:   $built
bthidhub: $BTHIDHUB_COMMIT
bluez:   $BLUEZ_COMMIT
INFO
chmod 644 "$ROOTDIR/etc/bthidhub-image"

# --- 6. copy the changes into the ext4 image --------------------------------
read -r NEED FREE < <(python3 - "$WORK/baseline.json" "$ROOTDIR" "$ROOTFS" "$HERE" <<'PY'
import json, subprocess, sys
sys.path.insert(0, sys.argv[4])
import image_tree
before = json.load(open(sys.argv[1], encoding="utf-8"))
after = image_tree.snapshot(sys.argv[2])
dirs, files, links, _removed = image_tree.changed(before, after)
need = sum(after[p]["size"] for p in files)
need += 4096 * (len(dirs) + len(files) + len(links))
out = subprocess.run(["dumpe2fs", "-h", sys.argv[3]],
                     capture_output=True, text=True).stdout
blocks = int([l for l in out.splitlines()
              if l.startswith("Free blocks:")][0].split(":")[1])
size = int([l for l in out.splitlines()
            if l.startswith("Block size:")][0].split(":")[1])
print(need, blocks * size)
PY
)
if [ "$NEED" -gt $(( FREE * 9 / 10 )) ]; then
    CUR="$(stat -c%s "$ROOTFS")"
    EXTRA_MB=$(( (NEED - FREE + 1048575) / 1048576 + 128 ))
    NEW_MB=$(( (CUR / 1048576 + EXTRA_MB + 255) / 256 * 256 ))
    log "growing the root filesystem image to ${NEW_MB} MiB for the new files"
    truncate -s "${NEW_MB}M" "$ROOTFS"
    resize2fs "$ROOTFS" >/dev/null
    ROOT_LEN=$(( NEW_MB * 1048576 ))
fi

log "writing changed files into the root filesystem"
python3 "$HERE/image_tree.py" sync "$WORK/baseline.json" "$ROOTDIR" "$ROOTFS"

log "checking the root filesystem"
set +e
e2fsck -fy "$ROOTFS" > "$WORK/e2fsck.log" 2>&1
FSCK_STATUS=$?
set -e
if [ "$FSCK_STATUS" -gt 2 ]; then
    tail -30 "$WORK/e2fsck.log"
    echo "e2fsck failed with status $FSCK_STATUS" >&2
    exit 1
fi
tail -2 "$WORK/e2fsck.log"

# --- 7. assemble the final image -------------------------------------------
FINAL_IMG="$WORK/final.img"
log "assembling the final image"
cp -f --reflink=auto "$BASE_IMG" "$FINAL_IMG"
if [ "$ROOT_LEN" != "$BASE_ROOT_LEN" ]; then
    python3 - "$FINAL_IMG" "$ROOT_INDEX" "$ROOT_OFF" "$ROOT_LEN" <<'PY'
import struct, sys
path = sys.argv[1]
index, offset, length = int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
with open(path, "r+b") as fh:
    fh.truncate(offset + length)
    fh.seek(446 + 16 * index + 8)
    fh.write(struct.pack("<II", offset // 512, length // 512))
PY
fi
dd if="$ROOTFS" of="$FINAL_IMG" bs=8M oflag=seek_bytes conv=notrunc \
   seek="$ROOT_OFF" status=none

log "adding wpa_supplicant.conf to the boot partition"
python3 "$HERE/patch_boot.py" "$FINAL_IMG" \
    "$ROOT/image/root/etc/wpa_supplicant/wpa_supplicant.conf"

log "verifying the finished image"
python3 "$HERE/verify_image.py" "$FINAL_IMG" "$ROOT/image/root"

# --- 8. compress and checksum ----------------------------------------------
log "compressing"
rm -f "$OUT/$IMAGE_NAME.img.xz" "$OUT/$IMAGE_NAME.img.xz.sha256" \
    "$OUT/$IMAGE_NAME.rpi-imager-manifest"
xz -T0 -6 -c "$FINAL_IMG" > "$OUT/$IMAGE_NAME.img.xz"
( cd "$OUT" && sha256sum "$IMAGE_NAME.img.xz" > "$IMAGE_NAME.img.xz.sha256" )

log "creating the Raspberry Pi Imager manifest"
MANIFEST_NAME="$IMAGE_NAME.rpi-imager-manifest"
python3 "$HERE/make_imager_manifest.py" --image "$OUT/$IMAGE_NAME.img.xz" \
    --uncompressed "$FINAL_IMG" --output "$OUT/$MANIFEST_NAME"
python3 "$HERE/make_imager_manifest.py" --check "$OUT/$MANIFEST_NAME"

cat > "$OUT/BUILD-INFO.txt" <<INFO
image:    $IMAGE_NAME.img.xz
manifest: $MANIFEST_NAME (Raspberry Pi Imager customisation: systemd)
built:    $built
base:     $BASE_URL
base sha: $BASE_SHA
size:     $(stat -c%s "$OUT/$IMAGE_NAME.img.xz") bytes compressed
info:     Raspberry Pi OS Lite (32-bit, Bookworm) + bthidhub
bthidhub: $BTHIDHUB_COMMIT
bluez:    $BLUEZ_COMMIT (Dreamsorcerer/bluez fork)
account:  pi / raspberry by default; set with Raspberry Pi Imager
ssh:      off by default; Imager remote access setting ignored
wifi:     access point from /boot/firmware/wpa_supplicant.conf, default open "pi400kb"
ssid/pw:  edit /boot/firmware/wpa_supplicant.conf; uncomment psk for a password
imager:   Imager Wi-Fi network and SSH settings ignored; Wi-Fi country kept
country:  from Raspberry Pi Imager Localisation (default GB)
web:      http://10.42.0.1:8080/ when Wi-Fi is on (no login)
wifi ap:  off at boot; Fn+Super+Tab toggles the access point
pairing:  Fn+Super+Shift toggles pairing mode and blinks the power LED
hid:      USB HID devices are captured by default
INFO

log "done"
ls -l "$OUT"
cat "$OUT/$IMAGE_NAME.img.xz.sha256"
