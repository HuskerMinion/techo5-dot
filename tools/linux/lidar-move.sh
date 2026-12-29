#!/bin/busybox.static sh
# Move an Echo Plus 2nd gen (lidar) from the first TECHO5 images, which had one system and no updates, to the
# two slots. Once, by hand, in a root shell on the unit (the USB console). Settings stay where they are.
#
#   lidar-move.sh /data/techo5-lidar-rootfs-<version>.tar.gz
#
# The old system has no slotctl, so the release's own is used. It puts the release into slot a and tries it at
# the next start. If that does not work out, U-Boot goes back to the old system, which is only removed
# once the new one has stayed up.
BB=/bin/busybox.static
die() { echo "lidar-move: $*" >&2; exit 1; }
[ $# -eq 1 ] && [ -f "$1" ] || die "usage: lidar-move.sh <techo5-lidar-rootfs-...tar.gz>"
[ ! -s /run/techo5/slot ] || die "this unit has its slots already; update it from Home Assistant"
[ -f /bootpart/boot/initramfs.gz ] || die "no TECHO5 system in /bootpart/boot"
$BB grep -q ' /bootpart ext4 rw' /proc/mounts || die "/bootpart is not mounted for writing"
D=/run/lidar-move
$BB rm -rf "${D:?}" && $BB mkdir -p $D /store/techo5 && cd $D || die "no room in /run"
$BB tar -xzOf "$1" initramfs.gz | $BB gzip -dc |
	$BB cpio -id usr/local/sbin/slotctl usr/local/bin/echod usr/share/techo5/lidar-boot/extlinux.conf 2> /dev/null
[ -s usr/local/sbin/slotctl ] && [ -x usr/local/bin/echod ] || die "$1 is not a release with slots"
SLOT_FILE=/dev/null FIXED_CONF=$D/usr/share/techo5/lidar-boot/extlinux.conf \
	CHECKPOINT="$D/usr/local/bin/echod ext4fs flush" $BB sh $D/usr/local/sbin/slotctl install "$1" || exit 1
cd / && $BB rm -rf "${D:?}"
echo "lidar-move: restart the unit now (reboot)"
