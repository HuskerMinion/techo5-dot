"""Host tests for the Echo Dot 4 (brownie) 6.18 image-slot boot side: slotctl in image mode (INSTALLER-618 6.2,
10.3a, 10.5, 10.6) (the init's tests are in the techo5 repo, tools/test_brownie618_init.py). Everything runs against fake stores in a
temporary directory; mount, ubiblock and losetup are PATH fakes that only log. Nothing here mounts anything.
Run: python3 -m unittest tools/test_brownie618_boot.py"""
import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SLOTCTL = os.path.join(HERE, 'linux', 'rootfs', 'usr', 'local', 'sbin', 'slotctl')
BOOT_SH = os.path.join(HERE, 'linux', 'rootfs-brownie618', 'etc', 'techo5', 'boot.sh')
TXN = 'u1'


def other(s):
    return 'b' if s == 'a' else 'a'


def image(slot, seed=''):
    return b'hsqs' + (slot + seed).encode() * 64


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Env:
    """A fake image-mode store. Slot a's image is slots/a.img, slot b's is the file named by SLOT_B_DEV."""

    def __init__(self, tmp):
        self.tmp = tmp
        self.store = os.path.join(tmp, 'store')
        self.snap = os.path.join(tmp, 'snap')
        self.fakes = os.path.join(tmp, 'fakes')
        self.bdev = os.path.join(tmp, 'bdev')
        self.slotfile = os.path.join(tmp, 'slot')
        self.abi = os.path.join(tmp, 'abi')
        for d in (self.store + '/slots', self.snap, self.fakes):
            os.makedirs(d)
        open(os.path.join(self.store, '.techo5-store'), 'w').close()
        self.put('slot-volumes-618', 'system_b')
        open(self.abi, 'w').write('T5_KERNEL_ABI=5\n')
        with open(os.path.join(self.fakes, 'sync'), 'w') as f:
            f.write('#!/bin/sh\nn=$(cat "$T5_SNAP/n" 2>/dev/null || echo 0); n=$((n+1)); echo $n > "$T5_SNAP/n"\n'
                    'cp -a "$T5_STORE" "$T5_SNAP/s$n"\n')
        os.chmod(os.path.join(self.fakes, 'sync'), 0o755)
        self.osrelease = os.path.join(tmp, 'osrelease')
        open(self.osrelease, 'w').write('6.18.56-mt8512\n')
        self.nolo = os.path.join(tmp, 'nolo')
        os.makedirs(self.nolo)
        with open(os.path.join(self.nolo, 'losetup'), 'w') as f:
            f.write('#!/bin/sh\nexit 1\n')   # no loop device can be allocated: the hash-only case
        os.chmod(os.path.join(self.nolo, 'losetup'), 0o755)
        self.booted('b')

    def env(self, snap=False):
        e = dict(os.environ, SLOT_FILE=self.slotfile, SLOT_B_DEV=self.bdev, ABI_FILE=self.abi, OSRELEASE_FILE=self.osrelease,
                 T5_STORE=self.store, T5_SNAP=self.snap)
        if snap:
            e['PATH'] = self.fakes + ':' + e['PATH']
        e['PATH'] = self.nolo + ':' + e['PATH']
        return e

    def proven(self, slot='a'):
        """Make slot's image mountable with an identity-passing tree (loop device or ubiblock node available)."""
        if not hasattr(self, 'mounts'):
            self.mounts = MountEnv(self)
        if slot == 'a':
            make_tree(self.store + '/slots/a.img.tree')
        else:
            open(self.bdev + '.blk', 'w').close()
            make_tree(self.bdev + '.blk.tree')
        return self.mounts

    def put(self, name, text):
        p = os.path.join(self.store, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, 'w').write(text + '\n')

    def get(self, name):
        try:
            return open(os.path.join(self.store, name)).read().strip()
        except OSError:
            return None

    def booted(self, s):
        open(self.slotfile, 'w').write(s + '\n')

    def write_image(self, slot, data):
        p = os.path.join(self.store, 'slots', 'a.img') if slot == 'a' else self.bdev
        with open(p, 'wb') as f:
            f.write(data)
            if slot == 'b':
                f.write(b'STALE' * 20)  # the volume's tail past the image is stale bytes, never hashed

    def write_meta(self, slot, data, **kw):
        kw = dict(dict(release='r1', key='arm64-brownie618', min_kernel_abi='1', image_sha256=sha(data),
                       image_size=str(len(data)), installed_at='1'), **kw)
        self.put('slots/%s.meta' % slot, '\n'.join('%s=%s' % kv for kv in kw.items() if kv[1] is not None))

    def slot(self, slot, state, seed='', **meta):
        data = image(slot, seed)
        self.write_image(slot, data)
        self.write_meta(slot, data, **meta)
        if state is not None:
            self.put('slots/%s.state' % slot, state)
        return data

    def txn(self, slot, stage, data, tid=TXN):
        self.put('update-618/txn', 'id=%s\nslot=%s\ndigest=%s\nsize=%d\nstage=%s' % (tid, slot, sha(data), len(data), stage))

    def dump(self):
        # every record; the two lock files (empty, no record) come with the first command that takes them
        out = {}
        for root, _, files in os.walk(self.store):
            for f in files:
                p = os.path.join(root, f)
                if f in ('.update.lock', '.update.lock.boot') and os.path.getsize(p) == 0:
                    continue
                out[os.path.relpath(p, self.store)] = open(p, 'rb').read()
        return out

    def ctl(self, *args, snap=False):
        return subprocess.run(['sh', SLOTCTL, '-s', self.store, *args], env=self.env(snap), capture_output=True, text=True)

    def snapshots(self):
        n = int(open(os.path.join(self.snap, 'n')).read()) if os.path.exists(os.path.join(self.snap, 'n')) else 0
        return [os.path.join(self.snap, 's%d' % i) for i in range(1, n + 1)]

    def clear_snaps(self):
        shutil.rmtree(self.snap)
        os.makedirs(self.snap)


def read_dir(path):
    out = {}
    for root, _, files in os.walk(path):
        for f in files:
            p = os.path.join(root, f)
            out[os.path.relpath(p, path)] = open(p, 'rb').read()
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.e = Env(self.d.name)


