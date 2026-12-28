#!/usr/bin/env python3
"""Take the partition backups of an Echo Dot 2nd gen (biscuit), Echo 2nd gen (radar), Echo Dot 3rd gen
(donut) or Echo Input (cupcake) already running TECHO5 Linux, over SSH, into backups/<serial>/.

    python3 tools/backup-dot.py --serial <serial> --address <address>
    python3 tools/backup-dot.py --address <address>
    python3 tools/backup-dot.py --serial <serial> --address <address> --boot-only

When backups/<serial>/ from the install was lost or sits on another computer, this restores what
tools/update-boot.py needs (recovery.img on the Dot 2 and Echo 2; swdl.img and the booted boot_a.img or
boot_b.img on the Dot 3 and Echo Input) — and by default every boot-critical partition the installer backs
up — without going back to TWRP or opening the case.

On a running TECHO5 unit the recovery (or swdl) partition holds TECHO5 Linux rather than TWRP, so
recovery.img (or swdl.img) is taken from /store/techo5/twrp.img, the copy of the unit's TWRP the installer
kept in the store, and checked to make sure it is an Android boot image and not TECHO5 Linux.

Needs SSH to the unit: turn on its SSH switch in Home Assistant, with a key set. Windows, Linux and macOS
alike; needs Python 3 and ssh. Keep backups/<serial>/ out of any public repository: the files and folder
carry your unit's serial and calibration data.
"""
import argparse
import glob
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from techo5lib import default_dir, fail, head_is_android, md5, need, note, run_main, step  # noqa: E402
from dotimage import (BOARD_NAMES, BOARD_TYPE_IDS, CANNOLI_TYPE_ID, CHEESECAKE_TYPE_ID, PARTS, PARTS_DONUT, donut_platform,  # noqa: E402
                      is_techo5_image)

PROBE_SCRIPT = r'''
echo type=$({ cat /proc/idme/device_type_id || cat /proc/device-tree/idme/device_type_id/value; } 2>/dev/null | tr -d '\000\r\n')
sn=$({ cat /proc/idme/serial || cat /proc/device-tree/idme/serial/value; } 2>/dev/null | tr -d '\000\r\n')
[ -n "$sn" ] || sn=$(sed -n 's/.*androidboot.serialno=\([^ ]*\).*/\1/p' /proc/cmdline 2>/dev/null)
echo serial=$sn
echo slot=$(sed -n 's/.*androidboot.slot_suffix=\([^ ]*\).*/\1/p' /proc/cmdline 2>/dev/null)
for t in /store/techo5/twrp.img /data/techo5-store/techo5/twrp.img /cache/techo5/twrp.img; do
	if [ -s "$t" ] && [ ! -L "$t" ]; then echo twrp=$t; break; fi
done
for b in /dev/mmcblk0boot0 /dev/block/mmcblk0boot0; do
	if [ -b "$b" ]; then echo PART:preloader=$b; break; fi
done
for u in /sys/block/mmcblk0/mmcblk0p*/uevent; do
	[ -r "$u" ] || continue
	pn=$(sed -n 's/^PARTNAME=//p' "$u")
	dn=$(sed -n 's/^DEVNAME=//p' "$u")
	[ -n "$pn" ] && [ -n "$dn" ] || continue
	for d in "/dev/$dn" "/dev/block/$dn"; do
		if [ -b "$d" ]; then echo "PART:$pn=$d"; break; fi
	done
done
for d in /dev/block/platform/bootdevice/by-name /dev/block/platform/*/by-name /dev/block/platform/*/*/by-name /dev/block/by-name; do
	[ -d "$d" ] || continue
	for l in "$d"/*; do
		[ -e "$l" ] || continue
		n=${l##*/}
		case "$n" in *_real) continue;; esac
		s=$l; [ -e "${l}_real" ] && s="${l}_real"
		r=$(readlink -f "$s" 2>/dev/null || echo "$s")
		case "$r" in /tmp/*) continue;; esac
		[ -b "$r" ] && echo "BYNAME:$n=$r"
	done
	break
done
'''


