#!/usr/bin/env python3
"""Put a root filesystem into the Echo Dot 4th gen's (brownie) store, over SSH, from slot-B Linux.
(push-cannoli-rootfs.py's copy for brownie: the same store and steps, and only a techo5-brownie tarball.)
With --board laser, the Echo 4th gen's: the same store on its ext4 userdata, and a techo5-laser tarball.

    python3 tools/linux/push-brownie-rootfs.py --host <address> [-i <key>] [--only] build/techo5-brownie-rootfs.tar.gz

The unit runs either the rescue ramdisk (init-brownie) or a slot already; both have SSH with the keys
on userdata. The store is /data/techo5-store/techo5 on userdata, the Dot 3's layout (slotctl): the
tarball goes into the slot that is not running, on trial, and becomes the next to boot. The try count
init-brownie keeps there goes back to zero, so a unit that gave up on an older slot tries the new one.
Then reboot; the ramdisk switches into the slot, or stays in rescue if it is
missing or never becomes healthy.

The tarball is unpacked as it arrives: userdata is Fire OS's own, about 180 MB with some 80 free, so
there is no room for the tarball beside the slot. --only (from the rescue, no slot running) empties
both slots first, for a unit with room for only one.

The tarball is build-dot-rootfs.py --board brownie's: nothing of the unit's own is in it. The unit's
Wi-Fi and Bluetooth driver and firmware come from its slot-B ramdisk, which adopts them into the store
at boot. A tarball whose etc/techo5-release does not start with techo5-brownie (another Dot's) is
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
# A slot on a volume of its own (techo5-only: slot b on system_a) is a mount point, maybe under another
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
fi
case "$(cat $S/active 2>/dev/null)" in a) t=b ;; b) t=a ;; *) t=a ;; esac
if [ "$t" = "$booted" ]; then if [ "$t" = a ]; then t=b; else t=a; fi; fi
# A TECHO5-only unit's slot b is system_a, mounted from the boot after techo5-only: never userdata.
if [ "$t" = b ] && [ -e $S/slot-volumes ] && ! grep -q " $S/slots/b " /proc/mounts; then
	echo "slot b belongs on system_a (techo5-only), which is not mounted yet: reboot the Dot first"; exit 1
fi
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


BOARD = 'techo5-brownie'
# Each board's release prefix and its name in messages.
BOARDS = {'brownie': (BOARD, 'Echo Dot 4th gen'), 'laser': ('techo5-laser', 'Echo 4th gen')}
# The name the closing hint uses.
SHORT = {'brownie': 'Dot', 'laser': 'Echo'}


def rootfs_release(path):
    """The first line of the tarball's etc/techo5-release, or None when it has none."""
    with tarfile.open(path, 'r:*') as t:
        for m in t:
            name = m.name[2:] if m.name.startswith('./') else m.name
            if name == 'etc/techo5-release' and m.isfile():
                return (t.extractfile(m).read(256).decode('utf-8', 'replace').splitlines() or [''])[0].strip()
    return None


def board_error(path, board='brownie'):
    """Why the tarball is not the board's root filesystem, or None when it is one."""
    prefix, title = BOARDS[board]
    try:
        release = rootfs_release(path)
    except (tarfile.TarError, EOFError, OSError) as e:
        return '%s is not a readable tarball (%s)' % (path, e)
    if release is None:
        return '%s has no etc/techo5-release: not a TECHO5 root filesystem' % path
    if not release.startswith(prefix):
        return ("%s is %r, not an %s root filesystem (its etc/techo5-release starts with %s): "
                'build it with build-dot-rootfs.py --board %s' % (path, release, title, prefix, board))
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--host', required=True, help="the unit's address on the network")
    ap.add_argument('-i', '--identity', help='the SSH key the unit takes')
    ap.add_argument('--known-hosts', help="a known_hosts file holding the unit's host key (then it must match)")
    ap.add_argument('--only', action='store_true',
                    help='from the rescue: empty both slots first, for a unit whose userdata holds only one')
    ap.add_argument('--board', choices=sorted(BOARDS), default='brownie',
                    help='brownie: the Echo Dot 4th gen; laser: the Echo 4th gen')
    ap.add_argument('--installer', action='store_true',
                    help='run by an installer, which reboots the unit itself: no reboot hint at the end')
    ap.add_argument('rootfs', help="build-dot-rootfs.py --board brownie's tarball (laser's with --board laser)")
    a = ap.parse_args()
    if not os.path.isfile(a.rootfs):
        sys.exit('no %s' % a.rootfs)
    err = board_error(a.rootfs, a.board)
    if err:
        sys.exit(err + '; nothing was sent')
    # Keepalives: a link that drops mid-stream ends the push in about 30 s rather than hanging it.
    cmd = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=3']
    if a.identity:
        cmd += ['-i', a.identity, '-o', 'IdentitiesOnly=yes']
    if a.known_hosts:
        cmd += ['-o', 'UserKnownHostsFile="%s"' % a.known_hosts, '-o', 'StrictHostKeyChecking=yes']
    quoted = "'" + INSTALL.replace("'", "'\\''") + "'"
    cmd += ['root@' + a.host, 'sh -c %s sh %s' % (quoted, 'only' if a.only else '')]
    print('sending %s (%d bytes)' % (a.rootfs, os.path.getsize(a.rootfs)))
    with open(a.rootfs, 'rb') as f:
        if subprocess.run(cmd, stdin=f).returncode != 0:
            sys.exit('installing failed')
    if a.installer:
        print('\ninstalled.')
    else:
        print('\ninstalled. Reboot, and the %s starts this root filesystem.' % SHORT[a.board])


if __name__ == '__main__':
    main()
