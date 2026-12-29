#!/usr/bin/env python3
"""Put a root filesystem into the Echo Dot 5th gen's (cannoli) store, over SSH, from slot-B Linux.

    python3 tools/linux/push-cannoli-rootfs.py --host <address> [-i <key>] [--only] build/techo5-cannoli-rootfs.tar.gz

The unit runs either the rescue ramdisk (init-cannoli) or a slot already; both have SSH with the keys
on userdata. The store is /data/techo5-store/techo5 on userdata, the Dot 3's layout (slotctl): the
tarball goes into the slot that is not running, on trial, and becomes the next to boot. The try count
init-cannoli keeps there goes back to zero, so a unit that gave up on an older slot tries the new one.
Then reboot holding Volume-Up (slot B); the ramdisk switches into the slot, or stays in rescue if it is
missing or never becomes healthy.

The tarball is unpacked as it arrives: userdata is Fire OS's own, about 180 MB with some 80 free, so
there is no room for the tarball beside the slot. --only (from the rescue, no slot running) empties
both slots first, for a unit with room for only one.

The tarball is build-dot-rootfs.py --board cannoli's: nothing of the unit's own is in it. The unit's
Wi-Fi and Bluetooth driver and firmware come from its slot-B ramdisk, which adopts them into the store
at boot. A tarball whose etc/techo5-release does not start with techo5-cannoli (another Dot's) is
refused here, before anything is sent. Needs Python 3 and an ssh client (OpenSSH, as Windows has).
"""
import argparse
import os
import subprocess
import sys
import tarfile

S = '/data/techo5-store/techo5'

# slotctl install's steps, with the tarball read from stdin. $1 is "only" or empty.
INSTALL = r'''set -e
umask 022
grep -q ' /data ' /proc/mounts || { echo "userdata is not mounted"; exit 1; }
S=%s
mkdir -p $S/slots
chmod 700 /data/techo5-store 2>/dev/null || true
: > $S/.techo5-store
# On a TECHO5-only unit each slot is a volume of its own, mounted here: its contents go, and the directory
# too where it can (it can't while it is a mount point).
empty_slot() {
	[ -d "$1" ] || { rm -f "$1"; return 0; }
	rm -rf "$1"/* "$1"/.[!.]* "$1"/..?* 2>/dev/null || true
	rmdir "$1" 2>/dev/null || true
	[ -z "$(ls -A "$1" 2>/dev/null)" ] || { echo "cannot empty $1"; exit 1; }
}
# A slot whose volume is not mounted would go to userdata, and the volume would hide it at the next start.
on_volume() {
	[ ! -e $S/slot-volumes ] || grep -q " $S/slots/$1 " /proc/mounts ||
		{ echo "slot $1 belongs on system_$1, which is not mounted: restart the Dot first; nothing was changed"; exit 1; }
}
booted=$(cat /run/techo5/slot 2>/dev/null || true)
if [ "$1" = only ]; then
	[ -z "$booted" ] || { echo "--only is for the rescue: slot $booted is running"; exit 1; }
	on_volume a; on_volume b
	empty_slot $S/slots/a; empty_slot $S/slots/b; rm -f $S/slots/a.state $S/slots/b.state $S/active
fi
case "$(cat $S/active 2>/dev/null)" in a) t=b ;; b) t=a ;; *) t=a ;; esac
if [ "$t" = "$booted" ]; then if [ "$t" = a ]; then t=b; else t=a; fi; fi
on_volume $t
empty_slot $S/slots/$t; rm -f $S/slots/$t.state
sync
mkdir -p $S/slots/$t
echo "unpacking into slot $t ($(df -h $S/slots/$t | awk 'NR==2 { print $4 }') free there)"
if ! tar -xzf - -C $S/slots/$t; then empty_slot $S/slots/$t; sync; echo "unpacking failed"; exit 1; fi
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


BOARD = 'techo5-cannoli'


def rootfs_release(path):
    """The first line of the tarball's etc/techo5-release, or None when it has none."""
    with tarfile.open(path, 'r:*') as t:
        for m in t:
            name = m.name[2:] if m.name.startswith('./') else m.name
            if name == 'etc/techo5-release' and m.isfile():
                return (t.extractfile(m).read(256).decode('utf-8', 'replace').splitlines() or [''])[0].strip()
    return None


def board_error(path):
    """Why the tarball is not an Echo Dot 5th gen root filesystem, or None when it is one."""
    try:
        release = rootfs_release(path)
    except (tarfile.TarError, EOFError, OSError) as e:
        return '%s is not a readable tarball (%s)' % (path, e)
    if release is None:
        return '%s has no etc/techo5-release: not a TECHO5 root filesystem' % path
    if not release.startswith(BOARD):
        return ("%s is %r, not an Echo Dot 5th gen root filesystem (its etc/techo5-release starts with %s): "
                'build it with build-dot-rootfs.py --board cannoli' % (path, release, BOARD))
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--host', required=True, help="the unit's address on the network")
    ap.add_argument('-i', '--identity', help='the SSH key the unit takes')
    ap.add_argument('--only', action='store_true',
                    help='from the rescue: empty both slots first, for a unit whose userdata holds only one')
    ap.add_argument('rootfs', help="build-dot-rootfs.py --board cannoli's tarball")
    a = ap.parse_args()
    if not os.path.isfile(a.rootfs):
        sys.exit('no %s' % a.rootfs)
    err = board_error(a.rootfs)
    if err:
        sys.exit(err + '; nothing was sent')
    cmd = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10']
    if a.identity:
        cmd += ['-i', a.identity, '-o', 'IdentitiesOnly=yes']
    quoted = "'" + INSTALL.replace("'", "'\\''") + "'"
    cmd += ['root@' + a.host, 'sh -c %s sh %s' % (quoted, 'only' if a.only else '')]
    print('sending %s (%d bytes)' % (a.rootfs, os.path.getsize(a.rootfs)))
    with open(a.rootfs, 'rb') as f:
        if subprocess.run(cmd, stdin=f).returncode != 0:
            sys.exit('installing failed')
    print('\ninstalled. Reboot into slot B: power on holding Volume-Up (from Linux: reboot, then hold it).')


if __name__ == '__main__':
    main()
