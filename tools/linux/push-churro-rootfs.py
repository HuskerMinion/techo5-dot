#!/usr/bin/env python3
"""Put a root filesystem into the Echo Pop's (churro) store, over SSH, from its rescue or a running slot.
(push-brownie-rootfs.py's copy for the Pop: the same store and steps, only a techo5-churro tarball, and slot b on
system_b.)

    python3 tools/linux/push-churro-rootfs.py --host <address> [-i <key>] [--only [--slot-volumes]] build/churro-rootfs.tar.gz

On the Pop the boot ramdisk is init-churro (TECHO5's tools/linux/mt8519/kernel/initramfs): it mounts userdata on
/data and, with the store's slot-volumes marker (naming system_b), system_b over slots/b; with no store or no
bootable slot it starts the flash-mode rescue (t5-flash: Wi-Fi and SSH), with /data still mounted. --only (from
the rescue) empties both slots first; --slot-volumes also writes the marker, so the next boot mounts system_b as
slot b (an empty system_b is formatted by UBIFS as it mounts). Every driver and firmware is in the image and the
kernel: nothing of the unit's own is adopted.

"""
import argparse
import os
import subprocess
import sys
import tarfile

S = '/data/techo5-store/techo5'

# slotctl install's steps, with the tarball read from stdin. $1 is "only" or empty; $2 is "volumes" or empty.
INSTALL = r'''set -e
umask 022
grep -q ' /data ' /proc/mounts || { echo "userdata is not mounted"; exit 1; }
S=%s
mkdir -p $S/slots
chmod 700 /data/techo5-store 2>/dev/null || true
: > $S/.techo5-store
# A slot on a volume of its own (the Pop: slot b on system_b) is a mount point, maybe under another
# path than this one: its contents go, and the directory too where it can.
empty_slot() {
	[ -d "$1" ] || { rm -f "$1"; return 0; }
	rm -rf "$1"/* "$1"/.[!.]* "$1"/..?* 2>/dev/null || true
	rmdir "$1" 2>/dev/null || true
	[ -z "$(ls -A "$1" 2>/dev/null)" ] || { echo "cannot empty $1"; exit 1; }
}
booted=$(cat /run/techo5/slot 2>/dev/null || true)
if [ "$1" = only ]; then
	[ -z "$booted" ] || { echo "--only is for the rescue: slot $booted is running"; exit 1; }
	empty_slot $S/slots/a; empty_slot $S/slots/b; rm -f $S/slots/a.state $S/slots/b.state $S/active
	# The Pop's A/B layout: slot b is ubi0:system_b, mounted by init-churro from the next boot on.
	rm -f $S/slot-volumes
	[ "$2" = volumes ] && echo system_b > $S/slot-volumes
fi
case "$(cat $S/active 2>/dev/null)" in a) t=b ;; b) t=a ;; *) t=a ;; esac
if [ "$t" = "$booted" ]; then if [ "$t" = a ]; then t=b; else t=a; fi; fi
# Slot b is system_b, mounted by init-churro: never the directory underneath on userdata.
if [ "$t" = b ] && ! grep -q " $S/slots/b ubifs " /proc/mounts; then
	echo "slot b belongs on system_b, which is not mounted: reboot the Pop first (init-churro mounts it)"; exit 1
fi
empty_slot $S/slots/$t; rm -f $S/slots/$t.state
sync
mkdir -p $S/slots/$t
echo "unpacking into slot $t ($(df -h $S/slots/$t | awk 'NR==2 { print $4 }') free there)"
if ! tar -xzf - -C $S/slots/$t; then empty_slot $S/slots/$t; sync; echo "unpacking failed"; exit 1; fi
sync
for f in sbin/init bin/busybox.static usr/local/bin/echod etc/techo5/boot.sh etc/inittab; do
	[ -e $S/slots/$t/$f ] || { empty_slot $S/slots/$t; sync; echo "not a TECHO5 Dot rootfs: $f missing"; exit 1; }
done
echo "trial 2" > $S/slots/$t.state
echo $t > $S/active
echo "0 install" > $S/tries
rm -f $S/rescue
sync
echo "slot $t: $(cat $S/slots/$t/etc/techo5-release), $(cat $S/slots/$t.state); active: $(cat $S/active)"
df -h /data | awk 'NR==2 { print $4 " free on userdata" }'
''' % S


BOARD = 'techo5-churro'


def rootfs_release(path):
    """The first line of the tarball's etc/techo5-release, or None when it has none."""
    with tarfile.open(path, 'r:*') as t:
        for m in t:
            name = m.name[2:] if m.name.startswith('./') else m.name
            if name == 'etc/techo5-release' and m.isfile():
                return (t.extractfile(m).read(256).decode('utf-8', 'replace').splitlines() or [''])[0].strip()
    return None


def board_error(path):
    """Why the tarball is not an Echo Pop root filesystem, or None when it is one."""
    try:
        release = rootfs_release(path)
    except (tarfile.TarError, EOFError, OSError) as e:
        return '%s is not a readable tarball (%s)' % (path, e)
    if release is None:
        return '%s has no etc/techo5-release: not a TECHO5 root filesystem' % path
    if not release.startswith(BOARD):
        return ("%s is %r, not an Echo Pop root filesystem (its etc/techo5-release starts with %s): "
                'build it with build-dot-rootfs.py --board churro' % (path, release, BOARD))
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--host', required=True, help="the unit's address on the network")
    ap.add_argument('-i', '--identity', help='the SSH key the unit takes')
    ap.add_argument('--known-hosts', help="a known_hosts file holding the unit's host key (then it must match)")
    ap.add_argument('--only', action='store_true',
                    help='from the rescue: empty both slots first')
    ap.add_argument('--slot-volumes', action='store_true',
                    help='with --only: write the store\'s slot-volumes marker (slot b on system_b from the next boot)')
    ap.add_argument('rootfs', help="build-dot-rootfs.py --board churro's tarball")
    a = ap.parse_args()
    if a.slot_volumes and not a.only:
        sys.exit('--slot-volumes goes with --only (from the rescue)')
    if not os.path.isfile(a.rootfs):
        sys.exit('no %s' % a.rootfs)
    err = board_error(a.rootfs)
    if err:
        sys.exit(err + '; nothing was sent')
    # Keepalives: a link that drops mid-stream ends the push in about 30 s rather than hanging it.
    cmd = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=3']
    if a.identity:
        cmd += ['-i', a.identity, '-o', 'IdentitiesOnly=yes']
    if a.known_hosts:
        cmd += ['-o', 'UserKnownHostsFile="%s"' % a.known_hosts, '-o', 'StrictHostKeyChecking=yes']
    quoted = "'" + INSTALL.replace("'", "'\\''") + "'"
    cmd += ['root@' + a.host, 'sh -c %s sh %s %s' % (quoted, 'only' if a.only else '-', 'volumes' if a.slot_volumes else '-')]
    print('sending %s (%d bytes)' % (a.rootfs, os.path.getsize(a.rootfs)))
    with open(a.rootfs, 'rb') as f:
        if subprocess.run(cmd, stdin=f).returncode != 0:
            sys.exit('installing failed')
    print('\ninstalled. Reboot, and the Pop starts this root filesystem.')


if __name__ == '__main__':
    main()
