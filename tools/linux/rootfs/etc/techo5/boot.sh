#!/bin/busybox.static sh
# Bring the Echo Dot up, once, from a rootfs slot. Run by busybox init as its sysinit.
#
# The same ground the initramfs covers — no devtmpfs, so /dev is made by hand; the USB gadget wants
# its function count and device class; the combo chip wants its patch searches answered — with one
# difference: this is the real root, so the daemon lives here rather than being fetched from wherever
# it happened to be.
BB=/bin/busybox.static
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export HOME=/root

MISC=/dev/mmcblk0p8
RECOVERY=/dev/mmcblk0p12
SYSTEMS="/dev/mmcblk0p14 /dev/mmcblk0p13"   # system_b and system_a: Fire OS's files are adopted from them, once
STORE=/dev/mmcblk0p15    # cache: the slot store, /techo5 on it
DATA=/dev/mmcblk0p16     # userdata: the daemon's state, and the logs
S=/store/techo5

exec > /dev/kmsg 2>&1

# The slot has to be writable: it keeps state. After a run of watchdog resets one boot came up with it
# read-only and no filesystem error recorded (errors_count 0); what did that is still open, so this
# says what it must be rather than trusting it.
$BB mount -o remount,rw / 2>/dev/null
$BB chmod 755 / 2>/dev/null

$BB mount -t proc proc /proc 2>/dev/null
# Every line of this start is kept: the kernel's limit for /dev/kmsg (10 lines in 5 seconds, then dropped)
# would lose some, errors too. Back to the limit once the start is done.
[ -w /proc/sys/kernel/printk_devkmsg ] && echo on > /proc/sys/kernel/printk_devkmsg
# Another user's processes, and their command lines, are root's to see: the services that drop root
# (avahi, the AirPlay and Spotify Connect receivers) see only their own. As on TECHO5's images.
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
# The initramfs wrote which slot this is into /run before switching; a tmpfs over /run would hide it,
# so it is read first and put back after.
SLOT=$($BB cat /run/techo5/slot 2>/dev/null)
# 0755, not the 1777 a tmpfs gets without a mode: root's scripts and the daemon use fixed names in
# /run (the DHCP script, pid files), and the root filesystem runs users other than root (TECHO5's
# feature/addons).
$BB mount -t tmpfs -o mode=0755 tmpfs /run 2>/dev/null
$BB chown 0:0 /run && $BB chmod 755 /run
# /tmp and /var/tmp are memory anyone can write to: bounded, so a user other than root (an add-on) that
# fills them cannot take the memory the daemon needs on a board with about 445 MB free. Nothing of
# TECHO5's own keeps anything there.
$BB mount -t tmpfs -o size=32m,mode=1777 tmpfs /tmp 2>/dev/null
# Logs that matter go to userdata (/data/techo5-linux); what services write to /var/log and /var/tmp
# lives in RAM rather than wearing the slot's flash.
$BB mount -t tmpfs -o mode=0755 tmpfs /var/log 2>/dev/null
$BB mount -t tmpfs -o size=16m,mode=1777 tmpfs /var/tmp 2>/dev/null
[ -s /etc/hostname ] && $BB hostname -F /etc/hostname
# After /run is mounted, not before: a directory made first is hidden by the tmpfs, and then the
# marker the daemon waits for can never be written. The first slot boot waited on it for ever.
$BB mkdir -p /run/techo5
# Root's scratch folder: ntpd's output goes here rather than to a fixed name in /tmp, where a link another
# user left would be written through as root.
$BB chmod 700 /run/techo5
[ -n "$SLOT" ] && echo "$SLOT" > /run/techo5/slot

