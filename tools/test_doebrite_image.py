#!/usr/bin/env python3
"""Offline tests for the Echo Dot 3rd gen with clock (doebrite): its boot image builder
(tools/linux/build-doebrite-image.py), and what the scripts on the Dot make of its device type. No device.

    python3 tools/test_doebrite_image.py

With TECHO5_MT8167 naming echo-mt8167-installer's folder and TECHO5_DOEBRITE_FIRMWARE a folder with boot.img and lk.img
out of an update file of Amazon's, an image is made of those too. That needs a Python with keystone, and --inputs in
TECHO5_INPUTS.
"""
import gzip
import hashlib
import importlib.util
import os
import re
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tc = load('test_crumpet_image_for_doebrite', os.path.join(HERE, 'test_crumpet_image.py'))
build = load('build_doebrite_image', os.path.join(HERE, 'linux', 'build-doebrite-image.py'))
crumpet, text = build.crumpet, tc.text
RAMDISK = gzip.compress(b'techo5-crumpet rescue', mtime=0)
TYPE, OTHER = 'A30YDR2MK8HMRV', 'A1RABVCI4QCIKC'


def wrap(inner, slot='b', extra=b'dtb' * 1000):
    """The container, laid out as doebrite_bootchain.wrap_boot_image does."""
    header, kernel = crumpet.parse_boot(inner, 'inner')
    kernel = kernel[crumpet.MTK_HDR:]
    size = struct.unpack_from('<I', inner, 16)[0]
    at = crumpet.PAGE + len(crumpet.pad(inner[crumpet.PAGE:crumpet.PAGE + struct.unpack_from('<I', inner, 8)[0]]))
    ramdisk = inner[at:at + size]
    payload = (kernel + extra).ljust((len(kernel + extra) + 0xFFF) & ~0xFFF, b'\0')
    line = b' '.join([b'bootopt=64S3,32N2,32N2', b'initrd=%#x,%#x' % (build.STAGING + len(payload), size),
                      b'androidboot.slot_suffix=_' + slot.encode()] +
                     [w for w in header[64:576].split(b'\0')[0].split() if not w.startswith(b'bootopt=')])
    out = bytearray(crumpet.BOOT_MAX)
    out[:8] = b'ANDROID!'
    struct.pack_into('<I', out, 36, build.WRAPPED_PAGE)
    out[64:64 + len(line)] = line
    out[build.PAYLOAD_AT:build.PAYLOAD_AT + len(payload) + size] = payload + ramdisk
    return bytes(out)


class Container(tc.Image):
    """The other builder's tests, whose code this one uses, and the container round its image."""

    def inner(self, line=b'bootopt=64S3,32N2,32N2 quiet'):
        header, kernel = crumpet.parse_boot(tc.boot(tc.zimage()), 'boot_a')
        header = header[:64] + line.ljust(512, b'\0') + header[576:]
        return crumpet.boot_image(header, build_stub(kernel, self.stub), RAMDISK)

    def setUp(self):
        super().setUp()
        known = dict(crumpet.STUBS)
        self.addCleanup(lambda: (crumpet.STUBS.clear(), crumpet.STUBS.update(known)))
        with open(self.stub, 'rb') as f:
            crumpet.STUBS[hashlib.sha256(f.read()).hexdigest()] = 'test'

    def test_taken_out_again(self):
        inner = self.inner()
        image = wrap(inner)
        self.assertTrue(build.is_wrapped(image))
        self.assertFalse(build.is_wrapped(inner))
        self.assertEqual(build.wrapped_ramdisk(image)[1], RAMDISK)
        out = build.unwrap(image, 'boot_a')
        header, kernel = crumpet.parse_boot(out, 'boot_a')
        self.assertEqual(kernel[crumpet.MTK_HDR:], crumpet.parse_boot(inner, 'x')[1][crumpet.MTK_HDR:])
        line = header[64:576].split(b'\0')[0]
        self.assertEqual(line, b'bootopt=64S3,32N2,32N2 quiet')

    def test_one_that_cannot_be_taken_out(self):
        image = bytearray(wrap(self.inner()))
        no_stub = bytearray(image)
        no_stub[build.PAYLOAD_AT + 0x80] ^= 1
        cut = bytearray(image)
        struct.pack_into('<I', cut, build.PAYLOAD_AT + crumpet.ZIMAGE_END_AT, 0x7fffffff)
        nowhere = image.replace(b'initrd=0x45', b'initrd=0x44')
        for bad in (no_stub, cut, nowhere, image.replace(b'initrd=', b'initrx=')):
            with self.assertRaises(SystemExit):
                build.unwrap(bytes(bad), 'boot_a')


def build_stub(kernel, stub):
    return crumpet.with_stub(kernel, stub)


