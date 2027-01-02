#!/usr/bin/env python3
"""Offline tests for the Echo Dot 3rd gen with clock's installer (install-doebrite.py), against the made-up Dot of
test_install_crumpet.py with this one's partition table, loader and unlock. What the two installers share is run again
here, on this Dot. No device.

    python3 tools/test_install_doebrite.py
"""
import gzip
import importlib.util
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


di = load('install_doebrite', os.path.join(HERE, 'install-doebrite.py'))
# A copy of the other installer's tests of its own, turned to this one.
tc = load('test_install_crumpet_for_doebrite', os.path.join(HERE, 'test_install_crumpet.py'))
tc.ic = ic = di.base
techo5lib = tc.techo5lib

BLOCK = 262144
LK = b'LK of the unit'.ljust(6 * BLOCK, b'\xff')
TABLE = {name: name.encode().ljust(16, b'.').ljust(BLOCK, b'\0') for name in ('unlocked', 'stock', 'shared')}

# Stands for echo-mt8167-installer's module: the same names, on a table that only says which one it is.
CHAIN = r'''
PAGE_SIZE, PAYLOAD_OFFSET, STAGING, BOOT_SLOT_PHYSICAL_SIZE = 0x03293368, 0x100000, 0x45000000, 0xF40000
BOOT_SLOT_CHAINB_SIZE = 0x4000000
def table(image):
    name = image[:16].rstrip(b'.').decode('latin-1')
    if len(image) != 262144 or name not in ('unlocked', 'stock', 'shared'):
        raise ValueError('GPT header signature missing')
    return name
def is_gpt_64m(image):
    return table(image) == 'unlocked'
def classify_boot_slot_safety(image, shell):
    if table(image) == 'shared':
        return 'shared_gpt'
    return 'stale_session' if shell('cat /proc/mtd').count('stale') else 'independent'
def validate_lk(lk):
    if not lk.startswith(b'LK of the unit'):
        raise ValueError('Connected LK does not match the qualified Doebrite LK build')
'''

crumpet_dot, crumpet_folder = tc.Dot, tc.unlock_folder


class Dot(crumpet_dot):
    def __init__(self, folder, table='unlocked', lk_a=LK, lk_b=LK, slot_bytes=0x4000000, **kw):
        # The unlock leaves tee1 and the preloader as they were here.
        super().__init__(folder, tee1=b'z' * len(tc.TEE1), preloader=TABLE.get(table, table), **kw)
        self.props('doebrite', '0')
        lines = [x for x in tc.read(self.root + '/proc/mtd').decode().splitlines() if '"boot_' not in x]
        lines += ['%s: %08x 00040000 "%s"' % (tc.PARTS[n], slot_bytes, n) for n in ('boot_a', 'boot_b')]
        for name, dev, data in (('lk_a', 'mtd2', lk_a), ('lk_b', 'mtd3', lk_b)):
            lines.append('%s: 00180000 00040000 "%s"' % (dev, name))
            tc.write('%s/dev/mtd/%s' % (self.root, dev), data)
        tc.write(self.root + '/proc/mtd', '\n'.join(lines) + '\n')


def unlock_folder(folder):
    crumpet_folder(folder)
    about = tc.json.loads(tc.read(folder + '/crumpet-recovery.json'))
    for end in ('.bin', '.json'):
        os.rename(folder + '/crumpet-recovery' + end, folder + '/doebrite-recovery' + end)
    tc.write(folder + '/doebrite-recovery.json', tc.json.dumps(dict(about, board='doebrite')))
    tc.write(folder + '/tools/doebrite_bootchain.py', CHAIN)
    return folder


tc.Dot, tc.unlock_folder = Dot, unlock_folder
tc.FILES['etc/techo5/boards/doebrite'] = (b'', 0o644)


class ThisInstaller:
    """The other installer's tests with this one's main, and a stand-in for the Python with keystone."""

    def setUp(self):
        super().setUp()
        # Every folder's module is its own.
        sys.modules.pop('doebrite_bootchain', None)
        for p in (mock.patch.object(ic, 'main', di.main), mock.patch.object(di, 'keystone_python', lambda *a: sys.executable)):
            p.start()
            self.addCleanup(p.stop)


