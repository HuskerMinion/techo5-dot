#!/bin/busybox.static sh
# Bring the Echo 4th gen (laser) up, once, from a rootfs slot. Run by busybox init as its sysinit.
# The Echo Dot 4th gen's boot.sh (rootfs-brownie) on the Echo 4th gen's eMMC: the ramdisk (init-laser) has
# already started the HiFi DSP and bound its i2c bus, so the sound card is up; the speaker's tuning is Fire
# OS's own coefficients, linked at /vendor/etc/audio-algorithms for echod (lib/asp); the Bluetooth stack is the
# Echo Dot 4th gen's modules, in /usr/lib/techo5/modules.
#
# Storage is eMMC with a GPT, partitions found by name: userdata is Fire OS's ext4, which the ramdisk
# (init-laser) mounted and moved in here with the store bound at /store; nothing here writes misc (the
# bootloader's) for breadcrumbs or a try count, so the count is a file in the store. The ring, amplifier and microphones are already up: the ramdisk
# started the HiFi DSP before switching. Wi-Fi and Bluetooth are the unit's own MediaTek modules and
# firmware, which the ramdisk adopted into the store from itself (it is built from the unit's backup);
# they are never in a published rootfs. The USB console is the configfs gadget, the UART a getty of its
# own (etc/inittab).
BB=/bin/busybox.static
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export HOME=/root

STOREDIR=/data/techo5-store
S=/store/techo5
# tries_set <text>: write the try counter under the short boot lock (the one slotctl next and commit take),
# best effort: a lock held for 3 seconds, or no flock, only costs a warning. A boot is never held up.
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

exec > /dev/kmsg 2>&1


$BB mount -o remount,rw / 2>/dev/null
$BB chmod 755 / 2>/dev/null
mounted() { $BB grep -q " $1 " /proc/mounts; }
mounted /proc || $BB mount -t proc proc /proc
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
mounted /sys || $BB mount -t sysfs sysfs /sys
mounted /dev || $BB mount -t devtmpfs devtmpfs /dev 2>/dev/null || $BB mount -t tmpfs -o mode=0755 tmpfs /dev
# /dev/null has to be the device, first thing on the fresh /dev: everything from here on writes to
# /dev/null, and a redirect into one that isn't there yet makes a plain
# file, root's only, which mdev then leaves alone. A program running as another user (the receivers,
# the DNS helper, an add-on) could then not send its output to /dev/null at all, and whatever read it
# got what others had written.
if [ ! -c /dev/null ]; then
	$BB rm -f /dev/null
	$BB mknod -m 666 /dev/null c 1 3
fi
$BB mkdir -p /dev/pts /dev/shm /tmp /data /store /config
mounted /dev/pts || $BB mount -t devpts devpts /dev/pts
# POSIX shared memory, where nqptp keeps the clock AirPlay 2's receiver reads (feature/streaming).
$BB mount -t tmpfs -o mode=1777,size=1m tmpfs /dev/shm 2>/dev/null
mounted /config || $BB mount -t configfs configfs /config 2>/dev/null
# The ramdisk wrote which slot this is into /run before switching; read it before the tmpfs hides it.
SLOT=$($BB cat /run/techo5/slot 2>/dev/null)
# Likewise the flag with which the ramdisk says it finishes an in-place update (init-laser); the daemon's
# updater reads it from /run/techo5/inplace and without it never stages one.
INPLACE=$($BB cat /run/techo5/inplace 2>/dev/null)
# Taken out of the slot as it is read: it lives on the slot's own disk under the tmpfs, and a later boot by an
# older ramdisk, which writes none, must not find this one and believe it.
$BB rm -f /run/techo5/inplace
# 0755, not the 1777 a tmpfs gets without a mode: root's scripts and the daemon use fixed names in
# /run (the DHCP script, pid files), and the root filesystem runs users other than root (TECHO5's
# feature/addons).
$BB mount -t tmpfs -o mode=0755 tmpfs /run 2>/dev/null
$BB chown 0:0 /run && $BB chmod 755 /run
# /tmp and /var/tmp are memory anyone can write to: bounded, so a user other than root (an add-on) that
# fills them cannot take the memory the daemon needs. Nothing of TECHO5's own keeps anything there.
$BB mount -t tmpfs -o size=32m,mode=1777 tmpfs /tmp 2>/dev/null
$BB mount -t tmpfs -o mode=0755 tmpfs /var/log 2>/dev/null
$BB mount -t tmpfs -o size=16m,mode=1777 tmpfs /var/tmp 2>/dev/null
[ -s /etc/hostname ] && $BB hostname -F /etc/hostname
$BB mkdir -p /run/techo5
# Root's scratch folder: ntpd's output, insmod's errors and system_a's mount go here rather than to fixed
# names in /tmp, where a link another user left would be written through as root.
$BB chmod 700 /run/techo5
[ -n "$SLOT" ] && echo "$SLOT" > /run/techo5/slot
[ -n "$INPLACE" ] && echo "$INPLACE" > /run/techo5/inplace

