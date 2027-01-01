#!/usr/bin/env python3
"""Checks what build-lidar.sh made for the Echo Plus 2nd gen (lidar), before anyone publishes it: every file in
it comes from a source the build names, so nothing of Amazon's can be in it. Stops with a list otherwise.

    check-image.py boot                U-Boot's image and the kernel's modules and firmware
    check-image.py system FILE...      the system image or slot archives (.ext4, .ext4.gz, .tar.gz)

Runs in the build container (build-lidar.sh): /out and /build are the build's, /repo this repository, /inputs the
inputs folder. A file in the root filesystem has to be, byte for byte, one from an Alpine package or the Alpine
base in /inputs (pinned by inputs.sha256), one in this repository, the daemon, one of TECHO5's own programs in
bin/, the Thread firmware (its hash is in build-lidar.sh), or one from the kernel build. The names of Fire OS's own files are refused as well.
"""
import fnmatch
import gzip
import hashlib
import os
import re
import struct
import subprocess
import sys
import tarfile
import tempfile
import zlib

OUT, BUILD, REPO, INPUTS = "/out", "/build", "/repo", "/inputs"
KREL = "7.3.0"
FIRMWARE = ("lib/firmware/mediatek/mt7668pr2h.bin", "lib/firmware/regulatory.db", "lib/firmware/regulatory.db.p7s")
FIRMWARE_LINKS = {"lib/firmware/mt7668_patch_e2_hdr.bin": "mediatek/mt7668pr2h.bin"}
# Files of Fire OS the Echo Plus reads on its own system_a, and Amazon's boot chain.
FIREOS = ("WIFI_RAM_CODE*", "EEPROM_MT7668*", "TxPwrLimit*", "wifi.cfg", "bt.cfg", "libasp*", "libpryon*", "*.apk", "*.odex",
          "ncp-uart*", "zigbeed", "cpcd", "libcpc.so*", "*preloader*", "lk.bin", "lk_*", "tee*.bin", "tee*.img", "boot_a*", "boot_b*",
          "idme*", "build.prop")
problems = []


def problem(text):
    problems.append(text)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    with open(path, "rb") as f:
        return f.read()


def cpio(data):
    """{path: (mode, content)} of a newc cpio archive."""
    out, links, pos = {}, {}, 0
    while True:
        if data[pos:pos + 6] != b"070701":
            sys.exit("not a newc cpio archive")
        f = [int(data[pos + 6 + 8 * i:pos + 14 + 8 * i], 16) for i in range(13)]
        name = data[pos + 110:pos + 110 + f[11] - 1].decode()
        start = (pos + 110 + f[11] + 3) & ~3
        body = data[start:start + f[6]]
        pos = (start + f[6] + 3) & ~3
        if name == "TRAILER!!!":
            break
        name = name[2:] if name.startswith("./") else name
        out[name] = (f[1], body)
        if f[4] > 1 and f[1] & 0o170000 == 0o100000:
            links.setdefault((f[0], f[7], f[8]), []).append(name)
    # Of a hard-linked file, only the last name carries the content.
    for names in links.values():
        body = max((out[n][1] for n in names), key=len)
        for n in names:
            out[n] = (out[n][0], body)
    return out


def tar_files(source):
    with tarfile.open(**source) as t:
        for m in t:
            if m.isfile():
                yield m.name, t.extractfile(m).read()


def check_firmware(files, where):
    """lib/firmware holds the build's pinned files and nothing else."""
    for name, (mode, body) in files.items():
        if not name.startswith("lib/firmware/") or mode & 0o170000 == 0o040000:
            continue
        if mode & 0o170000 == 0o120000:
            if FIRMWARE_LINKS.get(name) != body.decode():
                problem("%s: %s is a link to %s" % (where, name, body.decode()))
        elif name not in FIRMWARE:
            problem("%s: firmware that is not on the list: %s" % (where, name))
        elif digest(body) != digest(read(os.path.join(BUILD, "firmware", name))):
            problem("%s: %s is not the pinned file" % (where, name))


def check_names(files, where):
    for name in files:
        base = os.path.basename(name)
        for pattern in FIREOS:
            if fnmatch.fnmatchcase(base, pattern):
                problem("%s: %s has the name of a Fire OS file (%s)" % (where, name, pattern))


