#!/usr/bin/env python3
"""Build the Echo Dot 4th gen's (brownie) first Linux boot image: a boot_b FIT carrying the unit's own
signed kernel and device trees and our initramfs (tools/linux/init-brownie). Brownie's port of
build-cannoli-image.py: same method, brownie's FIT, configuration, Wi-Fi modules and no hwfixup.

    python3 tools/linux/build-brownie-image.py --unit ../brownie-unit -o build/brownie-boot_b.img
    python3 tools/linux/build-brownie-image.py --unit ../brownie-unit --payload build/brownie-payload.sqfs
    python3 tools/linux/build-brownie-image.py --board laser --unit ../laser-unit -o build/laser-boot_b.img

--board laser builds the Echo 4th gen's (eMMC) the same way, from its own 8349 boot.img and system image,
with init-laser; see BOARDS.

Brownie notes (2026-12-04, one unit, NS6575/8349): every configuration signs fdt and kernel only, so
ramdisk-1 can be replaced. U-Boot boots "<board>-recovery" (with ramdisk-1) and root=/dev/ram0 only in
boot mode 8; slot B's U-Boot for this image is the "techo5b" loader, which takes that path on every
boot. U-Boot reads the whole boot volume (bootimage_size = 0xc1c000), so the image must fit in it.
The amplifier (TAS5805M), microphone ADC (TLV320ADC5140) and LED ring (LP5036) drivers are built into
brownie's kernel: no hwfixup module.

--unit is a folder with boot.img (the 8349 OTA's, the FIT every brownie slot boots) and m0/ (modules/
and firmware/ from the same OTA's system image: the MT7663 driver and firmware and the HiFi DSP's
dsp_firmware.bin). The other inputs are techo5-dot's usual ones (docs/building.md): the Alpine armv7
minirootfs, busybox.static and apks-dot/ in TECHO5_INPUTS (default inputs/).

The ramdisk is the shell alone by default (UART and USB consoles); the rest of the rescue tree, which
does not fit beside the kernel in brownie's 12.4 MiB boot volume, is --payload's SquashFS image for
system_b, which init-brownie mounts and copies over the ramdisk.

How the image is made. The FIT's configurations sign the kernel and the device tree (sign-images = fdt,
kernel) and leave the ramdisk out, so a ramdisk can be swapped for another with its hash-1 updated and
the signature still holds. The configuration booted is brownie-mt8512-nand-recovery, the one with the
ramdisk. The kernel's command line is U-Boot's, not the FIT's (no configuration carries bootargs, and
the configuration nodes are signed); the techo5b loader gives it root=/dev/ram0.

Two checks before anything is written: every node and property of the result but the three changed
(the ramdisk's data, its hash, the default configuration) is byte-for-byte the stock FIT's, so whatever a
signature covers is unchanged; and the image fits the boot volume U-Boot reads whole (BOARDS boot_volume).

The image carries Amazon's kernel, device trees, driver and firmware: never redistributable. Build it
on the computer that installs it, from the public OTA. Windows, Linux and macOS; needs Python 3.
"""
import argparse
import glob
import hashlib
import importlib.util
import lzma
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))

# The boards this builds for (--board). For each: Fire OS NS6575/8349's boot.img, the FIT both of the unit's
# slots boot; the configuration with the ramdisk, made the default; how much of boot_b U-Boot reads; the
# init; and what system_b holds for the payload.
#
# The Echo 4th gen (laser, eMMC): its U-Boot reads 0x6000 blocks of 512 bytes (12 MiB) of the active slot's
# boot image and starts laser-mt8512-recovery when misc begins with "boot-recovery" (firebreak's
# docs/laser.md, traced in the 8349 OTA's U-Boot on 2026-12-16), which slot B's stock U-Boot does on every
# boot while misc says so: no loader of ours. Every one of its -recovery configurations boots ramdisk-1, and
# every configuration signs fdt and kernel only (read off the 8349 boot.img, 2026-12-20). system_b is
# 1000 MiB.
BOARDS = {
    "brownie": {
        "boot_sha256": "32d150fe98eccdfbab264aea94c7c8963c9f0aa1b351dcb55aa6c951c273b69a",
        "config": "brownie-mt8512-nand-recovery",
        "boot_volume": 0xC1C000,  # partition-size:boot_b and U-Boot's bootimage_size
        "init": "init-brownie",
        "system_b": 0x7728000,
    },
    "laser": {
        "boot_sha256": "771c93d070a19f33928842779f2dabcc42fa50159f5d0dd7fab7ba17b1a32830",
        "config": "laser-mt8512-recovery",
        "boot_volume": 0x6000 * 512,
        "init": "init-laser",
        "system_b": 1000 << 20,
    },
}
# The Echo Dot 4th gen's, by the names update_boot_brownie.py reads.
STOCK_BOOT_SHA256 = BOARDS["brownie"]["boot_sha256"]
BOOT_VOLUME = BOARDS["brownie"]["boot_volume"]

