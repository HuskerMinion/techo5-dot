"""Tests for the Echo 4th gen's (laser) boot image pieces: build-brownie-image.py's board table and
init-laser. Nothing here touches a device or needs Amazon's images.
Run: python3 -m unittest tools/test_laser_image.py"""
import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
INIT = os.path.join(HERE, 'linux', 'init-laser')


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bbi = _load('build_brownie_image', os.path.join(HERE, 'linux', 'build-brownie-image.py'))


class Boards(unittest.TestCase):
    def test_laser(self):
        b = bbi.BOARDS['laser']
        self.assertEqual(b['config'], 'laser-mt8512-recovery')
        # U-Boot reads 0x6000 blocks of 512 bytes of the boot image (firebreak's docs/laser.md).
        self.assertEqual(b['boot_volume'], 12 << 20)
        self.assertEqual(b['init'], 'init-laser')
        self.assertTrue(os.path.exists(os.path.join(HERE, 'linux', b['init'])))

    def test_brownie_unchanged(self):
        # update_boot_brownie.py reads these two by name.
        self.assertEqual(bbi.STOCK_BOOT_SHA256, '32d150fe98eccdfbab264aea94c7c8963c9f0aa1b351dcb55aa6c951c273b69a')
        self.assertEqual(bbi.BOOT_VOLUME, 0xC1C000)
        self.assertEqual(bbi.BOARDS['brownie']['config'], 'brownie-mt8512-nand-recovery')
        self.assertEqual(bbi.BOARDS['brownie']['init'], 'init-brownie')


