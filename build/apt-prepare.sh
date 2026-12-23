#!/bin/bash
# Runs inside the emulated rootfs with the build directory mounted at /mnt.
# Refresh the apt lists and print the package URIs for the host fetcher.
set -euxo pipefail

export DEBIAN_FRONTEND=noninteractive
source /mnt/apt-common.sh

apt-get "${APT_OPTIONS[@]}" update
apt-get "${APT_OPTIONS[@]}" --print-uris --yes install "${APT_PACKAGES[@]}" \
    > /tmp/bthidhub-apt-uris.txt