def sh_quote(s):
    return "'" + s.replace("'", "'\"'\"'") + "'"


def parse_probe(out):
    kv = {}
    parts = {}
    byname = {}
    for line in out.splitlines():
        if line.startswith('PART:') and '=' in line:
            k, v = line[5:].split('=', 1)
            if k and v.strip():
                parts.setdefault(k, v.strip())
        elif line.startswith('BYNAME:') and '=' in line:
            k, v = line[7:].split('=', 1)
            if k and v.strip():
                byname.setdefault(k, v.strip())
        elif '=' in line:
            k, v = line.split('=', 1)
            kv[k.strip()] = v.strip()
    for k, v in byname.items():
        parts.setdefault(k, v)
    return kv, parts


def valid_serial(s):
    return bool(s and re.fullmatch(r'[A-Za-z0-9_-]{4,64}', s))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--serial', help="the unit's serial number (read from the unit over SSH when omitted, and checked against it when given)")
    ap.add_argument('--address', required=True, help="the unit's address on your network")
    ap.add_argument('--boot-only', action='store_true',
                    help="copy only what update-boot.py reads (recovery.img on Dot 2 / Echo 2; swdl.img and the booted boot_a/b.img on Dot 3 / Echo Input)")
    ap.add_argument('--backups', default=default_dir('TECHO5_BACKUPS', 'backups'))
    ap.add_argument('--ssh', default='ssh')
    a = ap.parse_args()
    need(a.ssh, 'an OpenSSH client (built into Windows 10 and later, Linux and macOS)')

    if a.serial is not None and not valid_serial(a.serial):
        fail("invalid serial '%s'" % a.serial)

    target_host = 'root@' + a.address
    ssh = [a.ssh, '-o', 'ConnectTimeout=10', target_host]

    def remote(command):
        r = subprocess.run(ssh + [command], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return r.returncode, r.stdout.decode('utf-8', 'replace').strip()

    def stream_to_file(src_path, dest_path):
        with open(dest_path, 'wb') as f:
            r = subprocess.run(ssh + ['cat ' + sh_quote(src_path)], stdout=f, stderr=subprocess.PIPE)
        return r.returncode

    step('checking %s over SSH' % a.address)
    rc, out = remote(PROBE_SCRIPT)
    if rc != 0 or 'type=' not in out:
        fail('could not read the unit over SSH from %s (%s)' % (a.address, out or 'no output'))
    kv, dev_parts = parse_probe(out)

    type_id = kv.get('type', '')
    if type_id in (CANNOLI_TYPE_ID, CHEESECAKE_TYPE_ID):
        model = 'with clock (cheesecake)' if type_id == CHEESECAKE_TYPE_ID else '(cannoli)'
        fail('%s is an Echo Dot 5th gen %s, which uses UBI volumes on NAND rather than eMMC boot '
             'partitions; install-cannoli.py keeps its backups' % (a.address, model))
    board = BOARD_TYPE_IDS.get(type_id)
    if not board:
        fail("%s reports device type id '%s', not an Echo Dot 2nd gen (biscuit), an Echo 2nd gen (radar), an "
             "Echo Dot 3rd gen (donut) or an Echo Input (cupcake)" % (a.address, type_id))

    unit_serial = kv.get('serial', '')
    if a.serial and unit_serial and a.serial.upper() != unit_serial.upper():
        fail("%s reports serial '%s', not '%s'; check --address and --serial" % (a.address, unit_serial, a.serial))
    serial = a.serial or unit_serial
    if not valid_serial(serial):
        fail('could not read a valid serial number from %s; pass --serial <serial>' % a.address)

    donut = donut_platform(board)
    slot = kv.get('slot', '')
    if slot not in ('_a', '_b'):
        slot = '_a'
    target = 'swdl' if donut else 'recovery'
    twrp_src = kv.get('twrp', '')
    if not twrp_src:
        fail("no saved TWRP copy on %s (/store/techo5/twrp.img is missing). On a running TECHO5 unit the %s "
             "partition holds TECHO5 Linux, so %s.img cannot be read from the partition itself."
             % (a.address, target, target))

    wanted = [target, 'boot' + slot] if (a.boot_only and donut) else ([target] if a.boot_only else (PARTS_DONUT if donut else PARTS))
    sources = {}
    for p in wanted:
        if p == target:
            sources[p] = twrp_src
            continue
        src = dev_parts.get(p)
        if not src:
            fail('partition %s was not found on %s' % (p, a.address))
        sources[p] = src

    note('%s, serial %s%s' % (BOARD_NAMES[board], serial, ', slot ' + slot if donut else ''))

    rc, sum_out = remote('md5sum ' + ' '.join(sh_quote(sources[p]) for p in wanted))
    remote_sums = {}
    for line in sum_out.splitlines():
        bits = line.strip().split(None, 1)
        if len(bits) == 2 and re.fullmatch(r'[0-9a-f]{32}', bits[0]):
            remote_sums[bits[1].strip()] = bits[0]
    if rc != 0 or any(sources[p] not in remote_sums for p in wanted):
        fail('could not hash the partitions on %s (%s)' % (a.address, sum_out or 'no output'))

    unit = os.path.join(a.backups, serial)
    os.makedirs(unit, exist_ok=True)
    step('backups to %s' % unit)

    for p in wanted:
        src = sources[p]
        dev = remote_sums[src]
        out_path = os.path.join(unit, p + '.img')
        if os.path.exists(out_path) and md5(out_path) == dev:
            if p == target and (not head_is_android(out_path) or is_techo5_image(out_path)):
                fail("%s is not the unit's TWRP Android boot image; move it aside and run this again" % out_path)
            note('%s already backed up' % p)
            continue
        same = [f for f in glob.glob(os.path.join(unit, p + '-*.img')) if md5(f) == dev]
        if same and os.path.exists(out_path):
            note('%s already backed up as %s' % (p, os.path.basename(same[0])))
            continue
        if os.path.exists(out_path) and p == target and head_is_android(out_path) and not is_techo5_image(out_path):
            note('%s: keeping the earlier TWRP backup at %s.img' % (p, p))
            continue
        dest = out_path if not os.path.exists(out_path) else os.path.join(unit, '%s-%s.img' % (p, time.strftime('%Y%m%d-%H%M%S')))
        tmp = dest + '.partial'
        if stream_to_file(src, tmp) != 0:
            if os.path.exists(tmp):
                os.remove(tmp)
            fail('reading %s (%s) over SSH failed' % (p, src))
        got = md5(tmp)
        if got != dev:
            os.remove(tmp)
            fail('%s copy does not match %s (%s vs %s)' % (p, a.address, got, dev))
        if p == target:
            if not head_is_android(tmp):
                os.remove(tmp)
                fail('%s on %s is not an Android boot image' % (src, a.address))
            if is_techo5_image(tmp):
                os.remove(tmp)
                fail('%s on %s is a TECHO5 Linux boot image, not TWRP' % (src, a.address))
        os.replace(tmp, dest)
        where = ' (from %s)' % src if p == target else ''
        extra = '' if dest == out_path else ' (changed since %s.img; saved as %s)' % (p, os.path.basename(dest))
        note('%s %d bytes, md5 ok%s%s' % (p, os.path.getsize(dest), where, extra))

    recovery = os.path.join(unit, target + '.img')
    if not head_is_android(recovery) or is_techo5_image(recovery):
        fail("%s is not the unit's TWRP Android boot image" % recovery)
    if donut:
        donor = os.path.join(unit, 'boot%s.img' % slot)
        if not head_is_android(donor):
            fail('%s is not an Android boot image' % donor)

    print('Done: backups for %s are in %s.' % (serial, unit))


if __name__ == '__main__':
    run_main(main)