# Every command by name, not only through $BB. The unpacked slot can arrive without Alpine's /bin
# applet links — the first one did, and a bare `cat` writing the DHCP lease script then failed, so a
# lease was obtained and thrown away. Installing them here costs nothing when they are already there.
$BB --install -s 2>/dev/null
# SSH sessions get dropbear's own PATH, which has no /usr/local: the unit's tools are linked where it looks.
for t in slotctl wifi-set to-twrp techo5-net; do $BB ln -sfn /usr/local/sbin/$t /usr/sbin/$t; done
$BB mknod -m 600 $MISC b 179 8 2>/dev/null
$BB mknod -m 600 $RECOVERY b 179 12 2>/dev/null
for p in $SYSTEMS; do $BB mknod -m 600 $p b 179 ${p##*p} 2>/dev/null; done
$BB mknod -m 600 $STORE b 179 15 2>/dev/null
$BB mknod -m 600 $DATA b 179 16 2>/dev/null
$BB mdev -s
echo 7 4 1 7 > /proc/sys/kernel/printk

say() { echo "techo5-dot boot: $*"; }
say "slot $($BB cat /run/techo5/slot 2>/dev/null) release $($BB cat /etc/techo5-release 2>/dev/null)"

# The same image runs on the Echo 2nd gen (radar), a biscuit with a bigger speaker. Amazon's device type
# id tells them apart; the idme driver ends it with a NUL, and Linux 6.1 (LibreEcho's) has it in the
# device tree instead. The Echo 2nd gen's 3.18 has both, so the second is read only without the first.
# Anything else is taken for a biscuit.
BOARD=biscuit
[ "$({ $BB cat /proc/idme/device_type_id || $BB cat /proc/device-tree/idme/device_type_id/value; } 2>/dev/null | $BB tr -d '\000\n')" = A7WXQPH584YP ] && BOARD=radar
say "board $BOARD"

# The bootloader message is the initramfs's to manage, and it has already asked for the next boot to
# be Linux too (tools/linux/init). This script used to clear it, which silently undid that: a power
# cut then came back in Android.

# The store, which the initramfs mounted for itself and which does not survive the switch into the
# slot. The slot is a directory on the same filesystem, so this is a second mount of one filesystem:
# updates unpack into the other slot through it, and the slot state lives there.
$BB mount -t ext4 -o noatime $STORE /store 2>/dev/null
# The installer makes the store from TWRP, where all of it came out writable by every user (#75).
# /store is Fire OS's cache partition, so it loses group and world write while $S is root's alone.
lock_store() {
	local p
	for p in $S/slots/*.state; do
		[ -L "$p" ] && $BB rm -f "$p"
	done
	[ ! -L /store ] && $BB chmod go-w /store 2>/dev/null
	[ ! -L $S ] && $BB chmod 700 $S 2>/dev/null
	for p in /store $S $S/slots $S/slots/a $S/slots/b $S/firmware $S/firmware/* \
		$S/audio-algorithms $S/audio-algorithms/* $S/audio_device.xml* $S/VolumeCurves.xml* \
		$S/vendor-wake $S/vendor-wake/* \
		$S/linux.img $S/linux-prev.img $S/twrp.img $S/back-to-linux.sh \
		$S/.techo5-store $S/active $S/slots/*.state; do
		[ -e "$p" ] && [ ! -L "$p" ] && $BB chmod go-w "$p" 2>/dev/null
	done
}
lock_store
say "store $([ -e $S/.techo5-store ] && echo mounted || echo unavailable)"

# commit=60: ext4 commits its journal every 60 s rather than every 5 s. eMMC wears with what is written
# to it, and each commit writes journal blocks however little changed (TECHO5's techo5-lib.sh,
# t5_data_commit, measured on a Show 8). What syncs itself is unaffected: the daemon's state and alive
# marker fsync as they are written, and its log is flushed after every warning or error. A power cut can
# lose up to 60 s of writes nothing synced, such as routine log lines. No lazytime: the Dot 2's 3.18
# kernel does not know it. A userdata already mounted without it is remounted with it, and a mount
# that refuses it is made again with the options it had before.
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
say "userdata $([ -d /data/techo5-linux ] && echo mounted || echo unavailable)"
# The daemon's state (the Home Assistant key and token, SSH keys) and the logs are root's alone.
# EchoLocal's install left the state directory writable by everyone.
[ ! -L /data/techo5-linux ] && $BB chmod 700 /data/techo5-linux 2>/dev/null
# And the logs in it are root's alone too, whatever made them before; links left there go.
for p in /data/techo5-linux/*.log*; do
	[ -L "$p" ] && $BB rm -f "$p"
	[ -e "$p" ] && [ ! -L "$p" ] && $BB chmod 600 "$p" 2>/dev/null
done
# The installer makes it; made here too, so a unit without one still finds the zone files below.
[ -d /data/techo5-linux ] && $BB mkdir -p /data/misc/echolocal
[ -d /data/misc/echolocal ] && [ ! -L /data/misc/echolocal ] && $BB chmod 700 /data/misc/echolocal
# The clock's zone is the unit's, not the image's: /etc/localtime and /etc/timezone link (mkrootfs.py)
# to the files echod writes there from Home Assistant or the setup page (feature/timezone). A unit
# that has none yet starts on UTC.
if [ -d /data/misc/echolocal ] && { [ ! -e /data/misc/echolocal/timezone ] || [ ! -e /data/misc/echolocal/localtime ]; }; then
	$BB ln -sfn /usr/share/zoneinfo/UTC /data/misc/echolocal/localtime
	# Removed first: written through, a link left there would put the write somewhere else. A zone
	# chosen on the device that is gone is forgotten too, so Home Assistant's applies again.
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
# The kernel keeps its last words in RAM across a restart (pstore), where it has it. Mounting it
# makes them readable, and a copy on userdata outlives the next boot; a power cut clears the RAM, so
# this only catches a device that restarted itself.
if [ -d /data/techo5-linux ] && { $BB mount -t pstore pstore /sys/fs/pstore 2>/dev/null || [ -d /sys/fs/pstore ]; }; then
	for f in /sys/fs/pstore/*; do
		[ -e "$f" ] || continue
		$BB mkdir -p /data/techo5-linux/crash
		$BB cp "$f" "/data/techo5-linux/crash/$($BB date +%Y%m%d-%H%M%S)-${f##*/}" 2>/dev/null &&
			say "kernel crash record kept: ${f##*/}" && $BB rm -f "$f"
	done
fi
# The 3.18 kernels have no pstore: their last words are MediaTek's RAM console, /proc/last_kmsg,
# which outlives a warm reset. A copy is kept when the unit restarted itself (a watchdog reset or a
# panic, by the reason above), so a hang that ended in a watchdog reset leaves what the kernel said
# before it (#57). Only the newest five are kept, as a unit in a reset loop would otherwise fill
# userdata with them.
case "$($BB cat /run/techo5/boot-reason 2>/dev/null)" in watchdog | panic)
	# A proc file reports a size of 0 however much it holds, so it is read whole and the copy is kept
	# only if something came out of it.
	if [ -d /data/techo5-linux ] && [ -r /proc/last_kmsg ]; then
		$BB mkdir -p /data/techo5-linux/crash
		f="/data/techo5-linux/crash/$($BB date +%Y%m%d-%H%M%S)-$$-last_kmsg"
		if $BB cat /proc/last_kmsg > "$f" 2>/dev/null && [ -s "$f" ]; then
			say "the previous boot's kernel log kept (last_kmsg)"
		else
			$BB rm -f "$f"
		fi
		$BB ls -1t /data/techo5-linux/crash/*-last_kmsg 2>/dev/null | $BB tail -n +6 | while read -r old; do
			$BB rm -f "$old"
		done
	fi
	;;
esac
# The wake word models the image carries, any this unit does not have yet: the installer copied
# a set once, and a model added to the image since reaches the unit at its next update, so every
# unit offers the same words. Nothing on the unit is replaced or removed, and a word the owner
# removed or replaced on the setup page (<id>.removed) stays gone.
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

# --- Inbound closed except what the Dot serves, before any network exists (usr/local/sbin/techo5-firewall).
/usr/local/sbin/techo5-firewall 2>&1 | while read -r l; do say "$l"; done

# --- USB serial console.
g=/sys/class/android_usb/android0
if [ -d $g ]; then
	echo 1 > /sys/devices/platform/mt_usb/cmode 2>/dev/null
	echo 0 > $g/enable 2>/dev/null
	echo 18d1 > $g/idVendor 2>/dev/null
	echo 4ee7 > $g/idProduct 2>/dev/null
	echo "TECHO5" > $g/iManufacturer 2>/dev/null
	if [ $BOARD = radar ]; then echo "Echo 2 Linux"; else echo "Echo Dot 2 Linux"; fi > $g/iProduct 2>/dev/null
	# The unit's own serial, so the PC tells Dots apart: the installer finds this unit's COM port by it.
	sn=$($BB sed -n 's/.*androidboot.serialno=\([^ ]*\).*/\1/p' /proc/cmdline)
	[ -n "$sn" ] && echo "$sn" > $g/iSerial 2>/dev/null
	echo 1 > $g/f_acm/instances 2>/dev/null
	echo acm > $g/functions 2>/dev/null
	echo 02 > $g/bDeviceClass 2>/dev/null
	echo 1 > $g/enable 2>/dev/null
	i=0
	while [ $i -lt 15 ] && [ ! -e /dev/ttyGS0 ]; do $BB mdev -s; $BB sleep 1; i=$((i + 1)); done
	say "usb console $([ -e /dev/ttyGS0 ] && echo up || echo missing)"