# The unit's Wi-Fi: the modules in the order Fire OS loads them (init.connectivity.rc, then the driver)
# and the MT7663's firmware, then its Bluetooth side's driver and settings (btmtksdio.ko, bt.cfg; the
# patch is the Wi-Fi one). Nothing of the DSP goes in: the ramdisk is small. A slot boot adopts all of
# them into the store on userdata (init-brownie), so the root filesystem, which is published, carries
# none of the unit's own.
# Brownie: cfg80211 is built in; Fire OS loads prealloc, then mac80211 (init.connectivity.rc), then the driver.
WIFI_MODULES = ["wlan_mt76x3_sdio_prealloc", "mac80211", "wlan_mt76x3_sdio", "btmtksdio"]
# Brownie's HiFi DSP firmware (its Fire OS's /vendor/firmware): the DSP provides the i2c bus the
# microphone converter is on (init-brownie's dsp()). In the payload, with the Wi-Fi firmware.
DSP_FIRMWARE = ["dsp_firmware.bin"]
WIFI_FIRMWARE = ["WIFI_RAM_CODE_MT7663.bin", "mt7663_patch_e2_hdr.bin", "EEPROM_MT7663.bin",
                 "TxPwrLimit_MT76x3.dat", "wifi.cfg", "regulatory.db", "bt.cfg"]

# The scripts of the Dot's root filesystem the rescue environment uses (slotctl: init-brownie picks the
# slot with it).
SCRIPTS = ["techo5-net", "techo5-firewall", "wifi-set", "slotctl"]

FDT_BEGIN_NODE, FDT_END_NODE, FDT_PROP, FDT_NOP, FDT_END = 1, 2, 3, 4, 9


class Fdt:
    """A flattened device tree (a FIT is one), read into its structure tokens and written back."""

    def __init__(self, data):
        (magic, total, off_struct, off_strings, _rsv, version, _last, _boot, size_strings,
         size_struct) = struct.unpack_from(">10I", data)
        if magic != 0xD00DFEED or total > len(data):
            raise ValueError("not a FIT")
        self.head = bytearray(data[:off_struct])
        self.strings = data[off_strings:off_strings + size_strings]
        self.tail = data[off_strings:total]
        self.version = version
        s = data[off_struct:off_struct + size_struct]
        self.tokens = []  # (kind, path, name, value)
        path, i = [], 0
        while True:
            tag = struct.unpack_from(">I", s, i)[0]
            i += 4
            if tag == FDT_BEGIN_NODE:
                end = s.index(b"\0", i)
                name = s[i:end].decode()
                i = (end + 4) & ~3
                path.append(name)
                self.tokens.append(("node", self.pathname(path), None, None))
            elif tag == FDT_END_NODE:
                self.tokens.append(("end", self.pathname(path), None, None))
                path.pop()
            elif tag == FDT_PROP:
                size, nameoff = struct.unpack_from(">II", s, i)
                i += 8
                name = self.strings[nameoff:self.strings.index(b"\0", nameoff)].decode()
                self.tokens.append(("prop", self.pathname(path), (name, nameoff), s[i:i + size]))
                i = (i + size + 3) & ~3
            elif tag == FDT_NOP:
                # Kept where it is: a signature's hashed regions take NOPs inside its nodes too.
                self.tokens.append(("nop", self.pathname(path), None, None))
            elif tag == FDT_END:
                break
            else:
                raise ValueError("bad FDT token %d" % tag)

    @staticmethod
    def pathname(parts):
        return "/" + "/".join(parts[1:])

    def get(self, path, name):
        for kind, p, n, v in self.tokens:
            if kind == "prop" and p == path and n[0] == name:
                return v
        raise KeyError("%s:%s" % (path, name))

    def set(self, path, name, value):
        for i, (kind, p, n, _) in enumerate(self.tokens):
            if kind == "prop" and p == path and n[0] == name:
                self.tokens[i] = (kind, p, n, value)
                return
        raise KeyError("%s:%s" % (path, name))

    def props(self):
        return {(p, n[0]): v for kind, p, n, v in self.tokens if kind == "prop"}

    def nodes(self):
        return [p for kind, p, _, _ in self.tokens if kind == "node"]

    def blob(self):
        out = bytearray()
        for kind, path, n, v in self.tokens:
            if kind == "node":
                name = path.rsplit("/", 1)[1] if path != "/" else ""
                raw = name.encode() + b"\0"
                out += struct.pack(">I", FDT_BEGIN_NODE) + raw + b"\0" * (-len(raw) % 4)
            elif kind == "end":
                out += struct.pack(">I", FDT_END_NODE)
            elif kind == "nop":
                out += struct.pack(">I", FDT_NOP)
            else:
                out += struct.pack(">III", FDT_PROP, len(v), n[1]) + v + b"\0" * (-len(v) % 4)
        out += struct.pack(">I", FDT_END)
        head = bytearray(self.head)
        off_struct = len(head)
        off_strings = off_struct + len(out)
        total = off_strings + len(self.tail)
        struct.pack_into(">I", head, 4, total)
        struct.pack_into(">I", head, 12, off_strings)
        struct.pack_into(">I", head, 36, len(out))
        return bytes(head) + bytes(out) + self.tail


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_mkimage():
    return load_module("mkimage", os.path.join(HERE, "mkimage.py"))


