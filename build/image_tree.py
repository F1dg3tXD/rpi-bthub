#!/usr/bin/env python3
"""Work on a Raspberry Pi OS root filesystem without root or loop mounts.

The image build installs bthidhub inside an emulated ARM chroot that runs on a
plain directory extracted with debugfs.  This tool records what that
directory contained before the install and later copies only the new and
changed files back into the real ext4 filesystem image with debugfs, with
root:root ownership everywhere except /home/pi.
"""

import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile

# Paths that are runtime state or download caches.  They are never copied
# into the image even if the install touched them.
SKIP_TOP = {"proc", "sys", "dev", "run", "tmp", "boot", "host-rootfs"}
SKIP_PREFIXES = (
    "var/cache",
    "var/lib/apt/lists",
    "var/log",
    "root/.cache",
    "root/.local",
    "home/pi/.cache",
    "home/pi/.local",
)
SKIP_NAMES = {"__pycache__"}

S_IFDIR = 0o040000
S_IFREG = 0o100000
S_IFLNK = 0o120000


def _skip(relative):
    for part in relative.split("/"):
        if part in SKIP_NAMES:
            return True
    for prefix in SKIP_PREFIXES:
        if relative == prefix or relative.startswith(prefix + "/"):
            return True
    return False


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot(root):
    """Return {relative path: entry} for every file, directory and symlink."""
    root = os.path.abspath(root)
    entries = {}
    for current, dirs, files in os.walk(root):
        relative_dir = os.path.relpath(current, root)
        if relative_dir == ".":
            relative_dir = ""
            dirs[:] = sorted(d for d in dirs if d not in SKIP_TOP)
        keep = []
        for name in sorted(dirs):
            relative = os.path.join(relative_dir, name).replace(os.sep, "/")
            if _skip(relative):
                continue
            keep.append(name)
            full = os.path.join(current, name)
            if os.path.islink(full):
                entries[relative] = {
                    "type": "l",
                    "mode": stat.S_IMODE(os.lstat(full).st_mode),
                    "target": os.readlink(full),
                }
            else:
                entries[relative] = {
                    "type": "d",
                    "mode": stat.S_IMODE(os.lstat(full).st_mode),
                }
        dirs[:] = keep
        for name in sorted(files):
            relative = os.path.join(relative_dir, name).replace(os.sep, "/")
            if _skip(relative):
                continue
            full = os.path.join(current, name)
            info = os.lstat(full)
            if stat.S_ISLNK(info.st_mode):
                entries[relative] = {
                    "type": "l",
                    "mode": stat.S_IMODE(info.st_mode),
                    "target": os.readlink(full),
                }
            elif stat.S_ISREG(info.st_mode):
                entries[relative] = {
                    "type": "f",
                    "mode": stat.S_IMODE(info.st_mode),
                    "size": info.st_size,
                    "sha256": sha256_file(full),
                }
            # Device nodes and sockets cannot exist in the extracted tree.
    return entries


def save_snapshot(root, path):
    data = snapshot(root)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, sort_keys=True)
    return len(data)


def changed(before, after):
    """Return (dirs, files, symlinks, removed) that differ between trees."""
    new_dirs = []
    new_files = []
    new_links = []
    removed = []
    for relative, entry in sorted(after.items()):
        old = before.get(relative)
        if entry["type"] == "d":
            if old is None or old.get("type") != "d":
                new_dirs.append(relative)
        elif entry["type"] == "l":
            if (old is None or old.get("type") != "l"
                    or old.get("target") != entry["target"]):
                new_links.append(relative)
        elif entry["type"] == "f":
            if (old is None or old.get("type") != "f"
                    or old.get("sha256") != entry["sha256"]):
                new_files.append(relative)
    for relative, entry in sorted(before.items()):
        if relative not in after:
            removed.append(relative)
    return new_dirs, new_files, new_links, removed


def owner_for(relative):
    if relative == "home/pi" or relative.startswith("home/pi/"):
        return 1000, 1000
    return 0, 0


def debugfs_owner(fs_image, path):
    """Return (uid, gid) of a path in the ext4 image, or None."""
    result = subprocess.run(["debugfs", "-R", "stat %s" % path, fs_image],
                            capture_output=True, text=True)
    if "Inode:" not in result.stdout:
        return None
    uid = gid = None
    for line in result.stdout.splitlines():
        if line.strip().startswith("User:"):
            parts = line.split()
            try:
                uid, gid = int(parts[1]), int(parts[3])
            except (IndexError, ValueError):
                return None
    if uid is None:
        return None
    return uid, gid