$BB --install -s 2>/dev/null
for t in slotctl wifi-set to-fireos techo5-net techo5-wlan-mac; do $BB ln -sfn /usr/local/sbin/$t /usr/sbin/$t; done
$BB mdev -s
echo 0 > /sys/module/printk/parameters/disable_uart 2>/dev/null
# Warnings and worse reach the serial console; the kernel's own chatter (a tick broadcast line every 5 s,
# the DSP's heap, all at level 6) stays in dmesg.
echo 5 4 1 7 > /proc/sys/kernel/printk

# On a slot on trial, say's lines also go to userdata (BOOTLOG, set below once the store is read).
BOOTLOG=
say() {
	echo "techo5-laser boot: $*"
	# No network identifiers on userdata (the log may be shared): addresses and MACs replaced, IPv6 first
	# (with an IPv4 tail, the full form, then '::' forms, each with its zone) so the MAC and IPv4 rules
	# never take a piece out of an IPv6 address and leave the rest.
	[ -z "$BOOTLOG" ] || echo "$($BB cut -d' ' -f1 /proc/uptime) slot $SLOT: $*" |
		LC_ALL=C $BB sed -E -e 's/([0-9A-Fa-f]{0,4}:){2,7}[0-9]{1,3}(\.[0-9]{1,3}){3}(%[A-Za-z0-9_.-]+)?/<ipv6>/g' -e 's/([0-9A-Fa-f]{1,4}:){7}[0-9A-Fa-f]{1,4}(%[A-Za-z0-9_.-]+)?/<ipv6>/g' -e 's/[0-9A-Fa-f:]*::[0-9A-Fa-f:]*(%[A-Za-z0-9_.-]+)?/<ipv6>/g' -e 's/([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}/<mac>/g' -e 's/[0-9]{1,3}(\.[0-9]{1,3}){3}/<ipv4>/g' >> "$BOOTLOG" 2>/dev/null
	return 0
}

say "slot $SLOT release $($BB cat /etc/techo5-release 2>/dev/null)"

# --- The restart hold (tools/linux/dsphold): Amazon's driver can leave the audio DSP running over a restart, and the
# next start then sometimes finds damaged memory. The module acts at the restart itself, so it goes in first of all.
# Without it the Echo starts as before, so a failure is a line in the log and no more.
err=$($BB insmod /usr/lib/techo5/modules/t5_dsphold.ko 2>&1) ||
	say "restart hold did not load, starting without it: $(echo "$err" | $BB tr '\n' ' ')"

