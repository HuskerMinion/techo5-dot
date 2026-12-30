#!/usr/bin/env python3
"""Leaves only the kernel modules the Echo Plus 2nd gen uses in a modules folder.

    trim-modules.py LIB/MODULES/<release> initramfs-modules.txt

The kernel is built from the arm64 defconfig, which makes hundreds of modules for other boards. Kept are the
ones the list names (lidar-mainline's tools/initramfs-modules.txt, one a line), everything under the WHOLE
folders less UNUSED, which are for other hardware and networks, and all they depend on (modules.dep and modules.softdep, so run depmod before, and again after).
"""
import os
import sys

WHOLE = ("kernel/net/", "kernel/crypto/", "kernel/arch/", "extra/")
UNUSED = tuple("kernel/net/%s/" % d for d in ("802", "8021q", "9p", "dsa", "hsr", "mac80211", "netfilter/ipvs", "nfc",
                                              "qrtr", "sched")) + ("kernel/crypto/tcrypt.ko", "kernel/crypto/zstd.ko")


def name(path):
    return os.path.basename(path).split(".ko")[0].replace("-", "_")


def main(folder, listfile):
    path, needs = {}, {}
    with open(os.path.join(folder, "modules.dep")) as f:
        for line in f:
            mod, _, deps = line.partition(":")
            path[name(mod)] = mod
            needs[name(mod)] = [name(d) for d in deps.split()]
    with open(os.path.join(folder, "modules.softdep")) as f:
        for line in f:
            words = line.split()
            if words[:1] == ["softdep"]:
                needs.setdefault(name(words[1]), []).extend(name(w) for w in words[2:] if not w.endswith(":"))
    with open(listfile) as f:
        wanted = [name(l.strip()) for l in f if l.strip() and not l.startswith("#")]
    missing = [w for w in wanted if w not in path]
    if missing:
        sys.exit("%s names modules the kernel build did not make: %s" % (listfile, " ".join(missing)))
    keep = set()
    todo = wanted + [m for m, p in path.items() if p.startswith(WHOLE) and not p.startswith(UNUSED)]
    while todo:
        m = todo.pop()
        if m in path and m not in keep:
            keep.add(m)
            todo += needs.get(m, [])
    for m, p in path.items():
        if m not in keep:
            os.remove(os.path.join(folder, p))
    for d, _, _ in os.walk(folder, topdown=False):
        if d != folder and not os.listdir(d):
            os.rmdir(d)
    print("modules: %d of %d kept" % (len(keep), len(path)))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(*sys.argv[1:])