class Reconcile(Base):
    """The rows of the 10.3a table the shell can see, for the target on either side (a is a file, b a volume)."""

    def build(self, y, ystate, stage, active, booted, ytxn=TXN, corrupt=False, psw=False):
        e = self.e
        x = other(y)
        e.slot(x, 'good')
        data = e.slot(y, ystate if ytxn is None else '%s txn=%s' % (ystate, ytxn) if ystate != 'none' else None)
        if ystate == 'none':
            os.remove(os.path.join(e.store, 'slots', y + '.meta'))
        if stage:
            e.txn(y, stage, data)
        if corrupt:
            e.write_image(y, image(y, 'other'))
        e.put('active', x if active == 'X' else y)
        e.booted(x if booted == 'X' else y)
        if psw:
            e.put('update-618/pending-switch', TXN)
        return x

    def row(self, expect, *a, **kw):
        y = kw.pop('y', 'a')
        self.setUp()
        self.build(y, *a, **kw)
        before = self.e.dump()
        r = self.e.ctl('reconcile')
        self.assertEqual(r.stdout.split()[:2], ['row', str(expect)], (a, kw, r.stdout, r.stderr))
        return before, r

    def same(self, before):
        self.assertEqual(before, self.e.dump())

    def test_rows_both_target_slots(self):
        for y in ('a', 'b'):
            with self.subTest(y=y):
                kw = dict(y=y)
                # row 0: steady state (also a leftover pending-switch is retired)
                b, _ = self.row(0, 'good', None, 'X', 'X', ytxn=None, **kw)
                self.same(b)
                self.row(0, 'bad', None, 'X', 'X', ytxn=None, psw=True, **kw)
                self.assertIsNone(self.e.get('update-618/pending-switch'))
                # row 1, 2, 3: before the trial
                b, _ = self.row(1, 'installing', 'installing', 'X', 'X', **kw)
                self.same(b)
                for st in ('staged', 'trial-set'):
                    b, _ = self.row(2, 'installing', st, 'X', 'X', **kw)
                    self.same(b)
                for ys in ('good', 'bad', 'none'):
                    self.row(3, ys, 'installing', 'X', 'X', **kw)
                    self.assertIsNone(self.e.get('update-618/txn'))
                # row 4: the explicit choice, nothing automatic
                for st in ('staged', 'trial-set', 'active-set'):
                    b, _ = self.row(4, 'trial 2', st, 'X', 'X', **kw)
                    self.same(b)
                # row 5 and 5a: not ours
                self.row(5, 'trial 2', None, 'X', 'X', ytxn=None, **kw)
                self.assertEqual(self.e.get('slots/%s.state' % y), 'installing')
                self.row(5, 'trial 2', 'staged', 'X', 'X', ytxn='other', **kw)
                self.assertEqual(self.e.get('slots/%s.state' % y), 'installing')
                b, _ = self.row('5a', 'installing', None, 'X', 'X', ytxn=None, **kw)
                self.same(b)
                b, _ = self.row('5a', 'installing', 'staged', 'X', 'X', ytxn='other', **kw)
                self.same(b)
                # row 6: the cancel committed, finish c3 and c4
                for ys in ('trial 2', 'installing'):
                    self.row(6, ys, 'cancelling', 'X', 'X', **kw)
                    self.assertEqual(self.e.get('slots/%s.state' % y).split()[0], 'installing')
                    self.assertIsNone(self.e.get('update-618/txn'))
                # row 7 and 8: armed (active=Y)
                for st in ('staged', 'trial-set'):
                    self.row(7, 'trial 2', st, 'Y', 'X', **kw)
                    self.assertIn('stage=active-set', self.e.get('update-618/txn'))
                b, _ = self.row(7, 'trial 2', 'active-set', 'Y', 'X', **kw)
                self.same(b)
                b, _ = self.row(8, 'trial 2', 'cancelling', 'Y', 'X', **kw)
                self.same(b)
                # row 9: failed trial retires the txn and the hint
                self.row(9, 'bad', 'active-set', 'X', 'X', psw=True, **kw)
                self.assertIsNone(self.e.get('update-618/txn'))
                self.assertIsNone(self.e.get('update-618/pending-switch'))
                # row 10: running trial, any cancel is void; row 11: committed
                self.row(10, 'trial 1', 'staged', 'Y', 'Y', **kw)
                self.assertIn('stage=active-set', self.e.get('update-618/txn'))
                self.row(11, 'good', 'active-set', 'Y', 'Y', psw=True, **kw)
                self.assertIsNone(self.e.get('update-618/txn'))
                self.assertIsNone(self.e.get('update-618/pending-switch'))
                # row 12: not verified, frozen (never touches X)
                self.row(12, 'trial 2', 'staged', 'X', 'X', corrupt=True, **kw)
                self.assertEqual(self.e.get('slots/%s.state' % y), 'installing')
                self.assertEqual(self.e.get('slots/%s.state' % other(y)), 'good')
                self.assertIsNone(self.e.get('update-618/txn'))
                self.row(12, 'trial 2', 'active-set', 'Y', 'X', corrupt=True, **kw)
                # row 13: nothing known, nothing changed, refused
                self.setUp()
                self.build(y, 'good', 'staged', 'Y', 'X')
                before = self.e.dump()
                r = self.e.ctl('reconcile')
                self.assertEqual(r.returncode, 2)
                self.assertTrue(r.stdout.startswith('row 13'))
                self.same(before)

    def test_leftover_aside_files_are_removed_in_steady_state(self):
        self.build('a', 'good', None, 'X', 'X', ytxn=None)
        self.e.put('slots/a.state.new', 'junk')
        self.e.put('update-618/txn.new', 'junk')
        self.assertEqual(self.e.ctl('reconcile').stdout.split()[:2], ['row', '0'])
        self.assertIsNone(self.e.get('slots/a.state.new'))
        self.assertIsNone(self.e.get('update-618/txn.new'))

    def test_old_orders_resolve(self):
        # draft 7's order (Y installing, no txn) and the pre-draft-7 order (state ahead of the stage) never wedge
        self.build('a', 'installing', None, 'X', 'X', ytxn=None)
        self.assertEqual(self.e.ctl('reconcile').stdout.split()[:2], ['row', '5a'])
        self.build('a', 'trial 2', 'staged', 'X', 'X', ytxn=None)  # trial state without the token
        self.assertEqual(self.e.ctl('reconcile').stdout.split()[:2], ['row', '5'])
        self.assertEqual(self.e.get('slots/a.state'), 'installing')