class Scripts(unittest.TestCase):
    def test_they_parse(self):
        for path in (('init-crumpet',), ('rootfs-donut', 'etc', 'techo5', 'boot.sh'),
                     ('rootfs-donut', 'usr', 'local', 'sbin', 'to-android'),
                     ('rootfs-donut', 'usr', 'local', 'sbin', 'techo5-vendor-wake-adopt')):
            r = subprocess.run(['sh', '-n', os.path.join(build.HERE, *path)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_root_filesystem_has_its_mark(self):
        for board in ('crumpet', 'doebrite'):
            self.assertTrue(os.path.exists(os.path.join(build.HERE, 'rootfs-donut', 'etc', 'techo5', 'boards', board)))

    def run_sh(self, script, kind, root):
        """A piece of a script, with the paths it reads and writes led into a folder and the shell's own tools."""
        with open(os.path.join(root, 'type'), 'wb') as f:
            f.write(kind.encode() + b'\0')
        script = script.replace('$BB ', '').replace('/proc/idme/device_type_id', root + '/type')
        script = re.sub(r'(?:/newroot)?/run/techo5', root, script)
        r = subprocess.run(['sh', '-c', script], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return r.stdout.decode()

    @unittest.skipIf(os.name == 'nt', 'needs a POSIX shell')
    def test_the_ramdisk_and_boot_sh_agree_which_dot_it_is(self):
        init = text('init-crumpet')
        start = init.index('	echo crumpet > /newroot/run/techo5/board')
        write = init[start:init.index("\n	# Tells the daemon's updater", start)]
        boot = text('rootfs-donut', 'etc', 'techo5', 'boot.sh')
        read = boot[boot.index('\nCRUMPET=\n'):boot.index('\nINPLACE=')]
        with tempfile.TemporaryDirectory() as root:
            for kind, board in ((TYPE, 'doebrite'), (OTHER, 'crumpet'), ('', 'crumpet')):
                self.assertEqual(self.run_sh(write + read + '\necho "$BOARD,$CRUMPET"', kind, root), board + ',1\n')
            # The 2018 Dot 3's ramdisk writes no board.
            os.remove(os.path.join(root, 'board'))
            self.assertEqual(self.run_sh(read + '\necho "$BOARD,$CRUMPET"', 'A32DDESGESSHZA', root), ',\n')

    @unittest.skipIf(os.name == 'nt', 'needs a POSIX shell')
    def test_the_helpers_know_it_too(self):
        android = text('rootfs-donut', 'usr', 'local', 'sbin', 'to-android')
        adopt = text('rootfs-donut', 'usr', 'local', 'sbin', 'techo5-vendor-wake-adopt')
        nand = adopt[adopt.index('\nNAND=\n'):adopt.index('\nif [ -n "$NAND" ]')].replace('bb tr', 'tr') + '\necho "nand=$NAND"'
        with tempfile.TemporaryDirectory() as root:
            for kind, guide in ((TYPE, 'install-doebrite.md'), (OTHER, 'install-crumpet.md')):
                self.assertIn('docs/' + guide, self.run_sh(android, kind, root))
                self.assertEqual(self.run_sh(nand, kind, root), 'nand=1\n')
            self.assertIn('This reboots into Fire OS', self.run_sh(android, 'A32DDESGESSHZA', root))
            self.assertEqual(self.run_sh(nand, 'A32DDESGESSHZA', root), 'nand=\n')


@unittest.skipUnless(os.environ.get('TECHO5_MT8167') and os.environ.get('TECHO5_DOEBRITE_FIRMWARE'),
                     'needs echo-mt8167-installer and an update file of Amazon\'s')
class RealFirmware(unittest.TestCase):
    def make(self, tmp, name, boot):
        out, ram = os.path.join(tmp, name + '.img'), os.path.join(tmp, name + '.ram')
        fw = os.environ['TECHO5_DOEBRITE_FIRMWARE']
        r = subprocess.run([sys.executable, os.path.join(build.HERE, 'build-doebrite-image.py'), '--boot', boot, '--lk',
                            os.path.join(fw, 'lk.img'), '--mt8167', os.environ['TECHO5_MT8167'], '--ramdisk-out', ram,
                            '--release', 'test', '-o', out], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(r.returncode, 0, r.stdout.decode())
        return crumpet.read(out), crumpet.read(ram)

    def test_from_amazons_boot_and_from_one_already_in_a_container(self):
        stock = os.path.join(os.environ['TECHO5_DOEBRITE_FIRMWARE'], 'boot.img')
        with tempfile.TemporaryDirectory() as tmp:
            image, ram = self.make(tmp, 'first', stock)
            self.assertEqual(build.wrapped_ramdisk(image)[1], ram)
            kernel = crumpet.parse_boot(build.unwrap(image, 'image'), 'image')[1][crumpet.MTK_HDR:]
            theirs = crumpet.parse_boot(crumpet.read(stock), 'boot')[1][crumpet.MTK_HDR:]
            self.assertEqual(kernel[crumpet.STUB_PAGE:], theirs)
            self.assertEqual(self.make(tmp, 'again', os.path.join(tmp, 'first.img'))[0], image)


if __name__ == '__main__':
    unittest.main()
