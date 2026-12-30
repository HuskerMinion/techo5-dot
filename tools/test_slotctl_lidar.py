"""Tests for the Echo Plus 2nd gen's slotctl: a tree and a misc partition of its own in a temporary directory,
the power cut before, during and after everything it writes, and U-Boot as a model in Python.
Run: python3 tools/test_slotctl_lidar.py"""
import concurrent.futures
import gzip
import hashlib
import io
import os
import shutil
import struct
import subprocess
import tarfile
import tempfile
import unittest
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
LIDAR = os.path.join(HERE, 'linux', 'rootfs-lidar')
SLOTCTL = os.path.join(LIDAR, 'usr', 'local', 'sbin', 'slotctl')
CONF = os.path.join(LIDAR, 'usr', 'share', 'techo5', 'lidar-boot')
FILES = ['Image.gz', 'initramfs.gz', 'mt8516-amazon-lidar.dtb', 'extlinux.conf', 'etc/techo5-release']
SIZE = 65536
DEFAULT_ENV = {'bootcmd': 'run lidar_boot_slot; run lidar_other_slot', 'lidar_boot_slot': 'as built',
               'lidar_slot': 'b', 'bootlimit': '3'}

# Stands in front of every command that changes something. At the CUT_AT-th of them the power goes: before
# it, half way through it, or right after it. Killing the group is what ends the script and all it started.
CUT = r'''#!/bin/sh
real=%(real)s name=%(name)s
case "$name" in
dd) case "$*" in *of=*) ;; *) exec $real "$@" ;; esac ;;
tar) case "$1" in -xzf) ;; *) exec $real "$@" ;; esac ;;
rm) [ "$1" != -r ] || exec $real "$@" ;; # its work folder, in memory
esac
n=$(($(cat "$CUT_COUNT") + 1)); echo $n > "$CUT_COUNT"
[ "$n" = "${CUT_AT:-0}" ] || exec $real "$@"
case "$CUT_HOW" in
before) kill -9 0 ;;
half)
	case "$name" in
	dd)
		for a; do case "$a" in if=*) i=${a#if=} ;; of=*) o=${a#of=} ;; seek=*) s=${a#seek=} ;; esac; done
		$real if="$i" of="$o" bs=1 count=30000 seek=$((s * 65536)) conv=notrunc 2>/dev/null
		;;
	tar) head -c $(($(wc -c < "$2") / 2)) "$2" | $real -xzf - -C "$4" 2>/dev/null ;;
	cp) for o; do :; done; head -c 20 "$1" > "$o" ;;
	rm) for o; do :; done; [ ! -d "$o" ] || $real -f "$o/Image.gz" ;;
	esac
	kill -9 0
	;;
after) $real "$@"; kill -9 0 ;;
esac
'''


def files(name):
    f = {'Image.gz': b'kernel ' + name.encode(), 'initramfs.gz': gzip.compress(os.urandom(300) + name.encode()),
         'mt8516-amazon-lidar.dtb': b'dtb ' + name.encode(), 'extlinux.conf': b'conf',
         'etc/techo5-release': b'techo5-lidar ' + name.encode()}
    f['SHA256SUMS'] = ''.join('%s  %s\n' % (hashlib.sha256(f[k]).hexdigest(), k) for k in FILES).encode()
    return f


def env_copy(env, flag):
    data = b''.join(('%s=%s' % kv).encode() + b'\0' for kv in env.items()) + b'\0'
    data = data.ljust(SIZE - 5, b'\0')
    return struct.pack('<IB', zlib.crc32(data), flag) + data