# mark_recovery: tells the next start this one left a slot on trial (restart-reason, read and removed
# above), as root on shared userdata: a symlink already there is removed first, and if it can't be,
# nothing is written, so a link left in its place is not followed out of /data/techo5-linux.
mark_recovery() {
	f=/data/techo5-linux/restart-reason
	[ -d /data/techo5-linux ] || return 0
	if [ -L "$f" ]; then
		$BB rm -f "$f" 2>/dev/null
		[ -L "$f" ] && return 0
	fi
	echo recovery > "$f"
}

# --- Userdata and the store: moved in by the ramdisk; mounted here only if they were not.
# part <name>: the eMMC partition with that GPT name, as /dev/mmcblk0pN.
part() {
	local u
	for u in /sys/class/block/*/uevent; do
		$BB grep -qx "PARTNAME=$1" $u 2>/dev/null || continue
		u=${u%/uevent}
		echo /dev/${u##*/}
		return 0
	done
	return 1
}
# commit=60: ext4 commits its journal every 60 s rather than every 5 s, as on the Echo Dot 3rd gen
# (rootfs-donut's boot.sh says why); a mount that refuses it is made with the old options. No fsck: this
# userdata is Fire OS's own (init-laser says why).
mounted /data || { d=$(part userdata) && { $BB mount -t ext4 -o noatime,commit=60 $d /data 2>/dev/null ||
	$BB mount -t ext4 -o noatime $d /data 2>/dev/null; }; }
