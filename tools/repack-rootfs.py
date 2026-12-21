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
manifest.json.sig by the release key): what comes out runs as root on the unit.
"""
from __future__ import annotations

import argparse
import io
import tarfile
import time

DAEMON = "usr/local/bin/echod"
RELEASE = "etc/techo5-release"
REPLACE = {DAEMON, RELEASE}


def norm(name: str) -> str:
    return name[2:] if name.startswith("./") else name.lstrip("/")


def repack(base: str, echod: bytes, release: str, out: str) -> None:
    payload = {DAEMON: echod, RELEASE: (release.strip() + "\n").encode()}
    seen = set()
    now = int(time.time())
    with tarfile.open(base, "r:gz") as src, tarfile.open(out, "w:gz", format=tarfile.GNU_FORMAT) as dst:
        for m in src:
            key = norm(m.name)
            if key in REPLACE and m.isfile():
                data = payload[key]
                m.size = len(data)
                m.mtime = now
                dst.addfile(m, io.BytesIO(data))
                seen.add(key)
            elif m.isfile():
                dst.addfile(m, src.extractfile(m))
            else:
                dst.addfile(m)
    missing = REPLACE - seen
    if missing:
        raise SystemExit(f"the base has no {', '.join(sorted(missing))} as a file; not a TECHO5 Dot root filesystem")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--base", required=True, help="the release's techo5-<board>-rootfs-<version>.tar.gz")
    p.add_argument("--echod", required=True, help="your daemon, built for the same board")
    p.add_argument("--release", required=True, help="what etc/techo5-release says")
    p.add_argument("--out", required=True)
    a = p.parse_args()
    with open(a.echod, "rb") as f:
        echod = f.read()
    if not echod.startswith(b"\x7fELF"):
        raise SystemExit(f"{a.echod} is not a Linux program")
    repack(a.base, echod, a.release, a.out)
    print(f"{a.out}: echod and the release line replaced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