class UpdateOrder(Base):
    """Run the real slotctl steps of one update with a sync that snapshots the store: every snapshot is one cut."""

    def setup_update(self):
        e = self.e
        e.slot('b', 'good')
        e.put('active', 'b')
        e.put('tries', '0 healthy')
        e.booted('b')
        self.data = image('a', 'new')
        e.proven()
        e.write_image('a', self.data)  # w3: the image bytes are on userdata (checkpoints are echod's)
        return sha(self.data), str(len(self.data))

    def rows_of(self, snaps, booted):
        rows = []
        for s in snaps:
            tmp = tempfile.mkdtemp(dir=self.d.name)
            store = os.path.join(tmp, 'store')
            shutil.copytree(s, store)
            sf = os.path.join(tmp, 'slot')
            open(sf, 'w').write(booted + '\n')
            r = subprocess.run(['sh', SLOTCTL, '-s', store, 'reconcile'], env=dict(self.e.env(), SLOT_FILE=sf),
                               capture_output=True, text=True)
            rows.append(r.stdout.split()[1] if r.stdout.startswith('row') else r.stdout + r.stderr)
        out = []
        for x in rows:
            if not out or out[-1] != x:
                out.append(x)
        return out

    def check_stage_not_behind(self, snaps):
        rank = {'installing': 1, 'staged': 2, 'trial-set': 3, 'active-set': 4, 'cancelling': 5}
        for s in snaps:
            files = read_dir(s)
            txn = files.get('update-618/txn')
            if txn is None:
                continue
            stage = [l.split('=')[1] for l in txn.decode().split() if l.startswith('stage=')][0]
            for slot in 'ab':
                st = files.get('slots/%s.state' % slot, b'').decode()
                if 'txn=' + TXN not in st:
                    continue
                need = 3 if st.startswith('trial') else 1
                self.assertGreaterEqual(rank[stage], need, (s, stage, st))
            if files['active'].decode().strip() == 'a':
                self.assertGreaterEqual(rank[stage], 4, (s, stage))

    def test_every_cut_of_one_update_has_a_row_and_the_stage_is_never_behind(self):
        e = self.e
        digest, size = self.setup_update()
        e.clear_snaps()
        run = lambda *a: self.assertEqual(e.ctl(*a, snap=True).returncode, 0, a)
        run('txn-begin', 'a', digest, size, TXN)                     # w1, w2
        run('meta-write', 'a', 'r2', '1')                            # w4
        run('txn-stage', 'staged')                                   # w5
        run('trial-set', 'a')                                        # w6, w7
        run('resume')                                                # w8, w9 and the hint removal
        pre = e.snapshots()
        self.check_stage_not_behind(pre)
        # w1 -> row 3, w2/w4 -> row 1, w5/w6 -> row 2, w7/w8 -> row 4, w9 -> row 7
        self.assertEqual(self.rows_of(pre, 'b'), ['3', '1', '2', '4', '7'])
        # reboot into a: the init's `next` takes a try, the daemon commits, boot.sh writes tries, retire
        e.clear_snaps()
        e.booted('a')
        self.assertEqual(e.ctl('next', snap=True).stdout.strip(), 'a')
        self.assertEqual(e.get('slots/a.state'), 'trial 1 txn=' + TXN)
        run('commit')                                                # w10
        e.put('tries', '0 healthy')                                  # w11 (boot.sh)
        run('retire')                                                # w12, w13
        post = e.snapshots()
        self.check_stage_not_behind(post)
        self.assertEqual(self.rows_of(post, 'a'), ['10', '11', '0'])
        self.assertEqual(e.get('slots/a.state'), 'good')
        self.assertIsNone(e.get('update-618/txn'))
        # the .meta was synced before the state left installing
        self.assertTrue(os.path.exists(os.path.join(e.store, 'slots', 'a.meta')))

    def test_meta_is_written_before_the_state_and_only_for_the_verified_image(self):
        e = self.e
        digest, size = self.setup_update()
        self.assertEqual(e.ctl('txn-begin', 'a', digest, size, TXN).returncode, 0)
        e.write_image('a', image('a', 'torn'))  # bytes that do not hash to the transaction
        r = e.ctl('meta-write', 'a', 'r2', '1')
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(e.store, 'slots', 'a.meta')))
        # staged and trial-set are refused without a verified .meta
        self.assertNotEqual(e.ctl('txn-stage', 'staged').returncode, 0)
        self.assertNotEqual(e.ctl('trial-set', 'a').returncode, 0)
        self.assertEqual(e.get('slots/a.state'), 'installing txn=' + TXN)

    def test_a_cut_update_resumes_from_each_prefix(self):
        e = self.e
        digest, size = self.setup_update()
        self.assertEqual(e.ctl('txn-begin', 'a', digest, size, TXN).returncode, 0)
        r = e.ctl('txn-begin', 'a', digest, size, TXN)
        self.assertIn('resuming', r.stdout)
        self.assertEqual(e.ctl('meta-write', 'a', 'r2', '1').returncode, 0)
        self.assertEqual(e.ctl('txn-stage', 'staged').returncode, 0)
        self.assertEqual(e.ctl('trial-set', 'a').returncode, 0)
        self.assertEqual(e.ctl('trial-set', 'a').returncode, 0)  # again after a cut at w7: idempotent
        # a second update while one is pending is refused and changes nothing
        before = e.dump()
        self.assertNotEqual(e.ctl('txn-begin', 'a', digest, size, 'u2').returncode, 0)
        self.assertEqual(before, e.dump())

    def test_next_with_active_good_and_a_trial_only_writes_the_hint(self):
        # the reproduced case: active b good, a trial 2, however many times next runs
        e = self.e
        digest, size = self.setup_update()
        for args in (('txn-begin', 'a', digest, size, TXN), ('meta-write', 'a', 'r2', '1'), ('txn-stage', 'staged'),
                     ('trial-set', 'a')):
            self.assertEqual(e.ctl(*args).returncode, 0, args)
        for _ in range(3):
            r = e.ctl('next')
            self.assertEqual(r.stdout.strip(), 'b')
        self.assertEqual(e.get('slots/a.state'), 'trial 2 txn=' + TXN)
        self.assertEqual(e.get('active'), 'b')
        self.assertEqual(e.get('update-618/pending-switch'), TXN)
        # without a transaction there is no hint at all
        os.remove(os.path.join(e.store, 'update-618', 'txn'))
        os.remove(os.path.join(e.store, 'update-618', 'pending-switch'))
        self.assertEqual(e.ctl('next').stdout.strip(), 'b')
        self.assertIsNone(e.get('update-618/pending-switch'))
        self.assertEqual(e.get('slots/a.state'), 'trial 2 txn=' + TXN)

    def test_next_never_boots_a_slot_without_meta_or_an_installing_one(self):
        e = self.e
        e.slot('b', 'good')
        e.slot('a', 'good')
        os.remove(os.path.join(e.store, 'slots', 'a.meta'))  # the legacy 4.9 slot a
        e.put('active', 'a')
        r = e.ctl('next')
        self.assertEqual(r.stdout.strip(), 'b')
        self.assertEqual(e.get('active'), 'b')
        e.put('slots/b.state', 'installing txn=x')
        e.put('active', 'b')
        self.assertNotEqual(e.ctl('next').returncode, 0)

    def cancel_setup(self):
        e = self.e
        digest, size = self.setup_update()
        for args in (('txn-begin', 'a', digest, size, TXN), ('meta-write', 'a', 'r2', '1'), ('txn-stage', 'staged'),
                     ('trial-set', 'a')):
            self.assertEqual(e.ctl(*args).returncode, 0, args)

    def test_cancel_disarms_first_commits_at_cancelling_and_c1_equals_a_w8_cut(self):
        e = self.e
        self.cancel_setup()
        e.clear_snaps()
        self.assertEqual(e.ctl('resume', snap=True).returncode, 0)
        resume_snaps = e.snapshots()
        w8 = read_dir(resume_snaps[0])          # txn active-set, active still b
        self.assertEqual(w8['active'], b'b\n')
        self.assertIn(b'stage=active-set', w8['update-618/txn'])
        e.clear_snaps()
        r = e.ctl('cancel', snap=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        snaps = e.snapshots()
        c1 = read_dir(snaps[0])
        # c1 alone is identical to the w8-only store: nothing in the store tells a half cancel from a half resume
        self.assertEqual({k: v for k, v in c1.items() if k != 'update-618/pending-switch'},
                         {k: v for k, v in w8.items() if k != 'update-618/pending-switch'})
        self.assertEqual(self.rows_of_list(snaps), ['4', '6', '5a'])
        self.assertEqual(e.get('active'), 'b')
        self.assertEqual(e.get('slots/a.state'), 'installing txn=' + TXN)
        self.assertIsNone(e.get('update-618/txn'))

    def rows_of_list(self, snaps):
        return UpdateOrder.rows_of(self, snaps, 'b')

    def test_cancel_after_c2_cannot_be_resumed_and_a_running_y_is_never_cancelled(self):
        e = self.e
        self.cancel_setup()
        self.assertEqual(e.ctl('resume').returncode, 0)
        # a cut after c2 (cancelling written, active b): reconcile finishes c3 and c4; resume is then refused
        e.put('update-618/txn', open(os.path.join(e.store, 'update-618', 'txn')).read().replace('active-set', 'cancelling').strip())
        e.put('active', 'b')
        self.assertEqual(e.ctl('reconcile').stdout.split()[:2], ['row', '6'])
        self.assertNotEqual(e.ctl('resume').returncode, 0)
        # a stale record on a running Y: cancel refuses and Y is not demoted
        self.setUp()
        e = self.e
        self.cancel_setup()
        self.assertEqual(e.ctl('resume').returncode, 0)
        e.booted('a')
        before = e.dump()
        self.assertNotEqual(e.ctl('cancel').returncode, 0)
        self.assertEqual(before, e.dump())

    def test_resume_and_cancel_choices_from_row_4(self):
        e = self.e
        self.cancel_setup()
        self.assertEqual(e.ctl('resume').returncode, 0)
        self.assertEqual(e.get('active'), 'a')
        self.assertIsNone(e.get('update-618/pending-switch'))
        self.assertEqual(e.get('slots/a.state'), 'trial 2 txn=' + TXN)


class The49Kernel(Base):
    """A 4.9 boot image built from this tree meets the 6.18 marker while a unit goes back to 4.9 (after boot-written) or was
    cut while moving: slot a is the 4.9 tree with no .meta, b still an image. It must do what the old slotctl did."""

    def returned(self, kernel):
        open(self.e.osrelease, 'w').write(kernel + '\n')
        self.e.slot('b', 'good')
        self.e.put('slots/a.state', 'good')
        self.e.put('active', 'a')
        for f in ('sbin/init', 'usr/local/bin/echod', 'etc/techo5/boot.sh', 'etc/inittab'):
            self.e.put('slots/a/' + f, 'x')

    def test_next_boots_the_tree_in_slot_a(self):
        self.returned('4.9.77+')
        before = self.e.dump()
        r = self.e.ctl('next')
        self.assertEqual((r.returncode, r.stdout), (0, 'a\n'), r.stderr)
        self.assertEqual(self.e.dump(), before)

    def test_618_still_falls_back_to_b(self):
        self.returned('6.18.56-mt8512')
        self.assertEqual(self.e.ctl('next').stdout, 'b\n')
        self.assertEqual(self.e.get('active'), 'b')

    def test_image_commands_are_refused_on_49(self):
        self.returned('4.9.77+')
        before = self.e.dump()
        for c in ('retire', 'cancel', 'resume', 'return49'):
            self.assertNotEqual(self.e.ctl(c).returncode, 0, c)
        self.assertEqual(self.e.dump(), before)


class RollbackSwitch(Base):
    def stores(self):
        e = self.e
        e.slot('b', 'good')
        e.put('active', 'b')
        e.booted('b')

    def refused(self, *args):
        before = self.e.dump()
        r = self.e.ctl(*args)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertEqual(before, self.e.dump(), 'records must be byte-identical after a refusal')

    def test_rollback_to_a_legacy_slot_a_is_refused_and_b_is_not_marked_bad(self):
        self.stores()
        self.e.put('slots/a.state', 'good')       # the 4.9 tree: no .meta, no image
        os.makedirs(os.path.join(self.e.store, 'slots', 'a', 'sbin'))
        self.refused('rollback')

    def test_rollback_with_a_on_trial_is_refused(self):
        self.stores()
        self.e.slot('a', 'trial 2 txn=' + TXN)    # the cut after the trial sync, before active
        self.refused('rollback')

    def test_rollback_during_a_pending_switch_is_refused(self):
        self.stores()
        data = self.e.slot('a', 'good')
        self.e.txn('a', 'staged', data)
        self.refused('rollback')
        os.remove(os.path.join(self.e.store, 'update-618', 'txn'))
        self.e.put('update-618/pending-switch', TXN)
        self.refused('rollback')

    def test_rollback_to_an_image_that_fails_identity_is_refused(self):
        self.stores()
        self.e.slot('a', 'good', key='arm64-brownie')
        self.refused('rollback')
        self.e.slot('a', 'good', min_kernel_abi='99')
        self.refused('rollback')
        self.e.slot('a', 'good')
        self.e.write_image('a', b'xxxx' + b'\0' * 100)  # not SquashFS, size differs
        self.refused('rollback')

    def test_rollback_to_a_good_image_marks_the_running_slot_bad(self):
        self.stores()
        self.e.slot('a', 'good')
        self.e.proven()
        r = self.e.ctl('rollback')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.e.get('slots/b.state'), 'bad')
        self.assertEqual(self.e.get('active'), 'a')

    def test_rollback_to_a_legacy_slot_is_allowed_only_under_the_return_phase(self):
        self.stores()
        self.e.put('slots/a.state', 'good')
        self.e.put('return-49/phase', 'requested')
        self.assertEqual(self.e.ctl('rollback').returncode, 0)

    def test_switch_checks_before_changing(self):
        self.stores()
        self.e.proven()
        self.e.slot('a', 'installing txn=x')
        self.refused('switch', 'a')
        self.e.put('slots/a.state', 'bad')
        self.refused('switch', 'a')
        self.e.slot('a', 'good', image_sha256='0' * 64)
        self.e.put('slots/a.state', 'trial 2')
        self.refused('switch', 'a')                 # a trial slot is hashed
        self.e.slot('a', 'trial 2')
        self.assertEqual(self.e.ctl('switch', 'a').returncode, 0)
        self.assertEqual(self.e.get('active'), 'a')

    def test_switch_is_blocked_by_a_pending_switch(self):
        self.stores()
        data = self.e.slot('a', 'trial 2 txn=' + TXN)
        self.e.txn('a', 'trial-set', data)
        self.refused('switch', 'a')


