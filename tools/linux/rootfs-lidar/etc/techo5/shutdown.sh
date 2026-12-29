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
fi
# Then everything else that keeps files open on /data (the logs, Bluetooth, add-ons, shells), or the file
# system could not be let go of cleanly: this system and /data share it with what U-Boot reads. killall5
# leaves this script and the kernel alone, and init starts nothing again on the way down.
$BB killall5 -15
$BB sleep 1
$BB killall5 -9
$BB sync
for m in /store/techo5/slots /store /data /bootpart; do $BB umount $m 2>/dev/null; done
$BB umount -a -r 2>/dev/null
$BB grep -q ' /bootpart ext4 rw' /proc/mounts && $BB mount -o remount,ro /bootpart 2>/dev/null
$BB sync
