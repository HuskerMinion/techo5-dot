#!/usr/bin/env python3
"""Build the Echo 4th gen (laser) slot-B boot image: the unit's own FIT with OUR ramdisk swapped in.

laser's boot_a/boot_b are U-Boot FIT images (magic 0xd00dfeed) holding a signed 32-bit ARM kernel and
several board-revision FDTs, plus a ramdisk. The configurations are signed (sha256,rsa2048,
key "fireos-production") but `sign-images = "fdt","kernel"` only — the **ramdisk is not signed**. The
`*-recovery` configuration is the one that actually uses the ramdisk. So TECHO5's first-boot image is
the unit's own FIT with `ramdisk-1`'s data replaced by our init-laser ramdisk and its `hash-1` (sha256)
recomputed; the signed kernel and FDTs are left byte-for-byte, so the signature still verifies. This is
the same mechanism TWRP uses to boot on slot B.

    # pack a ramdisk from a dir (needs init at /init and a 32-bit arm busybox.static), then build:
    python3 build-laser-image.py --template boot_a.fit --ramdisk-dir rootfs-laser/ --out boot_b.fit
    # or with a prebuilt gzipped cpio:
    python3 build-laser-image.py --template boot_a.fit --ramdisk ramdisk.cpio.gz --out boot_b.fit
    python3 build-laser-image.py --self-test

The template FIT is the unit's own (Amazon's signed kernel/FDTs); it is never redistributed — it is read
from the unit (or firebreak's backup) at build time, exactly as the cannoli/brownie ports do.

Boot it by selecting slot B with the recovery trigger (tools/update_boot_laser.py select-b), which is how
the signed `laser-mt8512-recovery` config — the one carrying the ramdisk — is reached.
"""
import argparse
import hashlib
import os
import struct
import subprocess
import sys
import tempfile

FDT_MAGIC = 0xd00dfeed
BEGIN_NODE, END_NODE, PROP, NOP, END = 0x1, 0x2, 0x3, 0x4, 0x9


class FDT:
    """A minimal flattened-device-tree reader/writer (version 17), enough to swap one image's data."""

    def __init__(self, blob):
        (magic, self.totalsize, off_struct, off_strings, off_rsvmap, self.version,
         self.last_comp, self.boot_cpuid, size_strings, size_struct) = struct.unpack_from(">10I", blob)
        if magic != FDT_MAGIC:
            raise ValueError(f"not an FDT/FIT (magic 0x{magic:08x})")
        self.rsvmap = blob[off_rsvmap:off_struct]            # keep reserve map verbatim (ends at struct)
        self.struct = blob[off_struct:off_struct + size_struct]
        self.strings = blob[off_strings:off_strings + size_strings]

    def _str(self, off):
        end = self.strings.index(b"\0", off)
        return self.strings[off:end].decode()

    def _walk(self):
        """Yield ('node', name, pos) / ('prop', name, valueslice, pos) / ('end'|'endnode', pos)."""
        i = 0
        s = self.struct
        while i < len(s):
            (tok,) = struct.unpack_from(">I", s, i)
            i += 4
            if tok == BEGIN_NODE:
                end = s.index(b"\0", i)
                name = s[i:end].decode()
                i = (end + 4) & ~3
                yield ("node", name)
            elif tok == END_NODE:
                yield ("endnode", None)
            elif tok == PROP:
                length, nameoff = struct.unpack_from(">II", s, i)
                i += 8
                val = s[i:i + length]
                i = (i + length + 3) & ~3
                yield ("prop", self._str(nameoff), val)
            elif tok == NOP:
                continue
            elif tok == END:
                return
            else:
                raise ValueError(f"bad FDT token 0x{tok:x} at {i - 4}")

    def find_path(self):
        """Return {path: {propname: value}} for every node (for inspection/tests)."""
        out, stack = {}, []
        for item in self._walk():
            if item[0] == "node":
                stack.append(item[1])
                out["/".join(p for p in stack if p) or "/"] = {}
            elif item[0] == "endnode":
                stack.pop()
            elif item[0] == "prop":
                out["/".join(p for p in stack if p) or "/"][item[1]] = item[2]
        return out

    def set_prop(self, target_path, propname, newval):
        """Rebuild the struct block with one property's value replaced. target_path like
        'images/ramdisk-1'. Returns the number of replacements made."""
        out = bytearray()
        stack = []
        replaced = 0
        # name offset cache into the (unchanged) strings block
        def nameoff(name):
            nb = name.encode() + b"\0"
            idx = self.strings.find(nb)
            if idx < 0:
                raise ValueError(f"property name {name!r} not in strings block")
            return idx
        i = 0
        s = self.struct
        while i < len(s):
            (tok,) = struct.unpack_from(">I", s, i)
            if tok == BEGIN_NODE:
                end = s.index(b"\0", i + 4)
                name = s[i + 4:end].decode()
                stack.append(name)
                nxt = (end + 4) & ~3
                out += s[i:nxt]
                i = nxt
            elif tok == END_NODE:
                out += s[i:i + 4]
                stack.pop()
                i += 4
            elif tok == PROP:
                length, noff = struct.unpack_from(">II", s, i + 4)
                data_start = i + 12
                data_end = (data_start + length + 3) & ~3
                here = "/".join(p for p in stack if p)
                pname = self._str(noff)
                if here == target_path and pname == propname:
                    out += struct.pack(">III", PROP, len(newval), nameoff(propname))
                    out += newval
                    if len(newval) & 3:
                        out += b"\0" * (4 - (len(newval) & 3))
                    replaced += 1
                else:
                    out += s[i:data_end]
                i = data_end
            elif tok == NOP:
                out += s[i:i + 4]
                i += 4
            elif tok == END:
                out += s[i:i + 4]
                i += 4
                break
            else:
                raise ValueError(f"bad token 0x{tok:x}")
        self.struct = bytes(out)
        return replaced

    def serialize(self):
        header = 40
        off_rsvmap = header
        off_struct = off_rsvmap + len(self.rsvmap)
        off_strings = off_struct + len(self.struct)
        total = off_strings + len(self.strings)
        head = struct.pack(">10I", FDT_MAGIC, total, off_struct, off_strings, off_rsvmap,
                           self.version, self.last_comp, self.boot_cpuid,
                           len(self.strings), len(self.struct))
        return head + self.rsvmap + self.struct + self.strings


