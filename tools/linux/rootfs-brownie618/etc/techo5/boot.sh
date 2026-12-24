#!/bin/busybox.static sh
# Bring the Echo Dot 4th gen (brownie) up, once, from a rootfs slot on TECHO5's arm64 Linux 6.18 kernel.
# Run by busybox init as its sysinit.
# Every driver is in the kernel (Wi-Fi mt76 on wlan0, Bluetooth btmtksdio on hci0, the MT8512 AFE sound
# card, LP5036 LEDs, buttons, ALS), with the MT7663 firmware in this slot's /lib/firmware.
# The ramdisk (init-brownie) attached UBI, mounted ubi0:userdata on /data with the store bound at /store
# and, when slot-volumes names system_b, ubi0:system_b on slots/b, then switched here. Two things are adopted
# from Fire OS's system_a, read-only: the speaker's tuning (/vendor/etc/audio-algorithms), once, when the store
# does not yet have it, and Amazon's wake engine where its owner chose it (techo5-vendor-wake-adopt). No misc writes (the kernel's UBI lock lets Linux write only userdata, system_b
# and boot_b). The USB console is the kernel's built-in serial gadget (ttyGS0); the UART is a getty of
# its own (etc/inittab).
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
# Kernel addresses hidden from everyone, root included (as TECHO5's Show and Pop 6.18 images): mainline
# hardening rules, which echod's security check holds it to.
[ -w /proc/sys/kernel/kptr_restrict ] && echo 2 > /proc/sys/kernel/kptr_restrict
# Programs that are not root load no BPF programs of their own (2, or 1 on a kernel that knows only that), and
# no Magic SysRq key, as TECHO5's Show images do.
if [ -w /proc/sys/kernel/unprivileged_bpf_disabled ]; then
	echo 2 > /proc/sys/kernel/unprivileged_bpf_disabled 2>/dev/null ||
		echo 1 > /proc/sys/kernel/unprivileged_bpf_disabled 2>/dev/null || true
fi
[ -w /proc/sys/kernel/sysrq ] && echo 0 > /proc/sys/kernel/sysrq
# An oops that dies holding a kernel lock (such as sysctl_lock) otherwise leaves Wi-Fi and SSH spun up
# until the power is pulled: set the 10-second panic timeout and turn oopses into panics so it restarts.
[ -w /proc/sys/kernel/panic ] && echo 10 > /proc/sys/kernel/panic
[ -w /proc/sys/kernel/panic_on_oops ] && echo 1 > /proc/sys/kernel/panic_on_oops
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
# Likewise the flag with which the ramdisk says it finishes an in-place update (init-brownie); the daemon's
# updater reads it from /run/techo5/inplace and without it never stages one.
INPLACE=$($BB cat /run/techo5/inplace 2>/dev/null)
# Taken out of the slot as it is read: it lives on the slot's own disk under the tmpfs, and a later boot by an
# older ramdisk, which writes none, must not find this one and believe it.
$BB rm -f /run/techo5/inplace
# The ramdisk's overlay facts and the kernel ABI number, read the same way before the tmpfs hides them
# (INSTALLER-618 6.2 item 6, 10.2): the step-8 proof compares overlay.info with /proc/self/mountinfo.
OVERLAY_INFO=$($BB cat /run/techo5/overlay.info 2>/dev/null)
KABI=$($BB cat /run/techo5/kernel-abi 2>/dev/null)
# what the ramdisk's return mode can do (slotctl return49 reads it), kept the same way
RTOOLS=$($BB cat /run/techo5/return-tools 2>/dev/null)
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
# Root's scratch folder: ntpd's output and system_a's read-only mount go here rather than to fixed
# names in /tmp, where a link another user left would be written through as root.
$BB chmod 700 /run/techo5
[ -n "$SLOT" ] && echo "$SLOT" > /run/techo5/slot
[ -n "$INPLACE" ] && echo "$INPLACE" > /run/techo5/inplace
[ -n "$OVERLAY_INFO" ] && echo "$OVERLAY_INFO" > /run/techo5/overlay.info
[ -n "$KABI" ] && echo "$KABI" > /run/techo5/kernel-abi
[ -n "$RTOOLS" ] && echo "$RTOOLS" > /run/techo5/return-tools

$BB --install -s 2>/dev/null
for t in slotctl wifi-set techo5-net; do $BB ln -sfn /usr/local/sbin/$t /usr/sbin/$t; done
$BB mdev -s
{ echo 0 > /sys/module/printk/parameters/disable_uart; } 2>/dev/null
# Warnings and worse reach the serial console; the kernel's own chatter stays in dmesg.
echo 5 4 1 7 > /proc/sys/kernel/printk