def check_boot():
    img = read(OUT + "/lidar-uboot.img")
    size, _, rsize = struct.unpack_from("<3I", img, 8)
    page = struct.unpack_from("<I", img, 36)[0]
    kernel = img[page + 512:page + size]
    d = zlib.decompressobj(31)
    if d.decompress(kernel) != read(BUILD + "/obj/u-boot/u-boot.bin") or d.unused_data != read(BUILD + "/obj/u-boot/u-boot.dtb"):
        problem("lidar-uboot.img is not this build's U-Boot and device tree")
    ramdisk = page + (size + page - 1) // page * page
    if cpio(gzip.decompress(img[ramdisk:ramdisk + rsize])):
        problem("lidar-uboot.img's ramdisk is not empty")
    if img[ramdisk + rsize:].strip(b"\0"):
        problem("lidar-uboot.img holds more than U-Boot")

    where = "lidar-modules.cpio.gz"
    files = cpio(gzip.decompress(read(OUT + "/" + where)))
    check_names(files, where)
    check_firmware(files, where)
    modules = 0
    for name, (mode, body) in files.items():
        if mode & 0o170000 != 0o100000 or name.startswith(("lib/firmware/", "usr/share/licenses/")):
            continue
        if not name.startswith("lib/modules/%s/" % KREL):
            problem("%s: unexpected file %s" % (where, name))
        elif name.endswith(".ko"):
            modules += 1
            info = dict(p.split("=", 1) for p in re.findall(r"\0?((?:license|vermagic)=[^\0]*)", body.decode("latin-1")))
            if not info.get("vermagic", "").startswith(KREL + " "):
                problem("%s: %s is for %s" % (where, name, info.get("vermagic")))
            if not re.fullmatch(r"GPL( v2| and additional rights)?|Dual (BSD|MIT|MPL)/GPL", info.get("license", "")):
                problem("%s: %s has the license %s" % (where, name, info.get("license")))
        elif not os.path.basename(name).startswith("modules."):
            problem("%s: unexpected file %s" % (where, name))
    if not modules:
        problem("%s has no modules" % where)
    print("check: U-Boot's image and %d modules come from this build" % modules)


def known_files():
    """The hash of every file the root filesystem may hold, and the kind of source each came from."""
    known = {digest(b""): "empty"}
    with open(REPO + "/tools/linux/lidar/inputs.sha256") as f:
        lock = dict(reversed(line.split()) for line in f)
    for name, want in lock.items():
        path = os.path.join(INPUTS, name)
        if digest(read(path)) != want:
            problem("%s is not the file inputs.sha256 names" % name)
        elif name.endswith((".apk", ".tar.gz")):
            for _, body in tar_files({"name": path, "mode": "r:gz"}):
                known[digest(body)] = "Alpine"
        else:
            known[digest(read(path))] = "inputs"
    for top in ("rootfs", "rootfs-lidar", "licenses"):
        for folder, _, names in os.walk(os.path.join(REPO, "tools/linux", top)):
            for n in names:
                known[digest(read(os.path.join(folder, n)).replace(b"\r\n", b"\n"))] = "this repository"
                known[digest(read(os.path.join(folder, n)))] = "this repository"
    known[digest(read(REPO + "/NOTICE"))] = "this repository"
    known[digest(read(BUILD + "/daemon"))] = "echod"
    known[digest(read(REPO + "/tools/linux/lidar/hardening-baseline.json"))] = "this repository"
    known[digest(read(REPO + "/bin/lidar-ot-rcp.gbl"))] = "Thread firmware"
    for name in ("techo5-librespot", "techo5-shairport-sync-arm64", "techo5-nqptp-arm64"):
        known[digest(read(REPO + "/bin/" + name))] = "TECHO5's music programs"
    for name in ("pryon_stream", "vendorwake-exec", "vendorwake.wasm.gz", "wasm_exec.js"):
        known[digest(read(REPO + "/bin/" + name))] = "TECHO5's wake engine helpers"
    for mode, body in cpio(gzip.decompress(read(OUT + "/lidar-modules.cpio.gz"))).values():
        if mode & 0o170000 == 0o100000:
            known[digest(body)] = "kernel build"
    return known