# The config U-Boot runs on a boot-recovery trigger. Stock U-Boot reads the active slot's boot image
# and starts this configuration (it carries the ramdisk; the plain configs set ramdisk=None and boot
# system-as-root). firebreak sets the FIT's default to this same config when it stages TWRP, so we do
# too — see firebreak devices/laser.py recovery_config and cannoli_build.py ("/configurations",
# "default", recovery_config). Must name a configuration present in the template.
RECOVERY_CONFIG = b"laser-mt8512-recovery\0"


def swap_ramdisk(template_blob, ramdisk_gz, node="images/ramdisk-1", hashnode="images/ramdisk-1/hash-1",
                 default_config=RECOVERY_CONFIG):
    fdt = FDT(template_blob)
    tree = fdt.find_path()
    if node not in tree:
        raise ValueError(f"{node} not found in template FIT")
    algo = tree.get(hashnode, {}).get("algo", b"").split(b"\0")[0].decode() or "sha256"
    if algo != "sha256":
        raise ValueError(f"unexpected ramdisk hash algo {algo!r} (only sha256 handled)")
    n = fdt.set_prop(node, "data", ramdisk_gz)
    if n != 1:
        raise ValueError(f"expected to replace exactly one ramdisk data prop, replaced {n}")
    digest = hashlib.sha256(ramdisk_gz).digest()
    if fdt.set_prop(hashnode, "value", digest) != 1:
        raise ValueError("could not update ramdisk hash value")
    if default_config is not None:
        want = default_config.split(b"\0")[0].decode()
        cfgpath = "configurations/" + want
        if cfgpath not in tree:
            raise ValueError(f"recovery config {want!r} not in template FIT")
        rd = tree.get(cfgpath, {}).get("ramdisk", b"").split(b"\0")[0].decode()
        if ("images/" + rd) != node:
            raise ValueError(f"recovery config {want!r} ramdisk={rd!r} does not point at {node}")
        if fdt.set_prop("configurations", "default", default_config) != 1:
            raise ValueError("could not set configurations/default to the recovery config")
    return fdt.serialize()