say() { echo "techo5-brownie boot: $*"; }
say "slot $SLOT release $($BB cat /etc/techo5-release 2>/dev/null)"

# --- Userdata and the store: moved in by the ramdisk; mounted here only if they were not.
mounted /data || $BB mount -t ubifs -o noatime ubi0:userdata /data 2>/dev/null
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
		$S/fireos-audio-algorithms $S/fireos-audio-algorithms/* \
		$S/vendor-wake $S/vendor-wake/* \
		$S/.techo5-store $S/active $S/tries $S/slot-volumes-618 $S/wlan-mac $S/slots/*.state; do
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

# --- USB serial console: the kernel's built-in serial gadget (USB_G_SERIAL) already made ttyGS0; etc/inittab
# runs the shell on it.
say "usb console $([ -e /dev/ttyGS0 ] && echo up || echo missing)"

# --- The speaker's tuning (echod's lib/asp, asp.Cannoli): Fire OS's /vendor/etc/audio-algorithms, about
# 2 MB, adopted once into the store from system_a, a SquashFS UBI volume that a ubiblock device lets us
# mount read-only and leave as it was. Amazon's, so never in a published rootfs: every unit takes its own.
# On 6.18 slot-volumes names system_b (never system_a), so slot-volumes=system_b must NOT skip adoption;
# skip only when coefficients already exist, or system_a is mounted as UBIFS or listed in slot-volumes.
AA=$S/audio-algorithms
ubivol() {
	local d
	for d in /sys/class/ubi/ubi*_*; do
		[ "$($BB cat $d/name 2>/dev/null)" = "$1" ] && { $BB basename $d; return 0; }
	done
	return 1
}
adopt_audio() {
	local vol blk made= i src
	[ -e $AA/AFE.cfg ] && return 0
	[ -e $S/.techo5-store ] || return 0
	$BB grep -qx 'system_a' $S/slot-volumes-618 $S/slot-volumes 2>/dev/null && return 0
	$BB grep -q '^ubi0:system_a ' /proc/mounts && return 0
	vol=$(ubivol system_a) || { say "no system_a volume: the speaker plays untuned"; return 0; }
	[ -e /dev/$vol ] || $BB mdev -s
	blk=/dev/ubiblock${vol#ubi}
	if [ ! -e /sys/block/${blk#/dev/} ] && [ ! -b $blk ]; then
		# echod's ubiblock, never mtd-utils': that one opens the volume for writing, which 6.18 refuses.
		/usr/local/bin/ubiblock create /dev/$vol || { say "no block device for system_a: the speaker plays untuned"; return 0; }
		made=1
	fi
	i=0
	while [ $i -lt 5 ] && [ ! -b $blk ]; do $BB mdev -s; $BB sleep 1; i=$((i + 1)); done
	$BB mkdir -p /run/techo5/system_a
	$BB rm -rf $AA.new
	$BB mkdir -p $AA.new
	if $BB mount -t squashfs -o ro $blk /run/techo5/system_a 2>/run/techo5/system_a.err; then
		src=/run/techo5/system_a/system/vendor/etc/audio-algorithms
		[ -d "$src" ] || src=/run/techo5/system_a/vendor/etc/audio-algorithms
		[ -d "$src" ] && $BB cp "$src"/* $AA.new/ 2>/dev/null
		$BB umount /run/techo5/system_a
	else
		say "system_a will not mount: $($BB cat /run/techo5/system_a.err 2>/dev/null)"
	fi
	[ -n "$made" ] && /usr/local/bin/ubiblock remove /dev/$vol
	if [ -e $AA.new/AFE.cfg ]; then
		$BB rm -rf $AA
		$BB mv $AA.new $AA
		$BB sync
		say "audio coefficients adopted from system_a: $($BB ls $AA | $BB wc -l) files"
	else
		$BB rm -rf $AA.new
		say "no audio coefficients on system_a: the speaker plays untuned"
	fi
}
if [ ! -e $AA/AFE.cfg ] && [ -e $S/fireos-audio-algorithms/AFE.cfg ]; then
	AA=$S/fireos-audio-algorithms
fi
if ! $BB grep -q '^ubi0:system_a ' /proc/mounts; then
	adopt_audio
fi

# --- Amazon's wake engine, kept current with this unit's Fire OS: only where its owner once chose it
# (vendor-wake.on). The copy itself, and every rule about system_a, are techo5-vendor-wake-adopt's, which
# echod runs too when the word is first chosen. A failure leaves the copy there is.
adopt_vendor_wake() {
	local loc= out= rc=0
	[ -e $S/vendor-wake.on ] || return 0
	if [ -r $S/vendor-wake/want ] && [ ! -L $S/vendor-wake/want ]; then
		loc=$($BB sed 's/[[:space:]]//g; /^$/d' $S/vendor-wake/want 2>/dev/null | $BB tr '\n' ',' | $BB sed 's/,$//')
	fi
	out=$(/usr/local/sbin/techo5-vendor-wake-adopt ${loc:+--locales "$loc"} 2>&1) || rc=$?
	out=$(printf '%s' "$out" | $BB tr '\n' ' ')
	if [ $rc -eq 0 ]; then
		say "vendor-wake: ${out:-ok}"
	else
		say "vendor-wake: adopt failed (rc=$rc): $out"
	fi
}
adopt_vendor_wake
lock_store
if [ -e $AA/AFE.cfg ]; then
	for v in /vendor /system/vendor; do
		[ -L $v ] && continue
		$BB mkdir -p $v/etc
		$BB ln -sfn $AA $v/etc/audio-algorithms
	done
	say "audio coefficients at /vendor/etc/audio-algorithms"
fi

# --- Wi-Fi: mt76 (MT7663S) is in the kernel and probed before the switch; its firmware is in this slot's
# /lib/firmware for a chip reset. Wait up to 30 seconds for wlan0, apply an optional $S/wlan-mac override
# while the interface is still down, then join Wi-Fi with T5_V6_EARLY=1 so an IPv6-only network does not
# hold up the boot (techo5#1063).
i=0
while [ $i -lt 30 ] && [ ! -e /sys/class/net/wlan0 ]; do $BB sleep 1; i=$((i + 1)); done
say "wlan0 $([ -e /sys/class/net/wlan0 ] && echo up || echo missing) after ${i}s"
if [ -e /sys/class/net/wlan0 ]; then
	wmac=
	wmac_src=
	if [ -s $S/wlan-mac ] && [ ! -L $S/wlan-mac ]; then
		wmac=$($BB tr -d ':\r\n \t' < $S/wlan-mac 2>/dev/null | $BB tr 'A-F' 'a-f' | $BB grep -E '^[0-9a-f]{12}$')
		wmac_src="store override"
	elif [ -r /proc/device-tree/idme/mac_addr/value ]; then
		wmac=$($BB tr -d '\000:\r\n \t' < /proc/device-tree/idme/mac_addr/value 2>/dev/null | $BB tr 'A-F' 'a-f' | $BB grep -E '^[0-9a-f]{12}$')
		wmac_src="idme"
	fi
	case "$wmac" in "" | 000000000000 | ffffffffffff) wmac= ;; esac
	if [ -n "$wmac" ]; then
		wmac=$(echo "$wmac" | $BB sed 's/../&:/g; s/:$//')
		if [ "$($BB cat /sys/class/net/wlan0/address 2>/dev/null)" != "$wmac" ]; then
			$BB ip link set wlan0 down 2>/dev/null
			if $BB ip link set wlan0 address "$wmac" 2>/run/techo5/mac.err; then
				say "wlan0 address set from $wmac_src"
			else
				say "wlan0 address override failed: $($BB cat /run/techo5/mac.err 2>/dev/null)"
			fi
		fi
	fi
fi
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
		[ $n -ge 30 ] && { echo "techo5-brownie boot: clock not set yet, no time server answered; ntpd keeps trying" > /dev/kmsg; break; }
		$BB sleep 60
	done
	if [ $n -lt 30 ]; then
		$BB hwclock -w -u 2>/dev/null
		: > /run/techo5/ntp-set
		echo "techo5-brownie boot: clock $($BB date)" > /dev/kmsg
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

# --- Bluetooth: btmtksdio is in the kernel and hci0 is native (no btbridge, no /dev/vhci); techo5-bt starts
# BlueZ (with SecureConnections=off) and bluez-alsa on it and gives it the unit's own address from
# /proc/device-tree/idme/bt_mac_addr/value (TECHO5_BT_NATIVE). TECHO5_BT_CONNECT starts bluetoothd with -E
# for the BLE proxy's connections.
i=0
while [ $i -lt 10 ] && [ ! -d /sys/class/bluetooth/hci0 ]; do $BB sleep 1; i=$((i + 1)); done
if [ -d /sys/class/bluetooth/hci0 ]; then
	TECHO5_BT_NATIVE=1 TECHO5_BT_CONNECT=1 /usr/local/sbin/techo5-bt > /dev/null 2>&1 &
	say "bluetooth hci0 up; techo5-bt started"
else
	: > /run/techo5/bt-settled
	say "no hci0: no Bluetooth"
fi

# --- Room light: the 6.18 tsl2772 driver starts the TSL2572 at its shortest window (2.73 ms), where a
# lit room reads 0 lux. 690 ms at gain 120 is what 4.9 starts with: under half a lux per step behind the dark
# cover, about 1 behind the light one, and up to thousands of lux before it is full (then it says 65535).
for d in /sys/bus/iio/devices/iio:device*; do
	[ "$($BB cat "$d/name" 2>/dev/null)" = tsl2572 ] || continue
	echo 0.690690 > "$d/in_intensity0_integration_time" 2>/dev/null
	echo 120 > "$d/in_intensity0_calibscale" 2>/dev/null
	say "room light sensor: window $($BB cat "$d/in_intensity0_integration_time" 2>/dev/null) s, gain $($BB cat "$d/in_intensity0_calibscale" 2>/dev/null)"
done

# --- Everything the daemon needs is there: let it start (techo5-run waits on this).
$BB touch /run/techo5/ready
say "ready at $($BB date)"
[ -w /proc/sys/kernel/printk_devkmsg ] && echo ratelimit > /proc/sys/kernel/printk_devkmsg

# A boot is healthy once the daemon has stayed up for a while: then the slot is committed and the try
# count in the store (init-brownie counts it) goes back to zero. No bootloader misc write here: the
# 6.18 UBI lock holds misc read-only. If the daemon is not staying up, SSH is started here with the keys
# on userdata, so the unit can still be looked at without the rescue ramdisk.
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
		# Checked commit (INSTALLER-618 10.6 step 7): the try count goes back to zero only if the commit
		# succeeded, then the update's pending-switch and transaction are retired (10.3a w10 to w13).
		if /usr/local/sbin/slotctl commit > /dev/kmsg 2>&1; then
			tries_set "0 healthy"
			$BB sync
			/usr/local/sbin/slotctl retire > /dev/kmsg 2>&1
			echo "techo5-brownie boot: healthy; slot committed, try count reset" > /dev/kmsg
		else
			echo "techo5-brownie boot: healthy, but the commit was refused; try count kept" > /dev/kmsg
		fi
	else
		if ! $BB pidof dropbear > /dev/null && [ -s $KEYS/authorized_keys ]; then
			[ -s $HOSTKEYS/dropbear_ed25519_host_key ] ||
				/usr/bin/dropbearkey -t ed25519 -f $HOSTKEYS/dropbear_ed25519_host_key > /dev/null 2>&1
			/usr/sbin/dropbear -s -p 22 -r $HOSTKEYS/dropbear_ed25519_host_key 2>/dev/null &&
				echo "techo5-brownie boot: the daemon is not staying up; ssh started for a look" > /dev/kmsg
		fi
		case "$($BB cat $S/slots/$SLOT.state 2>/dev/null)" in
		trial*)
			# A slot on trial goes back to the good one by itself: init-brownie's next boot asks slotctl,
			# which leaves a trial whose tries are used up. Nothing else would restart the unit: the kernel
			# feeds the watchdog until a program opens it (WATCHDOG_OPEN_TIMEOUT=0), and a daemon that never
			# starts never opens it. A good slot is not restarted here (no restart loop); its failed boots
			# count toward the rescue instead.
			# Not while someone holds the daemon off for maintenance (techo5-run's /run/techo5/hold): an
			# unhealthy trial is then expected, and SSH stays up for the look.
			if [ -e /run/techo5/hold ]; then
				echo "techo5-brownie boot: slot $SLOT on trial never became healthy; held for maintenance, not restarting" > /dev/kmsg
			else
				echo "techo5-brownie boot: slot $SLOT on trial never became healthy; restarting to leave it" > /dev/kmsg
				[ -d /data/techo5-linux ] && echo recovery > /data/techo5-linux/restart-reason
				$BB sync
				$BB sleep 2
				$BB reboot
			fi
			;;
		*)
			echo "techo5-brownie boot: daemon not staying up; this boot counts as a failed try" > /dev/kmsg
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
