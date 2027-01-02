#!/usr/bin/env python3
"""Offline tests for install-pascal.py. No device: it runs whole against the made-up Dot of test_install_crumpet.py,
with this Echo's partition table, loaders and read-only rescue.

    python3 tools/test_install_pascal.py
"""
import contextlib
import gzip
import hashlib
import importlib.util
import io
import json
import os
import re
import struct
import sys
import tempfile
import types
import unittest
import zlib
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dotimage  # noqa: E402
import techo5lib  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tc = load('test_install_crumpet', 'test_install_crumpet.py')
ip = load('install_pascal', 'install-pascal.py')
ic = ip.ic
read, write = tc.read, tc.write
STOCK = {'boot_a': (0x1300, 0x223f), 'boot_b': (0x2740, 0x367f)}
LK = b'loader' * 1000


def table(slots, spoil=None):
    """brhgptpl_0 with a partition table that has these boot slots."""
    entries = bytearray(32 * 128)
    for n, (name, (first, last)) in enumerate({'misc': (0xa00, 0xbff), **slots}.items()):
        entries[n * 128:n * 128 + 128] = bytes([n + 1] * 32) + struct.pack('<3Q', first, last, 0) + name.encode('utf-16le').ljust(72, b'\0')
    head = bytearray(92)
    head[:16] = b'EFI PART' + struct.pack('<2I', 0x10000, 92)
    struct.pack_into('<Q3I', head, 72, 2, 32, 128, zlib.crc32(entries))
    struct.pack_into('<I', head, 16, zlib.crc32(head))
    out = bytearray(b'BRLYT'.ljust(0x3000, b'\0') + bytes(head).ljust(4096, b'\0') + entries)
    if spoil:
        out[spoil] ^= 1
    return bytes(out).ljust(262144, b'x')


def our_boot(size, name=b'boot_b\0', text=b'techo5-crumpet rescue test'):
    """An image in the shape doebrite_bootchain gives it, as far as the installer looks."""
    ramdisk = gzip.compress(text, mtime=0)
    image = bytearray(b'\xff' * size)
    line = b'bootopt=x initrd=%#x,%#x y\0' % (ip.STAGING + 0x20000, len(ramdisk))
    image[:8], image[0x40:0x40 + len(line)] = b'ANDROID!', line
    image[ip.SLOT_NAME_AT:ip.SLOT_NAME_AT + len(name)] = name
    at = ip.PAYLOAD_AT + 0x20000
    image[at:at + len(ramdisk)] = ramdisk
    return bytes(image)


BUILDER = '''
import json, sys
a = sys.argv[1:]
json.dump(a, open(%(log)r, 'w'))
if %(stop)r:
    sys.exit('no image for this loader')
open(a[a.index('-o') + 1], 'wb').write(open(%(image)r, 'rb').read())
'''


