#!/bin/busybox.static sh
# Bring the Echo Plus 2nd gen (lidar) up. Run by busybox init as its sysinit.
# The Pop's boot.sh (churro) for the mainline kernel of github.com/LeagueRaINi/lidar-mainline: U-Boot starts
# this system from system_b as an initramfs, so the root filesystem is in RAM and /data is a folder on that
# partition. Fire OS stays in system_a, which is only ever mounted read-only, for the unit's own Wi-Fi
# firmware and speaker tuning, and Amazon's wake engine where its owner chose it. TECHO5's own two slots are folders on system_b (/bootpart/boot/slots, see
# usr/local/sbin/slotctl): U-Boot starts one, counts the starts of a new one, and goes back by itself.
BB=/bin/busybox.static
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export HOME=/root

STOREDIR=/data/techo5-store
S=/store/techo5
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
# Kernel addresses hidden from everyone, root included (as TECHO5's Show images): the Pop runs the mainline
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
# 0755, not the 1777 a tmpfs gets without a mode: root's scripts and the daemon use fixed names in
# /run (the DHCP script, pid files), and the root filesystem runs users other than root (TECHO5's
# feature/addons).
# Bounded, as /var/log is below: this whole system is in memory already, and a full /run or log folder must
# not take the rest. 128 MB: a microphone dump (echod's rawdump) writes up to 32 there and leaves 64 free.
$BB mount -t tmpfs -o size=128m,mode=0755 tmpfs /run 2>/dev/null
$BB chown 0:0 /run && $BB chmod 755 /run
# /tmp and /var/tmp are memory anyone can write to: bounded, so a user other than root (an add-on) that
# fills them cannot take the memory the daemon needs. Nothing of TECHO5's own keeps anything there.
$BB mount -t tmpfs -o size=32m,mode=1777 tmpfs /tmp 2>/dev/null
$BB mount -t tmpfs -o size=8m,mode=0755 tmpfs /var/log 2>/dev/null
$BB mount -t tmpfs -o size=16m,mode=1777 tmpfs /var/tmp 2>/dev/null
[ -s /etc/hostname ] && $BB hostname -F /etc/hostname
$BB mkdir -p /run/techo5
# Root's scratch folder: ntpd's output goes here rather than to fixed
# names in /tmp, where a link another user left would be written through as root.
$BB chmod 700 /run/techo5
$BB --install -s 2>/dev/null
for t in slotctl wifi-set techo5-net; do $BB ln -sfn /usr/local/sbin/$t /usr/sbin/$t; done
$BB mdev -s
{ echo 0 > /sys/module/printk/parameters/disable_uart; } 2>/dev/null
# Warnings and worse reach the serial console; the kernel's own chatter (a tick broadcast line every 5 s,
# the DSP's heap, all at level 6) stays in dmesg.
echo 5 4 1 7 > /proc/sys/kernel/printk

say() { echo "techo5-lidar boot: $*"; }
say "release $($BB cat /etc/techo5-release 2>/dev/null)"

# --- The partitions by name, then /data: a folder on the partition this system was started from.
part() {
	for u in /sys/class/block/mmcblk*p*/uevent; do
		if $BB grep -qx "PARTNAME=$1" "$u"; then
			d=${u%/uevent}
			echo "/dev/${d##*/}"
			return
		fi
	done
}
# U-Boot says which partition it was. Slot a is Fire OS's and never written; with no word from U-Boot it is b.
slot=$($BB sed -n 's/.*lidar\.slot=\([ab]\).*/\1/p' /proc/cmdline)
DATADEV=
i=0
while [ "$slot" != a ] && [ $i -lt 50 ]; do
	DATADEV=$(part system_b)
	[ -n "$DATADEV" ] && break
	$BB sleep 0.2
	i=$((i + 1))
done
[ -n "$DATADEV" ] && [ ! -b "$DATADEV" ] && $BB mdev -s
$BB mkdir -p /bootpart
mount_data() {
	[ -n "$DATADEV" ] && $BB mount -t ext4 -o noatime,commit=60 "$DATADEV" /bootpart 2>/dev/null
}
# Checked before the mount, as the Echo Dot 3rd gen's userdata (lib/techo5-fsck.sh): repairs what a cut in
# the power left, and does the full check when the quick one is not enough.
[ -r /lib/techo5-fsck.sh ] && . /lib/techo5-fsck.sh && t5_fsck_dev "$DATADEV"
if ! mount_data; then
	command -v t5_fsck_dev > /dev/null && t5_fsck_dev "$DATADEV" force
	$BB sleep 2
	mount_data
