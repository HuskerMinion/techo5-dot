"""Tests for the in-place install in slotctl (a store with room for one slot only), run against a store
of its own in a temporary directory. Run: python3 -m unittest tools/test_slotctl_inplace.py"""
import gzip
import io
import os
import shlex
import shutil
import struct
import subprocess
import tarfile
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SLOTCTL = os.path.join(HERE, 'linux', 'rootfs', 'usr', 'local', 'sbin', 'slotctl')
INIT = os.path.join(HERE, 'linux', 'init-cannoli')
REQUIRED = ['sbin/init', 'usr/local/bin/echod', 'etc/techo5/boot.sh', 'etc/inittab']


def rootfs(path, release, drop=()):
    with tarfile.open(path, 'w:gz') as t:
        for f in REQUIRED + ['etc/techo5-release']:
            if f in drop:
                continue
            data = (release if f == 'etc/techo5-release' else 'x').encode()
            with tempfile.NamedTemporaryFile() as tmp:
                tmp.write(data)
                tmp.flush()
                t.add(tmp.name, './' + f)


class InPlace(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.store = os.path.join(self.d.name, 'store')
        a = os.path.join(self.store, 'slots', 'a')
        for f in REQUIRED + ['etc/techo5-release']:
            os.makedirs(os.path.dirname(os.path.join(a, f)), exist_ok=True)
            open(os.path.join(a, f), 'w').write('old' if f == 'etc/techo5-release' else 'x')
        open(os.path.join(self.store, '.techo5-store'), 'w').close()
        self.put('active', 'a')
        self.put('slots/a.state', 'good')
        self.slotfile = os.path.join(self.d.name, 'slot')
        open(self.slotfile, 'w').write('a\n')
        os.makedirs(os.path.join(self.store, 'incoming'))
        self.tar = os.path.join(self.store, 'incoming', 'new.tar.gz')
        rootfs(self.tar, 'new')

    def put(self, name, text):
        open(os.path.join(self.store, name), 'w').write(text + '\n')

    def get(self, name):
        try:
            return open(os.path.join(self.store, name)).read().strip()
        except OSError:
            return None

    def run_ctl(self, *args):
        env = dict(os.environ, SLOT_FILE=self.slotfile, **getattr(self, 'extra_env', {}))
        return subprocess.run(['sh', SLOTCTL, '-s', self.store, *args], env=env, capture_output=True, text=True)

    def fake_df(self, free_kb):
        bindir = os.path.join(self.d.name, 'bin')
        os.makedirs(bindir, exist_ok=True)
        df = os.path.join(bindir, 'df')
        with open(df, 'w') as f:
            f.write('#!/bin/sh\n'
                    'echo "Filesystem 1024-blocks Used Available Capacity Mounted on"\n'
                    'echo "fake 184320 100000 %d 50%% /store"\n' % free_kb)
        os.chmod(df, 0o755)
        self.extra_env = dict(getattr(self, 'extra_env', {}), PATH=bindir + ':' + os.environ['PATH'])

    def release(self):
        return open(os.path.join(self.store, 'slots', 'a', 'etc', 'techo5-release')).read()

    def test_activation_write_failure_keeps_recovery_files(self):
        self.assertEqual(self.run_ctl("inplace", self.tar).returncode, 0)
        bin_dir = os.path.join(self.d.name, "fail-active-write")
        os.mkdir(bin_dir)
        mv = os.path.join(bin_dir, "mv")
        with open(mv, "w") as f:
            f.write('#!/bin/sh\n'
                    'case "$2" in */active.tmp) exit 1;; esac\n'
                    'exec /bin/mv "$@"\n')
        os.chmod(mv, 0o755)
        self.extra_env = {"PATH": bin_dir + ":" + os.environ["PATH"]}
        result = self.run_ctl("inplace-apply")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.get("slots/a.state"), "trial 2")
        self.assertIsNotNone(self.get("inplace.pending"))
        self.assertTrue(os.path.isfile(os.path.join(self.store, "inplace.tar.gz")))
        self.extra_env = {}
        self.assertEqual(self.run_ctl("inplace-apply").returncode, 0)
        self.assertIsNone(self.get("inplace.pending"))

    def test_staging_touches_nothing_of_the_slot(self):
        r = self.run_ctl('inplace', self.tar)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.release(), 'old')
        self.assertEqual(self.get('slots/a.state'), 'good')
        self.assertTrue(os.path.exists(os.path.join(self.store, 'inplace.tar.gz')))
        self.assertIn('slot=a', self.get('inplace.pending'))

    def test_the_name_update_boot_ubi_stages_under_is_accepted(self):
        import sys
        sys.path.insert(0, HERE)
        import update_boot_ubi as ubi
        name = os.path.basename(ubi.stage_name())
        self.assertRegex(name, ubi.STAGE_RX)
        staged = os.path.join(self.store, 'incoming', name)
        shutil.copy(self.tar, staged)
        r = self.run_ctl('inplace', staged)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('slot=a', self.get('inplace.pending'))

    def test_apply_replaces_the_slot_and_puts_it_on_trial(self):
        self.run_ctl('inplace', self.tar)
        r = self.run_ctl('inplace-apply')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.release(), 'new')
        self.assertEqual(self.get('slots/a.state'), 'trial 2')
        self.assertIsNone(self.get('inplace.pending'))
        self.assertFalse(os.path.exists(os.path.join(self.store, 'inplace.tar.gz')))
        self.assertEqual(self.run_ctl('next').stdout.strip(), 'a')

    def test_a_cut_unpack_is_never_booted_and_is_redone(self):
        self.run_ctl('inplace', self.tar)
        # What a cut leaves: the state "installing", half a tree.
        self.put('slots/a.state', 'installing')
        os.remove(os.path.join(self.store, 'slots', 'a', 'usr', 'local', 'bin', 'echod'))
        r = self.run_ctl('next')
        self.assertNotEqual(r.returncode, 0, 'a slot being installed must not boot')
        self.assertEqual(r.stdout.strip(), '')
        self.assertEqual(self.run_ctl('inplace-apply').returncode, 0)
        self.assertEqual(self.release(), 'new')
        self.assertEqual(self.get('slots/a.state'), 'trial 2')

    def test_a_cut_with_the_tarball_gone_stays_in_rescue(self):
        self.run_ctl('inplace', self.tar)
        self.put('slots/a.state', 'installing')
        os.remove(os.path.join(self.store, 'inplace.tar.gz'))
        self.assertNotEqual(self.run_ctl('inplace-apply').returncode, 0)
        self.assertNotEqual(self.run_ctl('next').returncode, 0)

    def test_a_damaged_tarball_before_the_unpack_leaves_the_slot_booting(self):
        self.run_ctl('inplace', self.tar)
        with open(os.path.join(self.store, 'inplace.tar.gz'), 'ab') as f:
            f.write(b'junk')
        self.assertEqual(self.run_ctl('inplace-apply').returncode, 0)
        self.assertEqual(self.release(), 'old')
        self.assertEqual(self.get('slots/a.state'), 'good')
        self.assertIsNone(self.get('inplace.pending'))

    def test_gives_up_after_three_tries(self):
        self.run_ctl('inplace', self.tar)
        self.put('inplace.attempts', '3')
        self.put('slots/a.state', 'installing')
        self.assertNotEqual(self.run_ctl('inplace-apply').returncode, 0)
        self.assertEqual(self.release(), 'old')

    def test_refuses_what_is_not_a_rootfs_or_a_slot_not_good(self):
        bad = os.path.join(self.store, 'incoming', 'bad.tar.gz')
        rootfs(bad, 'x', drop=('usr/local/bin/echod',))
        self.assertNotEqual(self.run_ctl('inplace', bad).returncode, 0)
        self.assertIsNone(self.get('inplace.pending'))
        self.put('slots/a.state', 'trial 1')
        self.assertNotEqual(self.run_ctl('inplace', self.tar).returncode, 0)

    def test_a_tarball_outside_the_store_is_refused_not_copied(self):
        outside = os.path.join(self.d.name, 'outside.tar.gz')
        rootfs(outside, 'new')
        r = self.run_ctl('inplace', outside)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('not inside', r.stderr)
        self.assertTrue(os.path.exists(outside), 'the file must stay where it was')
        self.assertFalse(os.path.exists(os.path.join(self.store, 'inplace.tar.gz')))
        self.assertIsNone(self.get('inplace.pending'))

    def test_an_other_slot_sharing_files_is_refused(self):
        # A slot built by a delta update shares its unchanged files' inodes with the running one; the
        # ramdisk would count them as freed. Staging is refused until the other slot is emptied.
        b = os.path.join(self.store, 'slots', 'b', 'sbin')
        os.makedirs(b)
        os.link(os.path.join(self.store, 'slots', 'a', 'sbin', 'init'), os.path.join(b, 'init'))
        r = self.run_ctl('inplace', self.tar)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('shares 1 files with the running slot a', r.stderr)
        self.assertIsNone(self.get('inplace.pending'))
        self.assertTrue(os.path.exists(self.tar))
        # A spare slot with files of its own only is no reason to refuse.
        os.remove(os.path.join(b, 'init'))
        open(os.path.join(b, 'init'), 'w').write('x')
        r = self.run_ctl('inplace', self.tar)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNotNone(self.get('inplace.pending'))

    def test_slots_as_a_delta_update_leaves_them_are_refused(self):
        # Slot b as the daemon builds it: every file of slot a under sbin and usr hard linked, etc copied.
        a = os.path.join(self.store, 'slots', 'a')
        b = os.path.join(self.store, 'slots', 'b')
        os.makedirs(os.path.join(a, 'usr', 'lib'), exist_ok=True)
        for i in range(5):
            open(os.path.join(a, 'usr', 'lib', 'lib%d.so' % i), 'w').write('library %d' % i)
        linked = 0
        for top, _, files in os.walk(a):
            rel = os.path.relpath(top, a)
            os.makedirs(os.path.join(b, rel), exist_ok=True)
            for f in files:
                src, dst = os.path.join(top, f), os.path.join(b, rel, f)
                if rel.split(os.sep)[0] in ('usr', 'sbin', 'bin', 'lib'):
                    os.link(src, dst)
                    linked += 1
                else:
                    shutil.copy(src, dst)
        self.put('slots/b.state', 'good')
        r = self.run_ctl('inplace', self.tar)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('slot b shares %d files with the running slot a' % linked, r.stderr)
        self.assertIsNone(self.get('inplace.pending'))
        self.assertEqual(open(os.path.join(a, 'etc', 'techo5-release')).read(), 'old')

    def test_a_failed_scan_is_not_nothing_shared(self):
        # One shared inode, then the scan made to fail: a stat or a find that fails is refused, never
        # read as "no shared files".
        b = os.path.join(self.store, 'slots', 'b', 'sbin')
        os.makedirs(b)
        os.link(os.path.join(self.store, 'slots', 'a', 'sbin', 'init'), os.path.join(b, 'init'))
        bindir = os.path.join(self.d.name, 'failing')
        os.makedirs(bindir)
        real = {t: shutil.which(t) for t in ('stat', 'find')}
        for tool, when in (('stat', '*%i*'), ('find', '*-xdev*')):
            for f in os.listdir(bindir):
                os.remove(os.path.join(bindir, f))
            with open(os.path.join(bindir, tool), 'w') as f:
                # Fails only for the shared-file scan; the store's other checks still run.
                f.write('#!/bin/sh\ncase "$*" in %s) exit 1;; esac\nexec %s "$@"\n' % (when, real[tool]))
            os.chmod(os.path.join(bindir, tool), 0o755)
            self.extra_env = dict(PATH=bindir + ':' + os.environ['PATH'])
            r = self.run_ctl('inplace', self.tar)
            self.assertNotEqual(r.returncode, 0, tool)
            self.assertIn('could not tell whether slot b shares files', r.stderr, tool)
            self.assertIsNone(self.get('inplace.pending'), tool)
        # A stat that prints something other than inode numbers.
        with open(os.path.join(bindir, 'stat'), 'w') as f:
            f.write('#!/bin/sh\ncase "$*" in *%%i*) echo garbage; exit 0;; esac\nexec %s "$@"\n' % real['stat'])
        os.chmod(os.path.join(bindir, 'stat'), 0o755)
        os.remove(os.path.join(bindir, 'find'))
        r = self.run_ctl('inplace', self.tar)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('could not tell', r.stderr)

    def test_a_replaced_tree_loses_its_record(self):
        # The daemon's record of what a slot's tree took on the store goes with the tree, both when
        # slotctl install fills the other slot and when the ramdisk replaces the slot in place.
        self.put('slots/b.flash', '294912 655360 abc')
        r = self.run_ctl('install', self.tar)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(self.get('slots/b.flash'))
        self.put('active', 'a')
        self.put('slots/a.flash', '294912 655360 abc')
        rootfs(self.tar, 'new')
        self.assertEqual(self.run_ctl('inplace', self.tar).returncode, 0)
        r = self.run_ctl('inplace-apply')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(self.get('slots/a.flash'))

    def test_staging_is_a_rename(self):
        before = os.stat(self.tar).st_ino
        self.assertEqual(self.run_ctl('inplace', self.tar).returncode, 0)
        self.assertFalse(os.path.exists(self.tar))
        self.assertEqual(os.stat(os.path.join(self.store, 'inplace.tar.gz')).st_ino, before)

    def test_no_hash_recorded_is_refused_before_the_slot_is_touched(self):
        self.run_ctl('inplace', self.tar)
        with open(os.path.join(self.store, 'inplace.tar.gz'), 'wb') as f:
            f.write(b'not a tarball')
        size = os.path.getsize(os.path.join(self.store, 'inplace.tar.gz'))
        self.put('inplace.pending', 'slot=a\nsha256=-\nsize=%d' % size)
        # no hash recorded and sha256sum present: refused before the slot is touched
        self.assertEqual(self.run_ctl('inplace-apply').returncode, 0)
        self.assertEqual(self.get('slots/a.state'), 'good')
        self.assertEqual(self.release(), 'old')
        self.assertIsNone(self.get('inplace.pending'))

    def test_an_unpack_that_fails_leaves_no_half_tree(self):
        import hashlib
        self.run_ctl('inplace', self.tar)
        staged = os.path.join(self.store, 'inplace.tar.gz')
        data = open(staged, 'rb').read()[:60]  # cut short: a valid hash for what is there, an unreadable tar
        open(staged, 'wb').write(data)
        self.put('inplace.pending', 'slot=a\nsha256=%s\nsize=%d\nunpacked=10240' % (hashlib.sha256(data).hexdigest(), len(data)))
        r = self.run_ctl('inplace-apply')
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.get('slots/a.state'), 'installing')
        slot = os.path.join(self.store, 'slots', 'a')
        self.assertTrue(not os.path.exists(slot) or os.listdir(slot) == [], 'the half tree stays')
        self.assertEqual(self.get('inplace.attempts'), '1')
        self.assertTrue(os.path.exists(os.path.join(self.store, 'inplace.pending')))

    def test_install_is_refused_while_an_inplace_is_staged(self):
        self.run_ctl('inplace', self.tar)
        r = self.run_ctl('install', os.path.join(self.store, 'inplace.tar.gz'))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('inplace-cancel', r.stderr)

    def test_a_damaged_marker_is_dropped_and_the_slot_left(self):
        self.run_ctl('inplace', self.tar)
        self.put('inplace.pending', 'slot=')
        r = self.run_ctl('inplace-apply')
        self.assertEqual(r.returncode, 0)
        self.assertIn('damaged', r.stderr)
        self.assertIsNone(self.get('inplace.pending'))
        self.assertFalse(os.path.exists(os.path.join(self.store, 'inplace.tar.gz')))
        self.assertEqual(self.release(), 'old')

    def test_apply_says_when_it_installed(self):
        self.run_ctl('inplace', self.tar)
        self.assertIn('in-place install done', self.run_ctl('inplace-apply').stdout)

    def test_init_resets_the_count_only_on_an_install(self):
        self.assertIn('in-place install done', open(INIT).read())

    def test_cancel_says_when_the_slot_stays_installing(self):
        self.run_ctl('inplace', self.tar)
        r = self.run_ctl('inplace-cancel')
        self.assertIn('the running slot stays as it is', r.stdout)
        rootfs(self.tar, 'new')
        self.run_ctl('inplace', self.tar)
        self.put('slots/a.state', 'installing')
        r = self.run_ctl('inplace-cancel')
        self.assertIn('stays "installing"', r.stdout)

    def test_a_slot_on_a_volume_of_its_own_is_not_replaced_in_place(self):
        mounts = os.path.join(self.d.name, 'mounts')
        open(mounts, 'w').write('ubi0:system_b %s/slots/b ubifs rw 0 0\n' % self.store)
        self.extra_env = {'MOUNTS_FILE': mounts}
        r = self.run_ctl('inplace', self.tar)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('one filesystem', r.stderr)
        self.assertTrue(os.path.exists(self.tar))
        self.assertIsNone(self.get('inplace.pending'))

    def test_only_gzip_tarballs_are_staged(self):
        xz = os.path.join(self.store, 'incoming', 'new.tar.xz')
        os.rename(self.tar, xz)
        self.assertNotEqual(self.run_ctl('inplace', xz).returncode, 0)
        fake = os.path.join(self.store, 'incoming', 'fake.tar.gz')
        open(fake, 'wb').write(b'plain text, not gzip')
        r = self.run_ctl('inplace', fake)
        self.assertNotEqual(r.returncode, 0)
        self.assertIsNone(self.get('inplace.pending'))

    def test_the_staging_file_cannot_be_staged_again(self):
        self.run_ctl('inplace', self.tar)
        self.run_ctl('inplace-cancel')
        rootfs(os.path.join(self.store, 'inplace.tar.gz'), 'new')
        r = self.run_ctl('inplace', os.path.join(self.store, 'inplace.tar.gz'))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('staging file itself', r.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.store, 'inplace.tar.gz')))

    def test_a_finished_install_with_a_leftover_marker_is_cleaned_up(self):
        self.run_ctl('inplace', self.tar)
        self.put('inplace.attempts', '3')
        self.put('slots/a.state', 'trial 2')
        r = self.run_ctl('inplace-apply')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(self.get('inplace.pending'))
        self.assertFalse(os.path.exists(os.path.join(self.store, 'inplace.tar.gz')))
        self.assertEqual(self.get('slots/a.state'), 'trial 2')

    def test_a_cut_after_a_finished_attempt_is_not_redone(self):
        self.run_ctl('inplace', self.tar)
        self.put('inplace.attempts', '1')
        self.put('slots/a.state', 'trial 2')
        self.assertEqual(self.run_ctl('inplace-apply').returncode, 0)
        self.assertIsNone(self.get('inplace.pending'))
        self.assertEqual(self.release(), 'old', 'the slot is not unpacked again')
        self.assertEqual(self.get('slots/a.state'), 'trial 2')

    def test_a_slot_on_trial_with_an_incomplete_tree_is_unpacked_again(self):
        # A cut that let the state reach flash before the tree: "trial" with half a tree. It is not taken
        # as finished (which would drop the only tarball); it goes back to installing and is redone.
        self.run_ctl('inplace', self.tar)
        self.put('inplace.attempts', '1')
        self.put('slots/a.state', 'trial 2')
        os.remove(os.path.join(self.store, 'slots', 'a', 'usr', 'local', 'bin', 'echod'))
        r = self.run_ctl('inplace-apply')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('try 2 of', r.stdout)
        self.assertEqual(self.release(), 'new')
        self.assertEqual(self.get('slots/a.state'), 'trial 2')
        self.assertIsNone(self.get('inplace.pending'))

    def test_three_failures_still_stop_while_the_slot_is_installing(self):
        self.run_ctl('inplace', self.tar)
        self.put('inplace.attempts', '3')
        self.put('slots/a.state', 'installing')
        self.assertNotEqual(self.run_ctl('inplace-apply').returncode, 0)
        self.assertIsNotNone(self.get('inplace.pending'))

    def test_no_marker_is_a_no_op(self):
        self.assertEqual(self.run_ctl('inplace-apply').returncode, 0)
        self.assertEqual(self.get('slots/a.state'), 'good')

    def test_staging_records_unpacked_size_and_syncs_before_rename(self):
        r = self.run_ctl('inplace', self.tar)
        self.assertEqual(r.returncode, 0, r.stderr)
        staged = os.path.join(self.store, 'inplace.tar.gz')
        with open(staged, 'rb') as f:
            f.seek(-4, os.SEEK_END)
            want = struct.unpack('<I', f.read(4))[0]
        self.assertIn('unpacked=%d' % want, self.get('inplace.pending'))
        src = open(SLOTCTL).read()
        self.assertIn('> "$INPLACE_MARK.tmp" && sync && mv -f "$INPLACE_MARK.tmp" "$INPLACE_MARK"', src)

    def test_apply_skips_when_store_has_no_room_and_leaves_slot_booting(self):
        self.assertEqual(self.run_ctl('inplace', self.tar).returncode, 0)
        self.fake_df(1000)  # ~1 MiB free, below the 8 MiB margin + unpacked tree
        r = self.run_ctl('inplace-apply')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('in-place update skipped: not enough room to unpack; nothing was changed', r.stderr)
        self.assertNotIn('in-place install done', r.stdout)
        self.assertEqual(self.release(), 'old')
        self.assertEqual(self.get('slots/a.state'), 'good')
        self.assertIsNone(self.get('inplace.pending'))
        self.assertFalse(os.path.exists(os.path.join(self.store, 'inplace.tar.gz')))
        self.assertEqual(self.run_ctl('next').stdout.strip(), 'a')

    def test_apply_credits_running_slot_apparent_size(self):
        pad = os.path.join(self.store, 'slots', 'a', 'pad.bin')
        with open(pad, 'wb') as f:
            f.write(b'\x00' * (4 << 20))
        self.assertEqual(self.run_ctl('inplace', self.tar).returncode, 0)
        # 5000 KiB free alone is below the ~8.4 MiB needed, but + 4 MiB running slot fits.
        self.fake_df(5000)
        r = self.run_ctl('inplace-apply')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.release(), 'new')
        self.assertEqual(self.get('slots/a.state'), 'trial 2')
        self.assertIsNone(self.get('inplace.pending'))

    def test_a_file_with_several_names_is_credited_once(self):
        # btbridge and ubiblock are hard links to echod: the running slot frees echod's size once.
        pad = os.path.join(self.store, 'slots', 'a', 'pad.bin')
        with open(pad, 'wb') as f:
            f.write(b'\x00' * (4 << 20))
        for n in ('pad-link-1', 'pad-link-2'):
            os.link(pad, os.path.join(self.store, 'slots', 'a', n))
        self.assertEqual(self.run_ctl('inplace', self.tar).returncode, 0)
        # 1000 KiB free and 4 MiB credited is below the ~8.4 MiB needed; three names would be 13 MiB.
        self.fake_df(1000)
        r = self.run_ctl('inplace-apply')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('in-place update skipped: not enough room to unpack; nothing was changed', r.stderr)
        self.assertEqual(self.release(), 'old')

    def test_hard_links_in_the_tarball_stay_hard_links(self):
        # As build-dot-rootfs.py writes them: the file first, then its other names as hard links.
        with tarfile.open(self.tar, 'w:gz') as t:
            for f in REQUIRED + ['etc/techo5-release']:
                data = b'new' if f == 'etc/techo5-release' else b'echod' * 100
                ti = tarfile.TarInfo('./' + f)
                ti.size, ti.mode = len(data), 0o755
                t.addfile(ti, io.BytesIO(data))
            for n in ('btbridge', 'ubiblock'):
                ti = tarfile.TarInfo('./usr/local/bin/' + n)
                ti.type, ti.linkname, ti.mode = tarfile.LNKTYPE, './usr/local/bin/echod', 0o755
                t.addfile(ti)
        self.assertEqual(self.run_ctl('inplace', self.tar).returncode, 0)
        r = self.run_ctl('inplace-apply')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.release(), 'new')
        bin_dir = os.path.join(self.store, 'slots', 'a', 'usr', 'local', 'bin')
        echod = os.stat(os.path.join(bin_dir, 'echod'))
        for n in ('btbridge', 'ubiblock'):
            st = os.lstat(os.path.join(bin_dir, n))
            self.assertEqual((st.st_ino, st.st_dev), (echod.st_ino, echod.st_dev), n)
        self.assertEqual(echod.st_nlink, 3)

    def test_apply_tolerates_marker_without_unpacked_and_uses_gzip_isize(self):
        self.assertEqual(self.run_ctl('inplace', self.tar).returncode, 0)
        lines = [l for l in self.get('inplace.pending').splitlines() if not l.startswith('unpacked=')]
        self.put('inplace.pending', '\n'.join(lines))
        self.fake_df(1000)
        r = self.run_ctl('inplace-apply')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('in-place update skipped: not enough room to unpack; nothing was changed', r.stderr)
        self.assertEqual(self.release(), 'old')
        self.assertIsNone(self.get('inplace.pending'))

        rootfs(self.tar, 'new')
        self.assertEqual(self.run_ctl('inplace', self.tar).returncode, 0)
        lines = [l for l in self.get('inplace.pending').splitlines() if not l.startswith('unpacked=')]
        self.put('inplace.pending', '\n'.join(lines))
        self.fake_df(16000)
        r = self.run_ctl('inplace-apply')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.release(), 'new')
        self.assertEqual(self.get('slots/a.state'), 'trial 2')

    def test_a_cut_retry_is_not_refused_by_the_room_recheck(self):
        # A cut attempt leaves the slot "installing" and half emptied: free space + half a tree then reads
        # smaller than it did before the first attempt (UBIFS compresses), so a recheck would strand the
        # unit in rescue (Dot 4 bench 12-14). The room was checked before anything was emptied; the retry
        # goes on, and tar itself fails if it truly no longer fits.
        self.assertEqual(self.run_ctl('inplace', self.tar).returncode, 0)
        self.put('slots/a.state', 'installing')
        self.put('inplace.attempts', '1')
        self.fake_df(1000)
        r = self.run_ctl('inplace-apply')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn('not enough room', r.stderr + r.stdout)
        self.assertIn('try 2 of', r.stdout)
        self.assertEqual(self.release(), 'new')
        self.assertEqual(self.get('slots/a.state'), 'trial 2')
        self.assertIsNone(self.get('inplace.pending'))

    def test_staging_refuses_multimember_gzip_with_small_isize(self):
        with open(self.tar, 'ab') as f:
            f.write(gzip.compress(b''))
        r = self.run_ctl('inplace', self.tar)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('unpacked size', r.stderr)
        self.assertIsNone(self.get('inplace.pending'))
        self.assertTrue(os.path.exists(self.tar))

    def test_apply_uses_bbx_fallback_when_tools_are_missing_from_path(self):
        # Stage normally, then drop unpacked= so inplace-apply exercises gzip_unpacked, store_free_bytes
        # and slot_bytes (including find -exec "$BBX" stat -c %s {} +) without those tools on PATH.
        pad = os.path.join(self.store, 'slots', 'a', 'pad.bin')
        with open(pad, 'wb') as f:
            f.write(b'\x00' * (4 << 20))
        self.assertEqual(self.run_ctl('inplace', self.tar).returncode, 0)
        lines = [l for l in self.get('inplace.pending').splitlines() if not l.startswith('unpacked=')]
        self.put('inplace.pending', '\n'.join(lines))

        min_bin = os.path.join(self.d.name, 'min-bin')
        os.makedirs(min_bin)
        for tool in ('sh', 'cat', 'rm', 'mv', 'mkdir', 'tar', 'gzip', 'sync', 'sed', 'grep', 'cut', 'sha256sum'):
            real = shutil.which(tool)
            if not real:
                self.skipTest('missing %s on host PATH' % tool)
            os.symlink(real, os.path.join(min_bin, tool))

        bbx_log = os.path.join(self.d.name, 'bbx.log')
        bbx = os.path.join(self.d.name, 'busybox.static')
        host_path = os.environ['PATH']
        with open(bbx, 'w') as f:
            f.write('#!/bin/sh\n'
                    'cmd=$1; shift\n'
                    'echo "$cmd" >> %s\n'
                    'if [ "$cmd" = df ]; then\n'
                    '  echo "Filesystem 1024-blocks Used Available Capacity Mounted on"\n'
                    '  echo "fake 184320 100000 5000 50%% /store"\n'
                    '  exit 0\n'
                    'fi\n'
                    'PATH=%s\n'
                    'export PATH\n'
                    'exec "$cmd" "$@"\n' % (shlex.quote(bbx_log), shlex.quote(host_path)))
        os.chmod(bbx, 0o755)

        self.extra_env = {'PATH': min_bin, 'BBX': bbx}
        r = self.run_ctl('inplace-apply')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.release(), 'new')
        self.assertEqual(self.get('slots/a.state'), 'trial 2')
        self.assertIsNone(self.get('inplace.pending'))
        used = set(open(bbx_log).read().splitlines())
        for applet in ('wc', 'awk', 'head', 'od', 'tail', 'df', 'find', 'stat', 'tr'):
            self.assertIn(applet, used, 'expected %s to run via BBX' % applet)


