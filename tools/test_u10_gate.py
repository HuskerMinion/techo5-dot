"""Tests for the 4.9 side of the move to Linux 6.18 (design U10): the update lock ($S/.update.lock), the gate
file ($S/migrating-618) and the narrow boot class, in slotctl, techo5-bootslot and update_boot_ubi.
Run: python3 -m unittest tools/test_u10_gate.py"""
import fcntl
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SLOTCTL = os.path.join(HERE, 'linux', 'rootfs', 'usr', 'local', 'sbin', 'slotctl')
BOOTSLOT = os.path.join(HERE, 'linux', 'rootfs-brownie', 'usr', 'local', 'sbin', 'techo5-bootslot')
ONLY = os.path.join(HERE, 'linux', 'rootfs-brownie', 'usr', 'local', 'sbin', 'techo5-only')

# The unit's busybox flock has no -w: put a flock first on PATH that refuses it like the unit, else runs util-linux's.
_REAL_FLOCK = shutil.which('flock')
_WRAP = tempfile.mkdtemp(prefix='t5flock')
if _REAL_FLOCK:
    with open(os.path.join(_WRAP, 'flock'), 'w') as _f:
        _f.write('#!/bin/sh\nfor a in "$@"; do case "$a" in -w|-w*|--timeout*) echo "flock: unrecognized option: w" >&2; exit 1;; esac; done\n'
                 'exec %s "$@"\n' % _REAL_FLOCK)
    os.chmod(os.path.join(_WRAP, 'flock'), 0o755)
    os.environ['PATH'] = _WRAP + os.pathsep + os.environ['PATH']

REQUIRED = ['sbin/init', 'usr/local/bin/echod', 'etc/techo5/boot.sh', 'etc/inittab']


def snapshot(root):
    snap = {}
    for dp, dn, fn in os.walk(root):
        for n in dn + fn:
            p = os.path.join(dp, n)
            rel = os.path.relpath(p, root)
            if os.path.islink(p):
                snap[rel] = ('link', os.readlink(p))
            elif os.path.isdir(p):
                snap[rel] = ('dir',)
            else:
                with open(p, 'rb') as f:
                    snap[rel] = ('file', f.read())
    return snap