def lf(path):
    with open(path, "rb") as f:
        return f.read().replace(b"\r\n", b"\n")


def read(path):
    with open(path, "rb") as f:
        return f.read()


WPA_HINT = ("The release's root filesystem (techo5-brownie-rootfs-<version>.tar.gz) carries the patched one:\n"
            "install-brownie.py takes it from --rootfs, or give it here with --wpa-supplicant. To build it\n"
            "instead: tools/linux/build-wpa-supplicant.sh (WSL/Linux).")
MUSL_ARMHF = b"/lib/ld-musl-armhf.so.1"


def wpa_supplicant_problem(data):
    """Why data is not a wpa_supplicant the rescue can run, or None: a 32-bit little-endian ARM ELF,
    static or linked against Alpine's musl (the payload has no other C library), that says it is
    wpa_supplicant. A build for the computer itself, for arm64 or against glibc fails only on the Dot,
    where the rescue then never joins Wi-Fi."""
    if data[:4] != b"\x7fELF" or len(data) < 52:
        return "not an ELF executable"
    if data[4] != 1 or data[5] != 1:
        return "not a 32-bit little-endian ELF (the Dot 4 runs armv7)"
    if struct.unpack_from("<H", data, 18)[0] != 40:
        return "built for machine %d, not ARM (40)" % struct.unpack_from("<H", data, 18)[0]
    phoff, = struct.unpack_from("<I", data, 28)
    phentsize, phnum = struct.unpack_from("<HH", data, 42)
    for i in range(phnum):
        off = phoff + i * phentsize
        if off + 32 > len(data):
            return "its program headers are cut short"
        p_type, p_offset, _, _, p_filesz = struct.unpack_from("<IIIII", data, off)
        if p_type == 3:  # PT_INTERP
            interp = data[p_offset:p_offset + p_filesz].rstrip(b"\0")
            if interp != MUSL_ARMHF:
                return "linked for %s, not Alpine's musl (%s)" % (interp.decode(errors="replace"),
                                                                    MUSL_ARMHF.decode())
    if b"wpa_supplicant v" not in data:
        return "it does not say it is wpa_supplicant"
    return None


