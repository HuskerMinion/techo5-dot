#!/usr/bin/env python3
"""Checks the folder build-lidar.sh system left (OUT/release) before release-dot.ps1 publishes it.

    check-release.py FOLDER VERSION echod-arm64-lidar

Every file is there and is the one SHA256SUMS names, the update and the system image are VERSION's, both hold the
same slot, and the daemon inside is the given one. Python 3 only, so it runs on Windows as well.
"""
import gzip
import hashlib
import importlib.util
import os
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def cpio(data):
    spec = importlib.util.spec_from_file_location("check_image", os.path.join(HERE, "check-image.py"))
    image = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(image)
    return image.cpio(data)


def holds(path, body):
    """Whether the gzipped file holds body in one piece, as an ext4 this script's image tool made does."""
    keep = b""
    with gzip.open(path) as f:
        while chunk := f.read(1 << 24):
            if body in keep + chunk:
                return True
            keep = (keep + chunk)[-len(body):]
    return False


def check(folder, version, daemon):
    names = ["techo5-lidar-uboot-%s.img" % version, "techo5-lidar-system-%s.ext4.gz" % version,
             "techo5-lidar-rootfs-%s.tar.gz" % version, "techo5-lidar-source.tar.xz", "techo5-lidar-inputs-%s.tar" % version]
    try:
        with open(os.path.join(folder, "SHA256SUMS")) as f:
            sums = dict(reversed(line.split()) for line in f)
    except OSError:
        return ["no SHA256SUMS: build-lidar.sh system did not finish"]
    bad = ["SHA256SUMS does not name " + n for n in names if n not in sums]
    bad += ["%s is not the file SHA256SUMS names" % n for n in names
            if n in sums and not (os.path.isfile(os.path.join(folder, n)) and digest(os.path.join(folder, n)) == sums[n])]
    if bad:
        return bad
    with open(os.path.join(folder, names[0]), "rb") as f:
        if f.read(8) != b"ANDROID!":
            bad.append(names[0] + " is not a boot image")
    with tarfile.open(os.path.join(folder, names[2])) as t:
        slot = {m.name: t.extractfile(m).read() for m in t if m.isfile()}
    release = slot.get("etc/techo5-release", b"").decode()
    if not release.startswith("techo5-lidar %s (" % version):
        bad.append("%s says %r, not %s" % (names[2], release, version))
    root = cpio(gzip.decompress(slot.get("initramfs.gz", b"")))
    if hashlib.sha256(root.get("usr/local/bin/echod", (0, b""))[1]).hexdigest() != digest(daemon):
        bad.append("the daemon in %s is not %s" % (names[2], daemon))
    # The checksums of the slot's files are one block in the system image: the same slot as the update's.
    if not slot.get("SHA256SUMS") or not holds(os.path.join(folder, names[1]), slot["SHA256SUMS"]):
        bad.append("%s holds another slot than %s" % (names[1], names[2]))
    return bad


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    found = check(*sys.argv[1:])
    if found:
        sys.exit("check-release.py: not for publishing:\n  " + "\n  ".join(found))
    print("%s: the Echo Plus 2nd gen's files for %s" % (sys.argv[1], sys.argv[2]))