@unittest.skipUnless(tc.LINUX, 'needs a Linux shell')
class Install(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = t = os.path.realpath(tmp.name)
        self.mt8167 = tc.unlock_folder(t + '/mt8167')
        write(self.mt8167 + '/pascal-recovery-ro.bin', b'rescue')
        self.about(board='pascal', readonly=True)
        write(self.mt8167 + '/tools/doebrite_bootchain.py', 'BOARDS = ("doebrite", "pascal")')
        write(self.mt8167 + '/donor-cache/zImage-dtb', b'kernel')
        self.adb = t + '/adb'
        tc.script(self.adb, tc.ADB)
        self.rootfs = tc.rootfs(t + '/rootfs.tar.gz', {**tc.FILES, 'etc/techo5/boards/pascal': (b'', 0o644)})
        write(t + '/pass', 'correct horse\n')
        self.image = our_boot(8 * ic.ERASE)
        write(t + '/image', self.image)
        self.builder()
        ip.Run.args = ip.Run.lk = None
        ip.Run.own_words = ()
        for p in (mock.patch.dict(os.environ, {'TECHO5_NO_PROMPT': '1'}), mock.patch.object(ic, 'LEBS', 4),
                  mock.patch.object(ic, 'BOOT_BYTES', 8 * ic.ERASE), mock.patch.object(ic, 'PIECE', 8000),
                  mock.patch.object(ic, 'usb_python', lambda folder, given: sys.executable),
                  mock.patch.object(ip, 'repo_root', lambda: t + '/repo'), mock.patch.object(ic.time, 'sleep', lambda s: None),
                  mock.patch.dict(tc.PARTS, {'lk_a': 'mtd2', 'lk_b': 'mtd3'})):
            p.start()
            self.addCleanup(p.stop)

    def about(self, **kw):
        write(self.mt8167 + '/pascal-recovery-ro.json', json.dumps(
            {'persistent_operations': [], 'bundle_sha256': hashlib.sha256(b'rescue').hexdigest(), **kw}))

    def builder(self, stop=False):
        write(self.tmp + '/repo/tools/linux/build-pascal-image.py',
              BUILDER % dict(log=self.tmp + '/built', stop=stop, image=self.tmp + '/image'))

    def echo(self, slots=None, lk=(LK, LK), product='pascal', readonly='1', preloader=None, **kw):
        with mock.patch.object(tc, 'PARTS', {n: d for n, d in tc.PARTS.items() if not n.startswith('lk_')}):
            d = tc.Dot(self.tmp + '/echo', preloader=preloader or table(slots or ip.WIDE), **kw)
        for name, data in zip(('lk_a', 'lk_b'), lk):
            write(d.part(name), data.ljust(6 * ic.ERASE, b'\xff'))
            with open(d.root + '/proc/mtd', 'a') as f:
                f.write('%s: 00180000 00040000 "%s"\n' % (tc.PARTS[name], name))
        d.props(product, readonly)
        p = mock.patch.dict(os.environ, {'FAKE_DOT': d.root})
        p.start()
        self.addCleanup(p.stop)
        return d

    def run_installer(self, *args, name='Kitchen'):
        cmd = ['install-pascal.py', '--mt8167', self.mt8167, '--adb', self.adb, '--backups', self.tmp + '/backups',
               '--work', self.tmp + '/work'] + list(args)
        if '--select' not in args and '--restore' not in args:
            cmd += ['--inputs', self.tmp, '--no-wait', '--name', name, '--wifi', 'Net', '--wifi-passphrase-file', self.tmp + '/pass']
            cmd += [] if '--rootfs' in args else ['--rootfs', self.rootfs]
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', cmd), contextlib.redirect_stdout(out):
            try:
                ic.main()
            except techo5lib.Fail as e:
                return out.getvalue(), str(e)
        return out.getvalue(), None

    def refused(self, d, *args, says):
        before = d.fingerprint()
        out, stopped = self.run_installer('--force', *args)
        self.assertRegex(stopped or 'it did not stop', says)
        self.assertEqual(d.fingerprint(), before, out)

    def test_a_new_install(self):
        d = self.echo()
        boot_b, kept = read(d.part('boot_b')), d.fingerprint(but=('boot_b', 'misc', 'system_b'))
        out, stopped = self.run_installer('--force')
        self.assertIsNone(stopped, out)
        self.assertEqual(d.slots(), (0x8e, 0x8f))
        self.assertEqual(read(d.part('boot_b')), self.image)
        self.assertEqual(d.fingerprint(but=('boot_b', 'misc', 'system_b')), kept)
        self.assertEqual(read(d.file('techo5-store/techo5/slots/a.state')), b'good\n')
        self.assertEqual(read(d.file('techo5-store/techo5/slots/a/usr/local/bin/echod')), tc.FILES['usr/local/bin/echod'][0])
        self.assertEqual(read(d.file('misc/echolocal/name')), b'Kitchen')
        self.assertEqual(read(self.tmp + '/backups/%s/boot_b.img' % tc.SERIAL), boot_b)
        # The loader's copy went to the builder, and is not left behind.
        built = json.loads(read(self.tmp + '/built'))
        self.assertEqual(built[built.index('--lk') + 1], self.tmp + '/work/pascal-lk_b.img')
        self.assertEqual(os.listdir(self.tmp + '/work'), [])
        # Slot B is chosen last, and only boot_b is written.
        commands = read(d.root + '/commands').decode()
        self.assertEqual(re.findall(r'(bcb-select|write /dev/mtd/\w+)', commands), ['write /dev/mtd/mtd15', 'bcb-select'])

    def test_it_speaks_of_an_echo(self):
        self.echo()
        out, stopped = self.run_installer('--force', name='Office Dot')
        self.assertIsNone(stopped, out)
        self.assertIn("finds 'Office Dot'", out)
        self.assertNotRegex(out.replace('Office Dot', ''), r'\bDot')
        self.assertEqual(read(os.path.join(os.environ['FAKE_DOT'], 'volume_b/misc/echolocal/name')), b'Office Dot')

    def test_a_dry_run_writes_nothing(self):
        d = self.echo()
        before = d.fingerprint()
        out, stopped = self.run_installer('--dry-run')
        self.assertIsNone(stopped, out)
        self.assertEqual(d.fingerprint(), before)
        self.assertEqual(read(self.tmp + '/backups/%s/techo5-pascal-boot_b.img' % tc.SERIAL), self.image)

    def test_there_and_back(self):
        d = self.echo()
        fire_os = {n: d.fingerprint()[n] for n in ('boot_a', 'boot_b', 'system_a', 'system_b')}
        self.run_installer('--force')
        out, stopped = self.run_installer('--select', 'a')
        self.assertIsNone(stopped, out)
        self.assertEqual(d.slots()[0] & 15, 15)
        out, stopped = self.run_installer('--select', 'b')
        self.assertIsNone(stopped, out)
        self.assertEqual(d.slots(), (0x8e, 0x8f))
        out, stopped = self.run_installer('--force')
        self.assertIsNone(stopped, out)
        out, stopped = self.run_installer('--restore', '--force')
        self.assertIsNone(stopped, out)
        self.assertEqual({n: d.fingerprint()[n] for n in fire_os}, fire_os)
        self.assertEqual(ic.Flash.chosen(d.slots()), 'a')

    def test_it_makes_the_volumes_device_files(self):
        self.echo()
        self.run_installer('--dry-run')
        self.assertIn('mknod -m 600', read(os.environ['FAKE_DOT'] + '/commands').decode())

    def test_an_echo_that_is_not_unlocked(self):
        self.refused(self.echo(slots=STOCK), says='not enlarged')

    def test_a_damaged_partition_table(self):
        self.refused(self.echo(preloader=table(ip.WIDE, spoil=0x4000 + 200)), says='not enlarged')

    def test_two_different_loaders(self):
        self.refused(self.echo(lk=(LK, LK + b'x')), says='not the same')

    def test_another_board(self):
        self.refused(self.echo(product='crumpet'), says='not an Echo 3rd gen')

    def test_slot_a_is_never_written(self):
        self.refused(self.echo(), '--boot-slot', 'a', says='slot B only')
        self.assertRaises(techo5lib.Fail, ip.Flash(None, {}).write_boot, 'x', 'boot_a')

    def test_a_bad_block_in_boot_b(self):
        d = self.echo()
        d.fault('bad-block-mtd15')
        self.refused(d, says='boot_b cannot be used')

    def test_a_release_without_this_echo(self):
        self.refused(self.echo(), '--rootfs', tc.rootfs(self.tmp + '/other.tgz'), says='not made for this Echo.*supports the Echo 3rd gen')

    def test_it_takes_its_own_files_from_a_release(self):
        # The Dot 3's has another daemon: a release gives this Echo arm-pascal, and one without it is refused.
        asked = []

        class Release:
            version, rel, alpine = 'v1.0.123', types.SimpleNamespace(dir=self.tmp + '/rel'), self.tmp + '/alpine.tgz'

            def __init__(rel, work, tag, board):
                asked.append(board)
                rel.rootfs = self.rootfs
        os.makedirs(self.tmp + '/rel')
        write(self.tmp + '/alpine.tgz', b'alpine')
        a = types.SimpleNamespace(rootfs=None, inputs=None, work=self.tmp, release='latest')
        with mock.patch.object(ic, 'DotRelease', Release), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ic.get_release(a), (self.rootfs, self.tmp + '/rel', 'v1.0.123'))
        self.assertEqual(asked, ['pascal'])
        self.assertEqual(dotimage.ROOTFS_KEYS['pascal'], 'arm-pascal')
        self.assertEqual(dotimage.ROOTFS_KEYS[tc.ic.RELEASE_BOARD], 'arm-donut')
        # The installer of the Dot 2 and Dot 3 never takes this Echo for one of its own.
        self.assertFalse(dotimage.donut_platform('pascal'))
        self.assertNotIn('pascal', dotimage.BOARD_TYPE_IDS.values())

    def test_an_unlock_tool_without_this_echo(self):
        d = self.echo()
        write(self.mt8167 + '/tools/doebrite_bootchain.py', '')
        self.refused(d, says='supports the Echo 3rd gen')
        self.about(board='crumpet')
        self.refused(d, says='not the rescue system for this Echo')

    def test_a_boot_image_that_cannot_be_made(self):
        d = self.echo()
        self.builder(stop=True)
        self.refused(d, says='no image for this loader')
        self.builder()
        write(self.tmp + '/image', our_boot(8 * ic.ERASE, text=b'something else'))
        self.refused(d, says='does not read back')

    def test_cut_short_it_still_starts_fire_os(self):
        for fault, text in (('unplugged-at-piece', '2'), ('rot', ''), ('write-cut', ''), ('boot-byte', '')):
            with self.subTest(fault), tempfile.TemporaryDirectory(dir=self.tmp) as t, mock.patch.object(self, 'tmp', t):
                write(t + '/pass', 'correct horse\n')
                d = self.echo()
                d.fault(fault, text)
                out, stopped = self.run_installer('--force')
                self.assertTrue(stopped, out)
                self.assertEqual(ic.Flash.chosen(d.slots()), 'a')
                os.remove(d.root + '/faults/' + fault)
                write(d.root + '/state', 'rescue')
                out, stopped = self.run_installer('--force')
                self.assertIsNone(stopped, out)
                self.assertEqual(d.slots(), (0x8e, 0x8f))


class Images(unittest.TestCase):
    def test_which_images_are_ours(self):
        size = 8 * ic.ERASE
        self.assertTrue(ip.is_techo5_boot(our_boot(size)))
        for other in (our_boot(size, name=b'boot_a\0'), our_boot(size, text=b'a recovery'), tc.boot_image(b'fire os'), b'', b'\xff' * size):
            self.assertFalse(ip.is_techo5_boot(other))

    def test_the_partition_table(self):
        self.assertTrue(ip.enlarged(table(ip.WIDE)))
        for other in (table(STOCK), table({**ip.WIDE, 'boot_b': ip.WIDE['boot_a']}), table(ip.WIDE, 0x3000), table(ip.WIDE, 0x3040),
                      b'', b'\xff' * 262144):
            self.assertFalse(ip.enlarged(other))


if __name__ == '__main__':
    unittest.main()