def initramfs(a, unit_m0):
    mk = load_mkimage()
    c = mk.Cpio()
    c.dir("dev")
    c.chardev("dev/console", 5, 1)
    c.chardev("dev/null", 1, 3, 0o666)
    c.chardev("dev/kmsg", 1, 11)
    for d in ("proc", "sys", "run", "data", "config", "android"):
        c.dir(d)
    c.dir("tmp", 0o1777)
    alpine = sorted(glob.glob(os.path.join(a.inputs, "alpine-minirootfs-*-armv7.tar.gz")))
    if len(alpine) != 1:
        sys.exit("need exactly one Alpine armv7 minirootfs in %s (tools/fetch-inputs.py in TECHO5)" % a.inputs)
    preserved = c.add_cpio(a.keep_cpio) if getattr(a, "keep_cpio", None) else set()
    c.add_tar(alpine[0], preserved=preserved)
    # The patched wpa_supplicant (build-wpa-supplicant.sh) before Alpine's packages: the first entry of a
    # name is the one the cpio keeps. Alpine's 2.11 advertises 16 PTKSA replay counters, Amazon's MediaTek
    # driver puts its own RSNE into the association request, and the AP drops the station after EAPOL
    # msg 2/4: the Dot 3's MT7668 does it (docs/hardware-donut.md) and so does the Dot 5's MT7663 (first
    # boot, 2026-11-21: deauth reason 2 right after msg 2/4, every try).
    if a.shell_only:
        print("shell-only: no wpa_supplicant, rescue packages or Wi-Fi in the ramdisk (%s)"
              % ("brownie's boot volume is 12.4 MiB" if a.board == "brownie" else "U-Boot reads 12 MiB of boot_b"))
    elif os.path.exists(a.wpa_supplicant):
        data = read(a.wpa_supplicant)
        problem = wpa_supplicant_problem(data)
        if problem:
            # Only the file's presence was checked before: a binary for another machine went into the
            # payload without a word, and the rescue never joined Wi-Fi (techo5-dot#119).
            sys.exit("%s is not a wpa_supplicant the Dot can run (%s).\n%s" % (a.wpa_supplicant, problem, WPA_HINT))
        c.add_parents("sbin/wpa_supplicant")
        c.file("sbin/wpa_supplicant", data, 0o755)
        print("wpa_supplicant: %s (patched, sha256 %s)" % (a.wpa_supplicant, hashlib.sha256(data).hexdigest()))
    else:
        # A stop, not a note: Alpine's one would go in and never join, and install-brownie.py builds this
        # before it writes anything, so stopping here leaves the unit untouched.
        sys.exit("no %s: Alpine's wpa_supplicant will not join on this driver.\n%s" % (a.wpa_supplicant, WPA_HINT))
    rootfs_build = load_module("build_dot_rootfs", os.path.join(HERE, "build-dot-rootfs.py"))
    apkdir = os.path.join(a.inputs, "apks-dot")
    problem = None if a.shell_only else rootfs_build.apkdir_problem(os.path.join(HERE, "packages-rescue.txt"), apkdir)
    if problem:
        sys.exit(problem)
    for f in ([] if a.shell_only else rootfs_build.apk_list(os.path.join(HERE, "packages-rescue.txt"))):
        c.add_tar(os.path.join(apkdir, f), skip_dotfiles=True, preserved=preserved)
    busybox = getattr(a, "busybox_static", None) or os.path.join(a.inputs, "busybox.static")
    if not os.path.exists(busybox):
        sys.exit("missing %s" % busybox)
    c.add_parents("bin/busybox.static")
    c.file("bin/busybox.static", read(busybox), 0o755)
    for s in SCRIPTS:
        c.add_parents("usr/local/sbin/" + s)
        c.file("usr/local/sbin/" + s, lf(os.path.join(HERE, "rootfs", "usr", "local", "sbin", s)), 0o755)
    c.file("init", lf(os.path.join(HERE, BOARDS[a.board]["init"])), 0o755)
    c.add_parents("etc/mdev.conf")
    c.file("etc/mdev.conf", lf(os.path.join(HERE, "rootfs", "etc", "mdev.conf")), 0o644)
    c.file("etc/techo5-release", ("techo5-%s rescue %s\n" % (a.board, a.release)).encode())

    missing = []
    for m in ([] if a.shell_only else WIFI_MODULES):
        src = os.path.join(unit_m0, "modules", m + ".ko")
        if not os.path.exists(src):
            missing.append(src)
            continue
        c.add_parents("lib/modules/techo5/x")
        c.file("lib/modules/techo5/%s.ko" % m, read(src))
    for fw in ([] if a.shell_only else WIFI_FIRMWARE + DSP_FIRMWARE):
        src = os.path.join(unit_m0, "firmware", fw)
        if not os.path.exists(src):
            # Brownie's Fire OS has no regulatory.db, nor does its 4.9 kernel read one: not worth a note.
            if fw != "regulatory.db":
                missing.append(src)
            continue
        c.add_parents("lib/firmware/x")
        c.file("lib/firmware/" + fw, read(src))
    if missing:
        print("note: not in the unit's backup, so not in the image (Wi-Fi may not come up):\n  "
              + "\n  ".join(missing))

    raw = c.finish()
    names = mk.verify_cpio(raw)
    for need in ("init", "bin/busybox.static") + (() if a.shell_only else ("sbin/wpa_supplicant", "usr/sbin/dropbear")):
        if need not in names:
            print("note: %s is not in the initramfs" % need)
    # LZMA (the legacy .lzma format): this kernel has RD_LZMA.
    if getattr(a, "raw_out", None) is not None:
        a.raw_out.append(raw)
    return lzma.compress(raw, format=lzma.FORMAT_ALONE, preset=9 | lzma.PRESET_EXTREME), len(names), len(raw)


