.PHONY: all image test compile check clean distclean

all: image

## Build the SD card image from Raspberry Pi OS Lite (32-bit, Bookworm).
image:
	bash build/build-image.sh

## Run the tests on the build host.
test:
	PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests \
		-p 'test_*.py' -v

## Byte-compile the payload and build helpers (kept out of the source tree).
compile:
	@set -e; tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; \
		PYTHONPYCACHEPREFIX="$$tmp" python3 -m compileall -q \
		build/apply_payload.py build/image_tree.py build/patch_boot.py \
		build/fetch_apt_packages.py \
		build/make_imager_manifest.py build/verify_image.py \
		image/root/usr/local/lib/bthidhub-wifi/wifi_gate.py \
		image/root/usr/local/lib/bthidhub-wifi/wifi_config.py tests

## Everything CI would run.
check: compile test

clean:
	rm -rf build/work build/out build/__pycache__ tests/__pycache__ \
		image/root/usr/local/lib/bthidhub-wifi/__pycache__

## Also drop the downloaded base image, proot and BlueZ clone.
distclean: clean
	rm -rf build/cache