def check_initramfs(data, where, known, script):
    files = cpio(gzip.decompress(data))
    check_names(files, where)
    check_firmware(files, where)
    count = {}
    for name, (mode, body) in sorted(files.items()):
        kind = mode & 0o170000
        if kind in (0o040000, 0o120000):
            continue
        if kind != 0o100000:
            problem("%s: %s is not a file, folder or link" % (where, name))
            continue
        src = known.get(digest(body))
        if src is None and name == "etc/techo5-release" and re.fullmatch(rb"techo5-lidar v\S+ \([0-9a-f]*\)\n", body):
            src = "made by the build"
        if src is None and 16 <= len(body) < 4096 and body in script:
            src = "made by the build"  # written out by build-lidar-image.sh
        if src is None:
            problem("%s: %s comes from none of the build's sources" % (where, name))
        count[src] = count.get(src, 0) + 1
    for must in ("usr/local/bin/echod", "usr/local/sbin/techo5-vendor-wake-adopt", "usr/local/lib/techo5/vendorwake-exec",
                 "usr/local/lib/techo5/pryon_stream",
                 "usr/share/techo5/radio/thread.gbl", "usr/share/licenses/techo5/NOTICE",
                 "usr/share/licenses/linux-firmware/LICENCE.mediatek", "usr/share/licenses/wireless-regdb/LICENSE",
                 "usr/share/licenses/linux/GPL-2.0", "sbin/e2fsck",
                 "usr/share/licenses/thread-rcp/newlib-COPYING.NEWLIB", "lib/modules/%s/extra/wlan_mt76x8_sdio.ko" % KREL):
        if must not in files:
            problem("%s: has no %s" % (where, must))
    print("check: %s: %s" % (where, ", ".join("%d from %s" % (n, k) for k, n in sorted(count.items(), key=str))))


def outer_files(path):
    """The files of a system image or slot archive: {path: content}."""
    if path.endswith(".tar.gz"):
        return dict(tar_files({"name": path, "mode": "r:gz"}))
    with tempfile.TemporaryDirectory() as tmp:
        if path.endswith(".gz"):
            with gzip.open(path) as src, open(tmp + "/image", "wb") as dst:
                while chunk := src.read(1 << 20):
                    dst.write(chunk)
            path = tmp + "/image"
        os.mkdir(tmp + "/files")
        subprocess.run(["debugfs", "-R", "rdump / %s/files" % tmp, path], check=True, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        out = {}
        for folder, _, names in os.walk(tmp + "/files"):
            for n in names:
                full = os.path.join(folder, n)
                if os.path.islink(full):
                    problem("%s: a link in the file system: %s" % (path, full[len(tmp) + 7:]))
                else:
                    out[os.path.relpath(full, tmp + "/files")] = read(full)
        return out


def check_system(paths):
    known = known_files()
    script = read(REPO + "/tools/linux/build-lidar-image.sh")
    same = {"Image.gz": digest(read(OUT + "/Image.gz")),
            "mt8516-amazon-lidar.dtb": digest(read(OUT + "/mt8516-amazon-lidar.dtb"))}
    text = ("extlinux.conf", "SHA256SUMS", "techo5-release", "a.state")
    for path in paths:
        where, found = os.path.basename(path), 0
        for name, body in sorted(outer_files(path).items()):
            base = os.path.basename(name)
            if base == "initramfs.gz":
                check_initramfs(body, where + ":" + name, known, script)
                found += 1
            elif base in same:
                if digest(body) != same[base]:
                    problem("%s: %s is not this build's" % (where, name))
            elif base not in text or len(body) > 4096 or b"\0" in body:
                problem("%s: unexpected file %s" % (where, name))
        if not found:
            problem("%s has no root filesystem" % where)


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "boot":
        check_boot()
    elif len(sys.argv) > 2 and sys.argv[1] == "system":
        check_system(sys.argv[2:])
    else:
        sys.exit(__doc__)
    if problems:
        sys.exit("check-image.py: not for publishing:\n  " + "\n  ".join(problems))