@unittest.skipUnless(os.name == 'posix' and shutil.which('flock') and shutil.which('sh'), 'flock required')
class Gate(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.store = os.path.join(self.d.name, 'store')
        for s in ('a', 'b'):
            for f in REQUIRED + ['etc/techo5-release']:
                p = os.path.join(self.store, 'slots', s, f)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                open(p, 'w').write('x')
        open(os.path.join(self.store, '.techo5-store'), 'w').close()
        self.put('active', 'a')
        self.put('slots/a.state', 'trial 2')
        self.put('slots/b.state', 'good')
        self.slotfile = os.path.join(self.d.name, 'slot')
        open(self.slotfile, 'w').write('a\n')
        self.gate = os.path.join(self.store, 'migrating-618')
        self.lock = os.path.join(self.store, '.update.lock')
        os.makedirs(os.path.join(self.store, 'incoming'))
        self.tar = os.path.join(self.store, 'incoming', 'new.tar.gz')
        open(self.tar, 'wb').write(b'not used: the gate refuses first')
        self.children = []
        self.addCleanup(self.reap)

    def reap(self):
        for p in self.children:
            try:
                os.kill(p, signal.SIGKILL)
            except OSError:
                pass

    def put(self, name, text):
        open(os.path.join(self.store, name), 'w').write(text + '\n')

    def get(self, name):
        try:
            return open(os.path.join(self.store, name)).read().strip()
        except OSError:
            return None

    def ctl(self, *args, env=None, pass_fds=(), timeout=20):
        e = dict(os.environ, SLOT_FILE=self.slotfile, T5_LOCK_WAIT='1')
        e.pop('T5_LOCK_FD', None)
        e.update(env or {})
        return subprocess.run(['sh', SLOTCTL, '-s', self.store, *args], env=e, capture_output=True, text=True,
                              pass_fds=pass_fds, timeout=timeout)

    def mutating_commands(self):
        return [('install', self.tar), ('install', '--keep-active', self.tar), ('switch', 'b'), ('rollback',),
                ('rescue',), ('rescue', 'off'), ('inplace', self.tar), ('inplace-cancel',), ('inplace-apply',)]

    def make_gate(self, kind):
        if kind == 'file':
            open(self.gate, 'w').write('id=1\n')
        elif kind == 'dir':
            os.mkdir(self.gate)
        else:
            os.symlink('nowhere', self.gate)

    # --- gate
    def test_gate_refuses_every_mutating_command_and_changes_nothing(self):
        open(os.path.join(self.store, 'inplace.pending'), 'w').write('slot=a\nsha256=-\nsize=1\n')
        for kind in ('file', 'dir', 'symlink'):
            if os.path.lexists(self.gate):
                shutil.rmtree(self.gate) if os.path.isdir(self.gate) and not os.path.islink(self.gate) else os.unlink(self.gate)
            self.make_gate(kind)
            before = snapshot(self.store)
            for cmd in self.mutating_commands():
                r = self.ctl(*cmd)
                self.assertNotEqual(r.returncode, 0, (kind, cmd))
                self.assertIn('a move to Linux 6.18 is in progress (migrating-618); nothing was changed', r.stderr, (kind, cmd))
                self.assertEqual(snapshot(self.store), before, (kind, cmd))

    def test_gate_leaves_status_and_the_boot_class_alone(self):
        self.make_gate('file')
        r = self.ctl('status')
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.ctl('next')
        self.assertEqual((r.returncode, r.stdout.strip()), (0, 'a'), r.stderr)
        self.assertEqual(self.get('slots/a.state'), 'trial 1')
        r = self.ctl('commit')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.get('slots/a.state'), 'good')
        self.assertFalse(os.path.exists(self.lock), 'the boot class must not take the update lock')
        self.assertTrue(os.path.exists(self.lock + '.boot'))

    def test_no_gate_behaves_as_before(self):
        r = self.ctl('rescue')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.store, 'rescue')))
        r = self.ctl('switch', 'b')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.get('active'), 'b')
        self.assertEqual(oct(os.stat(self.lock).st_mode & 0o777), '0o600')

    # --- lock
    def hold(self):
        f = open(self.lock, 'a+')
        fcntl.flock(f, fcntl.LOCK_EX)
        self.addCleanup(f.close)
        return f

    def test_lock_held_elsewhere_waits_then_refuses_with_nothing_written(self):
        self.hold()
        before = snapshot(self.store)
        t = time.time()
        r = self.ctl('rescue')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('the update lock is held by another update', r.stderr)
        self.assertGreaterEqual(time.time() - t, 0.9)
        self.assertLess(time.time() - t, 10)
        self.assertEqual(snapshot(self.store), before)

    def test_boot_class_does_not_wait_for_the_update_lock(self):
        self.hold()
        r = self.ctl('commit')
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_boot_class_waits_on_its_own_lock_and_refuses(self):
        f = open(self.lock + '.boot', 'a+')
        fcntl.flock(f, fcntl.LOCK_EX)
        self.addCleanup(f.close)
        r = self.ctl('next')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('boot lock is held', r.stderr)
        self.assertEqual(self.get('slots/a.state'), 'trial 2')

    def test_inherited_descriptor_runs_without_deadlock(self):
        f = self.hold()
        r = self.ctl('rescue', env={'T5_LOCK_FD': str(f.fileno())}, pass_fds=(f.fileno(),))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.store, 'rescue')))

    def test_inherited_descriptor_elsewhere_is_refused(self):
        other = open(os.path.join(self.d.name, 'other.lock'), 'w')
        self.addCleanup(other.close)
        open(self.lock, 'w').close()
        for fd in (str(other.fileno()), '99', 'x'):
            before = snapshot(self.store)
            r = self.ctl('rescue', env={'T5_LOCK_FD': fd}, pass_fds=(other.fileno(),))
            self.assertNotEqual(r.returncode, 0, fd)
            self.assertIn('T5_LOCK_FD', r.stderr)
            self.assertEqual(snapshot(self.store), before)

    def test_inherited_descriptor_is_rechecked_against_the_gate(self):
        f = self.hold()
        self.make_gate('file')
        r = self.ctl('rescue', env={'T5_LOCK_FD': str(f.fileno())}, pass_fds=(f.fileno(),))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('migrating-618', r.stderr)

    def test_a_child_keeps_the_lock_after_the_parent_is_killed(self):
        open(self.lock, 'w').close()
        parent = subprocess.Popen(
            ['sh', '-c', 'exec 7>> "$1"; flock -x 7 || exit 1; sleep 60 & echo $!; wait', 'sh', self.lock],
            stdout=subprocess.PIPE, text=True)
        self.children.append(parent.pid)
        child = int(parent.stdout.readline())
        self.children.append(child)
        r = self.ctl('rescue')
        self.assertNotEqual(r.returncode, 0, 'the parent holds the lock')
        parent.kill()
        parent.wait()
        r = self.ctl('rescue')
        self.assertNotEqual(r.returncode, 0, 'the child still holds it after the parent is gone')
        self.assertFalse(os.path.exists(os.path.join(self.store, 'rescue')))
        os.kill(child, signal.SIGKILL)
        for _ in range(50):
            try:
                os.kill(child, 0)
                time.sleep(0.05)
            except OSError:
                break
        r = self.ctl('rescue')
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_slotctl_hands_the_lock_to_its_children(self):
        # a slotctl that took the lock exports T5_LOCK_FD: a nested slotctl run from it must not wait.
        text = open(SLOTCTL).read()
        self.assertIn('T5_LOCK_FD=7; export T5_LOCK_FD', text)


