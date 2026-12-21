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

    def test_boot_lock_held_never_fails_or_changes_the_boot_choice(self):
        f = open(self.lock + '.boot', 'a+')
        fcntl.flock(f, fcntl.LOCK_EX)
        self.addCleanup(f.close)
        r = self.ctl('next', env={'T5_BOOT_LOCK_WAIT': '1'})
        self.assertEqual((r.returncode, r.stdout.strip()), (0, 'a'), r.stderr)
        self.assertIn('warning', r.stderr)
        self.assertIn('going on without it', r.stderr)
        self.assertEqual(self.get('slots/a.state'), 'trial 1')
        r = self.ctl('commit', env={'T5_BOOT_LOCK_WAIT': '1'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.get('slots/a.state'), 'good')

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

    def test_inherited_descriptor_of_an_unlocked_description_is_refused(self):
        # same file, but a separate open description holds the lock: this one is not the lock
        self.hold()
        other = open(self.lock, 'a+')
        self.addCleanup(other.close)
        before = snapshot(self.store)
        r = self.ctl('rescue', env={'T5_LOCK_FD': str(other.fileno())}, pass_fds=(other.fileno(),))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('T5_LOCK_FD', r.stderr)
        self.assertEqual(snapshot(self.store), before)
        self.assertFalse(os.path.exists(os.path.join(self.store, 'rescue')))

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

    def test_unlocked_inherited_descriptor_is_refused_by_bootslot_and_only(self):
        lock = os.path.join(self.store, '.update.lock')
        holder = open(lock, 'a+')
        self.addCleanup(holder.close)
        fcntl.flock(holder, fcntl.LOCK_EX)
        other = open(lock, 'a+')
        self.addCleanup(other.close)
        r = subprocess.run(['sh', '-c', 'flock -x -n %d' % other.fileno()], pass_fds=(other.fileno(),))
        self.assertNotEqual(r.returncode, 0)
        r = self.run_bs('select', 'b', env={'T5_LOCK_FD': str(other.fileno())})
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(open(self.misc, 'rb').read(), self.initial)
        for path in (BOOTSLOT, ONLY):
            self.assertIn('flock_try "$T5_LOCK_FD" || die', open(path).read())

    def test_boot_lock_held_does_not_stop_mark_good(self):
        f = open(os.path.join(self.store, '.update.lock.boot'), 'a+')
        self.addCleanup(f.close)
        fcntl.flock(f, fcntl.LOCK_EX)
        r = self.run_bs('mark-good', env={'T5_BOOT_LOCK_WAIT': '1'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(open(self.misc, 'rb').read()[0x365], 15 | (3 << 4) | 128)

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


@unittest.skipUnless(os.name == 'posix' and shutil.which('flock') and shutil.which('sh'), 'flock required')
class UbiStagingLock(unittest.TestCase):
    """The prefix update_boot_ubi puts before every persistent store write, run in a real shell."""
    def setUp(self):
        import update_boot_ubi as ubi
        self.ubi = ubi
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.ul = os.path.join(self.d.name, '.update.lock')
        self.gate = os.path.join(self.d.name, 'migrating-618')
        self.prefix = ubi.LOCKED.replace(ubi.UPDATE_LOCK, self.ul).replace(ubi.GATE, self.gate).replace(
            'sleep 1', 'sleep 0.1').replace('-le %d' % ubi.LOCK_WAIT, '-le 3')
        self.target = os.path.join(self.d.name, 'boot_b-prev.img')

    def run_staged(self, cmd):
        return subprocess.run(['sh', '-c', self.prefix + cmd], capture_output=True, text=True, timeout=20)

    def test_writes_when_free(self):
        r = self.run_staged('echo old > %s' % self.target)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.exists(self.target))

    def test_gate_raised_after_the_first_check_stops_the_saved_image(self):
        open(self.gate, 'w').close()
        r = self.run_staged('echo old > %s' % self.target)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('migrating-618', r.stderr)
        self.assertFalse(os.path.exists(self.target))

    def test_lock_held_elsewhere_stops_the_write(self):
        f = open(self.ul, 'a+')
        self.addCleanup(f.close)
        fcntl.flock(f, fcntl.LOCK_EX)
        r = self.run_staged('echo old > %s' % self.target)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('update lock is held', r.stderr)
        self.assertFalse(os.path.exists(self.target))

    def test_every_store_write_is_behind_the_prefix(self):
        src = open(os.path.join(HERE, 'update_boot_ubi.py')).read()
        for frag in ("locked('cat > %s' % prev_tmp)", "locked('mv -f %s %s && sync' % (prev_tmp, PREV))",
                     "locked('cat > %s' % stage_tar)", "locked('mkdir -p %s' % INCOMING_DIR)"):
            self.assertIn(frag, src)
        self.assertLess(src.index("locked('cat > %s' % prev_tmp)"), src.index("ssh + ['cat > %s' % NEXT]"))


class UbiRefused(unittest.TestCase):
    def test_a_refusal_from_the_unit_is_not_reported_as_a_broken_write(self):
        import update_boot_ubi as ubi
        from techo5lib import Fail
        src = open(os.path.join(HERE, 'update_boot_ubi.py')).read()
        self.assertLess(src.index("result.startswith('REFUSED:')"), src.index("if result != 'ok ' + want"))
        self.assertIn("locked('mkdir -p %s; mkdir %s' % (STAGE, LOCK))", src.replace('-m 700 ', ''))
        # run the real function against a fake unit whose script answers REFUSED
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        prev = os.path.join(d, 'boot_b-prev.img')
        open(prev, 'wb').write(b'old')
        img = os.path.join(d, 'new.img')
        open(img, 'wb').write(b'new')
        import hashlib
        want = hashlib.sha256(b'new').hexdigest()

        def remote(cmd):
            if cmd.startswith('cat ') and ubi.RESULT in cmd:
                return 0, 'REFUSED: a move to Linux 6.18 is in progress (migrating-618); nothing was written'
            if 'sha256sum < ' + ubi.PREV in cmd:
                return 0, hashlib.sha256(b'old').hexdigest()
            if 'sha256sum < ' + ubi.NEXT in cmd:
                return 0, want
            if cmd.startswith('df'):
                return 0, '999999'
            if 'df -Pk' in cmd:
                return 0, '999999'
            return 0, ''
        fake = subprocess.CompletedProcess([], 0)
        orig = ubi.subprocess.run
        ubi.subprocess.run = lambda *a, **k: fake
        self.addCleanup(setattr, ubi.subprocess, 'run', orig)
        self.addCleanup(setattr, ubi.time, 'sleep', ubi.time.sleep)
        ubi.time.sleep = lambda s: None
        with self.assertRaises(Fail) as cm:
            ubi.lock_and_write(None, ['ssh', 'x'], remote, '/dev/ubi0_8', 'w', b'old', b'new', want, img, prev)
        msg = str(cm.exception)
        self.assertIn('refused the write', msg)
        self.assertIn('migrating-618', msg)
        self.assertNotIn('NOT updated', msg)
        self.assertNotIn('Do not reboot', msg)


@unittest.skipUnless(os.name == 'posix' and shutil.which('flock') and shutil.which('sh'), 'flock required')
class UbiCleanupLock(unittest.TestCase):
    """Persistent cleanup runs under the update lock and gate, and touches only this attempt's files."""
    def setUp(self):
        import update_boot_ubi as ubi
        self.ubi = ubi
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.store = os.path.join(self.d.name, 'store')
        os.makedirs(self.store)
        for a in ('PREV', 'INCOMING_TAR', 'INPLACE_TAR', 'INPLACE_MARK'):
            setattr(self, a, getattr(ubi, a).replace(ubi.STORE, self.store))
        self.ul = os.path.join(self.store, '.update.lock')
        self.gate = os.path.join(self.store, 'migrating-618')
        os.makedirs(os.path.join(self.store, 'incoming'))
        for p in (self.PREV + '.tmp', self.PREV, self.INCOMING_TAR, self.INPLACE_TAR, self.INPLACE_MARK):
            open(p, 'w').write('x')
        self.notes = []
        ubi.note = self.notes.append
        self.addCleanup(setattr, ubi, 'note', ubi.note)

    def remote(self, cmd):
        u = self.ubi
        cmd = cmd.replace(u.UPDATE_LOCK, self.ul).replace(u.GATE, self.gate).replace(u.STORE, self.store)
        cmd = cmd.replace('-le %d' % u.LOCK_WAIT, '-le 2')
        r = subprocess.run(['sh', '-c', cmd], capture_output=True, text=True,
                           timeout=20)
        return r.returncode, r.stdout + r.stderr

    def test_cleanup_removes_only_this_attempts_files(self):
        self.assertTrue(self.ubi.cleanup(self.remote, [self.INCOMING_TAR, self.PREV + '.tmp']))
        self.assertFalse(os.path.exists(self.INCOMING_TAR))
        self.assertFalse(os.path.exists(self.PREV + '.tmp'))
        for p in (self.INPLACE_TAR, self.INPLACE_MARK, self.PREV):
            self.assertTrue(os.path.exists(p), p)

    def test_gate_up_at_cleanup_removes_nothing_and_says_so(self):
        open(self.gate, 'w').close()
        self.assertFalse(self.ubi.cleanup(self.remote, [self.INCOMING_TAR, self.PREV + '.tmp']))
        for p in (self.INCOMING_TAR, self.PREV + '.tmp', self.INPLACE_TAR, self.INPLACE_MARK):
            self.assertTrue(os.path.exists(p), p)
        self.assertTrue(any('left in place' in n and 'migrating-618' in n for n in self.notes), self.notes)

    def test_lock_held_at_cleanup_removes_nothing(self):
        f = open(self.ul, 'a+')
        self.addCleanup(f.close)
        fcntl.flock(f, fcntl.LOCK_EX)
        self.assertFalse(self.ubi.cleanup(self.remote, [self.PREV + '.tmp']))
        self.assertTrue(os.path.exists(self.PREV + '.tmp'))
        self.assertTrue(any('left in place' in n for n in self.notes))

    def test_forget_previous_removal_is_locked_and_gated(self):
        src = open(os.path.join(HERE, 'update_boot_ubi.py')).read()
        self.assertIn("remote(locked('rm -f %s' % PREV))", src)
        for setup in ('gate', 'lock'):
            if setup == 'gate':
                open(self.gate, 'w').close()
            else:
                os.unlink(self.gate)
                f = open(self.ul, 'a+')
                self.addCleanup(f.close)
                fcntl.flock(f, fcntl.LOCK_EX)
            rc, out = self.remote(self.ubi.locked('rm -f %s' % self.ubi.PREV))
            self.assertNotEqual(rc, 0, setup)
            self.assertIn('REFUSED', out)
            self.assertTrue(os.path.exists(self.PREV), setup)

    def test_stage_tarball_never_removes_slotctls_staged_files(self):
        src = open(os.path.join(HERE, 'update_boot_ubi.py')).read()
        a = src.index('def stage_tarball')
        b = src.index('def live_volume_sha256')
        body = src[a:b]
        import re
        for m in re.finditer(r"rm -f[^\n]*", body):
            self.assertNotIn('INPLACE_TAR', m.group(0))
            self.assertNotIn('INPLACE_MARK', m.group(0))

    def test_concurrent_attempts_keep_their_own_staged_tar(self):
        ubi = self.ubi
        from techo5lib import Fail
        data = b'tarball'
        tmp = os.path.join(self.d.name, 'rel.tar.gz')
        open(tmp, 'wb').write(data)
        tar_info = {'path': tmp, 'sha256': 'f' * 64, 'size': len(data), 'unpacked': 1, 'release': 'r'}
        unit_info = {'booted': 'a', 'running': 1}
        second = []
        real_run = subprocess.run

        def fix(cmd):
            u = ubi
            return cmd.replace(u.UPDATE_LOCK, self.ul).replace(u.GATE, self.gate).replace(u.STORE, self.store).replace(
                '-le %d' % u.LOCK_WAIT, '-le 2')

        def run(argv, **kw):
            return real_run(['sh', '-c', fix(argv[-1])], input=kw.get('input'), stdin=kw.get('stdin'),
                            capture_output=True, text=kw.get('text'))

        def remote(cmd):
            if cmd.startswith('sha256sum <') and not second:
                # a second, lock-respecting attempt uploads its own tar before the first one's hash is read
                tok = ubi.INCOMING_TAR[:-7] + '.999.abcdefabcdef.tar.gz'
                r = run(['ssh', ubi.locked('cat > %s' % tok)], input=b'second')
                self.assertEqual(r.returncode, 0)
                second.append(fix(tok))
                return 0, 'bad'
            return self.remote(cmd)
        orig = ubi.subprocess.run
        ubi.subprocess.run = run
        self.addCleanup(setattr, ubi.subprocess, 'run', orig)
        with self.assertRaises(Fail):
            ubi.stage_tarball(['ssh'], remote, tar_info, unit_info, b'#!/bin/sh\n')
        self.assertTrue(os.path.exists(second[0]), 'the second attempt\'s tar must survive')
        self.assertEqual(open(second[0], 'rb').read(), b'second')
        left = [n for n in os.listdir(os.path.join(self.store, 'incoming')) if n.startswith('techo5-stage')]
        # the first attempt's own file is gone; a pre-existing fixed-name file and the second attempt's stay
        self.assertEqual(sorted(left), ['techo5-stage.999.abcdefabcdef.tar.gz', 'techo5-stage.tar.gz'])

    def sweep_setup(self):
        inc = os.path.join(self.store, 'incoming')
        hx = 'abcdef012345'
        names = {'old': 'techo5-stage.123.' + hx + '.tar.gz', 'oldfixed': 'techo5-stage.tar.gz', 'fresh': 'techo5-stage.77.' + hx + '.tar.gz',
                 'odd': 'techo5-stage.12.zzzz.tar.gz', 'other': 'unrelated.bin', 'own': 'techo5-stage.5.' + hx + '.tar.gz'}
        paths = {k: os.path.join(inc, v) for k, v in names.items()}
        for k, p in paths.items():
            open(p, 'w').write('x')
        old = time.time() - 2 * 3600
        for k in ('old', 'oldfixed', 'odd', 'other', 'own'):
            os.utime(paths[k], (old, old))
        prev_old = self.PREV + '.tmp.9.' + hx
        prev_new = self.PREV + '.tmp.8.' + hx
        for p in (prev_old, prev_new):
            open(p, 'w').write('x')
        os.utime(prev_old, (old, old))
        return paths, prev_old, prev_new

    def run_sweeps(self, paths):
        u = self.ubi
        a = u.sweep_stale(self.remote, u.INCOMING_DIR, u.STAGE_RX,
                          paths['own'].replace(self.store, u.STORE))
        b = u.sweep_stale(self.remote, u.STORE, r'^boot_b-prev\.img\.tmp\.[0-9]+\.[0-9a-f]{12}$', 'none')
        return a and b

    def test_sweep_removes_only_old_matching_attempt_files(self):
        paths, prev_old, prev_new = self.sweep_setup()
        self.assertTrue(self.run_sweeps(paths))
        self.assertFalse(os.path.exists(paths['old']))
        self.assertFalse(os.path.exists(paths['oldfixed']))
        self.assertFalse(os.path.exists(prev_old))
        for k in ('fresh', 'odd', 'other', 'own'):
            self.assertTrue(os.path.exists(paths[k]), k)
        self.assertTrue(os.path.exists(prev_new))
        for p in (self.INPLACE_TAR, self.INPLACE_MARK, self.PREV):
            self.assertTrue(os.path.exists(p), p)

    def test_sweep_skipped_under_the_gate_or_a_held_lock(self):
        paths, prev_old, prev_new = self.sweep_setup()
        open(self.gate, 'w').close()
        self.assertFalse(self.run_sweeps(paths))
        os.unlink(self.gate)
        f = open(self.ul, 'a+')
        self.addCleanup(f.close)
        fcntl.flock(f, fcntl.LOCK_EX)
        self.assertFalse(self.run_sweeps(paths))
        for p in list(paths.values()) + [prev_old, prev_new]:
            self.assertTrue(os.path.exists(p), p)

    def test_concurrent_attempts_keep_their_own_helper_slotctl(self):
        ubi = self.ubi
        from techo5lib import Fail
        tmp = os.path.join(self.d.name, 'rel.tar.gz')
        open(tmp, 'wb').write(b'tarball')
        import hashlib
        tar_info = {'path': tmp, 'sha256': hashlib.sha256(b'tarball').hexdigest(), 'size': 7, 'unpacked': 1,
                    'release': 'r'}
        unit_info = {'booted': 'a', 'running': 1}
        real_run = subprocess.run
        other = []
        stage_dir = os.path.join(self.d.name, 'run')
        os.makedirs(stage_dir)

        def fix(cmd):
            return cmd.replace(ubi.UPDATE_LOCK, self.ul).replace(ubi.GATE, self.gate).replace(
                ubi.STORE, self.store).replace(ubi.STAGE, stage_dir).replace('-le %d' % ubi.LOCK_WAIT, '-le 2')

        def run(argv, **kw):
            return real_run(['sh', '-c', fix(argv[-1])], input=kw.get('input'), stdin=kw.get('stdin'),
                            capture_output=True, text=kw.get('text'))

        def remote(cmd):
            if cmd.startswith('sha256sum <') and ubi.STAGE_SLOTCTL in cmd and not other:
                p = ubi.STAGE_SLOTCTL + '.999.abcdefabcdef'
                self.assertEqual(run(['ssh', 'cat > %s' % p], input=b'second helper').returncode, 0)
                other.append(fix(p))
            return self.remote(fix(cmd))
        ubi.subprocess.run = run
        self.addCleanup(setattr, ubi.subprocess, 'run', real_run)
        with self.assertRaises(Fail):
            ubi.stage_tarball(['ssh'], remote, tar_info, unit_info, b'my helper')
        self.assertTrue(os.path.exists(other[0]), "the second attempt's helper must survive")
        self.assertEqual(open(other[0], 'rb').read(), b'second helper')
        self.assertEqual([n for n in os.listdir(stage_dir) if n != os.path.basename(other[0])], [])

    def test_a_refused_staging_write_reports_the_reason(self):
        ubi = self.ubi
        open(self.gate, 'w').close()
        pre = ubi.LOCKED.replace(ubi.UPDATE_LOCK, self.ul).replace(ubi.GATE, self.gate)
        r = subprocess.run(['sh', '-c', pre + 'cat > %s.tmp' % self.PREV], input=b'x', capture_output=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('migrating-618', ubi.refusal(r, 'default'))
        self.assertEqual(ubi.refusal(subprocess.CompletedProcess([], 1, b'', b''), 'default'), 'default')
        self.assertIn('refusal(r', open(os.path.join(HERE, 'update_boot_ubi.py')).read())


def ubi_const(name):
    import update_boot_ubi as ubi
    return getattr(ubi, name)


if __name__ == '__main__':
    unittest.main()
