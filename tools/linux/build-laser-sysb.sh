#!/bin/sh
# Build the Echo 4th gen (laser) system_b (slot B) root filesystem image: Alpine Linux armv7, as a
# populated ext4 image sized to the unit's system_b partition (mmcblk0p14 = 1000 MiB).
#
# This is the FIRST switch_root target: console-first and minimal (no OpenRC yet), so a first boot
# cannot hang on a service. init-laser (the ramdisk PID 1) pivots into this image only when it carries
# the /etc/techo5-ready marker that this script writes — see tools/linux/init-laser.
#
# Unprivileged: the rootfs is unpacked and the image built under fakeroot so every file is recorded
# root:root, and mke2fs -d packs the directory without mounting anything. The Alpine minirootfs is the
# armv7 (armhf, hard-float) build — matches the unit's 32-bit ARM kernel and the Cortex-A53 VFP.
#
# Writing it to the unit (not done here): adb push the image, then on the unit (rooted Fire OS or the
# bring-up ramdisk) `dd if=sysb.img of=/dev/block/mmcblk0p14 bs=1048576`.
#
# Needs: curl, tar, fakeroot, mke2fs (e2fsprogs >= 1.43 for -d), e2fsck.
set -eu

ALPINE_BRANCH=v3.24
ALPINE_VER=3.24.4
ARCH=armv7
MIROOTFS=alpine-minirootfs-${ALPINE_VER}-${ARCH}.tar.gz
MIRROR=https://dl-cdn.alpinelinux.org/alpine/${ALPINE_BRANCH}/releases/${ARCH}

here=$(cd "$(dirname "$0")" && pwd)
overlay="$here/rootfs-laser-sysb"
out=${1:-sysb.ext4.img}
# system_b (mmcblk0p14) is 2048000 * 512 = 1,048,576,000 bytes = 256000 blocks of 4096.
blocks_4k=${2:-256000}

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

echo "fetching $MIROOTFS ..."
curl -sfL "$MIRROR/$MIROOTFS" -o "$work/$MIROOTFS"
curl -sfL "$MIRROR/$MIROOTFS.sha256" -o "$work/$MIROOTFS.sha256"
( cd "$work" && sha256sum -c "$MIROOTFS.sha256" ) \
  || { echo "ERROR: minirootfs sha256 mismatch"; exit 1; }

cat > "$work/build.sh" <<FR
set -e
cd "$work"
rm -rf rf && mkdir rf
tar -xzf "$MIROOTFS" -C rf
# overlay our whole tracked tree (etc/inittab, etc/hostname, usr/local/sbin/techo5-net.sh, ...)
cp -a "$overlay"/. rf/
chmod +x rf/usr/local/sbin/*.sh 2>/dev/null || true
# readiness marker init-laser checks before switch_root (must exist, content is informational)
echo "TECHO5 laser rootfs — Alpine ${ARCH} ${ALPINE_VER}, built \$(date -u +%Y-%m-%dT%H:%M:%SZ)" > rf/etc/techo5-ready
mkdir -p rf/proc rf/sys rf/dev rf/run rf/tmp
rm -f "$out"
mke2fs -q -F -t ext4 -b 4096 -d rf -L techo5-sysb -O ^has_journal "$out" $blocks_4k
FR
work="$work" MIROOTFS="$MIROOTFS" overlay="$overlay" out="$out" blocks_4k="$blocks_4k" ARCH="$ARCH" ALPINE_VER="$ALPINE_VER" \
  fakeroot sh "$work/build.sh"

e2fsck -fn "$out" >/dev/null && echo "image OK: $out ($(stat -c %s "$out") bytes)"
echo "write it: adb push $out /data/local/tmp/sysb.img && adb shell dd if=/data/local/tmp/sysb.img of=/dev/block/mmcblk0p14 bs=1048576"