fi

# system_with <path>...: mounts, read-only at /android, the system partition that has one of these files,
# named as under Fire OS's /system. SYSDEV is the partition, SYSROOT its /system, SYSREAL the file found.
# Fire OS runs from either partition, and the other can hold something else: one Echo 2nd gen had no
# system/ folder on system_b, its Wi-Fi firmware in etc/firmware there, and a whole Fire OS on system_a
# (techo5-dot#178). So a whole Fire OS is looked for on both before a partition without the system/ folder
# is taken. SYSALSO names a file that has to be beside the one found, for that call only. When it returns 1
# SYSSEEN is set if every partition that mounts was looked at, and nothing is mounted unless an unmount failed.
system_with() {
	local top dev p also=$SYSALSO
	SYSDEV= SYSROOT= SYSREAL= SYSSEEN= SYSALSO=
	# Never mounted over: a mount an earlier look could not take off comes off first, or nothing is looked at.
	while $BB grep -q ' /android ' /proc/mounts; do
		$BB umount /android 2>/dev/null || { say "/android will not unmount"; return 1; }
	done
	for top in /system ""; do
		for dev in $SYSTEMS; do
			$BB mount -t ext4 -o ro,noatime,noload $dev /android 2>/dev/null || continue
			SYSSEEN=1
			for p in "$@"; do
				on_system "/android$top/$p" && [ -s "$REAL" ] || continue
				p=$REAL
				[ -z "$also" ] || { on_system "${p%/*}/$also" && [ -s "$REAL" ]; } || continue
				SYSDEV=$dev SYSROOT=/android$top SYSREAL=$p
				return 0
			done
			# Not every partition was looked at then: no caller may take that for "not there".
			$BB umount /android 2>/dev/null || { SYSSEEN=; say "$dev will not unmount"; return 1; }
		done
	done
	return 1
}