class InitLaser(unittest.TestCase):
    def setUp(self):
        with open(INIT) as f:
            self.text = f.read()

    @unittest.skipUnless(shutil.which('sh'), 'no sh')
    def test_parses(self):
        r = subprocess.run(['sh', '-n', INIT], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_emmc_not_ubi(self):
        # Storage is eMMC: no UBI volume lookups or UBIFS mounts are left from init-brownie.
        for word in ('ubivol', 'ubifs', '/sys/class/ubi', 'ubiblock'):
            self.assertNotIn(word, self.text)
        self.assertIn('PARTNAME=$1', self.text)
        self.assertIn('vol=$(part userdata)', self.text)
        self.assertIn('mount -t ext4 -o noatime,commit=60 $vol /data', self.text)
        self.assertIn('dev=$(part system_b)', self.text)

    def test_no_dd_and_no_misc(self):
        # A tripwire: no dd anywhere in the rescue, and misc is never looked up.
        self.assertNotIn(' dd ', self.text)
        self.assertNotIn('part misc', self.text)


ROOTFS = os.path.join(HERE, 'linux', 'rootfs-laser')
bdr = _load('build_dot_rootfs', os.path.join(HERE, 'linux', 'build-dot-rootfs.py'))


class Rootfs(unittest.TestCase):
    """rootfs-laser, laid over rootfs and rootfs-brownie by build-dot-rootfs.py --board laser."""

    def read(self, *rel):
        with open(os.path.join(ROOTFS, *rel)) as f:
            return f.read()

    def test_scripts_parse_and_use_no_ubi(self):
        for rel in (('etc', 'techo5', 'boot.sh'), ('usr', 'local', 'sbin', 'to-fireos'),
                    ('usr', 'local', 'sbin', 'techo5-vendor-wake-adopt')):
            path = os.path.join(ROOTFS, *rel)
            r = subprocess.run(['sh', '-n', path], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, '%s: %s' % (path, r.stderr))
            text = self.read(*rel)
            for word in ('ubi', 'init-brownie', 'install-brownie', 'Dot 4 Linux', ' dd ', 'bootslot mark-good'):
                self.assertNotIn(word, text, '%s has %r' % (path, word))

    def test_boot_sh(self):
        s = self.read('etc', 'techo5', 'boot.sh')
        self.assertIn('d=$(part userdata)', s)
        self.assertIn('mount -t ext4 -o noatime,commit=60 $d /data', s)
        # Fire OS's system is read without replaying its journal, so it is never written.
        self.assertIn('blk=$(part system_a)', s)
        self.assertIn('mount -t ext4 -o ro,noload $blk /run/techo5/system_a', s)

    def test_vendor_wake_adopt_mounts_system_a_read_only(self):
        s = self.read('usr', 'local', 'sbin', 'techo5-vendor-wake-adopt')
        self.assertIn('blk=$(part system_a)', s)
        self.assertIn('mount -t ext4 -o ro,noload,nosuid,nodev,noexec "$blk" "$MNT"', s)

    def test_builder(self):
        # No UBI tools (packages-brownie.txt) in an eMMC board's image.
        self.assertEqual(bdr.package_dirs('laser'), bdr.PACKAGE_DIRS)


push = _load('push_brownie_rootfs', os.path.join(HERE, 'linux', 'push-brownie-rootfs.py'))


class Push(unittest.TestCase):
    def tarball(self, d, release):
        import io
        import tarfile
        path = os.path.join(d, 'rootfs.tar.gz')
        with tarfile.open(path, 'w:gz') as t:
            data = (release + '\n').encode()
            info = tarfile.TarInfo('etc/techo5-release')
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
        return path

    def test_board_error(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            laser = self.tarball(d, 'techo5-laser v0.0.1 (abc)')
            self.assertIsNone(push.board_error(laser, 'laser'))
            # The default stays the Echo Dot 4th gen's, for install-brownie.py.
            self.assertIn('--board brownie', push.board_error(laser))
            brownie = self.tarball(d, 'techo5-brownie v1.0.0 (abc)')
            self.assertIsNone(push.board_error(brownie))
            self.assertIn('not an Echo 4th gen root filesystem', push.board_error(brownie, 'laser'))


class LightSensor(unittest.TestCase):
    """boot.sh's check of the light sensor's interrupt, taken out of it and run with sh against a stand-in
    /proc/interrupts and driver folder: a line that is stuck has the driver unbound, any other keeps it."""

    def check(self, per_sleep, bound=True):
        with open(os.path.join(ROOTFS, 'etc', 'techo5', 'boot.sh'), encoding='utf-8') as f:
            src = f.read()
        body = src[src.index('light_irqs() {'):src.index('\nlight_sensor_check\n')]
        with tempfile.TemporaryDirectory() as d:
            irqs, drv, bb = os.path.join(d, 'interrupts'), os.path.join(d, 'tsl2x7x'), os.path.join(d, 'bb')
            os.mkdir(drv)
            if bound:
                open(os.path.join(drv, '2-0039'), 'w').close()
            with open(irqs, 'w') as f:
                f.write(' 22:  5  0  GICv2 thing\n139:   1000          0   mt-eint 111 Level     TSL2X7X_event\n')
            # busybox: awk is awk, and a sleep is the time the interrupt has to fire in.
            with open(bb, 'w') as f:
                f.write('#!/bin/sh\ncase "$1" in\nawk) shift; exec awk "$@";;\n'
                        'sleep) echo "139: %d 0 mt-eint 111 Level TSL2X7X_event" > %s;;\nesac\n'
                        % (1000 + per_sleep, irqs))
            os.chmod(bb, 0o755)
            script = ('BB=%s\nLIGHT_IRQS=%s\nLIGHT_DRIVER=%s\nsay() { echo "$*"; }\n%s\nlight_sensor_check\n'
                      % (bb, irqs, drv, body))
            r = subprocess.run(['sh', '-c', script], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            unbind = os.path.join(drv, 'unbind')
            wrote = None
            if os.path.exists(unbind):
                with open(unbind) as f:
                    wrote = f.read().strip()
            return wrote, r.stdout

    def test_a_stuck_line_unbinds_the_driver(self):
        wrote, out = self.check(1900)
        self.assertEqual(wrote, '2-0039')
        self.assertIn('fired 1900 times in 2 s', out)
        self.assertIn('no room brightness', out)

    def test_the_sensor_s_own_rate_keeps_it(self):
        for per_sleep in (0, 2, 200):
            wrote, out = self.check(per_sleep)
            self.assertIsNone(wrote, per_sleep)
            self.assertEqual(out, '')

    def test_no_driver_bound_does_nothing(self):
        self.assertEqual(self.check(1900, bound=False), (None, ''))


if __name__ == '__main__':
    unittest.main()