def fit_image(data):
    """A FIT as an image file: a whole UBI volume read from the unit carries its FIT and then the volume's
    unused bytes, so it is cut at the FIT's own length, rounded up to 4 KiB."""
    if data[:4] != b"\xd0\x0d\xfe\xed":
        return data
    total = struct.unpack_from(">I", data, 4)[0]
    return data[:total + (-total % 4096)]






def build_payload(a):
    """Brownie's boot volume is too small for the whole rescue ramdisk, so the full tree goes to system_b
    (free under TECHO5) as SquashFS, written with fastboot; init-brownie copies it over the ramdisk."""
    import shutil
    import subprocess
    import tempfile
    a.shell_only = False
    a.raw_out = []
    initramfs(a, os.path.join(a.unit, "m0"))
    raw = a.raw_out[0]
    with tempfile.TemporaryDirectory(prefix="%s-payload-" % a.board) as tmp:
        tree = os.path.join(tmp, "tree")
        os.makedirs(tree)
        # Device nodes can't be made without root and the ramdisk has its own: skip them.
        r = subprocess.run(["cpio", "-idm", "--no-absolute-filenames", "--quiet"], input=raw, cwd=tree,
                           capture_output=True, env=dict(os.environ, LC_ALL="C"))
        # Only the device nodes may fail (no root to make them); any other error is a broken payload.
        bad = [l for l in r.stderr.decode(errors="replace").splitlines()
               if l.strip() and not re.search(r"\bdev/[^ ]*: (Cannot mknod|Operation not permitted)", l)]
        if r.returncode not in (0, 2) or bad:
            sys.exit("cpio: " + "\n".join(bad or [r.stderr.decode(errors="replace")]))
        # Copied over a running ramdisk (init-brownie's payload()): never its mount points (data is Fire
        # OS's userdata, system:system 0771), the init and busybox it runs on, or Alpine's /sbin/reboot,
        # which would replace the ramdisk's own (PID 1 is a script).
        for leftover in ("init", "dev", "bin/busybox.static", "sbin/reboot",
                         "proc", "sys", "run", "data", "config", "android", "tmp"):
            p = os.path.join(tree, leftover)
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p)
            elif os.path.lexists(p):
                os.remove(p)
        with open(os.path.join(tree, "etc", "techo5-payload"), "w") as f:
            f.write("techo5-%s payload %s\n" % (a.board, a.release))
        os.makedirs(os.path.dirname(os.path.abspath(a.payload)), exist_ok=True)
        if os.path.exists(a.payload):
            os.remove(a.payload)
        subprocess.run(["mksquashfs", tree, a.payload, "-all-root", "-comp", "zstd", "-b", "131072",
                        "-noappend", "-quiet"], check=True)
    size = os.path.getsize(a.payload)
    room = BOARDS[a.board]["system_b"]
    print("payload: %s, %d bytes (system_b holds %d), sha256 %s" % (
        a.payload, size, room, hashlib.sha256(read(a.payload)).hexdigest()))
    if size > room:
        sys.exit("payload too large for system_b")


