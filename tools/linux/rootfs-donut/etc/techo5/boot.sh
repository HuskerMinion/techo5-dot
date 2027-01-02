#!/bin/busybox.static sh
# Bring the Echo Dot 3 (donut) up, once, from a rootfs slot. Run by busybox init as its sysinit. The
# Echo Input (cupcake) is the same board, partitions and kernel without a speaker, and boots here too.
#
# The Dot 2's boot.sh (techo5-dot) with the Dot 3's board in place of it: the store is a directory on
# userdata, not the cache partition (32 MB here); Wi-Fi is Amazon's MT7668 SDIO modules and firmware,
# adopted once from Fire OS's system partition, where the Dot 2 has its combo chip and wmtup; the USB
# console has a Linux Foundation id; Bluetooth is not brought up yet.
#
# The Echo Dot 3 of 2019 (crumpet) is the same Dot with a 32-bit kernel and raw NAND in place of the eMMC, and
# boots here too. Its ramdisk (init-crumpet) says which it is and hands /data and /store over mounted: one
# UBIFS volume of TECHO5's own, Fire OS's system_b. It has no MISC to write to, so the try count is a file
# in the store, and Fire OS's system is a SquashFS UBI volume. The Echo 3rd gen (pascal) has that Dot's storage and
# the same ramdisk, so CRUMPET is set on it too, and PASCAL beside it where its hardware differs.
BB=/bin/busybox.static
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export HOME=/root

MISC=/dev/mmcblk0p8
RECOVERY=/dev/mmcblk0p12 # swdl, which kaeru boots as recovery: this Linux image
DATA=/dev/mmcblk0p16     # userdata: the store, the daemon's state, and the logs
STOREDIR=/data/techo5-store
S=/store/techo5

exec > /dev/kmsg 2>&1

$BB mount -o remount,rw / 2>/dev/null
$BB chmod 755 / 2>/dev/null
$BB mount -t proc proc /proc 2>/dev/null
# Every line of this start is kept: the kernel's limit for /dev/kmsg (10 lines in 5 seconds, then dropped)
# would lose some, errors too. Back to the limit once the start is done.
[ -w /proc/sys/kernel/printk_devkmsg ] && echo on > /proc/sys/kernel/printk_devkmsg
$BB mount -o remount,hidepid=2 /proc 2>/dev/null
# Users other than root run here (avahi, the receivers, and add-ons, each as a user of its own:
# TECHO5's feature/addons), and root writes files of fixed names. The kernel's protections, where it has
# them: links in a folder anyone can write to are followed only when their owner is the follower or the
# folder's, and files and FIFOs there that root does not own are not opened to create. And the kernel
# log, where a driver can print an address or a name, is root's.
for k in protected_symlinks:1 protected_hardlinks:1 protected_fifos:2 protected_regular:2; do
	f=/proc/sys/fs/${k%%:*}
	[ -w "$f" ] && echo "${k##*:}" > "$f" 2>/dev/null
done
[ -w /proc/sys/kernel/dmesg_restrict ] && echo 1 > /proc/sys/kernel/dmesg_restrict
# Kernel addresses hidden from everyone, root included (as on the Echo Pop); echod's security check wants it.
[ -w /proc/sys/kernel/kptr_restrict ] && echo 2 > /proc/sys/kernel/kptr_restrict
# Programs that are not root load no BPF programs of their own (2, or 1 on a kernel that knows only that), and
# no Magic SysRq key, as TECHO5's Show images do.
if [ -w /proc/sys/kernel/unprivileged_bpf_disabled ]; then
	echo 2 > /proc/sys/kernel/unprivileged_bpf_disabled 2>/dev/null ||
		echo 1 > /proc/sys/kernel/unprivileged_bpf_disabled 2>/dev/null || true
fi
[ -w /proc/sys/kernel/sysrq ] && echo 0 > /proc/sys/kernel/sysrq
$BB mount -t sysfs sysfs /sys 2>/dev/null
$BB mount -t tmpfs -o mode=0755 tmpfs /dev 2>/dev/null
# /dev/null has to be the device, first thing on the fresh /dev: everything from here on writes to
# /dev/null, and a redirect into one that isn't there yet makes a plain
# file, root's only, which mdev then leaves alone. A program running as another user (the receivers,
# the DNS helper, an add-on) could then not send its output to /dev/null at all, and whatever read it
# got what others had written.
if [ ! -c /dev/null ]; then
	$BB rm -f /dev/null
	$BB mknod -m 666 /dev/null c 1 3
fi
$BB mkdir -p /dev/pts /dev/shm /tmp /data /android /store
$BB mount -t devpts devpts /dev/pts 2>/dev/null
# POSIX shared memory, where nqptp keeps the clock AirPlay 2's receiver reads (feature/streaming).
$BB mount -t tmpfs -o mode=1777,size=1m tmpfs /dev/shm 2>/dev/null
# The initramfs wrote which slot this is into /run before switching; read it before the tmpfs hides it.
SLOT=$($BB cat /run/techo5/slot 2>/dev/null)
# Likewise which board this is, where it is not the Dot 3 of 2018 or the Input, and the flag with which the
# 2019 one's ramdisk says it finishes an in-place update: the daemon's updater reads it from
# /run/techo5/inplace and without it never stages one. Taken out of the slot as they are read: they live on
# the slot's own disk under the tmpfs, where a later boot by another ramdisk must not find them.
CRUMPET=
PASCAL=
case "$($BB cat /run/techo5/board 2>/dev/null)" in
	crumpet) CRUMPET=1 ;;
	pascal) CRUMPET=1; PASCAL=1 ;;