fi
NODATA=
if mounted /bootpart; then
	$BB mkdir -p /bootpart/data
	$BB mount --bind /bootpart/data /data
	$BB mkdir -p /data/techo5-linux /data/techo5-store
	if [ -L /data/techo5-linux/fsck-next-boot ]; then
		$BB rm -f /data/techo5-linux/fsck-next-boot
	elif [ -f /data/techo5-linux/fsck-next-boot ] && command -v e2fsck > /dev/null; then
		$BB sync
		if $BB umount /data && $BB umount /bootpart; then
			t5_fsck_dev "$DATADEV" force
			mount_data && $BB mount --bind /bootpart/data /data && $BB rm -f /data/techo5-linux/fsck-next-boot
		fi
	fi
fi
if mounted /bootpart && mounted /data; then
	command -v t5_fsck_flush_log > /dev/null && t5_fsck_flush_log /data/techo5-linux
	say "userdata mounted"
else
	# Never on with settings in memory: the unit would come up as a new one, and what is saved would be gone
	# at the next restart. The daemon is held off (techo5-run), and the ring says so at the end of this start.
	NODATA=1
	: > /run/techo5/no-userdata
	: > /run/techo5/hold
	say "NO USERDATA: ${DATADEV:-system_b} does not mount (lidar.slot=$slot). TECHO5 is not started; the USB console has a shell"
fi
[ ! -L /data/techo5-linux ] && $BB chmod 700 /data/techo5-linux 2>/dev/null
# And the logs in it are root's alone too, whatever made them before; links left there go.
for p in /data/techo5-linux/*.log*; do
	[ -L "$p" ] && $BB rm -f "$p"
	[ -e "$p" ] && [ ! -L "$p" ] && $BB chmod 600 "$p" 2>/dev/null
done
if [ -z "$NODATA" ]; then
	[ ! -L $STOREDIR ] && $BB chmod 700 $STOREDIR 2>/dev/null
	$BB mkdir -p $STOREDIR/techo5
	[ -e $STOREDIR/techo5/.techo5-store ] || : > $STOREDIR/techo5/.techo5-store
	mounted /store || $BB mount --bind $STOREDIR /store 2>/dev/null
fi
# The slot U-Boot started: a or b, or nothing for a system from before the slots. The daemon updates by
# slot where the file is (TECHO5 internal/update), and finds the slots in the store as on the other Dots.
SLOT=$($BB sed -n 's/.*techo5\.slot=\([ab]\).*/\1/p' /proc/cmdline)
echo "$SLOT" > /run/techo5/slot
if [ -z "$NODATA" ]; then
	$BB mkdir -p /bootpart/boot/slots $S/slots
	mounted $S/slots || $BB mount --bind /bootpart/boot/slots $S/slots
fi
TRIAL=$(/usr/local/sbin/slotctl reconcile)
say "slot ${SLOT:-none}${TRIAL:+, on trial}"
if [ -n "$NODATA" ] && [ -n "$TRIAL" ]; then
	say "slot $SLOT on trial has no userdata; restarting to leave it"
	$BB sleep 5
	$BB reboot -f
fi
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
		$S/.techo5-store $S/active $S/tries $S/slots/*.state; do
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
	# U-Boot passes no reason on. The kernel's log of the start before is in memory: it is still there after
	# a restart nobody asked for (the watchdog), and gone when the power was.
	if $BB ls /sys/fs/pstore/console-* >/dev/null 2>&1; then echo watchdog; else echo power; fi
}
$BB mount -t pstore pstore /sys/fs/pstore 2>/dev/null
if [ -d /sys/module/ramoops ]; then t5_boot_reason; else echo unknown; fi > /run/techo5/boot-reason
# What a crash left is kept, the newest eight files of it. After a restart on purpose there is only that
# start's plain log, which is not worth the flash. Numbered, as the clock is not set yet.
if [ -d /sys/fs/pstore ]; then
	why=$($BB cat /run/techo5/boot-reason)
	n=$($BB ls /data/techo5-linux/crash 2>/dev/null | $BB sed -n 's/^\([0-9][0-9]*\)-.*/\1/p' | $BB sort -n | $BB tail -n 1)
	n=$((${n:-0} + 1))
	for f in /sys/fs/pstore/*; do
		[ -e "$f" ] || continue
		case "$why" in panic | watchdog)
			[ -d /data/techo5-linux ] || continue
			$BB mkdir -p /data/techo5-linux/crash
			$BB cp "$f" "/data/techo5-linux/crash/$n-${f##*/}" 2>/dev/null || continue
			say "kernel crash record kept: ${f##*/}"
			;;
		esac
		$BB rm -f "$f"
	done
	$BB ls /data/techo5-linux/crash 2>/dev/null | $BB sort -rn | $BB tail -n +9 | while read -r f; do
		$BB rm -f "/data/techo5-linux/crash/${f:?}"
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