def pack_ramdisk_dir(path):
    """Pack a directory into a gzipped newc cpio (needs /init inside). Uses the system cpio + gzip."""
    names = subprocess.run(["sh", "-c", "cd %s && find . -print0" % path.replace("'", "'\\''")],
                           capture_output=True)
    cpio = subprocess.run(["cpio", "-o", "-H", "newc", "--null", "-R", "0:0"],
                          input=names.stdout, cwd=path, capture_output=True)
    if cpio.returncode != 0:
        raise RuntimeError("cpio failed: " + cpio.stderr.decode()[:200])
    gz = subprocess.run(["gzip", "-9", "-n"], input=cpio.stdout, capture_output=True)
    return gz.stdout


def _self_test():
    # Build a tiny synthetic FIT with a ramdisk + sha256 hash, swap it, verify hash + round-trip.
    import io
    strings = b"\0description\0data\0algo\0value\0type\0"

    def soff(name):
        return strings.index(b"\0" + name.encode() + b"\0") + 1

    def prop(name, val):
        v = val + b"\0" * ((4 - len(val) % 4) % 4)
        return struct.pack(">III", PROP, len(val), soff(name)) + v

    def begin(name):
        nb = name.encode() + b"\0"
        nb += b"\0" * ((4 - len(nb) % 4) % 4)
        return struct.pack(">I", BEGIN_NODE) + nb

    old = b"OLDRAMDISK-DATA!"
    st = begin("")
    st += begin("images") + begin("ramdisk-1")
    st += prop("type", b"ramdisk\0") + prop("data", old)
    st += begin("hash-1") + prop("algo", b"sha256\0") + prop("value", hashlib.sha256(old).digest())
    st += struct.pack(">I", END_NODE)            # /images/ramdisk-1/hash-1
    st += struct.pack(">I", END_NODE)            # /images/ramdisk-1
    st += struct.pack(">I", END_NODE)            # /images
    st += struct.pack(">I", END_NODE)            # /
    st += struct.pack(">I", END)
    rsv = b"\0" * 16
    blob = struct.pack(">10I", FDT_MAGIC, 40 + len(rsv) + len(st) + len(strings),
                       40 + len(rsv), 40 + len(rsv) + len(st), 40,
                       17, 16, 0, len(strings), len(st)) + rsv + st + strings

    new = b"NEW-TECHO5-RAMDISK-much-longer-than-before"
    out = swap_ramdisk(blob, new)
    t = FDT(out).find_path()
    assert t["images/ramdisk-1"]["data"] == new, "data not swapped"
    assert t["images/ramdisk-1/hash-1"]["value"] == hashlib.sha256(new).digest(), "hash wrong"
    # untouched prop preserved
    assert t["images/ramdisk-1"]["type"] == b"ramdisk\0"
    print("self-test OK")


def main(argv=None):
    p = argparse.ArgumentParser(description="Build laser slot-B boot FIT by swapping in our ramdisk.")
    p.add_argument("--template", help="the unit's own boot FIT (boot_a/boot_b dump)")
    p.add_argument("--ramdisk", help="prebuilt gzipped cpio ramdisk")
    p.add_argument("--ramdisk-dir", help="directory to pack into a gzipped newc cpio (needs /init)")
    p.add_argument("--out", help="output boot FIT")
    p.add_argument("--self-test", action="store_true")
    args = p.parse_args(argv)

    if args.self_test:
        _self_test()
        return 0
    if not (args.template and args.out and (args.ramdisk or args.ramdisk_dir)):
        p.error("need --template, --out and one of --ramdisk / --ramdisk-dir")

    with open(args.template, "rb") as f:
        template = f.read()
    if args.ramdisk:
        with open(args.ramdisk, "rb") as f:
            rd = f.read()
    else:
        rd = pack_ramdisk_dir(args.ramdisk_dir)
    if rd[:2] != b"\x1f\x8b":
        print("warning: ramdisk is not gzip-compressed; the FIT ramdisk-1 is type gzip", file=sys.stderr)

    out = swap_ramdisk(template, rd)
    with open(args.out, "wb") as f:
        f.write(out)
    print(f"wrote {args.out}: {len(out)} bytes, ramdisk {len(rd)} bytes "
          f"(sha256 {hashlib.sha256(rd).hexdigest()[:16]}…)")
    print("boot it: tools/update_boot_laser.py select-b <misc>, write boot_b, power-cycle, watch USB.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