class Install(Base):
    """Tree stores keep the exact old cmd_install: same output, same end state, same sync points as before image mode (OLD)."""
    OLD = '4d0e580'         # the last slotctl without image mode

    def tree_store(self, name, bad):
        import tarfile
        tmp = tempfile.mkdtemp(dir=self.d.name, prefix=name)
        store = os.path.join(tmp, 'store')
        os.makedirs(store + '/slots/a')
        open(store + '/.techo5-store', 'w').close()
        open(store + '/active', 'w').write('a\n')
        open(store + '/slots/a.state', 'w').write('good\n')
        req = ('sbin/init', 'usr/local/bin/echod', 'etc/techo5/boot.sh', 'etc/inittab')
        for f in req:
            os.makedirs(os.path.dirname(os.path.join(store, 'slots', 'a', f)), exist_ok=True)
            open(os.path.join(store, 'slots', 'a', f), 'w').write('x')
        tar = os.path.join(tmp, 'r.tar.gz')
        if bad == 'corrupt':
            open(tar, 'wb').write(b'not a tarball')
        else:
            with tarfile.open(tar, 'w:gz') as tf:
                for f in req:
                    if bad == 'incomplete' and f == 'etc/inittab':
                        continue
                    p = os.path.join(tmp, 'f')
                    open(p, 'w').write('y')
                    tf.add(p, './' + f)
        slotfile = os.path.join(tmp, 'slotfile')
        open(slotfile, 'w').write('a\n')
        return store, tar, slotfile

    def run_old_and_new(self, bad, *extra):
        old = os.path.join(self.d.name, 'slotctl-old')
        got = subprocess.run(['git', 'show', self.OLD + ':tools/linux/rootfs/usr/local/sbin/slotctl'], cwd=HERE,
                             capture_output=True, text=True)
        if got.returncode != 0:
            self.skipTest('commit %s is not in this checkout' % self.OLD)
        src = got.stdout
        open(old, 'w').write(src)
        res = []
        for name, script in (('old', old), ('new', SLOTCTL)):
            store, tar, slotfile = self.tree_store(name, bad)
            snap = tempfile.mkdtemp(dir=self.d.name, prefix='snap-')
            env = dict(os.environ, SLOT_FILE=slotfile, T5_STORE=store, T5_SNAP=snap,
                       PATH=self.e.fakes + ':' + os.environ['PATH'])
            r = subprocess.run(['sh', script, '-s', store, 'install', tar, *extra], env=env, capture_output=True, text=True)
            n = int(open(os.path.join(snap, 'n')).read()) if os.path.exists(os.path.join(snap, 'n')) else 0
            seq = [read_dir(os.path.join(snap, 's%d' % i)) for i in range(1, n + 1)]
            res.append((r.returncode, r.stdout.replace(store, 'S').replace(tar, 'T'),
                        r.stderr.replace(store, 'S').replace(tar, 'T'), read_dir(store), seq))
        return res

    def test_tree_store_install_is_unchanged(self):
        for bad in (None, 'corrupt', 'incomplete'):
            for extra in ((), ('--keep-active',)):
                old, new = self.run_old_and_new(bad, *extra)
                self.assertEqual(old, new, (bad, extra))
                if bad is None:
                    self.assertEqual(new[3]['slots/b.state'], b'trial 2\n')
                else:
                    self.assertNotEqual(new[0], 0)
                    self.assertNotIn('slots/b.state', new[3])

    def test_an_image_mode_store_refuses_tarball_install_and_inplace(self):
        self.e.slot('b', 'good')
        self.e.put('active', 'b')
        for args in (('install', '/nonexistent.tar.gz'), ('inplace', '/nonexistent.tar.gz')):
            self.assertNotEqual(self.e.ctl(*args).returncode, 0)
        self.assertEqual(self.e.ctl('inplace-apply').returncode, 0)