# on_system <path under /android>: a file that is really on the mounted partition, its own path in REAL. A
# link there can be absolute (vendor -> /system/vendor) and would lead to this slot's files instead.
on_system() {
	REAL=$($BB readlink -f "$1" 2>/dev/null)
	case "$REAL" in "$($BB readlink -f /android)"/*) [ -f "$REAL" ] ;; *) return 1 ;; esac
}

# copy_system <folder> <to> [but]: copies the files of the folder that are really on the partition, except but.
copy_system() {
	local f
	for f in "$1"/*; do
		[ "${f##*/}" != "$3" ] && on_system "$f" && $BB cp "$REAL" "$2/${f##*/}" 2>/dev/null
	done
}

# --- The unit's audio coefficients: the speaker's tuning (lib/asp) and the microphones' beamformer
# (lib/subband), which Fire OS keeps beside the firmware and which nothing carried across until now.
# Without them the speaker plays untuned, the Speaker EQ switch cannot turn on because there is no
# chain for it to enable, and the seven microphones run without the vendor's beamforming. Amazon's,
# so never in a published rootfs: every unit takes its own, exactly as it does its firmware.
adopt_audio() {
	[ -e $AA/MBCL.cfg ] && return 0
	$BB mkdir -p $AA
	if [ -d /etc/audio-algorithms ] && [ ! -L /etc/audio-algorithms ]; then
		$BB cp /etc/audio-algorithms/* $AA/ 2>/dev/null
		say "audio coefficients taken from this slot into $AA"
	elif system_with vendor/etc/audio-algorithms/MBCL.cfg etc/audio-algorithms/MBCL.cfg; then
		copy_system ${SYSREAL%/*} $AA
		$BB umount /android
		say "audio coefficients adopted from $SYSDEV: $($BB ls $AA 2>/dev/null | $BB wc -l) files"
	else
		say "no audio coefficients to adopt: the speaker plays untuned"
	fi
	$BB sync
}

# --- Files from the system partition's /system/etc that echod reads from the store. Not ours to ship,
# so adopted the same way, once each, each checked by its own presence: a unit that adopted the
# coefficients above before a file was added here has those and not it. A biscuit takes its copies as
# well; nothing there needs them.
#   audio_device.xml   the codec paths for each output. The Echo 2nd gen's speaker EQ (the biquad
#                      coefficients of its ext_speaker_output path) is in it; without them its speaker
#                      is silent.
#   VolumeCurves.xml   the level each volume step plays at, per output and stream. The Echo 2nd gen's
#                      speaker follows it (echod speaker/vendor_volume.go).
adopt_system_etc() {
	[ -d $S ] || return 0
	# .missing was written by releases that looked on system_b alone: those units look once more.
	{ [ -e $S/$1 ] || [ -e $S/$1.missing2 ]; } && return 0
	if system_with etc/$1; then
		if $BB cp $SYSREAL $S/$1.new 2>/dev/null; then
			$BB mv $S/$1.new $S/$1
			$BB rm -f $S/$1.missing
			say "$1 adopted from $SYSDEV"
		else
			$BB rm -f $S/$1.new
			say "$1 is on $SYSDEV but could not be copied"
		fi
		$BB umount /android
		$BB sync
	elif [ -n "$SYSSEEN" ]; then
		# Not looked for again on every boot: the system partitions are not mounted for nothing.
		$BB rm -f $S/$1.missing
		: > $S/$1.missing2
		$BB sync
		say "no $1 on the system partitions"
	else
		say "no system partition to adopt $1 from"
	fi
}

adopt_vendor_wake() {
	local loc= out= rc=0
	[ -d $S ] && [ -e $S/vendor-wake.on ] || return 0
	[ -x /usr/local/bin/echod ] || { say "vendor-wake: /usr/local/bin/echod missing"; return 0; }
	if system_with lib/libpryon.so; then
		if [ -r $S/vendor-wake/want ] && [ ! -L $S/vendor-wake/want ]; then
			loc=$($BB sed 's/[[:space:]]//g; /^$/d' $S/vendor-wake/want 2>/dev/null | $BB tr '\n' ',' | $BB sed 's/,$//')
		fi
		out=$($BB timeout -s KILL 120 /usr/local/bin/echod tools vendor-wake-adopt --system $SYSROOT --store "$S" ${loc:+--locales "$loc"} 2>&1) || rc=$?
		out=$(printf '%s' "$out" | $BB tr '\n' ' ')
		if [ $rc -eq 0 ]; then
			$BB sync
			say "vendor-wake: ${out:-ok}"
		else
			say "vendor-wake: adopt failed (rc=$rc): $out"
		fi
		$BB umount /android
		lock_store
	elif [ -n "$SYSSEEN" ]; then
		say "vendor-wake: no lib/libpryon.so on the system partitions"
	else
		say "vendor-wake: no system partition to adopt from"
	fi
}

# --- Wi-Fi firmware. The unit's own, adopted once into the store and shared by both slots, so a slot
# that arrives by update needs nothing from Android. It is Amazon's, so it is never in a published
# rootfs — every unit takes it from itself: from a slot that adopted it before the store kept it, or
# from Fire OS's system partitions (system_with), which are then not mounted for it again.
FW=$S/firmware
AA=$S/audio-algorithms
[ -d $S ] || FW=/etc/firmware.slot
[ -d $S ] || AA=/etc/audio-algorithms.slot
if [ ! -e $FW/WIFI_RAM_CODE_8163 ]; then
	$BB mkdir -p $FW
	if [ -e /etc/firmware/WIFI_RAM_CODE_8163 ] && [ ! -L /etc/firmware ]; then
		$BB cp /etc/firmware/* $FW/ 2>/dev/null
		say "firmware taken from this slot into $FW"
	elif SYSALSO=WMT_SOC.cfg; system_with vendor/firmware/WIFI_RAM_CODE_8163 etc/firmware/WIFI_RAM_CODE_8163; then
		# WIFI_RAM_CODE_8163 is what says the set is there, so it goes in last and whole, and only beside a
		# whole WMT_SOC.cfg: the driver's start panics without that one.
		copy_system ${SYSREAL%/*} $FW WIFI_RAM_CODE_8163
		if $BB cmp -s ${SYSREAL%/*}/WMT_SOC.cfg $FW/WMT_SOC.cfg &&
			$BB cp $SYSREAL $FW/wifi.new 2>/dev/null && $BB cmp -s $SYSREAL $FW/wifi.new &&
			$BB sync && $BB mv $FW/wifi.new $FW/WIFI_RAM_CODE_8163; then
			say "firmware adopted from $SYSDEV into $FW: $($BB ls $FW | $BB tr '\n' ' ')"
		else
			# Nothing half copied is taken for the firmware: the next start tries again.
			$BB rm -f $FW/wifi.new
			say "the Wi-Fi firmware is on $SYSDEV but could not be copied into $FW"
		fi
		$BB umount /android
	elif [ -n "$SYSSEEN" ]; then
		say "no WIFI_RAM_CODE_8163 with WMT_SOC.cfg on the system partitions ($SYSTEMS): nothing to adopt"
	else
		say "no firmware anywhere to adopt: the system partitions ($SYSTEMS) could not be read"
	fi
	$BB sync
fi
adopt_system_etc audio_device.xml
adopt_system_etc VolumeCurves.xml
adopt_vendor_wake
if [ -e $FW/WIFI_RAM_CODE_8163 ]; then
	[ -L /etc/firmware ] || $BB rm -rf /etc/firmware
	$BB ln -sfn $FW /etc/firmware
	# The Linux 6.1 kernel's connectivity driver (the Echo 2nd gen's, from LibreEcho) reads WMT_SOC.cfg and
	# the Wi-Fi image from /lib/firmware: without them its /dev/stpwmt refuses wmtup's first open with
	# EPERM. Links to the unit's copy, beside whatever else the slot keeps there; harmless on 3.18.
	$BB mkdir -p /lib/firmware
	for f in $FW/*; do [ -e /lib/firmware/${f##*/} ] || $BB ln -s $f /lib/firmware/; done
	# The driver's module init reads WMT_SOC.cfg from a path compiled into the kernel,
	# /system/vendor/firmware/, whatever anyone tells it. Missing, wmt_lib_init fails and the kernel's
	# own cleanup of that failure dereferences NULL — a panic and a watchdog reset, which is how this
	# was found. So that path exists here, and it is the unit's firmware.
	[ -L /system ] && $BB rm -f /system
	$BB mkdir -p /system/vendor
	$BB ln -sfn $FW /system/vendor/firmware
	# And the Wi-Fi driver looks for WIFI_RAM_CODE_8163 under /vendor/firmware, a second path of its own.
	# Without it the chip powers on and wlanProbe fails with "Open FW image: WIFI_RAM_CODE failed" — the
	# write to /dev/wmtWifi returns EIO a second later and nothing else says why.
	[ -e /vendor/firmware/WIFI_RAM_CODE_8163 ] || $BB ln -sfn /system/vendor /vendor
	adopt_audio
	if [ -e $AA/MBCL.cfg ]; then
		# lib/asp and lib/subband read /vendor/etc/audio-algorithms. /vendor is usually the symlink to
		# /system/vendor made just above; where it is a directory of its own, the link goes in it.
		$BB mkdir -p /system/vendor/etc
		$BB ln -sfn $AA /system/vendor/etc/audio-algorithms
		if [ ! -L /vendor ]; then
			$BB mkdir -p /vendor/etc
			$BB ln -sfn $AA /vendor/etc/audio-algorithms
		fi
		say "audio coefficients at /vendor/etc/audio-algorithms"
	fi
	lock_store
	/usr/local/bin/wmtup -patches $FW/ -power >> /data/techo5-linux/wmtup.log 2>&1 &
	i=0
	while [ $i -lt 45 ] && [ ! -e /sys/class/net/wlan0 ]; do $BB sleep 1; i=$((i + 1)); done
	say "wlan0 $([ -e /sys/class/net/wlan0 ] && echo up || echo missing) after ${i}s"