$BB grep -q ' /data ext4 .*commit=60' /proc/mounts || $BB mount -o remount,noatime,commit=60 /data 2>/dev/null
mounted /data && $BB mkdir -p /data/techo5-linux
say "userdata $([ -d /data/techo5-linux ] && echo mounted || echo unavailable)"
[ ! -L /data/techo5-linux ] && $BB chmod 700 /data/techo5-linux 2>/dev/null
# And the logs in it are root's alone too, whatever made them before; links left there go.
for p in /data/techo5-linux/*.log*; do
	[ -L "$p" ] && $BB rm -f "$p"
	[ -e "$p" ] && [ ! -L "$p" ] && $BB chmod 600 "$p" 2>/dev/null
done
[ ! -L $STOREDIR ] && $BB chmod 700 $STOREDIR 2>/dev/null
mounted /store || $BB mount --bind $STOREDIR /store 2>/dev/null
lock_store() {
	local p
	for p in $S/slots/*.state; do
		[ -L "$p" ] && $BB rm -f "$p"
	done
	[ ! -L /store ] && $BB chmod go-w /store 2>/dev/null
	[ ! -L $S ] && $BB chmod 700 $S 2>/dev/null
	for p in /store $S $S/slots $S/slots/a $S/slots/b $S/firmware $S/firmware/* \
		$S/modules $S/modules/* $S/audio-algorithms $S/audio-algorithms/* \
		$S/vendor-wake $S/vendor-wake/* $S/radio \
		$S/.techo5-store $S/active $S/tries $S/slots/*.state; do
		[ -e "$p" ] && [ ! -L "$p" ] && $BB chmod go-w "$p" 2>/dev/null
	done
}
lock_store
say "store $([ -e $S/.techo5-store ] && echo mounted || echo unavailable)"
# A slot on trial keeps its own boot log on userdata as well (techo5-dot#140): these lines otherwise reach
# the kernel log only, which is gone by the time a trial that never got to ready is looked at from the
# rescue. They go to the ramdisk's own first-boot.log (init-laser writes it), uptime first as it writes them,
# only on a trial, so a slot that is committed writes nothing more there. A link there was removed above
# with the other logs.
TRIAL=
case "$($BB cat $S/slots/$SLOT.state 2>/dev/null)" in
trial*) [ -n "$SLOT" ] && [ -d /data/techo5-linux ] && TRIAL=1 ;;
esac
if [ -n "$TRIAL" ]; then
	BOOTLOG=/data/techo5-linux/first-boot.log
	say "on trial ($($BB cat $S/slots/$SLOT.state 2>/dev/null)): this boot's lines are kept in $BOOTLOG"
fi
[ -d /data/techo5-linux ] && $BB mkdir -p /data/misc/echolocal
[ -d /data/misc/echolocal ] && [ ! -L /data/misc/echolocal ] && $BB chmod 700 /data/misc/echolocal
if [ -d /data/misc/echolocal ] && { [ ! -e /data/misc/echolocal/timezone ] || [ ! -e /data/misc/echolocal/localtime ]; }; then
	$BB ln -sfn /usr/share/zoneinfo/UTC /data/misc/echolocal/localtime
	$BB rm -f /data/misc/echolocal/timezone /data/misc/echolocal/timezone-set-here
	echo UTC > /data/misc/echolocal/timezone
fi
# Why this boot happened, for Last boot reason (echod's diagnostics), as on the Dot 3.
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
if [ -d /data/techo5-linux ] && [ -d /sys/fs/pstore ]; then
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

# --- The loopback (AirPlay 2's receiver and nqptp talk over it), then inbound closed except what the
# Dot serves, before any network exists.
$BB ip link set lo up 2>/dev/null
/usr/local/sbin/techo5-firewall 2>&1 | while read -r l; do say "$l"; done

# --- USB serial console: an ACM function on the configfs gadget under a Linux Foundation id, as the
# rescue ramdisk makes it (etc/inittab runs the shell on it).
usb_console() {
	local g=/config/usb_gadget/techo5 udc sn
	[ -d /config/usb_gadget ] || return 1
	[ -n "$($BB cat $g/UDC 2>/dev/null)" ] && return 0
	$BB mkdir -p $g/strings/0x409 $g/configs/c.1/strings/0x409 $g/functions/acm.usb0 || return 1
	echo 0x1d6b > $g/idVendor
	echo 0x0104 > $g/idProduct
	echo 0x0200 > $g/bcdUSB
	echo 0xEF > $g/bDeviceClass
	echo 0x02 > $g/bDeviceSubClass
	echo 0x01 > $g/bDeviceProtocol
	sn=$($BB sed -n 's/.*androidboot.serialno=\([^ ]*\).*/\1/p' /proc/cmdline)
	[ -n "$sn" ] || sn=$($BB tr -d '\000 \n' < /proc/idme/serial 2>/dev/null)
	echo "${sn:-laser}" > $g/strings/0x409/serialnumber
	echo "TECHO5" > $g/strings/0x409/manufacturer
	echo "Echo 4 Linux" > $g/strings/0x409/product
	echo "ACM" > $g/configs/c.1/strings/0x409/configuration
	echo 250 > $g/configs/c.1/MaxPower
	[ -e $g/configs/c.1/acm.usb0 ] || $BB ln -s $g/functions/acm.usb0 $g/configs/c.1/
	udc=$($BB ls /sys/class/udc 2>/dev/null | $BB head -1)
	[ -n "$udc" ] && echo "$udc" > $g/UDC
}
usb_console
i=0
while [ $i -lt 10 ] && [ ! -e /dev/ttyGS0 ]; do $BB mdev -s; $BB sleep 1; i=$((i + 1)); done
say "usb console $([ -e /dev/ttyGS0 ] && echo up || echo missing)"