class FixRound1(Base):
    def begin_args(self, tag='new'):
        data = image('a', tag)
        self.e.write_image('a', data)
        return sha(data), str(len(data))

    def base(self):
        e = self.e
        e.slot('b', 'good')
        e.put('active', 'b')
        e.booted('b')

    def test_commit_drops_the_transaction_token(self):
        e = self.e
        e.proven()
        digest, size = self.begin_args()
        self.base()
        for args in (('txn-begin', 'a', digest, size, TXN), ('meta-write', 'a', 'r2', '1'), ('txn-stage', 'staged'),
                     ('trial-set', 'a'), ('resume',)):
            self.assertEqual(e.ctl(*args).returncode, 0, args)
        e.booted('a')
        self.assertEqual(e.ctl('commit').returncode, 0)
        self.assertEqual(e.get('slots/a.state'), 'good')
        self.assertEqual(e.ctl('reconcile').stdout.split()[:2], ['row', '11'])
        self.assertIsNone(e.get('update-618/txn'))

    def test_cancel_of_a_cut_download_frees_the_slot_for_a_new_release(self):
        e = self.e
        digest, size = self.begin_args()
        self.base()
        self.assertEqual(e.ctl('txn-begin', 'a', digest, size, TXN).returncode, 0)
        self.assertEqual(e.ctl('reconcile').stdout.split()[:2], ['row', '1'])
        d2, s2 = self.begin_args('newer')
        self.assertNotEqual(e.ctl('txn-begin', 'a', d2, s2, 'u2').returncode, 0)   # no dead end hidden: still refused...
        r = e.ctl('cancel')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(e.get('update-618/txn'))
        self.assertEqual(e.get('slots/a.state'), 'installing txn=' + TXN)
        self.assertEqual(e.ctl('reconcile').stdout.split()[:2], ['row', '5a'])
        self.assertEqual(e.ctl('txn-begin', 'a', d2, s2, 'u2').returncode, 0)     # ...until the cancel
        self.assertIn('id=u2', e.get('update-618/txn'))

    def booted_y(self, stage, **meta):
        e = self.e
        e.slot('b', 'good')
        data = e.slot('a', 'good txn=' + TXN, **meta)
        e.txn('a', stage, data)
        e.put('active', 'a')
        e.booted('a')

    def test_a_running_y_with_a_bad_meta_is_never_demoted(self):
        e = self.e
        self.booted_y('installing', image_sha256='1' * 64)
        r = e.ctl('reconcile')
        self.assertEqual(r.stdout.split()[:2], ['row', '3'], r.stdout + r.stderr)
        self.assertIsNone(e.get('update-618/txn'))
        self.assertEqual(e.get('slots/a.state'), 'good txn=' + TXN)
        self.setUp()
        e = self.e
        self.booted_y('staged', image_sha256='1' * 64)
        before = e.dump()
        r = e.ctl('reconcile')
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.stdout.startswith('row 13'))
        self.assertEqual(before, e.dump())

    def test_switch_and_rollback_are_blocked_while_a_download_transaction_exists(self):
        e = self.e
        digest, size = self.begin_args()
        self.base()
        e.slot('a', 'good')
        e.txn('a', 'installing', image('a'))
        before = e.dump()
        self.assertNotEqual(e.ctl('switch', 'b').returncode, 0)
        self.assertNotEqual(e.ctl('rollback').returncode, 0)
        self.assertEqual(before, e.dump())

    def test_txn_begin_is_refused_by_the_gate_and_the_choice_record(self):
        e = self.e
        digest, size = self.begin_args()
        self.base()
        for name in ('migrating-618', 'chose-4.9'):
            e.put(name, 'x')
            before = e.dump()
            r = e.ctl('txn-begin', 'a', digest, size, TXN)
            self.assertNotEqual(r.returncode, 0, name)
            self.assertEqual(before, e.dump(), name)
            os.remove(os.path.join(e.store, name))
        self.assertEqual(e.ctl('txn-begin', 'a', digest, size, TXN).returncode, 0)

    def test_reconcile_on_a_tree_store_is_the_usage_error_it_always_was(self):
        os.remove(os.path.join(self.e.store, 'slot-volumes-618'))
        r = self.e.ctl('reconcile')
        self.assertEqual(r.returncode, 1)
        self.assertIn('usage:', r.stdout)

    def test_retire_on_a_steady_store_is_quiet(self):
        self.base()
        r = self.e.ctl('retire')
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, '', ''))

    def test_an_unreadable_kernel_abi_fails_the_check(self):
        e = self.e
        e.slot('b', 'good')
        self.assertEqual(e.ctl('verify', 'b').returncode, 0)
        open(e.abi, 'w').write('garbage\n')
        self.assertNotEqual(e.ctl('verify', 'b').returncode, 0)
        os.remove(e.abi)
        self.assertNotEqual(e.ctl('verify', 'b').returncode, 0)

    def test_commit_refuses_when_the_kernel_abi_is_unknown_and_changes_nothing(self):
        e = self.e
        e.slot('b', 'trial 1')
        e.put('active', 'b')
        e.booted('b')
        for bad in ('missing', 'garbage'):
            if bad == 'missing':
                os.remove(e.abi)
            else:
                open(e.abi, 'w').write('garbage\n')
            before = e.dump()
            r = e.ctl('commit')
            self.assertNotEqual(r.returncode, 0, r.stdout)
            self.assertEqual(e.dump(), before)
        open(e.abi, 'w').write('T5_KERNEL_ABI=5\n')
        self.assertEqual(e.ctl('commit').returncode, 0)