else
	say "no Wi-Fi firmware: no Wi-Fi"
fi

# --- The network: the one set with wifi-set, or the one Fire OS saved (usr/local/sbin/techo5-net).
# T5_V6_EARLY: on a network with no IPv4 at all, stop waiting for a lease once it is plainly IPv6 only
# (techo5#1063); this boot only logs the address. The rescue and wifi-set wait for IPv4 as before.
IP=$(T5_V6_EARLY=1 /usr/local/sbin/techo5-net)
say "address ${IP:-none}"

# --- SSH belongs to the daemon (TECHO5 feature/security): it starts dropbear only while the SSH
# switch in Home Assistant is on, with keys Home Assistant sent over its encrypted link. Here it only
# gets its places on userdata, which outlast slots and updates: the keys in the daemon's state
# directory, the host keys (dropbear -R) in /data/techo5-linux/dropbear.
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
	# Once, from before the daemon ran SSH: the key and host key boot.sh used, and the switch left on so
	# the unit stays reachable the way it was (a new install starts with it off).
	OLD=/data/techo5-linux/ssh
	if [ -s $OLD/authorized_keys ] && [ ! -L $OLD/authorized_keys ] && [ ! -e $KEYS/authorized_keys ] && [ ! -L $KEYS/authorized_keys ]; then
		$BB cp $OLD/authorized_keys $KEYS/authorized_keys
		[ ! -L $KEYS/authorized_keys ] && $BB chmod 600 $KEYS/authorized_keys
		[ -s $OLD/dropbear_ed25519_host_key ] && [ ! -e $HOSTKEYS/dropbear_ed25519_host_key ] &&
			$BB cp $OLD/dropbear_ed25519_host_key $HOSTKEYS/dropbear_ed25519_host_key
		STATE=/data/misc/echolocal/state.json
		if [ -s $STATE ] && ! $BB grep -q '"security"' $STATE && [ "$($BB head -1 $STATE)" = "{" ]; then
			$BB sed -i '1s/^{$/{\n  "security": {"ssh": true},/' $STATE
		fi
		$BB mv $OLD $OLD.migrated
		$BB sync
		say "ssh keys moved to $KEYS; the SSH switch stays on"
	fi