# A slot on trial that hangs before it is ready restarts instead of waiting for someone to pull the plug, so
# its starts are used up and U-Boot goes back (as on the Echo Dot 5th gen). busybox init holds a reboot
# back until this script has ended, so it goes to the kernel directly. Never for a good slot, and not
# while someone holds the daemon off (/run/techo5/hold).
READY_DEADLINE=600
if [ -n "$TRIAL" ]; then
	(
		$BB sleep $READY_DEADLINE
		[ -e /run/techo5/ready ] && exit 0
		[ -e /run/techo5/hold ] && { say "slot $SLOT on trial not ready; held for maintenance, not restarting"; exit 0; }
		say "slot $SLOT on trial not ready after ${READY_DEADLINE}s; restarting to leave it"
		[ -d /data/techo5-linux ] && echo recovery > /data/techo5-linux/restart-reason
		$BB sync
		$BB sleep 2
		$BB reboot -f
	) < /dev/null &
fi

# --- The loopback (AirPlay 2's receiver and nqptp talk over it), then inbound closed except what the
# Dot serves, before any network exists.
$BB ip link set lo up 2>/dev/null
if ! /usr/local/sbin/techo5-firewall > /run/techo5/firewall.log 2>&1; then
	: > /run/techo5/firewall-failed
	say "FIREWALL FAILED: inbound is not closed"
fi
while read -r l; do say "$l"; done < /run/techo5/firewall.log

# --- USB: a serial console (etc/inittab), as the Pop has, built from configfs. No network link: the firewall
# is for Wi-Fi.
g=/config/usb_gadget/lidar
if [ -d /config/usb_gadget ] && [ -n "$($BB ls /sys/class/udc 2>/dev/null)" ]; then
	$BB mkdir -p $g/strings/0x409 $g/configs/c.1 $g/functions/acm.usb0
	echo 0x1d6b > $g/idVendor
	echo 0x0104 > $g/idProduct
	echo TECHO5 > $g/strings/0x409/manufacturer
	echo "TECHO5 Echo Plus 2" > $g/strings/0x409/product
	$BB ln -s $g/functions/acm.usb0 $g/configs/c.1/
	$BB ls /sys/class/udc | $BB head -n1 > $g/UDC
	$BB mdev -s
fi
say "usb console $([ -e /dev/ttyGS0 ] && echo up || echo missing)"

# Amazon's wake engine in the store, kept current with this unit's Fire OS: only where its owner once chose it
# (vendor-wake.on, from techo5-vendor-wake-adopt). Nothing is written when it is current, and a failure leaves
# the copy there is.
adopt_vendor_wake() {
	local sys=$1 loc= out= rc=0
	[ -e $S/vendor-wake.on ] || return 0
	if [ ! -s "$sys/lib/libpryon.so" ]; then
		say "vendor-wake: no lib/libpryon.so in Fire OS"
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
	lock_store
}