class Return49(Base):
    """slotctl return49, the front end of the wireless way back: refuses without writing, else requested then armed"""

    FIT = b'FIT' * 100

    def setUp(self):
        super().setUp()
        self.tools = os.path.join(self.d.name, 'tools')
        open(self.tools, 'w').write('boot_b_writer\n')
        os.environ['RETURN_TOOLS_FILE'] = self.tools
        self.addCleanup(os.environ.pop, 'RETURN_TOOLS_FILE', None)

    def test_a_ramdisk_without_the_boot_b_writer_refuses_and_writes_nothing(self):
        for content in (None, 'other\n'):
            self.stage()
            if content is None:
                os.remove(self.tools)
            else:
                open(self.tools, 'w').write(content)
            before = self.e.dump()
            r = self.e.ctl('return49')
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('no boot_b writer', r.stderr)
            self.assertEqual(self.e.dump(), before)

    def stage(self, mode=None, gate='direction=return\nstate=active', fit=None, b='good', tree=None):
        e = self.e
        if b:
            e.slot('b', b)
        e.put('active', 'b')
        lst = b'x  y\n'
        open(os.path.join(e.store, 'return-49', 'tree.list'), 'wb').write(lst) if os.makedirs(os.path.join(e.store, 'return-49'), exist_ok=True) is None else None
        e.put('return-49/auth', 'id=t1\nfit_sha256=%s\nfit_size=%d\ntree_list_sha256=%s' % (sha(self.FIT), len(self.FIT), sha(lst) if tree is None else tree))
        open(os.path.join(e.store, 'return-49', 'fit.img'), 'wb').write(self.FIT if fit is None else fit)
        if gate:
            e.put('migrating-618', gate)
        if mode:
            e.put('return-49-mode', mode)

    def refused(self, why, **kw):
        self.stage(**kw)
        before = self.e.dump()
        r = self.e.ctl('return49')
        self.assertNotEqual(r.returncode, 0, why)
        self.assertEqual(self.e.dump(), before, why)
        return r

    def test_armed_after_requested_and_synced_each(self):
        self.stage()
        r = self.e.ctl('return49', snap=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.e.get('return-49/phase'), 'armed id=t1 entry=wireless')
        phases = [open(os.path.join(s, 'return-49/phase')).read().split(' ')[0] for s in self.e.snapshots() if os.path.exists(os.path.join(s, 'return-49/phase'))]
        self.assertEqual(phases, ['requested', 'armed'])

    def test_the_mode_file_is_read_first_and_nothing_is_written(self):
        r = self.refused('installer-only', mode='installer-only')
        self.assertIn('Use the TECHO5 installer on your computer', r.stderr)
        r = self.refused('usb-only', mode='usb-only', gate=None, fit=b'x')    # refused before any other check
        self.assertIn('full reinstall over USB', r.stderr)
        self.refused('mode key', mode='mode=usb-only id=x')
        for junk in ('id=t1\nmode=usb-only', 'id=t1\nmode=installer-only', 'junk', '', 'mode=', 'id=t1\nx=1'):
            self.refused('mode form %r' % junk, mode=junk)

    def test_other_refusals_write_nothing(self):
        self.refused('no gate', gate=None)
        self.refused('gate not active', gate='direction=return\nstate=staging')
        self.refused('gate is the move direction', gate='direction=move\nstate=active')
        self.refused('fit differs', fit=b'other')
        self.refused('tree list differs', tree='0' * 64)
        self.refused('b bad', b='bad')
        self.refused('b absent', b=None)
        self.stage()
        self.e.put('return-49/phase', 'armed id=t1 entry=wireless')
        before = self.e.dump()
        self.assertNotEqual(self.e.ctl('return49').returncode, 0)
        self.assertEqual(self.e.dump(), before)

    def test_a_pending_update_blocks_it(self):
        self.stage()
        self.e.txn('a', 'installing', image('a'))
        before = self.e.dump()
        self.assertNotEqual(self.e.ctl('return49').returncode, 0)
        self.assertEqual(self.e.dump(), before)

    def test_a_tree_store_is_refused(self):
        self.stage()
        os.remove(os.path.join(self.e.store, 'slot-volumes-618'))
        r = self.e.ctl('return49')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('image-mode', r.stderr)


class Shipped(unittest.TestCase):
    def test_scripts_parse(self):
        for p in (SLOTCTL, BOOT_SH):
            self.assertEqual(subprocess.run(['sh', '-n', p], capture_output=True).returncode, 0, p)

    def test_nothing_writes_the_moved_upper_directly(self):
        # 10.2: only the overlay writes the upper; no shipped script names a path under /.t5/upper except the init's setup
        for p in (SLOTCTL, BOOT_SH):
            self.assertNotIn('/.t5/upper', open(p).read(), p)

    def test_boot_sh_checks_the_commit_before_it_resets_the_tries(self):
        t = open(BOOT_SH).read()
        self.assertLess(t.index('if /usr/local/sbin/slotctl commit'), t.index('tries_set "0 healthy"'))
        self.assertIn('slot-volumes-618', t)

    def test_boot_sh_keeps_the_kernel_abi_across_its_run_remount(self):
        # the ramdisk's /run/techo5/kernel-abi is read BEFORE boot.sh mounts a fresh /run tmpfs, then written back into it
        t = open(BOOT_SH).read()
        read = t.index("KABI=$($BB cat /run/techo5/kernel-abi")
        mount = t.index("$BB mount -t tmpfs -o mode=0755 tmpfs /run")
        write = t.index('echo "$KABI" > /run/techo5/kernel-abi')
        self.assertLess(read, mount)
        self.assertLess(mount, write)
        self.assertIn('[ -n "$KABI" ] && echo "$KABI" > /run/techo5/kernel-abi', t)
        # the return tool list the ramdisk publishes survives the remount the same way
        r1 = t.index('RTOOLS=$($BB cat /run/techo5/return-tools')
        self.assertLess(r1, mount)
        self.assertLess(mount, t.index('echo "$RTOOLS" > /run/techo5/return-tools'))
        # and the part that does it works on a fake /run: read first, remount (the fake wipes the dir), write back
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            run = os.path.join(d, 'run')
            os.makedirs(os.path.join(run, 'techo5'))
            open(os.path.join(run, 'techo5', 'kernel-abi'), 'w').write('T5_KERNEL_ABI=7\n')
            snippet = t[read:t.index('\n', write)].replace('/run', run)
            snippet = snippet.replace('$BB mount -t tmpfs -o mode=0755 tmpfs %s 2>/dev/null' % run, 'rm -rf %s/techo5' % run)
            lines = [l for l in snippet.splitlines() if l.startswith(('KABI=', 'rm -rf', 'mkdir', '$BB mkdir', '[ -n "$KABI"'))]
            script = 'BB=\n' + '\n'.join(l.replace('$BB mkdir', 'mkdir') for l in lines)
            subprocess.run(['sh', '-c', script], check=True)
            self.assertEqual(open(os.path.join(run, 'techo5', 'kernel-abi')).read().strip(), 'T5_KERNEL_ABI=7')