class Unit:
    def __init__(self, d, slots=True):
        self.d, self.boot = d, os.path.join(d, 'boot')
        self.misc, self.count = os.path.join(d, 'misc'), os.path.join(d, 'count')
        os.makedirs(self.boot + '/extlinux')
        os.makedirs(d + '/data')
        self.put(d + '/data/settings', b'mine')
        if slots:
            self.slot('a', 'v1')
            self.put(self.boot + '/slots/a.state', b'good\n')
            shutil.copy(CONF + '/extlinux.conf', self.boot + '/extlinux/')
        else:
            for f in ('Image.gz', 'initramfs.gz', 'dtbs/mediatek/mt8516-amazon-lidar.dtb', 'extlinux/extlinux.conf'):
                self.put(self.boot + '/' + f, b'legacy')
        self.write_misc(env_copy(DEFAULT_ENV, 1), b'\xff' * SIZE)
        self.bin = d + '/bin'
        os.makedirs(self.bin)
        for name in ('mkdir', 'mv', 'rm', 'rmdir', 'cp', 'dd', 'tar'):
            self.script(name, CUT % {'real': shutil.which(name), 'name': name})
        self.script('checkpoint', '#!/bin/sh\nexit ${CHECKPOINT_FAILS:-0}\n')

    def script(self, name, text):
        self.put(self.bin + '/' + name, text.encode())
        os.chmod(self.bin + '/' + name, 0o755)

    @staticmethod
    def put(path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)

    def slot(self, s, name):
        for k, v in files(name).items():
            self.put('%s/slots/%s/%s' % (self.boot, s, k), v)

    def write_misc(self, c0, c1):
        self.amazon = b'AMZN'.ljust(6 * SIZE, b'\1')
        self.put(self.misc, self.amazon + c1 + c0)

    def tar(self, name, drop=(), change=None):
        path = os.path.join(self.d, name + '.tar.gz')
        content = files(name)
        content.update(change or {})
        with tarfile.open(path, 'w:gz') as t:
            for k, v in content.items():
                if k not in drop:
                    i = tarfile.TarInfo(k)
                    i.size = len(v)
                    t.addfile(i, io.BytesIO(v))
        return path

    def ctl(self, running, *args, at=0, how='', part='b', **extra):
        self.put(self.d + '/slot', running.encode() + b'\n')
        self.put(self.d + '/cmdline', ('lidar.slot=%s quiet\n' % part).encode())
        self.put(self.count, b'0\n')
        env = dict(os.environ, PATH=self.bin + ':' + os.environ['PATH'], BOOT=self.boot, SLOT_FILE=self.d + '/slot',
                   UPDATE_LOCK=self.d + '/ul', ENV_LOCK=self.d + '/el', CMDLINE=self.d + '/cmdline',
                   FIXED_CONF=CONF + '/extlinux.conf', CHECKPOINT='checkpoint', DROP_CACHES='/dev/null',
                   MISC=self.misc, TMPDIR=self.d, CUT_COUNT=self.count, CUT_AT=str(at), CUT_HOW=how, **extra)
        env.pop('T5_LOCK_FD', None)
        return subprocess.run(['sh', SLOTCTL, *args], env=env, capture_output=True, text=True, start_new_session=True)

    def writes(self):
        return int(open(self.count).read())

    def state(self, s):
        try:
            return open('%s/slots/%s.state' % (self.boot, s)).read().strip()
        except OSError:
            return None

    # --- U-Boot, as far as slotctl relies on it

    def copies(self):
        raw = open(self.misc, 'rb').read()
        assert raw[:6 * SIZE] == self.amazon, "Amazon's part of misc was written to"
        return [raw[7 * SIZE:], raw[6 * SIZE:7 * SIZE]]

    def env(self):
        best = None
        for c in self.copies():
            crc, flag = struct.unpack('<IB', c[:5])
            if zlib.crc32(c[5:]) == crc and (best is None or (flag > best[0] and (flag, best[0]) != (255, 0))
                                             or (flag, best[0]) == (0, 255)):
                best = flag, c[5:]
        if best is None:
            return dict(DEFAULT_ENV)
        return dict(v.decode().split('=', 1) for v in best[1].split(b'\0\0')[0].split(b'\0'))

    def whole(self, s):
        d = '%s/slots/%s/' % (self.boot, s)
        try:
            return all(hashlib.sha256(open(d + f, 'rb').read()).hexdigest() == h
                       for h, f in (x.split() for x in open(d + 'SHA256SUMS')))
        except OSError:
            return False

    def start(self):
        """Power on: the slot that starts ('' the old system), or None."""
        e = self.env()
        if e.get('upgrade_available') == '1':
            e['bootcount'] = str(int(e.get('bootcount', 0)) + 1)
            if int(e['bootcount']) > int(e['bootlimit']):
                e.update(t5_slot=e.get('t5_prev', ''), upgrade_available='0', bootcount='0')
            self.write_misc(env_copy(e, 7), env_copy(e, 6))
        own = e.get('t5_slot') if 't5_slot' in e['lidar_boot_slot'] else ''
        for s in [own] if own else []:
            if os.path.exists('%s/slots/%s/extlinux.conf' % (self.boot, s)) and self.whole(s):
                return s
        if open(self.boot + '/extlinux/extlinux.conf', 'rb').read() == b'legacy':
            return '' if all(os.path.exists(self.boot + '/' + f) for f in
                             ('Image.gz', 'initramfs.gz', 'dtbs/mediatek/mt8516-amazon-lidar.dtb')) else None
        # The fixed one: slot a, then, as U-Boot's handle_pxe_menu tries the labels it has not tried, slot b.
        return next((s for s in 'ab' if self.whole(s)), None)