def main():
    j = os.path.join
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--board", choices=sorted(BOARDS), default="brownie",
                    help="brownie: the Echo Dot 4th gen (the default); laser: the Echo 4th gen")
    ap.add_argument("--unit", required=True, help="the unit's folder, with boot.img and m0/ (modules/, firmware/)")
    ap.add_argument("--boot", help="brownie 8349's stock boot FIT, or laser's with --board laser (default <unit>/boot.img)")
    ap.add_argument("--inputs", default=os.environ.get("TECHO5_INPUTS") or j(REPO, "inputs"))
    ap.add_argument("--release", default="first", help="what /etc/techo5-release says")
    ap.add_argument("--wpa-supplicant", default=j(REPO, "build", "wpa_supplicant", "wpa_supplicant"),
                    help="the patched one, in place of Alpine's: build-wpa-supplicant.sh's, or the release "
                         "root filesystem's /sbin/wpa_supplicant (install-brownie.py passes that one)")
    ap.add_argument("--busybox-static", default=None,
                    help="static busybox for /bin/busybox.static (default <inputs>/busybox.static)")
    ap.add_argument("--keep-cpio", default=None,
                    help="newc cpio of rescue libraries to keep verbatim ahead of Alpine and rescue apks")
    ap.add_argument("--full-ramdisk", dest="shell_only", action="store_false",
                    help="put the whole rescue tree in the ramdisk (too large for brownie's boot volume; the "
                         "default is the shell alone, with the rest as the --payload image in system_b)")
    ap.add_argument("--shell-only", dest="shell_only", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--payload", help="write the full rescue tree (Wi-Fi, SSH, firewall) as a SquashFS image "
                    "for the system_b volume, which init-brownie mounts and copies over its ramdisk, and stop")
    ap.add_argument("-o", "--output", default=None, help="default: <unit>/builds/techo5-brownie-boot_b.img "
                    "(techo5-laser-boot_b.img with --board laser)")
    a = ap.parse_args()
    board = BOARDS[a.board]
    if a.payload:
        return build_payload(a)

    m0 = j(a.unit, "m0")
    boot = a.boot or j(a.unit, "boot.img")
    stock = fit_image(read(boot))
    if hashlib.sha256(stock).hexdigest() != board["boot_sha256"]:
        sys.exit("%s is not Fire OS 8349's boot.img" % boot)
    limit = board["boot_volume"]
    config = board["config"]

    ramdisk, entries, raw_size = initramfs(a, m0)

    fit = Fdt(stock)
    if config not in [p.rsplit("/", 1)[1] for p in fit.nodes() if p.startswith("/configurations/")]:
        sys.exit("the stock FIT has no configuration %s" % config)
    if fit.get("/configurations/" + config, "ramdisk") != b"ramdisk-1\0":
        sys.exit("%s does not boot ramdisk-1" % config)
    for sig in [p for p in fit.nodes() if p.endswith("/signature-1")]:
        if b"ramdisk" in fit.get(sig, "sign-images"):
            sys.exit("%s signs the ramdisk: it cannot be replaced" % sig)
    if fit.get("/images/ramdisk-1/hash-1", "algo") != b"sha256\0":
        sys.exit("ramdisk-1's hash is not sha256")
    changed = {("/images/ramdisk-1", "data"): ramdisk,
               ("/images/ramdisk-1/hash-1", "value"): hashlib.sha256(ramdisk).digest(),
               ("/configurations", "default"): config.encode() + b"\0"}
    for (path, name), value in changed.items():
        fit.set(path, name, value)
    image = fit.blob()
    image += b"\0" * (-len(image) % 4096)

    # Everything but the three changed properties is the stock FIT's, byte for byte.
    before, after = Fdt(stock), Fdt(image)
    if [t[:3] for t in before.tokens] != [t[:3] for t in after.tokens] or before.strings != after.strings:
        sys.exit("the FIT's structure changed")
    if before.nodes() != after.nodes():
        sys.exit("the node list changed")
    b, c = before.props(), after.props()
    if b.keys() != c.keys():
        sys.exit("the property list changed")
    for key in b:
        if key not in changed and b[key] != c[key]:
            sys.exit("%s:%s changed" % key)
    if c[("/images/ramdisk-1", "data")] != ramdisk:
        sys.exit("the ramdisk did not go in")

    size = len(image)
    print("initramfs: %d entries, %d bytes raw, %d bytes lzma" % (entries, raw_size, len(ramdisk)))
    print("image: %d bytes of the %d the unit's U-Boot reads (%d to spare)" % (size, limit, limit - size))
    if size > limit:
        sys.exit("too large: U-Boot reads only %d bytes of boot_b; take something out of the ramdisk" % limit)

    out = a.output or j(a.unit, "builds", "techo5-%s-boot_b.img" % a.board)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "wb") as f:
        f.write(image)
    print("\nbuilt: %s (sha256 %s)" % (out, hashlib.sha256(image).hexdigest()))
    if a.board == "laser":
        print("tools/install-laser.py writes it to boot_b, with misc selecting slot B and its recovery")
        print("(docs/install-laser.md).")
    else:
        print("tools/install-brownie.py writes it to boot_b through the RAM access loader, with the techo5b")
        print("loader in uboot_b and misc selecting slot B (docs/install-brownie.md).")


if __name__ == "__main__":
    main()