ELF = bytes([0x7f, 0x45, 0x4c, 0x46, 2, 1, 1, 0]) + bytes(8) + bytes([2, 0, 0xb7, 0]) + bytes(40)


def make_tree(root, key='arm64-brownie618', elf=True):
    """A rootfs tree that passes the identity check (the one init-brownie's identity_ok makes)."""
    for d in ('etc/techo5', 'bin', 'usr/local/bin', 'sbin', '.t5/lower', '.t5/upper'):
        os.makedirs(os.path.join(root, d), exist_ok=True)
    open(os.path.join(root, 'etc/techo5/device.conf'), 'w').write('T5_ROOTFS_KEY=%s\nT5_MIN_KERNEL_ABI=1\n' % key)
    for f in ('bin/busybox.static', 'usr/local/bin/echod'):
        open(os.path.join(root, f), 'wb').write(ELF if elf else b'xx')
    open(os.path.join(root, 'sbin/init'), 'w').write('#!/bin/sh\n')
    os.chmod(os.path.join(root, 'sbin/init'), 0o755)
    open(os.path.join(root, 'etc/techo5/boot.sh'), 'w').write('x\n')


class MountEnv:
    """PATH fakes for losetup, mount and umount: losetup remembers which file a loop device holds; mount copies the
    tree named <file>.tree into the mount point (and fails when there is none)."""

    def __init__(self, env):
        self.dir = os.path.join(env.tmp, 'mfakes')
        os.makedirs(self.dir + '/map')
        self.log = os.path.join(env.tmp, 'mlog')
        scripts = {
            'losetup': 'echo "losetup $*" >> "$T5_MLOG"\nif [ "$1" = -f ]; then echo /dev/loop7; exit 0; fi\n'
                       'if [ "$1" = -r ]; then echo "$3" > "$T5_MAP/$(basename $2)"; exit 0; fi\nexit 0\n',
            'mount': 'echo "mount $*" >> "$T5_MLOG"\nfor a; do dev=$mp; mp=$a; done\n'
                     '[ -f "$T5_MAP/$(basename $dev)" ] && dev=$(cat "$T5_MAP/$(basename $dev)")\n'
                     '[ -d "$dev.tree" ] || exit 32\ncp -a "$dev.tree/." "$mp"\n: > "$T5_MAP/mounted"\n',
            'umount': 'echo "umount $*" >> "$T5_MLOG"\nrm -f "$T5_MAP/mounted"\nexit 0\n',
            # the kernel makes the node only when $T5_MAP/ubiblock-ok exists, and keeps a mounted one; mdev does nothing here
            'ubiblock': 'echo "ubiblock $*" >> "$T5_MLOG"\n[ -e "$T5_MAP/ubiblock-ok" ] || exit 1\n'
                        'case $1 in create) [ -e "$T5_MAP/ubiblock-nonode" ] || : > "$SLOT_B_BLK";; remove) [ ! -e "$T5_MAP/mounted" ] || exit 1; rm -f "$SLOT_B_BLK";; esac\n',
            'mdev': 'exit 0\n',
        }
        for n, body in scripts.items():
            p = os.path.join(self.dir, n)
            open(p, 'w').write('#!/bin/sh\n' + body)
            os.chmod(p, 0o755)
        self._orig = env.env

        def env_fn(snap=False, _o=self._orig):
            e = _o(snap)
            e['PATH'] = self.dir + ':' + e['PATH']
            e['T5_MLOG'] = self.log
            e['T5_MAP'] = self.dir + '/map'
            e['SLOT_B_BLK'] = env.bdev + '.blk'
            e['UBIBLOCK'] = self.dir + '/ubiblock'
            return e
        env.env = env_fn

    def lines(self):
        return open(self.log).read().splitlines() if os.path.exists(self.log) else []


