#!/usr/bin/env bash
# Install bthidhub into the emulated Raspberry Pi OS (32-bit) root filesystem.
#
# This script runs as fake root inside the armhf chroot (proot + qemu-arm).
# It follows upstream bthidhub's setup.sh and on_pi_setup.sh, made
# non-interactive for an image build: no SSH, no reboot, no ACT LED poke.
set -euxo pipefail

export DEBIAN_FRONTEND=noninteractive
export HOME=/root
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export PIP_DISABLE_PIP_VERSION_CHECK=1
export MAKE_JOBS="${MAKE_JOBS:-8}"

# The build script binds the build directory at /mnt and shares the apt
# package list and options there through apt-common.sh.
source /mnt/apt-common.sh

BTHIDHUB=/home/pi/bthidhub
ON_RPI="$BTHIDHUB/install/on_rpi"

# The real boot initrd lives on the FAT boot partition, not in this root
# filesystem.  Regenerating the unused /boot copies under emulation would
# only take minutes, so the dpkg trigger is skipped during apt-get install.
RESTORE_INITRAMFS=0
if [ -f /usr/sbin/update-initramfs ] \
        && [ ! -e /usr/sbin/update-initramfs.real ]; then
    mv /usr/sbin/update-initramfs /usr/sbin/update-initramfs.real
    ln -s /bin/true /usr/sbin/update-initramfs
    RESTORE_INITRAMFS=1
fi

# --- dependencies from on_pi_setup.sh --------------------------------------
# The base image ships stale package lists; the May-2025 versions are no
# longer on the mirrors, so refresh them as upstream's on_pi_setup.sh does.
# The image build resolves the package URIs in the chroot and downloads the
# .deb files on the host (apt's HTTP method can stall under proot + qemu-arm
# when a mirror closes a connection).  With BTHIDHUB_APT_PREFETCHED=1 all
# packages are already in /var/cache/apt/archives, so apt does not download.
if [ "${BTHIDHUB_APT_PREFETCHED:-0}" = "1" ]; then
    apt-get "${APT_OPTIONS[@]}" install -y --no-download \
        "${APT_PACKAGES[@]}"
else
    apt-get "${APT_OPTIONS[@]}" update
    apt-get "${APT_OPTIONS[@]}" install -y "${APT_PACKAGES[@]}"
fi

if [ "$RESTORE_INITRAMFS" = "1" ]; then
    rm -f /usr/sbin/update-initramfs
    mv /usr/sbin/update-initramfs.real /usr/sbin/update-initramfs
fi

# --- Python requirements ---------------------------------------------------
pip3 install -r "$BTHIDHUB/requirements.txt" --break-system-packages

# --- modified BlueZ fork (Dreamsorcerer/bluez, pinned by the build) --------
cd "$ON_RPI/bluez"
autoreconf -fvi
./configure --prefix=/usr --sysconfdir=/etc --localstatedir=/var \
    --disable-a2dp --disable-avrcp --disable-network --disable-manpages
automake
make -j"$MAKE_JOBS"
make install

# --- system configuration from on_pi_setup.sh ------------------------------
python3 "$ON_RPI/config_replacer.py"
# config_replacer.py replaces the ExecStart line without a trailing newline,
# which glues NotifyAccess=main onto the plugin list (and disables the
# deviceinfo plugin).  Restore the line break; everything else is upstream.
if grep -q 'deviceinfoNotifyAccess=main' /lib/systemd/system/bluetooth.service; then
    sed -i 's/deviceinfoNotifyAccess=main/deviceinfo\nNotifyAccess=main/' \
        /lib/systemd/system/bluetooth.service
fi
cp "$BTHIDHUB/sdp_record_template.xml" /etc/bluetooth/sdp_record.xml
sed -i 's/{}//' /etc/bluetooth/sdp_record.xml
cp "$ON_RPI/input.conf" /etc/bluetooth/input.conf
cp "$ON_RPI/main.conf" /etc/bluetooth/main.conf
sed -i 's/^ProtectSystem/#ProtectSystem/' /lib/systemd/system/bluetooth.service
sed -i 's/^PrivateTmp/#PrivateTmp/' /lib/systemd/system/bluetooth.service
# Let systemd restart bluetoothd after a crash instead of leaving it failed.
sed -i 's/^#Restart=on-failure$/Restart=on-failure\nRestartSec=2/' \
    /lib/systemd/system/bluetooth.service

# The image payload replaces this with the adapted unit that starts bthidhub
# through /usr/local/bin/bthidhub-remapper and has no boot ordering cycle.
cp "$ON_RPI/remapper.service" /lib/systemd/system/remapper.service
chmod 644 /lib/systemd/system/remapper.service

# systemctl enable writes the wants symlinks even inside a chroot.  daemon-reload
# and start cannot run without systemd, so those two upstream calls are skipped.
systemctl enable bluetooth
systemctl enable remapper.service

sed -Ei 's/^127\.0\.1\.1.*$/127.0.1.1\tbthidhub/' /etc/hosts
echo bthidhub > /etc/hostname

# Upstream's optional mypyc step is skipped: the pinned mypy 2.3.0 reports
# type errors in upstream hid_devices.py, and upstream notes the project is
# already usable without compilation.
