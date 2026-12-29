#!/bin/bash
# Put the Echo Plus 2nd gen's (lidar) TECHO5 system together: the root filesystem from
# build-dot-rootfs.py --board lidar, plus the kernel, DTB, modules and firmware of a lidar-mainline build.
#
#   build-lidar-image.sh <rootfs.tar.gz> <lidar-mainline out folder> <output folder> <version> [size]
#
# It writes two files, from the same slot folder:
#   techo5-lidar-rootfs-<version>.tar.gz   an update: one slot (slotctl install)
#   techo5-lidar-system-<version>.ext4.gz  a first install: system_b, with that release in slot a
#
# The out folder is the one `build.sh testimg` leaves: Image.gz, initramfs.gz (its modules and firmware are
# taken from it) and mt8516-amazon-lidar.dtb. Run as root (a container will do); needs cpio and mke2fs.
# size is the file system's (1G). system_b is 1224 MiB on the unit it was read on.
set -euo pipefail
[ $# -ge 4 ] || { sed -n '2,15p' "$0"; exit 1; }
[ "$(id -u)" = 0 ] || { echo "run as root (or fakeroot): the image's files must be root's" >&2; exit 1; }
here=$(dirname "$(realpath "$0")")
conf=$here/rootfs-lidar/usr/share/techo5/lidar-boot
rootfs=$(realpath "$1") kout=$(realpath "$2") out=$(realpath -m "$3") version=$4 size=${5:-1G}
for f in "$rootfs" "$kout/Image.gz" "$kout/initramfs.gz" "$kout/mt8516-amazon-lidar.dtb"; do
	[ -f "$f" ] || { echo "missing $f" >&2; exit 1; }
done
# One time for every file and a fixed file system id: the same input makes the same two files.
export SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-$(stat -c %Y "$rootfs")}
uuid=7465636f-3500-4c49-8441-520000000001
T=$(mktemp -d)
trap 'rm -rf "${T:?}"' EXIT
slot=$T/fs/boot/slots/a
mkdir -p "$out" "$T/root" "$T/kernel" "$T/fs/boot/extlinux" "$slot/etc" "$T/fs/data"

tar -xzf "$rootfs" -C "$T/root"
(cd "$T/kernel" && gzip -dc "$kout/initramfs.gz" | cpio -idm --quiet --no-absolute-filenames)
mkdir -p "$T/root/lib/modules" "$T/root/lib/firmware" "$T/root/usr/share/licenses"
cp -a "$T/kernel/lib/modules/." "$T/root/lib/modules/"
cp -a "$T/kernel/lib/firmware/." "$T/root/lib/firmware/"
cp -a "$T/kernel/usr/share/licenses/linux-firmware" "$T/root/usr/share/licenses/"
grep -q lidar "$T/root/etc/techo5-release" || { echo "$rootfs is not a lidar root filesystem" >&2; exit 1; }
grep -qF -- "$version" "$T/root/etc/techo5-release" || { echo "$rootfs is not $version" >&2; exit 1; }

# The kernel runs /init in an initramfs: devtmpfs first, so init's console and boot.sh's output have it.
cat > "$T/root/init" <<'INIT'
#!/bin/busybox.static sh
/bin/busybox.static mount -t devtmpfs devtmpfs /dev
exec /bin/busybox.static init
INIT
chmod 755 "$T/root/init"

# --- One slot: everything that has to match, in one folder (rootfs-lidar/usr/local/sbin/slotctl)
find "$T/root" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
(cd "$T/root" && find . | LC_ALL=C sort | cpio -o -H newc --reproducible --quiet | gzip -9n) > "$slot/initramfs.gz"
cp "$kout/Image.gz" "$kout/mt8516-amazon-lidar.dtb" "$slot/"
cp "$conf/slot.conf" "$slot/extlinux.conf"
cp "$T/root/etc/techo5-release" "$slot/etc/"
# U-Boot (amazon_lidar.env): the kernel is unpacked into 64 MiB, and the initramfs goes to 0x54000000,
# below the log of the last start at 0x60000000.
[ "$(gzip -dc "$slot/Image.gz" | wc -c)" -le $((0x4000000)) ] || { echo "the kernel is too large for U-Boot" >&2; exit 1; }
[ "$(stat -c %s "$slot/initramfs.gz")" -le $((0xC000000)) ] || { echo "the initramfs is too large for U-Boot" >&2; exit 1; }
chmod -R u=rwX,go=rX "$T/fs/boot"
files='Image.gz etc/techo5-release extlinux.conf initramfs.gz mt8516-amazon-lidar.dtb'
(cd "$slot" && sha256sum $files > SHA256SUMS)
tar -C "$slot" --mtime="@$SOURCE_DATE_EPOCH" --owner=0 --group=0 --numeric-owner -cf - $files SHA256SUMS | gzip -9n > "$out/techo5-lidar-rootfs-$version.tar.gz"

# --- The whole of system_b
cp "$conf/extlinux.conf" "$T/fs/boot/extlinux/"
echo good > "$T/fs/boot/slots/a.state"
chmod 700 "$T/fs/data"
find "$T/fs" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
mke2fs -q -t ext4 -L techo5 -U "$uuid" -E root_owner=0:0,hash_seed="$uuid" -d "$T/fs" "$T/system.ext4" "$size"
gzip -9n < "$T/system.ext4" > "$out/techo5-lidar-system-$version.ext4.gz"
ls -l "$out/techo5-lidar-rootfs-$version.tar.gz" "$out/techo5-lidar-system-$version.ext4.gz" "$slot"