@unittest.skipUnless(tc.LINUX, 'needs a Linux shell')
class Install(ThisInstaller, tc.Install):
    pass


@unittest.skipUnless(tc.LINUX, 'needs a Linux shell')
class Stops(ThisInstaller, tc.Stops):
    def test_the_wrong_dot(self):
        d = self.dot()
        d.props('crumpet', '0')
        self.assertNotIn('without', self.stops(d, 'not an Echo Dot 3rd gen with clock'))

    def test_the_read_only_rescue(self):
        d = self.dot()
        d.props('doebrite', '1')
        self.stops(d, 'read-only rescue')

    def test_no_unlock(self):
        for name, kw, words in (
                ('stock', dict(table='stock', slot_bytes=0xF40000), 'the boot slots have Amazon\'s size'),
                ('shared', dict(table='shared'), 'both boot slots are the same flash'),
                ('other', dict(table=b'?' * BLOCK), "partition table is not one echo-mt8167-installer knows"),
                ('not-restarted', dict(slot_bytes=0xF40000), 'the unlock was changed since this rescue system started')):
            for args in (('--force',), ('--force', '--dry-run'), ('--select', 'b')):
                with self.subTest(name, args=args):
                    self.stops(self.dot(name + args[-1], **kw), words, args=args)

    def test_a_loader_the_boot_image_is_not_made_for(self):
        other = b'another'.ljust(len(LK), b'\xff')
        self.stops(self.dot('a', lk_a=other), 'lk_a')
        self.stops(self.dot('b', lk_b=other), 'lk_b')

    def test_slots_not_marked_as_ones_that_work(self):
        for name, marks in (('a', b'\x7f\x8e'), ('b', b'\x8f\x7e')):
            misc = bytearray(b'\xff' * 2097152)
            misc[0x360:0x367] = b'\0ABB\1' + marks
            self.dot(name, misc=bytes(misc))
            out, stopped = self.run_installer('--force', '--dry-run')
            self.assertIsNone(stopped, out)
            self.assertIn('not both slots are marked', out)

    def test_a_root_filesystem_for_the_dot_without_a_clock(self):
        d = self.dot()
        tc.rootfs(self.rootfs, {k: v for k, v in tc.FILES.items() if k != 'etc/techo5/boards/doebrite'})
        self.assertIn('has no release', self.stops(d, 'was not made for this Dot'))
        self.assertEqual(tc.read(d.root + '/state'), b'fastboot')

    def test_a_part_that_does_not_read(self):
        # Not tee1, which nothing here looks at, and both loaders, which it does.
        for n, dev in enumerate(('ubi1_0', 'ubi1_1', 'mtd/mtd0', 'mtd/mtd2', 'mtd/mtd3', 'mtd/mtd9', 'mtd/mtd13', 'mtd/mtd15')):
            d = self.dot('dot%d' % n)
            d.fault('unreadable', '/dev/' + dev)
            self.stops(d, '/dev/%s was not read whole' % dev)

    def test_a_copy_that_does_not_match(self):
        # Already the partition table's, before there is a folder for copies; and nothing half made is left.
        d = self.dot()
        d.fault('copy-short')
        self.stops(d, 'does not match the Dot')
        left = [f for at in ('/backups', '/work') for _, _, files in os.walk(self.tmp + at) for f in files]
        self.assertEqual([f for f in left if f.endswith(('.img', '.bin', '.partial'))], [])

    def test_a_bad_block_anywhere_in_boot_a_keeps_techo5_out_of_it(self):
        self.skipTest('TECHO5 never goes in slot A on this Dot (test_not_in_slot_a)')

    def test_not_in_slot_a(self):
        d = self.dot()
        for args in (('--boot-slot', 'a'), ('--boot-slot=a',), ('--boot-slot', 'b'), ('--boot', 'a')):
            self.stops(d, 'stays in slot A', args=('--force',) + args)


@unittest.skipUnless(tc.LINUX, 'needs a Linux shell')
class Select(ThisInstaller, tc.Select):
    def test_the_way_back_does_not_ask_for_the_unlock(self):
        d = self.dot(table='stock', slot_bytes=0xF40000)
        out, stopped = self.run_installer('--select', 'a')
        self.assertIsNone(stopped, out)
        self.assertEqual(ic.Flash.chosen(d.slots()), 'a')