class FixRound2(Base):
    def stores(self):
        e = self.e
        e.slot('b', 'good')
        e.put('active', 'b')
        e.booted('b')

    def refused(self, *args):
        before = self.e.dump()
        r = self.e.ctl(*args)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertEqual(before, self.e.dump(), 'records must be byte-identical after a refusal')
        return r

    # A1
    def test_rollback_full_hash_catches_same_size_corruption(self):
        self.stores()
        self.e.slot('a', 'good')
        data = bytearray(open(os.path.join(self.e.store, 'slots/a.img'), 'rb').read())
        data[50] ^= 1
        self.e.write_image('a', bytes(data))        # same size, header intact, meta untouched
        self.refused('rollback')
        self.refused('switch', 'a')

    def test_rollback_header_only_image_that_does_not_mount_is_refused(self):
        self.stores()
        self.e.slot('a', 'good')                    # hash and size match; the image is "hsqs" and filler
        m = MountEnv(self.e)
        self.refused('rollback')                    # no tree: the mount fails
        self.assertTrue(any(l.startswith('mount ') for l in m.lines()), m.lines())
        self.refused('switch', 'a')

    def test_rollback_mounted_tree_failing_identity_is_refused(self):
        self.stores()
        self.e.slot('a', 'good')
        MountEnv(self.e)
        t = os.path.join(self.e.store, 'slots/a.img.tree')
        make_tree(t, key='arm64-brownie')
        self.refused('rollback')
        shutil.rmtree(t)
        make_tree(t, elf=False)
        self.refused('switch', 'a')

    def test_rollback_to_a_mounted_good_tree_succeeds_and_unmounts(self):
        self.stores()
        self.e.slot('a', 'good')
        m = MountEnv(self.e)
        make_tree(self.e.store + '/slots/a.img.tree')
        r = self.e.ctl('rollback')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.e.get('slots/b.state'), 'bad')
        self.assertTrue(any(l.startswith('umount') for l in m.lines()), m.lines())
        self.assertTrue(any(l.startswith('losetup -d') for l in m.lines()), m.lines())

    def test_slot_b_is_mounted_through_its_ubiblock_node(self):
        e = self.e
        e.booted('a')
        e.slot('a', 'good')
        e.put('active', 'a')
        e.slot('b', 'good')
        MountEnv(e)
        open(e.bdev + '.blk', 'w').close()
        self.refused('switch', 'b')                 # the node exists but its tree does not mount
        make_tree(e.bdev + '.blk.tree', key='x')
        self.refused('switch', 'b')
        shutil.rmtree(e.bdev + '.blk.tree')
        make_tree(e.bdev + '.blk.tree')
        self.assertEqual(e.ctl('switch', 'b').returncode, 0)

    def test_attach_failure_is_refused_with_records_unchanged(self):
        self.stores()
        self.e.slot('a', 'good')
        m = MountEnv(self.e)
        make_tree(self.e.store + '/slots/a.img.tree')
        with open(os.path.join(m.dir, 'losetup'), 'w') as f:
            f.write('#!/bin/sh\nif [ "$1" = -f ]; then echo /dev/loop7; exit 0; fi\nexit 1\n')
        r = self.refused('rollback')
        self.assertIn('cannot attach', r.stderr)
        self.refused('switch', 'a')

    def test_rollback_and_switch_are_refused_with_records_unchanged_when_no_loop_device_can_be_allocated(self):
        self.stores()
        self.e.slot('a', 'good')
        m = MountEnv(self.e)
        make_tree(self.e.store + '/slots/a.img.tree')
        open(os.path.join(m.dir, 'losetup'), 'w').write('#!/bin/sh\nexit 1\n')
        r = self.refused('rollback')
        self.assertNotIn('hash only', r.stderr)
        self.refused('switch', 'a')

    def test_switch_to_slot_b_without_a_ubiblock_node_is_refused_with_records_unchanged(self):
        e = self.e
        e.booted('a')
        e.slot('a', 'good')
        e.put('active', 'a')
        e.slot('b', 'good')
        MountEnv(e)
        make_tree(e.bdev + '.blk.tree')             # a good tree, but no node to mount it from
        self.assertFalse(os.path.exists(e.bdev + '.blk'))
        r = self.refused('switch', 'b')
        self.assertNotIn('hash only', r.stderr)

    # a start from slot a leaves system_b without its ubiblock device: the proof makes it and takes it away again
    def from_a(self):
        e = self.e
        e.booted('a')
        e.slot('a', 'good')
        e.put('active', 'a')
        e.slot('b', 'good')
        m = MountEnv(e)
        make_tree(e.bdev + '.blk.tree')
        open(m.dir + '/map/ubiblock-ok', 'w').close()
        return m

    def ubiblock_calls(self, m):
        return [l for l in m.lines() if l.startswith('ubiblock ')]

    def test_from_slot_a_the_block_device_of_slot_b_is_made_for_the_check_and_removed(self):
        for cmd, state_a in ((('switch', 'b'), 'good'), (('rollback',), 'bad')):
            with self.subTest(cmd):
                self.setUp()
                m = self.from_a()
                r = self.e.ctl(*cmd)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.e.get('active'), 'b')
                self.assertEqual(self.e.get('slots/a.state'), state_a)
                self.assertEqual(self.ubiblock_calls(m), ['ubiblock create ' + self.e.bdev, 'ubiblock remove ' + self.e.bdev])
                self.assertLess(m.lines().index('ubiblock create ' + self.e.bdev), [i for i, l in enumerate(m.lines()) if l.startswith('mount ')][0])
                self.assertFalse(os.path.exists(self.e.bdev + '.blk'))

    def test_a_block_device_that_was_there_is_left_alone(self):
        m = self.from_a()
        open(self.e.bdev + '.blk', 'w').close()
        self.assertEqual(self.e.ctl('switch', 'b').returncode, 0)
        self.assertEqual(self.ubiblock_calls(m), [])
        self.assertTrue(os.path.exists(self.e.bdev + '.blk'))

    def test_a_made_block_device_is_removed_after_a_refusal_too(self):
        m = self.from_a()
        shutil.rmtree(self.e.bdev + '.blk.tree')
        make_tree(self.e.bdev + '.blk.tree', key='x')
        self.refused('rollback')
        self.assertFalse(os.path.exists(self.e.bdev + '.blk'))
        open(m.dir + '/map/ubiblock-nonode', 'w').close()      # made, but its node never shows up
        self.refused('rollback')
        self.assertEqual(self.ubiblock_calls(m)[-1], 'ubiblock remove ' + self.e.bdev)

    # meta-write proof (10.3 step 5)
    def mw_setup(self):
        e = self.e
        e.slot('b', 'good')
        e.put('active', 'b')
        e.booted('b')
        data = e.slot('a', 'installing txn=' + TXN)
        os.remove(os.path.join(e.store, 'slots/a.meta'))
        e.txn('a', 'installing', data)

    def test_meta_write_refuses_a_header_only_image_and_writes_nothing(self):
        self.mw_setup()
        MountEnv(self.e)                              # no tree: the mount fails
        r = self.refused('meta-write', 'a', 'r2', '1')
        self.assertFalse(os.path.exists(os.path.join(self.e.store, 'slots/a.meta')))

    def test_meta_write_refuses_an_identity_failure_and_an_attach_failure(self):
        self.mw_setup()
        m = MountEnv(self.e)
        t = self.e.store + '/slots/a.img.tree'
        make_tree(t, key='arm64-brownie')
        self.refused('meta-write', 'a', 'r2', '1')
        shutil.rmtree(t)
        make_tree(t)
        with open(os.path.join(m.dir, 'losetup'), 'w') as f:
            f.write('#!/bin/sh\nif [ "$1" = -f ]; then echo /dev/loop7; exit 0; fi\nexit 1\n')
        self.refused('meta-write', 'a', 'r2', '1')

    def test_meta_write_refuses_a_wrong_hash(self):
        self.mw_setup()
        data = bytearray(open(self.e.store + '/slots/a.img', 'rb').read())
        data[50] ^= 1
        self.e.write_image('a', bytes(data))
        self.refused('meta-write', 'a', 'r2', '1')

    def test_meta_write_of_a_good_image_writes_the_meta(self):
        self.mw_setup()
        MountEnv(self.e)
        make_tree(self.e.store + '/slots/a.img.tree')
        r = self.e.ctl('meta-write', 'a', 'r2', '1')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('image_sha256=', self.e.get('slots/a.meta'))

    def test_meta_write_is_refused_and_writes_no_meta_when_no_loop_device_can_be_allocated(self):
        self.mw_setup()
        r = self.refused('meta-write', 'a', 'r2', '1')   # the base fake losetup always fails
        self.assertNotIn('hash only', r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.e.store, 'slots/a.meta')))

    # A2
    def test_commit_fails_when_the_state_cannot_be_written(self):
        e = self.e
        e.slot('b', 'trial 1')
        e.put('active', 'b')
        os.makedirs(os.path.join(e.store, 'slots/b.state.new'))
        r = e.ctl('commit')
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertNotIn('committed', r.stdout)
        self.assertEqual(e.get('slots/b.state'), 'trial 1')

    def test_commit_fails_when_the_sync_fails(self):
        e = self.e
        e.slot('b', 'trial 1')
        e.put('active', 'b')
        with open(os.path.join(e.fakes, 'sync'), 'w') as f:
            f.write('#!/bin/sh\nexit 1\n')
        os.chmod(os.path.join(e.fakes, 'sync'), 0o755)
        r = e.ctl('commit', snap=True)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertNotIn('committed', r.stdout)

    # A3
    def test_switch_to_a_trial_slot_needs_positive_tries(self):
        self.stores()
        self.e.proven()
        self.e.slot('a', 'trial 0')
        self.refused('switch', 'a')
        self.e.slot('a', 'trial')
        self.refused('switch', 'a')
        self.e.slot('a', 'trial 1')
        self.assertEqual(self.e.ctl('switch', 'a').returncode, 0)

    # A4
    def row6(self, ystate):
        e = self.e
        e.slot('b', 'good')
        data = e.slot('a', ystate + ' txn=' + TXN)
        e.txn('a', 'cancelling', data)
        e.put('active', 'b')
        e.booted('b')
        os.makedirs(os.path.join(e.store, 'slots/a.state.new'))
        r = e.ctl('reconcile')
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertTrue(os.path.exists(os.path.join(e.store, 'update-618/txn')))
        return r

    def test_row_6_keeps_the_txn_when_c3_fails_then_finishes(self):
        e = self.e
        self.row6('installing')
        shutil.rmtree(os.path.join(e.store, 'slots/a.state.new'))
        r = e.ctl('reconcile')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split()[:2], ['row', '6'])
        self.assertFalse(os.path.exists(os.path.join(e.store, 'update-618/txn')))

    def test_row_6_with_a_trial_y_keeps_the_txn_when_c3_fails(self):
        self.row6('trial 2')


if __name__ == '__main__':
    unittest.main()
