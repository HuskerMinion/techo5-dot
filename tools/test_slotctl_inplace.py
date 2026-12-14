"""Tests for the in-place install in slotctl (a store with room for one slot only), run against a store
of its own in a temporary directory. Run: python3 -m unittest tools/test_slotctl_inplace.py"""
import os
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

    def release(self):
        return open(os.path.join(self.store, 'slots', 'a', 'etc', 'techo5-release')).read()

    def test_staging_touches_nothing_of_the_slot(self):
        r = self.run_ctl('inplace', self.tar)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.release(), 'old')
        self.assertEqual(self.get('slots/a.state'), 'good')
        self.assertTrue(os.path.exists(os.path.join(self.store, 'inplace.tar.gz')))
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
        self.put('inplace.pending', 'slot=a\nsha256=%s\nsize=%d' % (hashlib.sha256(data).hexdigest(), len(data)))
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

    def test_three_failures_still_stop_while_the_slot_is_installing(self):
        self.run_ctl('inplace', self.tar)
        self.put('inplace.attempts', '3')
        self.put('slots/a.state', 'installing')
        self.assertNotEqual(self.run_ctl('inplace-apply').returncode, 0)
        self.assertIsNotNone(self.get('inplace.pending'))

    def test_no_marker_is_a_no_op(self):
        self.assertEqual(self.run_ctl('inplace-apply').returncode, 0)
        self.assertEqual(self.get('slots/a.state'), 'good')


BOOT = os.path.join(HERE, 'linux', 'rootfs-cannoli', 'etc', 'techo5', 'boot.sh')


class Ramdisk(unittest.TestCase):
    def test_boot_sh_carries_the_inplace_flag_over_the_run_tmpfs(self):
        s = open(BOOT).read()
        read = s.index('cat /run/techo5/inplace')
        self.assertLess(read, s.index('mount -t tmpfs -o mode=0755 tmpfs /run'))
        self.assertGreater(s.index('> /run/techo5/inplace'), s.index('mount -t tmpfs -o mode=0755 tmpfs /run'))
        # The on-disk flag is removed before the tmpfs hides it, so an older ramdisk never inherits it.
        self.assertLess(read, s.index('rm -f /run/techo5/inplace'))
        self.assertLess(s.index('rm -f /run/techo5/inplace'), s.index('mount -t tmpfs -o mode=0755 tmpfs /run'))

    def test_brownie_ramdisk_does_not_flag_inplace(self):
        brownie = os.path.join(HERE, 'linux', 'init-brownie')
        self.assertNotIn('inplace', open(brownie).read())

    def test_init_applies_before_the_slot_is_chosen_and_flags_the_daemon(self):
        s = open(INIT).read()
        self.assertLess(s.index('inplace-apply'), s.index('slotctl next 2>'))
        self.assertLess(s.index('inplace-apply'), s.index('$S/rescue ]'))
        self.assertIn('/newroot/run/techo5/inplace', s)


if __name__ == '__main__':
    unittest.main()