fi

# The clock starts in 1970 and the daemon's TLS and logs both care. Several servers by name, now that DHCP
# has written a resolver, with the gateway as one more for networks that serve time locally: busybox ntpd
# takes one address for each name, so pool.ntp.org alone is one pool member, and one that never answers
# left the clock unset (techo5#77). Bounded, and in the background, so an unreachable server never holds
# the boot; tried again each minute for half an hour if none answers. Then the RTC, in UTC, which is how
# the kernel reads it at boot, so the next boot starts closer. After that ntpd keeps running, as on
# TECHO5's images, so a Dot that stays up for months stays on time, and one whose first half hour had
# no time server gets its clock when one answers.
gw=$($BB route -n 2>/dev/null | $BB awk '$1 == "0.0.0.0" { print $2; exit }')
# The peers (etc/techo5/ntp.sh): the home's own time server set on the setup page first, else the ones the
# network offered over DHCP, then the internet's.
. /etc/techo5/ntp.sh
( n=0
	until $BB timeout -s KILL 40 $BB ntpd -n -q $(t5_ntp_peers) > /run/techo5/ntpd.log 2>&1; do
		n=$((n + 1))
		[ $n -ge 30 ] && { echo "techo5-dot boot: clock not set yet, no time server answered; ntpd keeps trying" > /dev/kmsg; break; }
		$BB sleep 60
	done
	if [ $n -lt 30 ]; then
		$BB hwclock -w -u 2>/dev/null
		: > /run/techo5/ntp-set # echod: NTP has the clock, Home Assistant's time leaves it alone
		echo "techo5-dot boot: clock $($BB date)" > /dev/kmsg
	fi
	t5_ntp_keep ) &

