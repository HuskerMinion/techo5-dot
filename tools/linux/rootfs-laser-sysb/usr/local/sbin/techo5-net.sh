#!/bin/sh
# TECHO5 Echo 4th gen (laser): bring up USB-RNDIS networking and a real clock at boot.
#
# The unit has no battery-backed RTC (the clock starts at the epoch, which breaks TLS), and the
# ramdisk's USB gadget may be console-only on older boot images, so this is self-healing:
#   1. if the running gadget has no rndis function, add one and rebind the UDC;
#   2. give the rndis netdev (rndis0 on this kernel) a static IP toward the host and a default route;
#   3. sync the clock by NTP so apk/TLS works (best-effort, backgrounded so boot never blocks offline).
#
# The host side must give its rndis iface 10.55.0.1/24 and NAT 10.55.0.0/24 to its uplink.
GADGET=/sys/kernel/config/usb_gadget/techo5
DEV_MAC=02:1a:11:00:00:02        # init-laser RNDIS_DEV_MAC (device side)
HOST_MAC=02:1a:11:00:00:01       # init-laser RNDIS_HOST_MAC (host side)
IP=10.55.0.2/24
GW=10.55.0.1
NTP=pool.ntp.org

mountpoint -q /sys/kernel/config 2>/dev/null || mount -t configfs none /sys/kernel/config 2>/dev/null

# 1. add rndis if the running gadget lacks it (e.g. a console-only boot_b), then rebind to apply.
if [ -d "$GADGET" ] && [ ! -e "$GADGET/configs/c.1/rndis.usb0" ]; then
	mkdir -p "$GADGET/functions/rndis.usb0" 2>/dev/null
	echo "$DEV_MAC"  > "$GADGET/functions/rndis.usb0/dev_addr"  2>/dev/null
	echo "$HOST_MAC" > "$GADGET/functions/rndis.usb0/host_addr" 2>/dev/null
	udc=$(cat "$GADGET/UDC" 2>/dev/null); [ -n "$udc" ] || udc=$(ls /sys/class/udc 2>/dev/null | head -1)
	echo "" > "$GADGET/UDC" 2>/dev/null
	ln -s "$GADGET/functions/rndis.usb0" "$GADGET/configs/c.1/" 2>/dev/null
	sleep 1
	echo "$udc" > "$GADGET/UDC" 2>/dev/null
	sleep 1
fi

# 2. find the rndis netdev by its MAC (name is rndis0 here) and configure it.
NET=
for _ in 1 2 3 4 5 6; do
	for d in /sys/class/net/*; do
		[ "$(cat "$d/address" 2>/dev/null)" = "$DEV_MAC" ] && NET=$(basename "$d") && break
	done
	[ -n "$NET" ] && break
	sleep 1
done
if [ -n "$NET" ]; then
	ip link set "$NET" up
	ip -o addr show dev "$NET" | grep -q "${IP%/*}" || ip addr add "$IP" dev "$NET"
	# RNDIS is the *fallback* uplink: give its default route a high metric so Wi-Fi (udhcpc adds
	# its default at ~metric 307) is preferred, and so a dead RNDIS route can never strand internet
	# when USB is unplugged. The 10.55.0.0/24 link route is unaffected, so SSH over RNDIS stays up.
	ip route del default via "$GW" 2>/dev/null
	ip route add default via "$GW" metric 1000 2>/dev/null
fi

[ -s /etc/resolv.conf ] || printf 'nameserver 1.1.1.1\nnameserver 8.8.8.8\n' > /etc/resolv.conf

# 3. one-shot NTP (no RTC). Backgrounded + best-effort so an offline boot still reaches the shell.
( ntpd -q -n -p "$NTP" >/dev/null 2>&1 || chronyd -q "pool $NTP iburst" >/dev/null 2>&1 ) &
