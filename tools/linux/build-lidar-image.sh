#!/bin/bash
# Put the Echo Plus 2nd gen's (lidar) TECHO5 system together: the root filesystem from
# build-dot-rootfs.py --board lidar, plus the kernel, DTB, modules and firmware of a lidar-mainline build,
# as the ext4 image U-Boot starts from system_b.
#
#   build-lidar-image.sh <rootfs.tar.gz> <lidar-mainline out folder> <image.ext4> [size]
#
# The out folder is the one `build.sh testimg` leaves: Image.gz, initramfs.gz (its modules and firmware are
# taken from it) and mt8516-amazon-lidar.dtb. Run as root (a container will do); needs cpio and mke2fs.
set -euo pipefail
[ $# -ge 3 ] || { sed -n '2,10p' "$0"; exit 1; }
rootfs=$(realpath "$1") kout=$(realpath "$2") img=$(realpath -m "$3") size=${4:-384M}
for f in "$rootfs" "$kout/Image.gz" "$kout/initramfs.gz" "$kout/mt8516-amazon-lidar.dtb"; do
	[ -f "$f" ] || { echo "missing $f" >&2; exit 1; }
done
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/root" "$T/kernel" "$T/fs/boot/extlinux" "$T/fs/boot/dtbs/mediatek" "$T/fs/data"

tar -xzf "$rootfs" -C "$T/root"
(cd "$T/kernel" && gzip -dc "$kout/initramfs.gz" | cpio -idm --quiet --no-absolute-filenames)
mkdir -p "$T/root/lib/modules" "$T/root/lib/firmware" "$T/root/usr/share/licenses"
cp -a "$T/kernel/lib/modules/." "$T/root/lib/modules/"
cp -a "$T/kernel/lib/firmware/." "$T/root/lib/firmware/"
cp -a "$T/kernel/usr/share/licenses/linux-firmware" "$T/root/usr/share/licenses/"

# The kernel runs /init in an initramfs: devtmpfs first, so init's console and boot.sh's output have it.
cat > "$T/root/init" <<'EOF'
#!/bin/busybox.static sh
/bin/busybox.static mount -t devtmpfs devtmpfs /dev
exec /bin/busybox.static init
EOF
chmod 755 "$T/root/init"

(cd "$T/root" && find . | cpio -o -H newc --quiet | gzip -9) > "$T/fs/boot/initramfs.gz"
cp "$kout/Image.gz" "$T/fs/boot/"
cp "$kout/mt8516-amazon-lidar.dtb" "$T/fs/boot/dtbs/mediatek/"
cat > "$T/fs/boot/extlinux/extlinux.conf" <<'EOF'
default techo5
timeout 1

label techo5
	kernel /boot/Image.gz
	fdtdir /boot/dtbs
	initrd /boot/initramfs.gz
	append console=ttyS0,921600n8 earlycon=uart8250,mmio32,0x11005000 loglevel=7 lidar.slot=${lidar_slot}
EOF
chmod 700 "$T/fs/data"

rm -f "$img"
mke2fs -q -t ext4 -L techo5 -d "$T/fs" "$img" "$size"
ls -l "$img" "$T/fs/boot/initramfs.gz"