class Lidar(unittest.TestCase):
    def unit(self, **k):
        d = tempfile.mkdtemp(prefix='lidar-test')
        self.addCleanup(shutil.rmtree, d)
        return Unit(d, **k)

    def ok(self, r):
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def refused(self, u, r, why):
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(why, r.stderr)
        self.assertEqual(u.start(), 'a')

    def test_update_confirmed(self):
        u = self.unit()
        self.ok(u.ctl('a', 'install', u.tar('v2')))
        self.assertEqual((u.state('a'), u.state('b')), ('good', 'trial'))
        self.assertEqual(u.start(), 'b')
        self.assertEqual(u.ctl('b', 'reconcile').stdout.strip(), 'trial')
        self.ok(u.ctl('b', 'commit'))
        self.assertEqual(u.state('b'), 'good')
        self.assertEqual([u.start() for _ in range(5)], ['b'] * 5)

    def test_a_start_of_a_good_slot_writes_nothing(self):
        u = self.unit()
        self.ok(u.ctl('a', 'install', u.tar('v2')))
        u.start()
        self.ok(u.ctl('b', 'commit'))
        for args in ('reconcile',), ('commit',):
            before = open(u.misc, 'rb').read()
            self.ok(u.ctl('b', *args))
            self.assertEqual((u.writes(), open(u.misc, 'rb').read()), (0, before), args)

    def test_unconfirmed_goes_back(self):
        u = self.unit()
        self.ok(u.ctl('a', 'install', u.tar('v2')))
        self.assertEqual([u.start() for _ in range(5)], ['b', 'b', 'b', 'a', 'a'])
        self.ok(u.ctl('a', 'reconcile'))
        self.assertEqual((u.state('a'), u.state('b')), ('good', 'bad'))
        self.ok(u.ctl('a', 'install', u.tar('v3')))
        self.assertEqual(u.start(), 'b')

    def test_rollback(self):
        u = self.unit()
        self.refused(u, u.ctl('a', 'rollback'), 'not good')
        self.ok(u.ctl('a', 'install', u.tar('v2')))
        u.start()
        self.ok(u.ctl('b', 'commit'))
        self.ok(u.ctl('b', 'rollback'))
        self.assertEqual((u.start(), u.state('b')), ('a', 'bad'))
        self.assertEqual(u.ctl('a', 'reconcile').stdout.strip(), 'trial')

    def test_refusals(self):
        u = self.unit()
        self.refused(u, u.ctl('a', 'install', u.tar('v2', drop=['Image.gz'])), 'not a release')
        self.refused(u, u.ctl('a', 'install', u.tar('v2', change={'Image.gz': b'broken'})), 'checksums')
        self.assertFalse(os.path.exists(u.boot + '/slots/b'))
        self.refused(u, u.ctl('a', 'install', u.tar('v2'), CHECKPOINT_FAILS='1'), 'through to the flash')
        self.refused(u, u.ctl('a', 'install', u.tar('v2'), part='a'), 'not started from system_b')
        u.script('df', '#!/bin/sh\necho head\necho "x 1 1 900 1% /"\n')
        self.refused(u, u.ctl('a', 'install', u.tar('v2')), 'not enough room')
        os.remove(u.bin + '/df')
        self.ok(u.ctl('a', 'install', u.tar('v2')))
        u.start()
        r = u.ctl('b', 'install', u.tar('v3'))
        self.assertIn('still on trial', r.stderr)
        self.assertEqual(u.start(), 'b')

    def test_no_saved_environment(self):
        u = self.unit()
        u.write_misc(b'\xff' * SIZE, b'\xff' * SIZE)
        before = open(u.misc, 'rb').read()
        self.refused(u, u.ctl('a', 'install', u.tar('v2')), 'saved environment')
        self.assertEqual(open(u.misc, 'rb').read(), before)

    def test_no_slot_chosen_while_b_runs(self):
        """The running slot is named before the other one is touched, so no cut leaves U-Boot to try slot a first."""
        def chosen_none():
            u = self.committed()
            u.write_misc(env_copy(DEFAULT_ENV, 1), b'\xff' * SIZE)
            return u
        u = chosen_none()
        self.ok(u.ctl('b', 'install', u.tar('v3')))
        for at in range(1, u.writes() + 1):
            c = chosen_none()
            c.ctl('b', 'install', c.tar('v3'), at=at, how='before')
            if not c.whole('a') or c.state('a') != 'good':
                self.assertIn(c.env().get('t5_slot'), ('a', 'b') if c.whole('a') else ('b',), at)
        self.assertEqual(u.start(), 'a')

    def test_flag_wraps(self):
        u = self.unit()
        u.write_misc(env_copy(DEFAULT_ENV, 255), env_copy(DEFAULT_ENV, 254))
        for i in range(3):
            self.ok(u.ctl('a', 'install', u.tar('v2')))
            self.assertEqual(u.env()['t5_slot'], 'b')

    def test_lidar_slot_missing_from_the_command_line(self):
        u = self.unit()
        self.ok(u.ctl('a', 'install', u.tar('v2'), part=''))
        self.assertEqual((u.start(), u.env()['lidar_slot']), ('b', 'b'))

    def cut_everywhere(self, make, running, args, allowed):
        """Runs args with the power cut at each write, and at each checks what starts, that settings and that
        slot are whole, and that an update afterwards works."""
        u = make()
        self.ok(u.ctl(running, *args(u)))
        total = u.writes()
        self.assertGreater(total, 0)
        seen = set()

        def cut(at, how):
            u = make()
            r = u.ctl(running, *args(u), at=at, how=how)
            self.assertNotEqual(r.returncode, 0)
            s = u.start()
            self.assertIn(s, allowed)
            seen.add(s)
            self.assertEqual(open(u.d + '/data/settings').read(), 'mine')
            trial = u.ctl(s, 'reconcile').stdout.strip()
            if trial or s == '':
                self.ok(u.ctl(s, 'commit'))
            self.assertEqual(u.start(), s)
            self.ok(u.ctl(s, 'install', u.tar('v9')))
            self.assertEqual(u.start(), 'b' if s == 'a' else 'a')

        # After one write is the same as before the next.
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            jobs = {(at, how): pool.submit(cut, at, how)
                    for at in range(1, total + 1) for how in ('before', 'half') + (('after',) if at == total else ())}
        for where, job in jobs.items():
            with self.subTest(cut=where):
                job.result()
        return seen

    def updated(self):
        u = self.unit()
        self.ok(u.ctl('a', 'install', u.tar('v2')))
        u.start()
        return u

    def committed(self):
        u = self.updated()
        self.ok(u.ctl('b', 'commit'))
        return u

    def moving(self):
        u = self.unit(slots=False)
        self.ok(u.ctl('', 'install', u.tar('v2')))
        self.assertEqual(u.start(), 'a')
        return u

    def test_cut_during_the_first_update(self):
        seen = self.cut_everywhere(self.unit, 'a', lambda u: ('install', u.tar('v2')), ('a', 'b'))
        self.assertEqual(seen, {'a', 'b'})

    def test_cut_during_the_next_update(self):
        self.cut_everywhere(self.committed, 'b', lambda u: ('install', u.tar('v3')), ('a', 'b'))

    def test_cut_during_commit(self):
        self.cut_everywhere(self.updated, 'b', lambda u: ('commit',), ('b',))

    def test_cut_during_rollback(self):
        self.cut_everywhere(self.committed, 'b', lambda u: ('rollback',), ('a', 'b'))

    def test_cut_while_moving_a_unit_from_before_the_slots(self):
        old = lambda: self.unit(slots=False)
        self.cut_everywhere(old, '', lambda u: ('install', u.tar('v2')), ('', 'a'))
        self.cut_everywhere(self.moving, 'a', lambda u: ('commit',), ('a',))

    def test_old_unit_goes_back_and_moves(self):
        u = self.unit(slots=False)
        self.ok(u.ctl('', 'install', u.tar('v2')))
        self.assertEqual([u.start() for _ in range(4)], ['a', 'a', 'a', ''])
        u = self.moving()
        self.ok(u.ctl('a', 'commit'))
        self.assertEqual(sorted(os.listdir(u.boot)), ['extlinux', 'slots'])
        u.write_misc(b'\xff' * SIZE, b'\xff' * SIZE)
        self.assertEqual(u.start(), 'a')


if __name__ == '__main__':
    unittest.main()
