#!/usr/bin/env python3
"""Make a slot root filesystem for a build of your own: an official TECHO5 Dot root filesystem with its
daemon (usr/local/bin/echod) replaced and etc/techo5-release saying which build it is. Every other member,
with its ownership, mode and times, is copied as it is; the hard links to the daemon (btbridge, ubiblock)
stay links, so they run the new one.

This is how a daemon built for a custom update server (TECHO5's internal/update/custom.go, stamped with
update.customKey and update.customURL) gets into the root filesystem a unit installs into its spare slot,
without building the whole image (docs/building.md, "Your own builds from a custom update server").

    python3 tools/repack-rootfs.py --base techo5-dot-rootfs-v1.0.111.tar.gz --echod echod-arm-dot \\
        --release "techo5-dot v1.0.112-custom.1" --out techo5-dot-rootfs-v1.0.112-custom.1.tar.gz

Check the base against its release's signed manifest first (the sha256 in manifest.json's rootfs entry,
manifest.json.sig by the release key): what comes out runs as root on the unit. A base with a member name
(or a hard link's target) that has a ".." in it or starts with "/" is refused, and so is a daemon built for
another machine than the base's busybox.
"""
from __future__ import annotations

import argparse
import io
import tarfile
import time

DAEMON = "usr/local/bin/echod"
RELEASE = "etc/techo5-release"
BUSYBOX = "bin/busybox.static"  # bin/busybox is a hard link to it
REPLACE = {DAEMON, RELEASE}

# e_machine values worth naming in a refusal
MACHINES = {3: "x86", 40: "ARM", 62: "x86-64", 183: "AArch64", 243: "RISC-V"}


def norm(name: str) -> str:
    return name[2:] if name.startswith("./") else name


def check_name(name: str, what: str = "member") -> None:
    """Refuse a name that would land outside the root the unit unpacks into."""
    if name.startswith("/") or ".." in name.split("/"):
        raise SystemExit(f"the base has a {what} named {name!r}; refusing a name with '..' or a leading '/'")


def elf_machine(head: bytes) -> tuple[int, int, int] | None:
    """(class, byte order, e_machine) of an ELF header, or None if it is not one."""
    if len(head) < 20 or not head.startswith(b"\x7fELF"):
        return None
    order = "little" if head[5] == 1 else "big"
    return head[4], head[5], int.from_bytes(head[18:20], order)


def describe(elf: tuple[int, int, int]) -> str:
    cls, data, machine = elf
    bits = {1: "32-bit", 2: "64-bit"}.get(cls, f"class {cls}")
    endian = {1: "little-endian", 2: "big-endian"}.get(data, f"byte order {data}")
    return f"{MACHINES.get(machine, f'machine {machine}')} ({bits}, {endian})"


def repack(base: str, echod: bytes, release: str, out: str) -> None:
    daemon_elf = elf_machine(echod)
    if daemon_elf is None:
        raise SystemExit("the daemon is not a Linux program (no ELF header)")

    payload = {DAEMON: echod, RELEASE: (release.strip() + "\n").encode()}
    now = int(time.time())
    with tarfile.open(base, "r:gz") as src:
        # First pass: check every name and the base's machine before anything is written.
        members = src.getmembers()
        busybox = None
        for m in members:
            check_name(m.name)
            if m.islnk():
                check_name(m.linkname, "hard link target")
            if norm(m.name) == BUSYBOX and m.isfile():
                busybox = m
        missing = REPLACE - {norm(m.name) for m in members if m.isfile()}
        if missing:
            raise SystemExit(f"the base has no {', '.join(sorted(missing))} as a file; not a TECHO5 Dot root filesystem")
        if busybox is None:
            raise SystemExit(f"the base has no {BUSYBOX} as a file; not a TECHO5 Dot root filesystem")
        base_elf = elf_machine(src.extractfile(busybox).read(20))
        if base_elf is None:
            raise SystemExit(f"the base's {BUSYBOX} is not a Linux program")
        if base_elf != daemon_elf:
            raise SystemExit(f"the daemon is built for {describe(daemon_elf)}, "
                             f"the base's {BUSYBOX} for {describe(base_elf)}; build it for the base's board")

        with tarfile.open(out, "w:gz", format=tarfile.GNU_FORMAT) as dst:
            for m in members:
                key = norm(m.name)
                if key in REPLACE and m.isfile():
                    data = payload[key]
                    m.size = len(data)
                    m.mtime = now
                    dst.addfile(m, io.BytesIO(data))
                elif m.isfile():
                    dst.addfile(m, src.extractfile(m))
                else:
                    dst.addfile(m)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--base", required=True, help="the release's techo5-<board>-rootfs-<version>.tar.gz")
    p.add_argument("--echod", required=True, help="your daemon, built for the same board")
    p.add_argument("--release", required=True, help="what etc/techo5-release says")
    p.add_argument("--out", required=True)
    a = p.parse_args()
    with open(a.echod, "rb") as f:
        echod = f.read()
    repack(a.base, echod, a.release, a.out)
    print(f"{a.out}: echod and the release line replaced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