# --- The services' own users, which their packages' install scripts would have made. Before the system
# bus starts, whoever starts it (techo5-bt, or the daemon for AirPlay and Spotify Connect): a bus policy
# naming a user that does not exist yet is dropped as the bus loads it.
$BB grep -q '^messagebus:' /etc/group || echo 'messagebus:x:101:messagebus' >> /etc/group
$BB grep -q '^messagebus:' /etc/passwd || echo 'messagebus:x:100:101:messagebus:/run/dbus:/sbin/nologin' >> /etc/passwd
$BB grep -q '^bluealsa:' /etc/passwd || echo 'bluealsa:x:120:18:bluealsa:/var/lib/bluealsa:/sbin/nologin' >> /etc/passwd
$BB grep -q '^avahi:' /etc/group || echo 'avahi:x:86:' >> /etc/group
$BB grep -q '^avahi:' /etc/passwd || echo 'avahi:x:86:86:avahi:/var/lib/avahi:/sbin/nologin' >> /etc/passwd
# avahi and the receivers (AirPlay, Spotify Connect; feature/streaming): these Android kernels give a
# network socket only to a member of the inet group (3003). avahi drops root for its own user; the
# receivers run as their own, streaming, which owns nothing else. (build-dot-rootfs.py leaves out avahi's SSH
# service files.)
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
		echo "techo5-dot boot: uid or gid 90 is taken; no techo5-dns, so no sign-in hotspot" > /dev/kmsg
	else
		$BB grep -q '^techo5-dns:' /etc/group || echo 'techo5-dns:x:90:' >> /etc/group
		echo 'techo5-dns:x:90:90:techo5-dns:/var/empty:/sbin/nologin' >> /etc/passwd
	fi
