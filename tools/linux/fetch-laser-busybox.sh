#!/bin/sh
# Fetch the 32-bit ARM static busybox for the laser (Echo 4th gen) first-build ramdisk.
#
# The laser FIT's kernel is arch=arm (32-bit), so PID 1 in our ramdisk must be a 32-bit ARM
# static binary. We take busybox.static from Alpine v3.24 armv7 (the same Alpine branch/arch the
# 32-bit TECHO5 targets use, see build-bluealsa.sh). The apk is just a gzipped tar; we extract
# bin/busybox.static and drop it into rootfs-laser/bin/. The binary is NOT committed to git
# (Alpine-licensed third-party build, regenerated on demand); only this fetcher is tracked.
#
# Pinned so the ramdisk is reproducible. Bump VER/SHA together when refreshing.
set -eu

MIRROR=https://dl-cdn.alpinelinux.org/alpine/v3.24/main/armv7
PKG=busybox-static-1.37.0-r32.apk
APK_SHA256=dc99b8afb95dd08aef0d155eda9f81a51e0ba7a830f9b33de2b0c5f2d09dfd31
BB_SHA256=  # filled below after extract, informational

here=$(cd "$(dirname "$0")" && pwd)
dest="$here/rootfs-laser/bin"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

echo "fetching $PKG ..."
curl -sfL "$MIRROR/$PKG" -o "$work/bb.apk"

echo "$APK_SHA256  $work/bb.apk" | sha256sum -c - \
  || { echo "ERROR: apk sha256 mismatch (mirror changed? bump PKG/APK_SHA256)"; exit 1; }

tar -xzf "$work/bb.apk" -C "$work" bin/busybox.static
file "$work/bin/busybox.static" | grep -q "ELF 32-bit.*ARM" \
  || { echo "ERROR: extracted busybox is not 32-bit ARM"; exit 1; }

mkdir -p "$dest"
install -m0755 "$work/bin/busybox.static" "$dest/busybox.static"
ln -sf busybox.static "$dest/busybox"
echo "installed $dest/busybox.static"
sha256sum "$dest/busybox.static"
