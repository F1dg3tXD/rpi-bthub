# Shared apt settings, sourced by apt-prepare.sh and install-bthidhub.sh
# inside the emulated rootfs (build/ is bind-mounted at /mnt).
APT_OPTIONS=(-o Acquire::http::Pipeline-Depth=0 -o Acquire::http::Timeout=30 \
    -o Acquire::http::Retries=5 -o Acquire::ForceIPv4=true)
APT_PACKAGES=(git libcairo2-dev libdbus-1-dev libgirepository1.0-dev \
    libglib2.0-dev libudev-dev libical-dev libreadline-dev autoconf automake \
    libtool python3-pip)
