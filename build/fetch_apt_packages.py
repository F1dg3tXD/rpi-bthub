#!/usr/bin/env python3
"""Download .deb files listed by ``apt-get --print-uris`` on the build host.

apt's HTTP method can stall under proot + qemu-arm when a mirror closes a
connection.  The image build resolves the package URIs inside the emulated
rootfs (fast, no download), fetches missing files with this host helper, and
then runs ``apt-get install --no-download`` inside the rootfs.
"""

import argparse
import concurrent.futures
import hashlib
import os
import re
import sys
import tempfile
import time
import urllib.request

LINE_RE = re.compile(r"^'([^']+)'\s+(\S+)\s+(\d+)\s+(\S+)\s*$")
HASH_ALGOS = {
    "md5sum": "md5",
    "sha256": "sha256",
    "sha512": "sha512",
    "sha1": "sha1",
}


def parse_uris(text):
    items = []
    for line in text.splitlines():
        match = LINE_RE.match(line.strip())
        if not match:
            continue
        uri, filename, size, checksum = match.groups()
        if "/" in filename or filename in (".", ".."):
            raise ValueError("unsafe package filename: %r" % filename)
        algo, _, digest = checksum.partition(":")
        items.append({
            "uri": uri,
            "filename": filename,
            "size": int(size),
            "hash_algo": HASH_ALGOS.get(algo.lower(), ""),
            "hash_digest": digest.lower(),
        })
    return items


def file_matches(path, item):
    if not os.path.isfile(path) or os.path.getsize(path) != item["size"]:
        return False
    if not item["hash_algo"] or not item["hash_digest"]:
        return True
    digest = hashlib.new(item["hash_algo"])
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest() == item["hash_digest"]


def download_one(item, archives_dir, retries=6):
    dest = os.path.join(archives_dir, item["filename"])
    if file_matches(dest, item):
        return "cached", item["filename"]
    last_error = None
    for attempt in range(retries):
        fd, temp = tempfile.mkstemp(prefix="." + item["filename"] + ".",
                                    suffix=".part", dir=archives_dir)
        try:
            with os.fdopen(fd, "wb") as out:
                request = urllib.request.Request(
                    item["uri"], headers={"User-Agent": "bthidhub-image-build"})
                with urllib.request.urlopen(request, timeout=60) as response:
                    for chunk in iter(lambda: response.read(1 << 20), b""):
                        out.write(chunk)
            if not file_matches(temp, item):
                raise IOError("size or checksum mismatch for %s" %
                              item["filename"])
            os.chmod(temp, 0o644)
            os.replace(temp, dest)
            return "downloaded", item["filename"]
        except Exception as exc:  # retry network and truncated downloads
            last_error = exc
            try:
                os.unlink(temp)
            except OSError:
                pass
            if attempt + 1 < retries:
                time.sleep(1 + attempt)
    raise RuntimeError("could not download %s (%s): %s" %
                       (item["filename"], item["uri"], last_error))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("uris_file", help="apt-get --print-uris output")
    parser.add_argument("archives_dir", help="destination apt archives directory")
    parser.add_argument("--jobs", type=int, default=6,
                        help="parallel downloads (default: %(default)s)")
    args = parser.parse_args()

    with open(args.uris_file, encoding="utf-8", errors="replace") as handle:
        items = parse_uris(handle.read())
    if not items:
        print("no package URIs found in " + args.uris_file, file=sys.stderr)
        return 1
    os.makedirs(args.archives_dir, exist_ok=True)

    downloaded = cached = 0
    errors = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = {pool.submit(download_one, item, args.archives_dir): item
                   for item in items}
        for future in concurrent.futures.as_completed(futures):
            item = futures[future]
            try:
                status, name = future.result()
            except Exception as exc:
                errors.append("%s: %s" % (item["filename"], exc))
                print("FAIL " + errors[-1], file=sys.stderr)
                continue
            if status == "cached":
                cached += 1
            else:
                downloaded += 1
            print("%s %s" % (status, name))
    print("apt packages: %d downloaded, %d cached, %d failed" %
          (downloaded, cached, len(errors)))
    if errors:
        for error in errors:
            print("error: " + error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