fi
if $BB grep -q '^techo5-dns:' /etc/passwd; then
	$BB grep -Eq "^inet:.*[:,]techo5-dns(,|\$)" /etc/group || $BB sed -i -E "/^inet:/{s/:\$/:techo5-dns/;t;s/\$/,techo5-dns/}" /etc/group
fi

# --- Bluetooth, in the background: the daemon does not wait for it (usr/local/sbin/techo5-bt).
# TECHO5_BT_CONNECT, on the Echo 2nd gen only: bluetoothd with -E, for the connections the daemon's Bluetooth
# proxy lends Home Assistant there. The Dot 2nd gen's daemon lends none.
BT_CONNECT=
[ $BOARD = radar ] && BT_CONNECT=1
TECHO5_BT_CONNECT=$BT_CONNECT /usr/local/sbin/techo5-bt > /dev/null 2>&1 &

# --- Everything the daemon needs is there: let it start (techo5-run waits on this).
$BB touch /run/techo5/ready
say "ready at $($BB date)"
[ -w /proc/sys/kernel/printk_devkmsg ] && echo ratelimit > /proc/sys/kernel/printk_devkmsg

# A boot is healthy once the daemon has stayed up for a while. Then the slot is committed (a slot fresh
# from an update stops being on trial) and the try count the initramfs keeps in MISC goes back to zero
# (tools/linux/init). A boot that never gets here spends one of the tries of both.
#
# The daemon has to have stayed up, not merely be up: init restarts one that crashes, so it is checked
# twice, 30 s apart, as the same process. A slot on trial that is not healthy by three minutes reboots,
# so its next try is spent and a broken update falls back to the good slot without anybody pulling
# the plug. A committed slot never reboots itself; its tries are spent only by real reboots.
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
		printf 'TECHO5-TRIES 0 healthy\n' | $BB dd of=$MISC bs=512 seek=14 count=1 conv=notrunc,sync 2>/dev/null
		echo "techo5-dot boot: healthy; slot committed, try count reset" > /dev/kmsg
	else
		case "$($BB cat $S/slots/$SLOT.state 2>/dev/null)" in
		trial*)
			echo "techo5-dot boot: slot $SLOT on trial never became healthy; rebooting to spend a try" > /dev/kmsg
			echo recovery > /data/techo5-linux/restart-reason 2>/dev/null
			$BB sync
			$BB reboot
			;;
		*)
			echo "techo5-dot boot: daemon not staying up; this boot counts as a failed try" > /dev/kmsg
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