# --- From Fire OS on system_a, read-only, at every start: the Wi-Fi firmware of this unit and Amazon's
# speaker tuning. Both stay in RAM. And the wake engine, above.
$BB mkdir -p /run/fireos /vendor/etc/audio-algorithms
a=
i=0
while [ $i -lt 25 ]; do a=$(part system_a); [ -n "$a" ] && break; $BB sleep 0.2; i=$((i + 1)); done
if [ -n "$a" ] && $BB mount -t ext4 -o ro,noload "$a" /run/fireos; then
	for f in WIFI_RAM_CODE_MT7668.bin WIFI_RAM_CODE2_SDIO_MT7668.bin EEPROM_MT7668.bin TxPwrLimit_MT76x8.dat wifi.cfg; do
		p=/run/fireos/system/vendor/firmware/$f
		[ -f "$p" ] && [ ! -L "$p" ] && $BB cp "$p" /lib/firmware/
	done
	for p in /run/fireos/system/vendor/etc/audio-algorithms/*; do
		[ -f "$p" ] && [ ! -L "$p" ] && $BB cp "$p" /vendor/etc/audio-algorithms/
	done
	# Amazon's Zigbee firmware for the radio, to load it back after Thread (echod's feature/zigbee).
	p=/run/fireos/system/vendor/firmware/silabs/xncp-fw.gbl
	[ -f "$p" ] && [ ! -L "$p" ] && $BB mkdir -p /run/techo5/radio && $BB cp "$p" /run/techo5/radio/zigbee.gbl
	adopt_vendor_wake /run/fireos/system
	$BB umount /run/fireos
else
	say "Fire OS's system partition would not mount: no Wi-Fi"
fi

# --- Drivers. The WLAN driver goes first: btmtksdio must not start while it downloads the chip's patch.
for m in snd-soc-mt8516-afe snd-soc-tlv320adc3xxx snd-soc-tlv320aic32x4-i2c mt8516-amazon-lidar uinput wlan_mt76x8_sdio btmtksdio; do
	$BB modprobe $m || say "$m did not load"
done
i=0
while [ $i -lt 30 ] && [ ! -e /sys/class/net/wlan0 ]; do $BB sleep 1; i=$((i + 1)); done
say "wlan0 $([ -e /sys/class/net/wlan0 ] && echo up || echo missing) after ${i}s"
$BB mdev -s

# The network: the one set with wifi-set (usr/local/sbin/techo5-net).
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
		[ $n -ge 30 ] && { echo "techo5-lidar boot: clock not set yet, no time server answered; ntpd keeps trying" > /dev/kmsg; break; }
		$BB sleep 60
	done
	if [ $n -lt 30 ]; then
		$BB hwclock -w -u 2>/dev/null
		: > /run/techo5/ntp-set
		echo "techo5-lidar boot: clock $($BB date)" > /dev/kmsg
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
# BlueZ and bluez-alsa on it and gives it the unit's own address (TECHO5_BT_NATIVE). TECHO5_BT_CONNECT: bluetoothd
# with -E, for the BLE proxy's connections (echod feature/bluetooth/central_cannoli.go, built in for churro).
i=0
while [ $i -lt 10 ] && [ ! -d /sys/class/bluetooth/hci0 ]; do $BB sleep 1; i=$((i + 1)); done
if [ -d /sys/class/bluetooth/hci0 ]; then
	TECHO5_BT_NATIVE=1 TECHO5_BT_CONNECT=1 /usr/local/sbin/techo5-bt > /dev/null 2>&1 &
	say "bluetooth hci0 up; techo5-bt started"
else
	: > /run/techo5/bt-settled
	say "no hci0: no Bluetooth"
fi

# --- Everything the daemon needs is there: let it start (techo5-run waits on this).
$BB touch /run/techo5/ready
[ -z "$NODATA" ] || for f in /sys/class/leds/ring*:red/brightness; do [ -w "$f" ] && echo 60 > "$f"; done
say "ready at $($BB date)"
[ -w /proc/sys/kernel/printk_devkmsg ] && echo ratelimit > /proc/sys/kernel/printk_devkmsg

# A boot is healthy once the daemon has stayed up for a while: then a slot on trial is confirmed, which
# ends U-Boot's count. If it is not, SSH is started here with the keys on userdata, for a look.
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
		/usr/local/sbin/slotctl commit > /dev/kmsg 2>&1 &&
			echo "techo5-lidar boot: healthy; slot committed" > /dev/kmsg
		# The file system is as large as the image it was installed with: let it have the whole partition. Once;
		# nothing is written when it has it already.
		/usr/local/bin/echod ext4fs grow /bootpart "$DATADEV" > /dev/kmsg 2>&1
		exit
	fi
	if ! $BB pidof dropbear > /dev/null && [ -s $KEYS/authorized_keys ]; then
		[ -s $HOSTKEYS/dropbear_ed25519_host_key ] ||
			/usr/bin/dropbearkey -t ed25519 -f $HOSTKEYS/dropbear_ed25519_host_key > /dev/null 2>&1
		/usr/sbin/dropbear -s -p 22 -r $HOSTKEYS/dropbear_ed25519_host_key 2>/dev/null &&
			echo "techo5-lidar boot: the daemon is not staying up; ssh started for a look" > /dev/kmsg
	fi
	if [ -z "$TRIAL" ]; then
		echo "techo5-lidar boot: the daemon is not staying up" > /dev/kmsg
	elif [ -e /run/techo5/hold ]; then
		echo "techo5-lidar boot: slot $SLOT on trial never became healthy; held for maintenance, not restarting" > /dev/kmsg
	else
		echo "techo5-lidar boot: slot $SLOT on trial never became healthy; restarting to leave it" > /dev/kmsg
		[ -d /data/techo5-linux ] && echo recovery > /data/techo5-linux/restart-reason
		$BB sync
		$BB sleep 2
		$BB reboot
	fi
) &

# Anything of the owner's, kept on userdata (as on the Dot 3).
if [ -x /data/techo5-linux/rc.local ]; then
	$BB mv -f /data/techo5-linux/rc.local.log /data/techo5-linux/rc.local.log.1 2>/dev/null
	(/data/techo5-linux/rc.local >> /data/techo5-linux/rc.local.log 2>&1) &
	say "rc.local started"
fi