# --- Wi-Fi: the unit's MT7663 driver and firmware from the store, loaded as Fire OS loads them
# (init.connectivity.rc, then the driver; /dev/wmtWifi powers the radio, as init.mt8519.rc writes it).
# The firmware links go in before the first insmod, and mdev answers requests that fall back to the user
# helper. Never rmmod the driver.
FW=$S/firmware
MODS=$S/modules
if [ -e $MODS/wlan_mt76x3_sdio.ko ]; then
	echo /sbin/mdev > /proc/sys/kernel/hotplug
	for l in /lib/firmware /etc/firmware /vendor/firmware; do
		[ -L $l ] || $BB rm -rf $l
		$BB mkdir -p ${l%/*}
		$BB ln -sfn $FW $l
	done
	$BB mkdir -p /system/vendor
	$BB ln -sfn $FW /system/vendor/firmware
	# Fire OS's order (init.connectivity.rc): prealloc first, so its buffers are taken before memory fragments.
	for m in compat cfg80211 wlan_mt76x3_sdio_prealloc mac80211 wlan_mt76x3_sdio; do
		[ -e $MODS/$m.ko ] || continue
		$BB grep -q "^$m " /proc/modules && continue
		$BB insmod $MODS/$m.ko 2>/run/techo5/insmod.err || say "insmod $m: $($BB cat /run/techo5/insmod.err)"
	done
	i=0
	while [ $i -lt 10 ] && [ ! -e /dev/wmtWifi ]; do $BB mdev -s; $BB sleep 1; i=$((i + 1)); done
	[ -e /dev/wmtWifi ] && echo 1 > /dev/wmtWifi
	i=0
	while [ $i -lt 30 ] && [ ! -e /sys/class/net/wlan0 ]; do $BB sleep 1; i=$((i + 1)); done
	say "wlan0 $([ -e /sys/class/net/wlan0 ] && echo up || echo missing) after ${i}s"
else
	say "no Wi-Fi driver in $MODS: no Wi-Fi (the rescue ramdisk adopts it there)"
fi

# --- The speaker's tuning (echod's lib/asp, asp.Cannoli): Fire OS's /vendor/etc/audio-algorithms, about
# 2 MB, adopted once into the store from system_a, Fire OS's ext4, mounted read-only without replaying
# its journal (noload) so it is left as it was. Amazon's, so never in a published rootfs: every unit takes its own.
# Without it the speaker plays untuned (flat: no bass lift and no limiter).
AA=$S/audio-algorithms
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
adopt_audio() {
	local need_aa= need_vw=
	[ -e $AA/AFE.cfg ] || need_aa=1
	[ -e $S/vendor-wake.on ] && need_vw=1
	[ -n "$need_aa" ] || [ -n "$need_vw" ] || return 0
	[ -e $S/.techo5-store ] || return 0
	blk=$(part system_a) || { [ -n "$need_aa" ] && say "no system_a partition: the speaker plays untuned"; return 0; }
	[ -b $blk ] || $BB mdev -s
	$BB mkdir -p /run/techo5/system_a
	[ -n "$need_aa" ] && $BB mkdir -p $AA.new
	if $BB mount -t ext4 -o ro,noload $blk /run/techo5/system_a 2>/run/techo5/system_a.err; then
		[ -n "$need_aa" ] && $BB cp /run/techo5/system_a/system/vendor/etc/audio-algorithms/* $AA.new/ 2>/dev/null
		[ -n "$need_vw" ] && adopt_vendor_wake /run/techo5/system_a/system
		$BB umount /run/techo5/system_a
	else
		say "system_a will not mount: $($BB cat /run/techo5/system_a.err)"
	fi
	if [ -n "$need_aa" ]; then
		if [ -e $AA.new/AFE.cfg ]; then
			$BB rm -rf $AA
			$BB mv $AA.new $AA
			$BB sync
			say "audio coefficients adopted from system_a: $($BB ls $AA | $BB wc -l) files"
		else
			$BB rm -rf $AA.new
			say "no audio coefficients on system_a: the speaker plays untuned"
		fi
	fi
}
adopt_audio
lock_store
if [ -e $AA/AFE.cfg ]; then
	for v in /vendor /system/vendor; do
		[ -L $v ] && continue
		$BB mkdir -p $v/etc
		$BB ln -sfn $AA $v/etc/audio-algorithms
	done
	say "audio coefficients at /vendor/etc/audio-algorithms"
fi

# --- A deadline for a slot on trial (techo5-dot#140). From here to ready normally takes under three minutes
# (association 45 s at most, the lease 54 s, Bluetooth 35 s), and the watcher that restarts a trial that
# never becomes healthy starts only at ready, so a trial that hangs before it would wait for someone to
# pull the power, its tries never spent. After READY_DEADLINE seconds without ready it restarts instead:
# the ramdisk's next boot spends one of the slot's tries (slotctl next), and with none left marks it bad
# and boots the other slot, or the rescue, which has SSH. busybox init holds a reboot request back until
# its sysinit (this script) has ended, so this one goes straight to the kernel after a sync (reboot -f), as
# the ramdisk's own reboot does. Only on a trial: a good slot is never restarted from here (no restart
# loop). Not while someone holds the daemon off for maintenance (techo5-run's /run/techo5/hold).
READY_DEADLINE=600
if [ -n "$TRIAL" ]; then
	(
		$BB sleep $READY_DEADLINE
		[ -e /run/techo5/ready ] && exit 0
		if [ -e /run/techo5/hold ]; then
			say "slot $SLOT on trial not ready after ${READY_DEADLINE}s; held for maintenance, not restarting"
			exit 0
		fi
		say "slot $SLOT on trial not ready after ${READY_DEADLINE}s; restarting to leave it"
		mark_recovery
		$BB sync
		$BB sleep 2
		$BB reboot -f
	) < /dev/null &
fi

# --- The same address every boot, before wpa_supplicant (usr/local/sbin/techo5-wlan-mac), then the
# network: the one set with wifi-set, or the one Fire OS saved (usr/local/sbin/techo5-net).
[ -e /sys/class/net/wlan0 ] && /usr/local/sbin/techo5-wlan-mac > /dev/null
# T5_V6_EARLY: on a network with no IPv4 at all, stop waiting for a lease once it is plainly IPv6 only
# (techo5#1063); this boot only logs the address. The rescue and wifi-set wait for IPv4 as before.
# T5_BOOT_LOG: on a trial, techo5-net keeps its lines and the steps it reaches in the same log.
IP=$(T5_BOOT_LOG="$BOOTLOG" T5_V6_EARLY=1 /usr/local/sbin/techo5-net)
say "address ${IP:-none}"

# --- SSH belongs to the daemon (feature/security); here it only gets its places on userdata.
KEYS=/data/misc/echolocal/ssh
HOSTKEYS=/data/techo5-linux/dropbear
if [ -d /data/techo5-linux ]; then
	$BB mkdir -p $KEYS $HOSTKEYS
	for p in $KEYS $HOSTKEYS; do
		[ ! -L "$p" ] && $BB chmod 700 "$p"
	done
	# Keys put there by hand for the rescue ramdisk count too, until the daemon has its own.
	[ -s $KEYS/authorized_keys ] || [ ! -s /data/techo5-linux/authorized_keys ] || [ -L /data/techo5-linux/authorized_keys ] || [ -L $KEYS/authorized_keys ] ||
		{ $BB cp /data/techo5-linux/authorized_keys $KEYS/authorized_keys && [ ! -L $KEYS/authorized_keys ] && $BB chmod 600 $KEYS/authorized_keys; }
	[ -L /root/.ssh ] || $BB rm -rf /root/.ssh
	$BB ln -sfn $KEYS /root/.ssh
	[ -L /etc/dropbear ] || $BB rm -rf /etc/dropbear
	$BB ln -sfn $HOSTKEYS /etc/dropbear
fi

# The clock starts in 1970: several time servers, the home's own first, in the background, then ntpd
# keeps running (as on the Dot 3).
gw=$($BB route -n 2>/dev/null | $BB awk '$1 == "0.0.0.0" { print $2; exit }')
. /etc/techo5/ntp.sh
( n=0
	until $BB timeout -s KILL 40 $BB ntpd -n -q $(t5_ntp_peers) > /run/techo5/ntpd.log 2>&1; do
		n=$((n + 1))
		[ $n -ge 30 ] && { echo "techo5-laser boot: clock not set yet, no time server answered; ntpd keeps trying" > /dev/kmsg; break; }
		$BB sleep 60
	done
	if [ $n -lt 30 ]; then
		$BB hwclock -w -u 2>/dev/null
		: > /run/techo5/ntp-set
		echo "techo5-laser boot: clock $($BB date)" > /dev/kmsg
	fi
	t5_ntp_keep ) &

# --- The services' own users (as on the Dot 2 and 3).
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

# --- Bluetooth: the unit's btmtksdio from the store (MediaTek's vendor driver, WMT inside: it makes
# /dev/stpbt, raw H4), after Wi-Fi as Fire OS loads it, since the two share the chip. The stock kernel
# has no Bluetooth stack, so ours comes as modules built for it (build-brownie-bt-modules.sh, in this
# slot's /usr/lib/techo5/modules with their load-order); btbridge turns /dev/stpbt into hci0 through
# /dev/vhci and techo5-bt starts BlueZ and bluez-alsa on it, as on the Dot 3.
BTMODS=/usr/lib/techo5/modules
if [ -e $MODS/btmtksdio.ko ] && [ -e /sys/class/net/wlan0 ]; then
	$BB grep -q '^btmtksdio ' /proc/modules || $BB insmod $MODS/btmtksdio.ko 2>/dev/null
	i=0
	while [ $i -lt 15 ] && [ ! -e /dev/stpbt ]; do $BB mdev -s; $BB sleep 1; i=$((i + 1)); done
	say "bluetooth radio $([ -e /dev/stpbt ] && echo up || echo missing)"
	if [ -e /dev/stpbt ]; then
		for m in $($BB cat $BTMODS/load-order 2>/dev/null); do
			$BB grep -q "^$m " /proc/modules && continue
			$BB insmod $BTMODS/$m.ko 2>/dev/null || say "bluetooth: $m.ko did not load"
		done
		$BB mdev -s
		if [ -e /dev/vhci ]; then
			# hci0 first: a BLE proxy that opened /dev/stpbt before btbridge did would split the
			# controller's replies with it. TECHO5_BT_LEGACY_ADV: this kernel's extended advertising
			# stops after 2 s (usr/local/sbin/techo5-bt). TECHO5_BT_CONNECT: bluetoothd with -E, for the
			# BLE proxy's connections (echod feature/bluetooth/central_cannoli.go).
			TECHO5_BT_LEGACY_ADV=1 TECHO5_BT_CONNECT=1 /usr/local/sbin/techo5-bt > /dev/null 2>&1 &
			i=0
			while [ $i -lt 20 ] && [ ! -d /sys/class/bluetooth/hci0 ]; do $BB sleep 1; i=$((i + 1)); done
			say "bluetooth hci0 $([ -d /sys/class/bluetooth/hci0 ] && echo up || echo missing)"
		fi
	fi
fi

# --- The light sensor's interrupt. On the first unit the line the kernel takes it from (GPIO 111, level
# low, tsl2x7x at 2-0039) reads low all the time, also with the chip off and no interrupt of its to
# clear, so the interrupt fires again as its handler returns: about 950 times a second from boot, each a
# transfer on the DSP's I2C bus, which keeps scp_send_thread on one of the two cores for good (the same
# timeouts are in that unit's kernel log under Fire OS). An Echo Dot 4th gen, with the same chip and
# driver, has one a second. Whether it is the board or that unit is not known, so the rate is read on
# every boot: a unit whose line is stuck has the driver unbound, and with it the room's brightness; any
# other keeps both. Before the daemon starts, which looks for the sensor once.
LIGHT_IRQS=/proc/interrupts
LIGHT_DRIVER=/sys/bus/i2c/drivers/tsl2x7x
# Every core's column is added up: the interrupt may be taken on either.
light_irqs() { $BB awk '/TSL2X7X_event/ { n = 0; for (i = 2; $i ~ /^[0-9]+$/; i++) n += $i; print n; exit }' "$LIGHT_IRQS" 2>/dev/null; }
light_sensor_check() {
	[ -e "$LIGHT_DRIVER/2-0039" ] || return 0
	was=$(light_irqs)
	$BB sleep 2
	now=$(light_irqs)
	[ -n "$was" ] && [ -n "$now" ] || return 0
	# One a second is the sensor's own; a stuck line gives hundreds.
	[ $((now - was)) -gt 200 ] || return 0
	if echo 2-0039 > "$LIGHT_DRIVER/unbind"; then
		say "light sensor: its interrupt fired $((now - was)) times in 2 s (the line is stuck); driver unbound, no room brightness on this unit"
	else
		say "light sensor: its interrupt fired $((now - was)) times in 2 s (the line is stuck), and the driver would not unbind"
	fi
}
light_sensor_check

# --- Everything the daemon needs is there: let it start (techo5-run waits on this).
$BB touch /run/techo5/ready
say "ready at $($BB date)"
[ -w /proc/sys/kernel/printk_devkmsg ] && echo ratelimit > /proc/sys/kernel/printk_devkmsg

# A boot is healthy once the daemon has stayed up for a while: then the slot is committed and the try
# count in the store (init-laser counts it) goes back to zero. If it is not, SSH is started here with
# the keys on userdata, so the unit can still be looked at without the rescue ramdisk.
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
		tries_set "0 healthy"
		$BB sync
		# No boot slot to mark good: stock U-Boot boots slot B's recovery for as long as misc asks for
		# it, with no try count of its own (build-dot-rootfs.py leaves the Echo Dot 4th gen's techo5-bootslot out).
		echo "techo5-laser boot: healthy; slot committed, try count reset" > /dev/kmsg
	else
		if ! $BB pidof dropbear > /dev/null && [ -s $KEYS/authorized_keys ]; then
			[ -s $HOSTKEYS/dropbear_ed25519_host_key ] ||
				/usr/bin/dropbearkey -t ed25519 -f $HOSTKEYS/dropbear_ed25519_host_key > /dev/null 2>&1
			/usr/sbin/dropbear -s -p 22 -r $HOSTKEYS/dropbear_ed25519_host_key 2>/dev/null &&
				echo "techo5-laser boot: the daemon is not staying up; ssh started for a look" > /dev/kmsg
		fi
		case "$($BB cat $S/slots/$SLOT.state 2>/dev/null)" in
		trial*)
			# A slot on trial goes back to the good one by itself: init-laser's next boot asks slotctl,
			# which leaves a trial whose tries are used up. Nothing else would restart the unit when the
			# kernel feeds the watchdog until a program opens it and a daemon that never starts never opens
			# it. A good slot is not restarted here (no restart loop); its failed boots count toward the
			# rescue instead.
			# Not while someone holds the daemon off for maintenance (techo5-run's /run/techo5/hold): an
			# unhealthy trial is then expected, and SSH stays up for the look.
			if [ -e /run/techo5/hold ]; then
				echo "techo5-laser boot: slot $SLOT on trial never became healthy; held for maintenance, not restarting" > /dev/kmsg
			else
				echo "techo5-laser boot: slot $SLOT on trial never became healthy; restarting to leave it" > /dev/kmsg
				mark_recovery
				$BB sync
				$BB sleep 2
				$BB reboot
			fi
			;;
		*)
			echo "techo5-laser boot: daemon not staying up; this boot counts as a failed try" > /dev/kmsg
			;;
		esac
	fi
) &

# Anything of the owner's, kept on userdata (as on the Dot 3).
if [ -x /data/techo5-linux/rc.local ]; then
	$BB mv -f /data/techo5-linux/rc.local.log /data/techo5-linux/rc.local.log.1 2>/dev/null
	(/data/techo5-linux/rc.local >> /data/techo5-linux/rc.local.log 2>&1) &
	say "rc.local started"
fi
