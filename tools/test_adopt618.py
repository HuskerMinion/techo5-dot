"""Host tests for techo5-vendor-wake-adopt on the Linux 6.18 UBI boards (rootfs-618ubi): when it takes Amazon's
wake engine from Fire OS's system_a, when it leaves system_a alone, and that it only ever reads it. Everything
runs against a made-up unit in a temporary directory; mount, ubiblock and the helper are fakes that only log.
Nothing here mounts anything. Run: python3 tools/test_adopt618.py"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, 'linux', 'rootfs-618ubi', 'usr', 'local', 'sbin', 'techo5-vendor-wake-adopt')
NO_FIRE_OS, NO_ENGINE = 5, 6  # what echod's EnsureAdopted reads (feature/vendorwake)

FAKE_BB = r'''#!/bin/sh
cmd=$1; shift
case "$cmd" in
id) echo 0 ;;
mount) echo "mount $*" >> "$T/calls"; [ -e "$T/mount-fails" ] && { echo "mount: bad superblock" >&2; exit 1; }; for mp; do :; done; cp -r "$T/fireos/." "$mp"/ ;;
umount) echo "umount $*" >> "$T/calls"; rm -rf "$1"; mkdir -p "$1" ;;
mdev|sync|sleep|flock|mknod) exit 0 ;;
timeout) shift 3; exec "$@" ;;
*) exec "$cmd" "$@" ;;
esac
'''

FAKE_UBIBLOCK = r'''#!/bin/sh
echo "ubiblock $*" >> "$T/calls"
case "$1" in
create) : > "$T/sys-block/ubiblock0_3"; : > "$T/dev/ubiblock0_3" ;;
remove) rm -f "$T/sys-block/ubiblock0_3" "$T/dev/ubiblock0_3" ;;
*) echo 'usage: ubiblock create|remove' >&2; exit 2 ;;
esac
'''


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


class Adopt(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        for sub in ('store', 'sys-ubi/ubi0_3', 'sys-block', 'dev', 'run', 'bin', 'fireos/system/lib'):
            os.makedirs(os.path.join(self.d, sub))
        self.write('sys-ubi/ubi0_3/name', 'system_a\n')
        self.write('dev/ubi0_3', '')
        self.write('mounts', 'ubi0:system_b /store/techo5/slots/b ubifs rw,noatime 0 0\n')
        self.write('fireos/system/lib/libpryon.so', 'made up')
        self.write('bin/fake_bb', FAKE_BB, 0o755)
        self.write('bin/ubiblock', FAKE_UBIBLOCK, 0o755)
        self.write('bin/vendorwake-exec', '#!/bin/sh\necho "vendorwake-exec $*" >> "$T/calls"\n', 0o755)
        with open(SCRIPT, encoding='utf-8') as f:
            s = f.read()
        j = lambda *p: os.path.join(self.d, *p)
        for old, new in (
            (r'(?m)^PATH=.*$', 'PATH=%s:/usr/bin:/bin' % j('bin')),
            (r'(?m)^BB=/bin/busybox\.static$', 'BB=%s' % j('bin', 'fake_bb')),
            (r'(?m)^S=/store/techo5$', 'S=%s' % j('store')),
            (r'/run/techo5', j('run')),
            (r'/sys/class/ubi/', j('sys-ubi') + '/'),
            (r'/sys/block/', j('sys-block') + '/'),
            (r'/proc/mounts', j('mounts')),
            (r'/usr/local/lib/techo5/', j('bin') + '/'),
            (r'/usr/local/bin/ubiblock', j('bin', 'ubiblock')),
            (r'blk=/dev/ubiblock', 'blk=%s/ubiblock' % j('dev')),
            (r'"/dev/\$(vol|UBI_VOL)"', r'"%s/$\1"' % j('dev')),
            (r'\[ -b "\$blk" \]', '[ -e "$blk" ]'),  # the fake block device is a plain file
            (r'\[ ! -b "\$blk" \]', '[ ! -e "$blk" ]'),
        ):
            s, n = re.subn(old, new, s)
            self.assertTrue(n, old)
        self.write('adopt', s, 0o755)

    def write(self, rel, text, mode=0o644):
        p = os.path.join(self.d, rel)
        with open(p, 'w', encoding='utf-8') as f:
            f.write(text)
        os.chmod(p, mode)

    def run_it(self, *args):
        calls = os.path.join(self.d, 'calls')
        if os.path.exists(calls):
            os.remove(calls)
        r = subprocess.run(['sh', os.path.join(self.d, 'adopt'), *args], env=dict(os.environ, T=self.d),
                           capture_output=True, text=True, timeout=60)
        log = read(calls) if os.path.exists(calls) else ''
        return r, log

    def assert_taken(self, *args):
        r, log = self.run_it(*args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        dev, mnt = os.path.join(self.d, 'dev'), os.path.join(self.d, 'run', 'vw-system')
        self.assertIn('ubiblock create %s/ubi0_3\n' % dev, log)
        self.assertIn('mount -t squashfs -o ro,nosuid,nodev,noexec %s/ubiblock0_3 %s\n' % (dev, mnt), log)
        self.assertIn('vendorwake-exec adopt --system %s/system --store %s/store' % (mnt, self.d), log)
        self.assertLess(log.index('umount '), log.index('ubiblock remove %s/ubi0_3' % dev))
        self.assertTrue(os.path.isfile(os.path.join(self.d, 'store', 'vendor-wake.on')))
        return log

    def assert_left_alone(self):
        r, log = self.run_it()
        self.assertEqual(r.returncode, NO_FIRE_OS, r.stdout + r.stderr)
        self.assertEqual(log, '', 'system_a was touched')
        self.assertFalse(os.path.exists(os.path.join(self.d, 'store', 'vendor-wake.on')))

    def test_a_unit_with_no_marker(self):
        self.assert_taken()

    def test_locales_and_words_reach_the_helper(self):
        log = self.assert_taken('--locales', 'en-US,de-DE', '--words', 'COMPUTER')
        self.assertIn('--locales en-US,de-DE --words COMPUTER', log)

    def test_the_6_18_markers_name_system_b(self):
        self.write('store/slot-volumes-618', 'system_b\n')
        self.assert_taken()
        self.write('store/slot-volumes', 'system_b\n')  # the Echo Pop's marker
        self.assert_taken()

    def test_a_marker_that_lists_system_a(self):
        for marker in ('slot-volumes-618', 'slot-volumes'):
            self.write('store/' + marker, 'system_a\n')
            self.assert_left_alone()
            os.remove(os.path.join(self.d, 'store', marker))

    def test_the_4_9_marker_after_techo5_only(self):
        # 4.9's slot-volumes is an empty file: system_a and system_b are both slots, whatever else is there.
        self.write('store/slot-volumes', '')
        self.assert_left_alone()
        self.write('store/slot-volumes-618', 'system_b\n')
        self.assert_left_alone()

    def test_system_a_mounted_as_ubifs(self):
        for line in ('ubi0:system_a /store/techo5/slots/a ubifs rw 0 0\n', '/dev/ubi0_3 /mnt ubifs ro 0 0\n',
                     'ubi0_3 /mnt ubifs ro 0 0\n'):
            self.write('mounts', line)
            self.assert_left_alone()

    def test_no_system_a_volume(self):
        self.write('sys-ubi/ubi0_3/name', 'other\n')
        self.assert_left_alone()

    def test_a_volume_that_cannot_be_opened_is_not_called_no_fire_os(self):
        self.write('bin/ubiblock', "#!/bin/sh\necho 'ubiblock: read-only file system' >&2\nexit 1\n", 0o755)
        r, log = self.run_it()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('read-only file system', r.stderr)
        self.assertTrue(r.stderr.strip().endswith('could not be opened for reading'), r.stderr)
        self.assertNotIn('mount', log)

    def test_a_volume_that_will_not_mount_says_why(self):
        self.write('mount-fails', '')
        r, log = self.run_it()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("system_a will not mount: mount: bad superblock", r.stderr)
        self.assertIn('ubiblock remove', log)
        self.assertNotIn('vendorwake-exec', log)

    def test_fire_os_without_the_engine(self):
        os.remove(os.path.join(self.d, 'fireos', 'system', 'lib', 'libpryon.so'))
        r, log = self.run_it()
        self.assertEqual(r.returncode, NO_ENGINE, r.stdout + r.stderr)
        self.assertIn('umount ', log)
        self.assertIn('ubiblock remove', log)
        self.assertNotIn('vendorwake-exec', log)

    def test_a_block_device_already_there_is_left_there(self):
        self.write('sys-block/ubiblock0_3', '')
        self.write('dev/ubiblock0_3', '')
        r, log = self.run_it()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn('ubiblock', log.replace('/ubiblock0_3', ''))

    def test_it_has_no_way_to_write_a_volume(self):
        with open(SCRIPT, encoding='utf-8') as f:
            code = '\n'.join(l for l in f.read().splitlines() if not l.lstrip().startswith('#'))
        for word in ('ubiupdatevol', 'ubiformat', 'ubimkvol', 'ubirmvol', 'ubirsvol', 'ubirename', ' dd ', 'ubifs ubi',
                     '-t ubifs', '-o rw', 'mkfs'):
            self.assertNotIn(word, code)

    def test_boot_sh_refreshes_through_this_script_only_where_chosen(self):
        for board in self.boards():
            with open(os.path.join(HERE, 'linux', 'rootfs-' + board, 'etc', 'techo5', 'boot.sh'),
                      encoding='utf-8') as f:
                boot = f.read()
            fn = re.search(r'(?ms)^adopt_vendor_wake\(\) \{\n.*?\n\}', boot).group(0)
            self.assertIn('[ -e $S/vendor-wake.on ] || return 0', fn)
            self.assertLess(boot.index('\nadopt_vendor_wake\n'), boot.index('$BB touch /run/techo5/ready'))
            store = os.path.join(self.d, 'store')
            script = ('BB="%s"\nS="%s"\nsay() { echo "say: $*"; }\n' % (os.path.join(self.d, 'bin', 'fake_bb'), store)
                      + fn.replace('/usr/local/sbin/', os.path.join(self.d, 'bin') + '/') + '\nadopt_vendor_wake\n')
            self.write('bin/techo5-vendor-wake-adopt', '#!/bin/sh\necho "args:$*"\n', 0o755)
            run = lambda: subprocess.run(['sh', '-c', script], capture_output=True, text=True).stdout
            self.assertEqual(run(), '', board)  # never chosen: nothing runs
            self.write('store/vendor-wake.on', '')
            self.assertEqual(run(), 'say: vendor-wake: args:\n', board)
            os.makedirs(os.path.join(store, 'vendor-wake'), exist_ok=True)
            self.write('store/vendor-wake/want', 'de-DE\n en-US\n\n')
            self.assertEqual(run(), 'say: vendor-wake: args:--locales de-DE,en-US\n', board)
            os.remove(os.path.join(store, 'vendor-wake.on'))

    def boards(self):
        return ['brownie618']


if __name__ == '__main__':
    unittest.main()