@unittest.skipUnless(os.name == 'posix' and shutil.which('flock') and shutil.which('sh'), 'flock required')
class BootslotGate(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        r = self.d.name
        self.store = os.path.join(r, 'store')
        os.makedirs(self.store)
        sysubi = os.path.join(r, 'sys', 'ubi0_0')
        os.makedirs(sysubi)
        os.makedirs(os.path.join(r, 'dev'))
        os.makedirs(os.path.join(r, 'bin'))
        os.makedirs(os.path.join(r, 'work'))
        open(os.path.join(sysubi, 'name'), 'w').write('misc\n')
        open(os.path.join(sysubi, 'data_bytes'), 'w').write('1024\n')
        self.misc = os.path.join(r, 'dev', 'ubi0_0')
        buf = bytearray(1024)
        buf[0x360:0x364] = b'\x00ABB'
        buf[0x365] = 15 | (3 << 4)
        buf[0x366] = 14 | 128
        open(self.misc, 'wb').write(buf)
        self.initial = bytes(buf)
        open(os.path.join(r, 'work', 'booted'), 'w').write('a\n')
        for name, body in (('ubiupdatevol', 'cp "$2" "$1"\n'), ('sync', 'exit 0\n')):
            p = os.path.join(r, 'bin', name)
            open(p, 'w').write('#!/bin/sh\n' + body)
            os.chmod(p, 0o755)
        self.env = dict(os.environ, STORE=self.store, SYS_UBI=os.path.join(r, 'sys'), DEV_DIR=os.path.join(r, 'dev'),
                        WORK=os.path.join(r, 'work'), PATH=os.path.join(r, 'bin') + ':' + os.environ['PATH'],
                        T5_LOCK_WAIT='1')
        self.env.pop('T5_LOCK_FD', None)

    def run_bs(self, *args, env=None):
        return subprocess.run(['sh', BOOTSLOT, *args], env=dict(self.env, **(env or {})), capture_output=True, text=True,
                              timeout=20)

    def test_gate_refuses_writers_and_allows_status_and_mark_good(self):
        img = os.path.join(self.d.name, 'boot.img')
        open(img, 'wb').write(b'\xd0\x0d\xfe\xed' + b'\0' * 64)
        open(os.path.join(self.store, 'migrating-618'), 'w').close()
        for args in (('install', img), ('select', 'b'), ('trial',)):
            r = self.run_bs(*args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertIn('migrating-618', r.stderr)
            self.assertEqual(open(self.misc, 'rb').read(), self.initial, args)
        self.assertEqual(self.run_bs('status').returncode, 0)
        r = self.run_bs('mark-good')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(open(self.misc, 'rb').read()[0x365], 15 | (3 << 4) | 128)

    def test_lock_held_refuses_a_writer(self):
        lock = os.path.join(self.store, '.update.lock')
        f = open(lock, 'a+')
        self.addCleanup(f.close)
        fcntl.flock(f, fcntl.LOCK_EX)
        r = self.run_bs('select', 'b')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('update lock is held', r.stderr)
        self.assertEqual(open(self.misc, 'rb').read(), self.initial)
        r = self.run_bs('select', 'b', env={'T5_LOCK_FD': str(f.fileno())})
        self.assertNotEqual(r.returncode, 0, 'a descriptor that was not passed on is not the lock')

    def test_without_a_store_nothing_changes(self):
        r = self.run_bs('select', 'b', env={'STORE': os.path.join(self.d.name, 'nostore')})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_techo5_only_takes_the_lock_before_writing(self):
        text = open(ONLY).read()
        self.assertLess(text.index('take_update_lock\nmkdir -p -m 0700 $WORK'), text.index('# 2. The booted'))


class UpdateBootUbiGate(unittest.TestCase):
    def test_gate_seen_on_the_unit_refuses(self):
        import update_boot_ubi as ubi
        from techo5lib import Fail
        seen = []

        def remote(cmd):
            seen.append(cmd)
            return 0, '0\ngated'
        with self.assertRaises(Fail) as cm:
            ubi.check_write_lock(remote)
        self.assertIn('migrating-618', str(cm.exception))
        self.assertIn(ubi.GATE, seen[0])

    def test_no_gate_passes(self):
        import update_boot_ubi as ubi
        ubi.check_write_lock(lambda cmd: (0, '0'))

    def test_write_script_takes_the_lock_and_rechecks_the_gate_before_writing(self):
        src = open(os.path.join(HERE, 'update_boot_ubi.py')).read()
        i = src.index("flock -x -n 7")
        self.assertLess(i, src.index("'%(w)s %(dev)s %(next)s || rc=1"))
        self.assertLess(i, src.index('[ -e %(gate)s ]'))
        self.assertEqual(ubi_const('UPDATE_LOCK'), '/store/techo5/.update.lock')


def ubi_const(name):
    import update_boot_ubi as ubi
    return getattr(ubi, name)


if __name__ == '__main__':
    unittest.main()