esac
INPLACE=$($BB cat /run/techo5/inplace 2>/dev/null)
$BB rm -f /run/techo5/board /run/techo5/inplace
# 0755, not the 1777 a tmpfs gets without a mode: root's scripts and the daemon use fixed names in
# /run (the DHCP script, pid files), and the root filesystem runs users other than root (TECHO5's
# feature/addons).
$BB mount -t tmpfs -o mode=0755 tmpfs /run 2>/dev/null
$BB chown 0:0 /run && $BB chmod 755 /run
# /tmp and /var/tmp are memory anyone can write to: bounded, so a user other than root (an add-on) that
# fills them cannot take the memory the daemon needs on a board with about 445 MB free. Nothing of
# TECHO5's own keeps anything there.
$BB mount -t tmpfs -o size=32m,mode=1777 tmpfs /tmp 2>/dev/null
$BB mount -t tmpfs -o mode=0755 tmpfs /var/log 2>/dev/null
$BB mount -t tmpfs -o size=16m,mode=1777 tmpfs /var/tmp 2>/dev/null
[ -s /etc/hostname ] && $BB hostname -F /etc/hostname
$BB mkdir -p /run/techo5
# Root's scratch folder: ntpd's output goes here rather than to a fixed name in /tmp, where a link another
# user left would be written through as root.
$BB chmod 700 /run/techo5
[ -n "$SLOT" ] && echo "$SLOT" > /run/techo5/slot
[ -n "$INPLACE" ] && echo "$INPLACE" > /run/techo5/inplace

$BB --install -s 2>/dev/null
for t in slotctl wifi-set to-twrp techo5-net; do $BB ln -sfn /usr/local/sbin/$t /usr/sbin/$t; done

# Fire OS's system slot is the active A/B one, which the bootloader names on the command line.
SYSNUM=13
[ "$($BB sed -n 's/.*androidboot.slot_suffix=_\([ab]\).*/\1/p' /proc/cmdline)" = b ] && SYSNUM=14
SYSTEM=/dev/mmcblk0p$SYSNUM
SYSNAME=system_$SYSNUM
if [ -n "$CRUMPET" ]; then
	# Slot A is Fire OS's, whichever slot this boot came from.
	SYSNAME=system_a
else
	$BB mknod -m 600 $MISC b 179 8 2>/dev/null
	$BB mknod -m 600 $RECOVERY b 179 12 2>/dev/null
	$BB mknod -m 600 $SYSTEM b 179 $SYSNUM 2>/dev/null
	$BB mknod -m 600 $DATA b 179 16 2>/dev/null
fi
$BB mdev -s
echo 7 4 1 7 > /proc/sys/kernel/printk

say() { echo "techo5-donut boot: $*"; }
say "slot $($BB cat /run/techo5/slot 2>/dev/null) release $($BB cat /etc/techo5-release 2>/dev/null)$([ -n "$PASCAL" ] && echo " on pascal" || echo "${CRUMPET:+ on crumpet}")"

# The 2019 Dot 3's mute latch reports its state on GPIO 108 (the kernel's gpio-privacy driver). Started from
# flash, that pin has the chip's pull-up on, which the latch cannot pull down: the button cuts the microphones
# and lights its own LED, but the kernel, and so the daemon, never hears of it. Off, the pin follows the latch.
# The Echo 3rd gen's latch is on another pin (GPIO 18, active high), so this is not for it.
if [ -n "$CRUMPET" ] && [ -z "$PASCAL" ]; then
	PINS=/sys/devices/platform/soc/1000b000.pinctrl/mt_gpio
	{ echo "pullen 108 0" > $PINS; } 2>/dev/null || say "mute: GPIO 108's pull-up is still on"
fi