class Debugfs:
    def __init__(self, fs_image):
        self.fs_image = fs_image
        self.commands = []

    @staticmethod
    def _escape(path):
        # debugfs splits its command file on whitespace; double quotes group
        # paths that contain spaces or shell-like punctuation.
        if re.fullmatch(r"[A-Za-z0-9._/@+:,=~-]+", path):
            return path
        return '"%s"' % path.replace('"', '\\"')

    def mkdir(self, path, mode, uid, gid):
        self.commands.append("mkdir %s" % self._escape(path))
        self.set_meta(path, mode, uid, gid)

    def rm(self, path):
        self.commands.append("rm %s" % self._escape(path))

    def write(self, dest, host_path, mode, uid, gid):
        # debugfs refuses to overwrite, so callers remove existing names.
        self.commands.append("write %s %s"
                             % (self._escape(host_path), self._escape(dest)))
        self.set_meta(dest, mode, uid, gid)

    def symlink(self, path, target):
        self.commands.append("symlink %s %s"
                             % (self._escape(path), self._escape(target)))
        # Do not touch the mode: debugfs symlink creates 0120777 and setting
        # a mode without the symlink type bits would turn it into a file.
        uid, gid = owner_for(path.lstrip("/"))
        self.commands.append("sif %s uid %d" % (self._escape(path), uid))
        self.commands.append("sif %s gid %d" % (self._escape(path), gid))

    def set_meta(self, path, mode, uid, gid):
        self.commands.append("sif %s mode 0%o"
                             % (self._escape(path), mode))
        self.commands.append("sif %s uid %d" % (self._escape(path), uid))
        self.commands.append("sif %s gid %d" % (self._escape(path), gid))

    def apply(self):
        if not self.commands:
            return
        handle = tempfile.NamedTemporaryFile("w", suffix=".debugfs",
                                             delete=False)
        handle.write("\n".join(self.commands) + "\n")
        handle.close()
        try:
            result = subprocess.run(
                ["debugfs", "-w", "-f", handle.name, self.fs_image],
                capture_output=True, text=True)
            # stdout only echoes the commands. Real errors go to stderr, after
            # the "debugfs <version>" banner line.
            problems = [line for line in result.stderr.splitlines()
                        if line.strip() and not line.startswith("debugfs ")]
            if result.returncode != 0 or problems:
                sys.stderr.write("\n".join(problems) + "\n")
                raise SystemExit("debugfs failed")
        finally:
            os.unlink(handle.name)
        self.commands = []


def sync_tree(before_path, root, fs_image, chunk=1500):
    """Copy everything that changed in `root` into the ext4 image."""
    with open(before_path, "r", encoding="utf-8") as handle:
        before = json.load(handle)
    after = snapshot(root)
    new_dirs, new_files, new_links, removed = changed(before, after)
    print("sync: %d new dirs, %d files, %d symlinks, %d removed"
          % (len(new_dirs), len(new_files), len(new_links), len(removed)))

    dbg = Debugfs(fs_image)
    count = 0

    def flush_if_needed():
        nonlocal count
        if count >= chunk:
            dbg.apply()
            count = 0

    for relative in new_dirs:
        uid, gid = owner_for(relative)
        dbg.mkdir("/" + relative,
                  S_IFDIR | after[relative]["mode"], uid, gid)
        count += 1
        flush_if_needed()
    dbg.apply()

    for relative in removed:
        entry = before[relative]
        if entry["type"] == "d":
            continue
        dbg.rm("/" + relative)
        count += 1
        flush_if_needed()
    dbg.apply()

    for relative in new_links:
        entry = after[relative]
        path = "/" + relative
        if relative in before:
            dbg.rm(path)
        dbg.symlink(path, entry["target"])
        count += 1
        flush_if_needed()
    dbg.apply()

    for relative in new_files:
        entry = after[relative]
        path = "/" + relative
        uid, gid = owner_for(relative)
        if relative in before:
            # Existing inode: keep its original uid/gid, remove it before
            # writing the new contents.
            old = debugfs_owner(fs_image, path)
            if old is not None:
                uid, gid = old
            dbg.rm(path)
        host = os.path.join(root, relative)
        dbg.write(path, os.path.abspath(host),
                  S_IFREG | entry["mode"], uid, gid)
        count += 1
        flush_if_needed()
    dbg.apply()
    return len(new_dirs), len(new_files), len(new_links), len(removed)


def main():
    if len(sys.argv) < 2:
        raise SystemExit("usage: image_tree.py snapshot ROOT OUT.json | "
                         "sync BEFORE.json ROOT IMAGE")
    command = sys.argv[1]
    if command == "snapshot":
        count = save_snapshot(sys.argv[2], sys.argv[3])
        print("snapshot: %d entries" % count)
    elif command == "sync":
        sync_tree(sys.argv[2], sys.argv[3], sys.argv[4])
    else:
        raise SystemExit("unknown command %s" % command)


if __name__ == "__main__":
    main()