@unittest.skipUnless(tc.LINUX, 'needs a Linux shell')
class Restore(ThisInstaller, tc.Restore):
    pass


class UnlockFolder(unittest.TestCase):
    def setUp(self):
        tmp = tc.tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sys.modules.pop('doebrite_bootchain', None)
        self.folder = unlock_folder(tmp.name)

    def refused(self, words):
        with self.assertRaises(techo5lib.Fail) as e:
            ic.unlock_tools(self.folder)
        self.assertIn(words, str(e.exception))

    def test_as_it_should_be(self):
        self.assertTrue(ic.unlock_tools(self.folder)[0].endswith('doebrite-recovery.bin'))
        self.assertEqual(di.Unlock.folder, self.folder)

    def test_one_that_does_not_know_this_dot(self):
        os.remove(self.folder + '/tools/doebrite_bootchain.py')
        self.refused('no tools/doebrite_bootchain.py')

    def test_one_that_makes_the_images_another_way(self):
        tc.write(self.folder + '/tools/doebrite_bootchain.py', CHAIN + 'PAYLOAD_OFFSET = 0x200000\n')
        self.refused('another way')

    def test_the_rescue_of_the_dot_without_a_clock(self):
        about = tc.json.loads(tc.read(self.folder + '/doebrite-recovery.json'))
        tc.write(self.folder + '/doebrite-recovery.json', tc.json.dumps(dict(about, board='crumpet')))
        self.refused('not the rescue system for this Dot')


class BootImage(unittest.TestCase):
    """Which boot images are taken for TECHO5's, and how the builder is called."""

    def wrapped(self, ramdisk):
        out = bytearray(0xF40000)
        out[:8] = b'ANDROID!'
        out[36:40] = di.image.WRAPPED_PAGE.to_bytes(4, 'little')
        at = 0x9000
        line = b'bootopt=x initrd=0x%x,0x%x androidboot.slot_suffix=_b' % (di.image.STAGING + at, len(ramdisk))
        out[64:64 + len(line)] = line
        at += di.image.PAYLOAD_AT
        out[at:at + len(ramdisk)] = ramdisk
        return bytes(out)

    def test_ours_is_told_from_another(self):
        self.assertTrue(ic.is_techo5_boot(self.wrapped(gzip.compress(b'... techo5-crumpet rescue ...'))))
        self.assertTrue(ic.is_techo5_boot(tc.OUR_BOOT))
        for other in (self.wrapped(gzip.compress(b'Fire OS')), self.wrapped(b'not a ramdisk'), self.wrapped(b'\x1f\x8bcut short'),
                      tc.boot_image(b'fire os'), b'\xff' * 9000, b''):
            self.assertFalse(ic.is_techo5_boot(other))

    def test_the_builder_gets_this_dots_loader_and_slot_b(self):
        with tc.tempfile.TemporaryDirectory() as tmp:
            out, seen = tmp + '/out.img', {}

            def run(cmd, **kw):
                seen['cmd'], seen['lk'] = cmd, tc.read(cmd[cmd.index('--lk') + 1])
                tc.write(out, b'x')
                return mock.Mock(returncode=0, stdout=b'')
            with mock.patch.object(di.subprocess, 'run', run), mock.patch.object(di.Unlock, 'python', 'py'), \
                    mock.patch.object(di.Unlock, 'lk', LK), tc.contextlib.redirect_stdout(tc.io.StringIO()):
                ic.build_boot_image('boot_a.img', 'inputs', 'folder', None, out)
            self.assertEqual((seen['cmd'][0], seen['lk']), ('py', LK))
            self.assertEqual(seen['cmd'][seen['cmd'].index('--slot') + 1], 'b')
            self.assertEqual(os.listdir(tmp), ['out.img'])

    def test_the_other_installer_is_as_it_was(self):
        other = load('install_crumpet_again', os.path.join(HERE, 'install-crumpet.py'))
        self.assertEqual((other.BOARD, other.RESCUE_IMAGE, other.BOARD_MARK),
                         ('crumpet', 'crumpet-recovery', 'etc/techo5/boards/crumpet'))


if __name__ == '__main__':
    unittest.main()
