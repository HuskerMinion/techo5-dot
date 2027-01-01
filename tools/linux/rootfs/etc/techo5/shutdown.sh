#!/bin/busybox.static sh
# Shutdown (see /etc/inittab). A clean stop for the daemon first, as on TECHO5's images: it gates the
# amplifier before letting go of the speaker, and its last writes reach userdata while it is still
# writable. Init sends everything else TERM, and KILL a second later, only after this.
BB=/bin/busybox.static
# A reboot through init is one on purpose, for the next boot's reason (boot.sh), unless whoever asked
# for it left a more exact one.
[ -d /data/techo5-linux ] && { [ -s /data/techo5-linux/restart-reason ] || echo restart > /data/techo5-linux/restart-reason; }
pid=$($BB pidof echod)
if [ -n "$pid" ]; then
	$BB kill -TERM $pid
	n=0; while [ $n -lt 10 ] && $BB pidof echod >/dev/null; do $BB sleep 1; n=$((n+1)); done
	# An update of a 2019 Dot 3 can hold Amazon's wake files in memory, mounted over their folder (#189): the
	# daemon writes them back before it ends, which takes longer. Killed before that, they would be lost.
	while [ $n -lt 150 ] && $BB grep -q '/vendor-wake tmpfs ' /proc/mounts && $BB pidof echod >/dev/null; do
		$BB sleep 1; n=$((n+1))
	done
fi
$BB killall dropbear ntpd udhcpc wpa_supplicant 2>/dev/null
$BB sync
$BB umount -a -r 2>/dev/null
$BB sync