# mount_system: Fire OS's system, read-only at /android; umount_system lets go of it. On the 2019 Dot 3 it
# is a SquashFS on a UBI volume, which a ubiblock device (echod's own, cmd/internal/ubiblock) lets us mount
# and leave as it was.
SYSVOL=
mount_system() {
	local d i=0
	if [ -z "$CRUMPET" ]; then
		$BB mount -t ext4 -o ro,noatime $SYSTEM /android 2>/dev/null
		return
	fi
	SYSVOL=
	for d in /sys/class/ubi/ubi*_*; do
		[ "$($BB cat $d/name 2>/dev/null)" = "$SYSNAME" ] && SYSVOL=${d##*/}
	done
	[ -n "$SYSVOL" ] || return 1
	[ -e /dev/$SYSVOL ] || $BB mdev -s
	d=/dev/ubiblock${SYSVOL#ubi}
	[ -e /sys/block/${d#/dev/} ] || /usr/local/bin/echod ubiblock create /dev/$SYSVOL || return 1
	while [ $i -lt 5 ] && [ ! -b $d ]; do $BB mdev -s; $BB sleep 1; i=$((i + 1)); done
	$BB mount -t squashfs -o ro $d /android 2>/dev/null && return 0
	/usr/local/bin/echod ubiblock remove /dev/$SYSVOL
	return 1
}
umount_system() {
	$BB umount /android
	[ -z "$CRUMPET" ] || /usr/local/bin/echod ubiblock remove /dev/$SYSVOL
}

# tries_set <text>: the 2019 Dot 3's try count, a file in the store, written under the short boot lock (the
# one slotctl next and commit take), best effort: a lock held for 3 seconds, or no flock, only costs a
# warning. As on the Echo Dot 5th gen.
tries_set() {
	(
		if ( : >> $S/.update.lock.boot ) 2>/dev/null; then
			exec 8>> $S/.update.lock.boot
			_n=0
			while :; do
				$BB flock -x -n 8 2>/dev/null && break
				_r=$?
				_n=$((_n + 1))
				if [ "$_r" -eq 127 ] || [ "$_n" -gt 3 ]; then
					echo "tries: warning: the boot lock is not available; writing the counter without it" >&2
					break
				fi
				$BB sleep 1
			done
		fi
		echo "$1" > $S/tries.tmp && $BB mv -f $S/tries.tmp $S/tries
	)
}

# keep_rescue_net: wpa_supplicant and the libraries it loads kept in the store, for the rescue of the 2019
# Dot 3's ramdisk, which has no room for them (build-crumpet-image.py). Hard links to this slot's files, which
# take no room and outlive the slot; made by the slot's path in the store, since / is another mount of the same
# volume and a link may not cross mounts. A copy where no link can be made. Only what differs is written.
keep_rescue_net() {
	local f r t d=$S/rescue-net n=0
	$BB mkdir -p $d
	for f in /sbin/wpa_supplicant /sbin/wpa_cli \
		$(/lib/ld-musl-armhf.so.1 --list /sbin/wpa_supplicant 2>/dev/null | $BB sed -n 's/.* => \(\/usr\/lib\/[^ ]*\) .*/\1/p'); do
		t=$d/${f##*/}
		r=$S/slots/$SLOT$($BB readlink -f "$f")
		[ -f "$r" ] && [ "$($BB stat -c %i "$r")" = "$($BB stat -c %i "$t" 2>/dev/null)" ] && continue
		$BB rm -f "$t.tmp"
		if ! { $BB cmp -s "$f" "$r" && $BB ln "$r" "$t.tmp" 2>/dev/null; }; then
			$BB cmp -s "$f" "$t" && continue
			$BB cp -L "$f" "$t.tmp" && $BB chmod 755 "$t.tmp" || continue
		fi
		$BB mv -f "$t.tmp" "$t" && n=$((n + 1))
	done
	[ $n -gt 0 ] && { $BB sync; say "rescue's wpa_supplicant kept in the store: $n files"; }
}

# --- Userdata first: the store is on it.
# commit=60: ext4 commits its journal every 60 s rather than every 5 s. eMMC wears with what is written
# to it, and each commit writes journal blocks however little changed (TECHO5's techo5-lib.sh,
# t5_data_commit, measured on a Show 8). What syncs itself is unaffected: the daemon's state and alive
# marker fsync as they are written, and its log is flushed after every warning or error. A power cut can
# lose up to 60 s of writes nothing synced, such as routine log lines. No lazytime: the Dot 2's 3.18
# kernel does not know it. A userdata already mounted without it is remounted with it, and a mount
# that refuses it is made again with the options it had before.
if [ -z "$CRUMPET" ]; then
[ -r /lib/techo5-fsck.sh ] && . /lib/techo5-fsck.sh && t5_fsck_dev "$DATA"
{ $BB mount -t ext4 -o noatime,commit=60 $DATA /data 2>/dev/null ||
	$BB mount -t ext4 -o noatime $DATA /data 2>/dev/null; } && $BB mkdir -p /data/techo5-linux
[ -L /data/techo5-linux/fsck-next-boot ] && $BB rm -f /data/techo5-linux/fsck-next-boot
if [ -f /data/techo5-linux/fsck-next-boot ] && command -v e2fsck >/dev/null 2>&1; then
	$BB sync
	if $BB umount /data 2>/dev/null; then
		t5_fsck_dev "$DATA" force
		{ $BB mount -t ext4 -o noatime,commit=60 $DATA /data 2>/dev/null ||
			$BB mount -t ext4 -o noatime $DATA /data 2>/dev/null; } &&
			$BB mkdir -p /data/techo5-linux && $BB rm -f /data/techo5-linux/fsck-next-boot 2>/dev/null
	fi
fi
[ -d /data/techo5-linux ] && command -v t5_fsck_flush_log >/dev/null 2>&1 && t5_fsck_flush_log /data/techo5-linux
$BB grep -q ' /data ext4 .*commit=60' /proc/mounts || $BB mount -o remount,noatime,commit=60 /data 2>/dev/null
fi
say "userdata $([ -d /data/techo5-linux ] && echo mounted || echo unavailable)"
[ ! -L /data/techo5-linux ] && $BB chmod 700 /data/techo5-linux 2>/dev/null
# And the logs in it are root's alone too, whatever made them before; links left there go.
for p in /data/techo5-linux/*.log*; do
	[ -L "$p" ] && $BB rm -f "$p"
	[ -e "$p" ] && [ ! -L "$p" ] && $BB chmod 600 "$p" 2>/dev/null
done
# The installer makes the store from TWRP, where all of it came out writable by every user (#75):
# on the Dot 3 and the Input it sits on userdata (/data is 0771), so only root may enter or write it.
[ ! -L $STOREDIR ] && $BB chmod 700 $STOREDIR 2>/dev/null
$BB grep -q ' /store ' /proc/mounts || $BB mount --bind $STOREDIR /store 2>/dev/null
lock_store() {
	local p
	for p in $S/slots/*.state; do
		[ -L "$p" ] && $BB rm -f "$p"
	done
	[ ! -L /store ] && $BB chmod go-w /store 2>/dev/null
	[ ! -L $S ] && $BB chmod 700 $S 2>/dev/null
	for p in /store $S $S/slots $S/slots/a $S/slots/b $S/firmware $S/firmware/* \
		$S/modules $S/modules/* $S/audio-algorithms $S/audio-algorithms/* \
		$S/vendor-wake $S/vendor-wake/* \
		$S/rescue-net $S/rescue-net/* $S/tries \
		$S/linux.img $S/linux-prev.img $S/twrp.img $S/back-to-linux.sh \
		$S/.techo5-store $S/active $S/slots/*.state; do
		[ -e "$p" ] && [ ! -L "$p" ] && $BB chmod go-w "$p" 2>/dev/null
	done
}
lock_store
say "store $([ -e $S/.techo5-store ] && echo mounted || echo unavailable)"
[ -d /data/techo5-linux ] && $BB mkdir -p /data/misc/echolocal
[ -d /data/misc/echolocal ] && [ ! -L /data/misc/echolocal ] && $BB chmod 700 /data/misc/echolocal
if [ -d /data/misc/echolocal ] && { [ ! -e /data/misc/echolocal/timezone ] || [ ! -e /data/misc/echolocal/localtime ]; }; then
	$BB ln -sfn /usr/share/zoneinfo/UTC /data/misc/echolocal/localtime
	$BB rm -f /data/misc/echolocal/timezone /data/misc/echolocal/timezone-set-here
	echo UTC > /data/misc/echolocal/timezone
fi
# Why this boot happened, for Last boot reason (echod's diagnostics), as on TECHO5's images: a restart
# on purpose leaves its reason in restart-reason (shutdown.sh for any reboot through init, the daemon
# for its own, and the trial's reboot below); a kernel that panicked leaves a dmesg record in pstore;
# anything else is what the bootloader says. MediaTek's bootloader calls a restart on purpose a
# watchdog reset (it goes through the watchdog), which is why the mark is read first.
t5_boot_reason() {
	r=$($BB cat /data/techo5-linux/restart-reason 2>/dev/null)
	$BB rm -f /data/techo5-linux/restart-reason
	case "$r" in update | restart | recovery)
		echo "$r"
		return
		;;
	esac
	if $BB ls /sys/fs/pstore/dmesg-* >/dev/null 2>&1; then
		echo panic
		return
	fi
	case " $($BB cat /proc/cmdline) " in
	*" androidboot.bootreason=kernel_panic "* | *" boot_reason=8 "*) echo panic ;;
	*" androidboot.bootreason=wdt"* | *" boot_reason=3 "* | *" boot_reason=4 "* | *" boot_reason=9 "* | *" boot_reason=10 "*) echo watchdog ;;
	*" androidboot.bootreason=power_key "* | *" androidboot.bootreason=usb "* | *" boot_reason=0 "* | *" boot_reason=1 "*) echo power ;;
	*) echo unknown ;;
	esac
}
$BB mount -t pstore pstore /sys/fs/pstore 2>/dev/null
t5_boot_reason > /run/techo5/boot-reason
if [ -d /data/techo5-linux ] && { $BB mount -t pstore pstore /sys/fs/pstore 2>/dev/null || [ -d /sys/fs/pstore ]; }; then
	for f in /sys/fs/pstore/*; do
		[ -e "$f" ] || continue
		$BB mkdir -p /data/techo5-linux/crash
		$BB cp "$f" "/data/techo5-linux/crash/$($BB date +%Y%m%d-%H%M%S)-${f##*/}" 2>/dev/null &&
			say "kernel crash record kept: ${f##*/}" && $BB rm -f "$f"
	done
fi
if [ -d /usr/share/techo5/models ] && [ -d /data/misc/echolocal ]; then
	$BB mkdir -p /data/misc/echolocal/models
	n=0
	for f in /usr/share/techo5/models/*; do
		[ -e "/data/misc/echolocal/models/${f##*/}" ] && continue
		wbase=${f##*/}; [ -e "/data/misc/echolocal/models/${wbase%.*}.removed" ] && continue
		$BB cp "$f" /data/misc/echolocal/models/ && n=$((n + 1))
	done
	[ $n -gt 0 ] && say "wake word models: $n files added from the image"
fi

# --- The loopback, which nothing else brings up: AirPlay 2's receiver and nqptp talk over it (localhost:9000).
# Without it the daemon keeps the classic AirPlay receiver (feature/streaming).
$BB ip link set lo up 2>/dev/null

# --- Inbound closed except what the Dot serves, before any network exists.
/usr/local/sbin/techo5-firewall 2>&1 | while read -r l; do say "$l"; done

# --- USB serial console. A Linux Foundation id, not a Google one: Windows binds 18d1:4ee7 to its ADB
# driver and the console never becomes a COM port.
g=/sys/class/android_usb/android0
if [ -d $g ]; then
	echo 1 > /sys/devices/platform/mt_usb/cmode 2>/dev/null
	echo 0 > $g/enable 2>/dev/null
	echo 1d6b > $g/idVendor 2>/dev/null
	echo 0104 > $g/idProduct 2>/dev/null
	echo "TECHO5" > $g/iManufacturer 2>/dev/null
	case "$($BB tr -d '\000 ' < /proc/idme/device_type_id 2>/dev/null)" in
	A1JJ0KFC4ZPNJ3) echo "Echo Input Linux" > $g/iProduct 2>/dev/null ;;
	A1RABVCI4QCIKC) echo "Echo Dot 3 2019 Linux" > $g/iProduct 2>/dev/null ;;
	A3FX4UWTP28V1P) echo "Echo 3 Linux" > $g/iProduct 2>/dev/null ;;
	*) echo "Echo Dot 3 Linux" > $g/iProduct 2>/dev/null ;;
	esac
	sn=$($BB sed -n 's/.*androidboot.serialno=\([^ ]*\).*/\1/p' /proc/cmdline)
	[ -n "$sn" ] && echo "$sn" > $g/iSerial 2>/dev/null
	echo 1 > $g/f_acm/instances 2>/dev/null
	echo acm > $g/functions 2>/dev/null
	echo 02 > $g/bDeviceClass 2>/dev/null
	echo 1 > $g/enable 2>/dev/null
	i=0
	while [ $i -lt 15 ] && [ ! -e /dev/ttyGS0 ]; do $BB mdev -s; $BB sleep 1; i=$((i + 1)); done
	[ -e /dev/ttyGS0 ] || $BB mknod -m 600 /dev/ttyGS0 c 246 0 2>/dev/null
	say "usb console $([ -e /dev/ttyGS0 ] && echo up || echo missing)"
