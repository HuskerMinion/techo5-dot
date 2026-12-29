#!/bin/busybox.static sh
# Bring the Echo Plus 2nd gen (lidar) up. Run by busybox init as its sysinit.
# The Pop's boot.sh (churro) for the mainline kernel of github.com/LeagueRaINi/lidar-mainline: U-Boot starts
# this system from system_b as an initramfs, so the root filesystem is in RAM and /data is a folder on that
# partition. Fire OS stays in system_a, which is only ever mounted read-only, for the unit's own Wi-Fi
# firmware and speaker tuning. No slots and no in-place update yet.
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
$BB mount -t tmpfs -o mode=0755 tmpfs /run 2>/dev/null
$BB chown 0:0 /run && $BB chmod 755 /run
# /tmp and /var/tmp are memory anyone can write to: bounded, so a user other than root (an add-on) that
# fills them cannot take the memory the daemon needs. Nothing of TECHO5's own keeps anything there.
$BB mount -t tmpfs -o size=32m,mode=1777 tmpfs /tmp 2>/dev/null
$BB mount -t tmpfs -o mode=0755 tmpfs /var/log 2>/dev/null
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
	for u in /sys/class/block/*/uevent; do
		if $BB grep -qx "PARTNAME=$1" "$u"; then
			d=${u%/uevent}
			echo "/dev/${d##*/}"
			return
		fi
	done
}
slot=$($BB sed -n 's/.*lidar\.slot=\([ab]\).*/\1/p' /proc/cmdline)
[ "$slot" = a ] && { say "started from slot a, where Fire OS belongs: not writing there"; slot=; }
i=0
while [ -n "$slot" ] && [ $i -lt 50 ] && [ -z "$(part system_$slot)" ]; do $BB sleep 0.2; i=$((i + 1)); done
$BB mkdir -p /bootpart
if [ -n "$slot" ] && $BB mount -t ext4 -o noatime,commit=60 "$(part system_$slot)" /bootpart; then
	$BB mkdir -p /bootpart/data
	$BB mount --bind /bootpart/data /data
	$BB mkdir -p /data/techo5-linux /data/techo5-store
	say "userdata mounted"
else
	say "no userdata: settings are lost at restart"
	$BB mkdir -p /data/techo5-linux /data/techo5-store
fi
[ ! -L /data/techo5-linux ] && $BB chmod 700 /data/techo5-linux 2>/dev/null
# And the logs in it are root's alone too, whatever made them before; links left there go.
for p in /data/techo5-linux/*.log*; do
	[ -L "$p" ] && $BB rm -f "$p"
	[ -e "$p" ] && [ ! -L "$p" ] && $BB chmod 600 "$p" 2>/dev/null
done
[ ! -L $STOREDIR ] && $BB chmod 700 $STOREDIR 2>/dev/null
$BB mkdir -p $STOREDIR/techo5
[ -e $STOREDIR/techo5/.techo5-store ] || : > $STOREDIR/techo5/.techo5-store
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

# --- USB: a serial console (etc/inittab) and a network link, built from configfs.
g=/config/usb_gadget/lidar
if [ -d /config/usb_gadget ] && [ -n "$($BB ls /sys/class/udc 2>/dev/null)" ]; then
	$BB mkdir -p $g/strings/0x409 $g/configs/c.1 $g/functions/acm.usb0 $g/functions/ncm.usb0
	echo 0x1d6b > $g/idVendor
	echo 0x0104 > $g/idProduct
	echo TECHO5 > $g/strings/0x409/manufacturer
	echo "TECHO5 Echo Plus 2" > $g/strings/0x409/product
	$BB ln -s $g/functions/acm.usb0 $g/configs/c.1/
	$BB ln -s $g/functions/ncm.usb0 $g/configs/c.1/
	$BB ls /sys/class/udc | $BB head -n1 > $g/UDC
fi
say "usb console $([ -e /sys/class/tty/ttyGS0 ] && echo up || echo missing)"

# --- From Fire OS on system_a, read-only, at every start: the Wi-Fi firmware of this unit and Amazon's
# speaker tuning. Both stay in RAM.
$BB mkdir -p /run/fireos /vendor/etc/audio-algorithms
a=$(part system_a)
if [ -n "$a" ] && $BB mount -t ext4 -o ro,noload "$a" /run/fireos; then
	for f in WIFI_RAM_CODE_MT7668.bin WIFI_RAM_CODE2_SDIO_MT7668.bin EEPROM_MT7668.bin TxPwrLimit_MT76x8.dat wifi.cfg; do
		p=/run/fireos/system/vendor/firmware/$f
		[ -f "$p" ] && [ ! -L "$p" ] && $BB cp "$p" /lib/firmware/
	done
	$BB cp /run/fireos/system/vendor/etc/audio-algorithms/* /vendor/etc/audio-algorithms/ 2>/dev/null
	# Amazon's Zigbee firmware for the radio, to load it back after Thread (echod's feature/zigbee).
	p=/run/fireos/system/vendor/firmware/silabs/xncp-fw.gbl
	[ -f "$p" ] && [ ! -L "$p" ] && $BB mkdir -p /run/techo5/radio && $BB cp "$p" /run/techo5/radio/zigbee.gbl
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
say "ready at $($BB date)"
[ -w /proc/sys/kernel/printk_devkmsg ] && echo ratelimit > /proc/sys/kernel/printk_devkmsg

# Anything of the owner's, kept on userdata (as on the Dot 3).
if [ -x /data/techo5-linux/rc.local ]; then
	$BB mv -f /data/techo5-linux/rc.local.log /data/techo5-linux/rc.local.log.1 2>/dev/null
	(/data/techo5-linux/rc.local >> /data/techo5-linux/rc.local.log 2>&1) &
	say "rc.local started"
fi