BOOT = os.path.join(HERE, 'linux', 'rootfs-cannoli', 'etc', 'techo5', 'boot.sh')
BOOT_BROWNIE = os.path.join(HERE, 'linux', 'rootfs-brownie', 'etc', 'techo5', 'boot.sh')
BOOT_LASER = os.path.join(HERE, 'linux', 'rootfs-laser', 'etc', 'techo5', 'boot.sh')
INIT_BROWNIE = os.path.join(HERE, 'linux', 'init-brownie')


class Ramdisk(unittest.TestCase):
    def test_boot_sh_carries_the_inplace_flag_over_the_run_tmpfs(self):
        for path in (BOOT, BOOT_BROWNIE, BOOT_LASER):
            s = open(path).read()
            read = s.index('cat /run/techo5/inplace')
            mount = s.index('mount -t tmpfs -o mode=0755 tmpfs /run')
            self.assertLess(read, mount, path)
            self.assertGreater(s.index('> /run/techo5/inplace'), mount, path)
            # The on-disk flag is removed before the tmpfs hides it, so an older ramdisk never inherits it.
            self.assertLess(read, s.index('rm -f /run/techo5/inplace'), path)
            self.assertLess(s.index('rm -f /run/techo5/inplace'), mount, path)

    def test_brownie_ramdisk_applies_and_flags_inplace_without_slot_volumes(self):
        s = open(INIT_BROWNIE).read()
        self.assertLess(s.index('inplace-apply'), s.index('slotctl next 2>'))
        self.assertLess(s.index('inplace-apply'), s.index('$S/rescue ]'))
        self.assertIn('[ ! -e $S/slot-volumes ] && [ -e $S/inplace.pending ]', s)
        self.assertIn('[ -e $S/slot-volumes ] || echo 1 > /newroot/run/techo5/inplace', s)
        # Updating boot_b alone leaves an older system_b payload in place; payload() must keep boot_b's slotctl.
        overlay = s.index('cp -a /payload/. /')
        self.assertLess(s.index('/tmp/slotctl.ramdisk'), overlay)
        self.assertGreater(s.rindex('/tmp/slotctl.ramdisk'), overlay)

    def test_init_applies_before_the_slot_is_chosen_and_flags_the_daemon(self):
        s = open(INIT).read()
        self.assertLess(s.index('inplace-apply'), s.index('slotctl next 2>'))
        self.assertLess(s.index('inplace-apply'), s.index('$S/rescue ]'))
        self.assertIn('/newroot/run/techo5/inplace', s)


if __name__ == '__main__':
    unittest.main()