fi

# --- Wi-Fi. Amazon's driver and firmware, the unit's own, adopted once into the store from Fire OS's
# system partition and shared by both slots, so a slot that arrives by update needs nothing from
# Android. They are Amazon's, so never in a published rootfs. The firmware links go in before the first
# insmod, and mdev answers the driver's requests that fall back to the user helper. Never rmmod the
# driver: a reload cannot claim its IRQ and a reset job the unloaded module left behind oopses the
# kernel.
FW=$S/firmware
MODS=$S/modules
if [ -d $S ] && { [ ! -e $FW/WIFI_RAM_CODE_MT7668.bin ] || [ ! -e $MODS/wlan_mt76x8_sdio.ko ]; }; then
	$BB mkdir -p $FW $MODS
	if mount_system; then
		$BB cp /android/system/vendor/firmware/* $FW/ 2>/dev/null
		for m in wlan_mt76x8_sdio_prealloc wlan_mt76x8_sdio btmtksdio; do
			$BB cp /android/system/lib/modules/$m.ko $MODS/ 2>/dev/null
		done
		umount_system
		say "Wi-Fi driver and firmware adopted from $SYSNAME: $($BB ls $FW $MODS | $BB tr '\n' ' ')"
	else
		say "no system partition to adopt the Wi-Fi driver from"
	fi
	$BB sync
	lock_store
fi
if [ -e $MODS/wlan_mt76x8_sdio.ko ]; then
	echo /sbin/mdev > /proc/sys/kernel/hotplug
	[ -L /etc/firmware ] || $BB rm -rf /etc/firmware
	$BB ln -sfn $FW /etc/firmware
	[ -L /lib/firmware ] || $BB rm -rf /lib/firmware
	$BB ln -sfn $FW /lib/firmware
	[ -L /system ] && $BB rm -f /system
	$BB mkdir -p /system/vendor
	$BB ln -sfn $FW /system/vendor/firmware
	[ -e /vendor/firmware ] || $BB ln -sfn /system/vendor /vendor
	# Loaded by hand at about 15 s of uptime on the first tries; kept there. The preallocation module
	# goes first where the unit's Fire OS has one (the Dot 3's does); the Echo Input's driver is a build
	# of its own, loaded alone if it comes without one.
	while [ "$($BB cut -d. -f1 /proc/uptime)" -lt 15 ]; do $BB sleep 1; done
	{ [ ! -e $MODS/wlan_mt76x8_sdio_prealloc.ko ] || $BB insmod $MODS/wlan_mt76x8_sdio_prealloc.ko; } &&
		$BB insmod $MODS/wlan_mt76x8_sdio.ko
	i=0
	while [ $i -lt 30 ] && [ ! -e /sys/class/net/wlan0 ]; do $BB sleep 1; i=$((i + 1)); done
	say "wlan0 $([ -e /sys/class/net/wlan0 ] && echo up || echo missing) after ${i}s"
else
	say "no Wi-Fi driver: no Wi-Fi"
fi

# --- The speaker's tuning (echod's lib/asp, asp.Donut): Fire OS's /vendor/etc/audio-algorithms, about
# 1.5 MB, adopted once into the store from the system partition as the Wi-Fi files are, and read by echod
# where Fire OS keeps it (techo5-dot#73). Without it the speaker plays untuned. Amazon's, so never in a
# published rootfs: every unit takes its own. A copy that did not finish is never taken for one.
adopt_vendor_wake() {
	local sys=$1 loc= out= rc=0
	[ -e $S/vendor-wake.on ] || return 0
	[ -x /usr/local/bin/echod ] || { say "vendor-wake: /usr/local/bin/echod missing"; return 0; }
	if [ ! -e "$sys/lib/libpryon.so" ]; then
		say "vendor-wake: no lib/libpryon.so under $sys"
		return 0
	fi
	if [ -r $S/vendor-wake/want ] && [ ! -L $S/vendor-wake/want ]; then
		loc=$($BB sed 's/[[:space:]]//g; /^$/d' $S/vendor-wake/want 2>/dev/null | $BB tr '\n' ',' | $BB sed 's/,$//')
	fi
	out=$($BB timeout -s KILL 120 /usr/local/bin/echod tools vendor-wake-adopt --system "$sys" --store "$S" ${loc:+--locales "$loc"} 2>&1) || rc=$?
	out=$(printf '%s' "$out" | $BB tr '\n' ' ')
	if [ $rc -eq 0 ]; then
		$BB sync
		say "vendor-wake: ${out:-ok}"
	else
		say "vendor-wake: adopt failed (rc=$rc): $out"
	fi
}
AA=$S/audio-algorithms
# The Echo 3rd gen's woofer and tweeter are split by filters in its codec, which are in Fire OS's mixer_paths.xml.
# Without them echod keeps the speaker muted (paths_pascal.go).
MX=$S/mixer_paths.xml
need_aa=
need_vw=
need_mx=
[ -d $S ] && [ ! -e $AA/AFE.cfg ] && need_aa=1
[ -d $S ] && [ -e $S/vendor-wake.on ] && need_vw=1
[ -n "$PASCAL" ] && [ -d $S ] && [ ! -s $MX ] && need_mx=1
if [ -n "$need_aa" ] || [ -n "$need_vw" ] || [ -n "$need_mx" ]; then
	if [ -n "$need_aa" ]; then
		$BB rm -rf $AA.new
		$BB mkdir -p $AA.new
	fi
	if mount_system; then
		[ -n "$need_aa" ] && $BB cp /android/system/vendor/etc/audio-algorithms/* $AA.new/ 2>/dev/null
		[ -n "$need_vw" ] && adopt_vendor_wake /android/system
		if [ -n "$need_mx" ]; then
			if $BB cp /android/system/vendor/etc/mixer_paths.xml $MX.new 2>/dev/null && [ -s $MX.new ]; then
				$BB mv $MX.new $MX
				$BB sync
				say "speaker crossover adopted from $SYSNAME"
			else
				$BB rm -f $MX.new
				say "no speaker crossover on $SYSNAME: the speaker stays muted"
			fi
		fi
		umount_system
	elif [ -n "$need_vw" ]; then
		say "vendor-wake: $SYSNAME would not mount"
	fi
	if [ -n "$need_aa" ]; then
		if [ -e $AA.new/AFE.cfg ]; then
			$BB rm -rf $AA
			$BB mv $AA.new $AA
			$BB sync
			say "audio coefficients adopted from $SYSNAME: $($BB ls $AA | $BB wc -l) files"
		else
			$BB rm -rf $AA.new
			say "no audio coefficients on $SYSNAME: the speaker plays untuned"
		fi
	fi
	lock_store
fi
if [ -e $AA/AFE.cfg ]; then
	for v in /vendor /system/vendor; do
		[ -L $v ] && continue
		$BB mkdir -p $v/etc
		$BB ln -sfn $AA $v/etc/audio-algorithms
	done
	say "audio coefficients at /vendor/etc/audio-algorithms"
fi

# The 2019 Dot 3's driver comes up with the chip's own address, the same on every unit: the unit's is in idme.
[ -n "$CRUMPET" ] && [ -e /sys/class/net/wlan0 ] && /usr/local/sbin/techo5-wlan-mac > /dev/null

# --- The network: the one set with wifi-set, or the one Fire OS saved (usr/local/sbin/techo5-net).
# T5_V6_EARLY: on a network with no IPv4 at all, stop waiting for a lease once it is plainly IPv6 only
# (techo5#1063); this boot only logs the address. The rescue and wifi-set wait for IPv4 as before.
IP=$(T5_V6_EARLY=1 /usr/local/sbin/techo5-net)
say "address ${IP:-none}"

# --- SSH belongs to the daemon (feature/security); here it only gets its places on userdata.
KEYS=/data/misc/echolocal/ssh
HOSTKEYS=/data/techo5-linux/dropbear
if [ -d /data/techo5-linux ]; then
	$BB mkdir -p $KEYS $HOSTKEYS
	for p in $KEYS $HOSTKEYS; do
		[ ! -L "$p" ] && $BB chmod 700 "$p"
	done
	[ -L /root/.ssh ] || $BB rm -rf /root/.ssh
	$BB ln -sfn $KEYS /root/.ssh
	[ -L /etc/dropbear ] || $BB rm -rf /etc/dropbear
	$BB ln -sfn $HOSTKEYS /etc/dropbear
fi

# The clock starts in 1970: several time servers, the home's own first, in the background (as on the
# Dot 2, techo5#77), then ntpd keeps running.
gw=$($BB route -n 2>/dev/null | $BB awk '$1 == "0.0.0.0" { print $2; exit }')
. /etc/techo5/ntp.sh
( n=0
	until $BB timeout -s KILL 40 $BB ntpd -n -q $(t5_ntp_peers) > /run/techo5/ntpd.log 2>&1; do
		n=$((n + 1))
		[ $n -ge 30 ] && { echo "techo5-donut boot: clock not set yet, no time server answered; ntpd keeps trying" > /dev/kmsg; break; }
		$BB sleep 60
	done
	if [ $n -lt 30 ]; then
		$BB hwclock -w -u 2>/dev/null
		: > /run/techo5/ntp-set
		echo "techo5-donut boot: clock $($BB date)" > /dev/kmsg
	fi
	t5_ntp_keep ) &

# --- The services' own users (as on the Dot 2).
$BB grep -q '^messagebus:' /etc/group || echo 'messagebus:x:101:messagebus' >> /etc/group
$BB grep -q '^messagebus:' /etc/passwd || echo 'messagebus:x:100:101:messagebus:/run/dbus:/sbin/nologin' >> /etc/passwd
$BB grep -q '^bluealsa:' /etc/passwd || echo 'bluealsa:x:120:18:bluealsa:/var/lib/bluealsa:/sbin/nologin' >> /etc/passwd
$BB grep -q '^avahi:' /etc/group || echo 'avahi:x:86:' >> /etc/group
$BB grep -q '^avahi:' /etc/passwd || echo 'avahi:x:86:86:avahi:/var/lib/avahi:/sbin/nologin' >> /etc/passwd
$BB grep -q '^streaming:' /etc/group || echo 'streaming:x:88:' >> /etc/group
$BB grep -q '^streaming:' /etc/passwd || echo 'streaming:x:88:88:streaming:/var/empty:/sbin/nologin' >> /etc/passwd
$BB grep -q '^inet:' /etc/group || echo 'inet:x:3003:' >> /etc/group
for u in avahi streaming; do
	$BB grep -Eq "^inet:.*[:,]$u(,|\$)" /etc/group || $BB sed -i -E "/^inet:/{s/:\$/:$u/;t;s/\$/,$u/}" /etc/group
done
# The sign-in hotspot's DHCP and DNS (TECHO5's echod feature/portal): dnsmasq drops root for a user of its
# own once its sockets are open, owning nothing but the hotspot's leases, in inet (3003) for the sockets it
# opens to the name servers after, as on the Shows (uid and gid 90). Not made where 90 is somebody else's:
# with no techo5-dns the daemon offers no hotspot rather than run dnsmasq as root.
if [ -x /usr/sbin/dnsmasq ] && ! $BB grep -q '^techo5-dns:' /etc/passwd; then
	if $BB cut -d: -f3 /etc/passwd | $BB grep -qx 90 ||
		$BB grep -v '^techo5-dns:' /etc/group | $BB cut -d: -f3 | $BB grep -qx 90; then
		echo "techo5-donut boot: uid or gid 90 is taken; no techo5-dns, so no sign-in hotspot" > /dev/kmsg
	else
		$BB grep -q '^techo5-dns:' /etc/group || echo 'techo5-dns:x:90:' >> /etc/group
		echo 'techo5-dns:x:90:90:techo5-dns:/var/empty:/sbin/nologin' >> /etc/passwd
	fi
fi
if $BB grep -q '^techo5-dns:' /etc/passwd; then
	$BB grep -Eq "^inet:.*[:,]techo5-dns(,|\$)" /etc/group || $BB sed -i -E "/^inet:/{s/:\$/:techo5-dns/;t;s/\$/,techo5-dns/}" /etc/group
fi

# --- Bluetooth's radio: Amazon's btmtksdio, after Wi-Fi as Fire OS loads it. It makes /dev/stpbt (H4).
# The stock kernel has no Bluetooth stack, so ours comes as modules built for it (tools/linux/
# build-bt-modules.sh): with them btbridge turns /dev/stpbt into hci0 through /dev/vhci, and BlueZ,
# bluez-alsa and echod's BLE proxy run on hci0 as on the Dot 2 (usr/local/sbin/techo5-bt). Without
# them echod's BLE proxy reads /dev/stpbt itself.
# The 2019 Dot 3's kernel is 32-bit and takes modules of its own.
BTMODS=/usr/lib/techo5/modules${CRUMPET:+/crumpet}
if [ -e $MODS/btmtksdio.ko ] && [ -e /sys/class/net/wlan0 ]; then
	$BB insmod $MODS/btmtksdio.ko 2>/dev/null
	i=0
	while [ $i -lt 10 ] && [ ! -e /dev/stpbt ]; do $BB mdev -s; $BB sleep 1; i=$((i + 1)); done
	say "bluetooth radio $([ -e /dev/stpbt ] && echo up || echo missing)"
	if [ -e /dev/stpbt ] && [ ! -e $BTMODS/bluetooth.ko ]; then
		say "bluetooth: no stack for this kernel in the image: BLE only, and no Bluetooth audio"
	elif [ -e /dev/stpbt ]; then
		# rfcomm: the Echo Wall Clock talks over an RFCOMM socket (techo5-dot#117).
		for m in cmac bluetooth hci_vhci rfcomm; do
			$BB insmod $BTMODS/$m.ko 2>/dev/null || say "bluetooth: $m.ko did not load"
		done
		$BB mdev -s
		if [ -e /dev/vhci ]; then
			# In the background: the daemon picks BlueZ and bluez-alsa up whenever they arrive. But hci0
			# itself comes first: this /dev/stpbt takes a second opener, and a BLE proxy that opened it
			# before btbridge did would split the controller's replies with it.
			/usr/local/sbin/techo5-bt > /dev/null 2>&1 &
			i=0
			while [ $i -lt 20 ] && [ ! -d /sys/class/bluetooth/hci0 ]; do $BB sleep 1; i=$((i + 1)); done
			say "bluetooth hci0 $([ -d /sys/class/bluetooth/hci0 ] && echo up || echo missing)"
		fi
	fi
fi

# --- Everything the daemon needs is there: let it start (techo5-run waits on this).
$BB touch /run/techo5/ready
say "ready at $($BB date)"
[ -w /proc/sys/kernel/printk_devkmsg ] && echo ratelimit > /proc/sys/kernel/printk_devkmsg

# A boot is healthy once the daemon has stayed up for a while (as on the Dot 2): then the slot is
# committed and the try count in MISC goes back to zero.
(
	$BB sleep 60
	healthy=
	n=0
	while [ $n -lt 5 ]; do
		p1=$($BB pidof echod)
		$BB sleep 30
		p2=$($BB pidof echod)
		if [ -n "$p1" ] && [ "$p1" = "$p2" ]; then healthy=1; break; fi
		n=$((n + 1))
	done
	if [ -n "$healthy" ]; then
		/usr/local/sbin/slotctl commit > /dev/kmsg 2>&1
		if [ -n "$CRUMPET" ]; then
			tries_set "0 healthy"
			keep_rescue_net
			$BB sync
		else
			printf 'TECHO5-TRIES 0 healthy\n' | $BB dd of=$MISC bs=512 seek=14 count=1 conv=notrunc,sync 2>/dev/null
		fi
		echo "techo5-donut boot: healthy; slot committed, try count reset" > /dev/kmsg
	else
		case "$($BB cat $S/slots/$SLOT.state 2>/dev/null)" in
		trial*)
			echo "techo5-donut boot: slot $SLOT on trial never became healthy; rebooting to spend a try" > /dev/kmsg
			echo recovery > /data/techo5-linux/restart-reason 2>/dev/null
			$BB sync
			$BB reboot
			;;
		*)
			echo "techo5-donut boot: daemon not staying up; this boot counts as a failed try" > /dev/kmsg
			;;
		esac
	fi
) &

# Anything of the owner's, as on TECHO5's images, kept on userdata because the root filesystem is
# replaced by an update: a helper that has to be running all the time, a mount, a tunnel. Executable,
# or it is not started, and in the background with its output captured, so a script that fails cannot
# hold up the daemon or hide why. Last, after the daemon has been let start and the health check is
# under way, so neither waits on it. One previous boot's output is kept, so a helper that chatters
# cannot grow the file forever; and appended to, like every log here, so techo5-logs can empty it in
# place during a long boot.
if [ -x /data/techo5-linux/rc.local ]; then
	$BB mv -f /data/techo5-linux/rc.local.log /data/techo5-linux/rc.local.log.1 2>/dev/null
	(/data/techo5-linux/rc.local >> /data/techo5-linux/rc.local.log 2>&1) &
	say "rc.local started"
fi
