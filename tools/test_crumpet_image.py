#!/usr/bin/env python3
"""Offline tests for the Echo Dot 3rd gen, 2019 (crumpet): its boot image builder (tools/linux/build-crumpet-image.py)
against made-up boot images, and what its ramdisk (init-crumpet) and the Dot 3's boot.sh agree on. No device.

    python3 tools/test_crumpet_image.py
"""
import hashlib
import importlib.util
import os
import re
import shutil
import struct
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
LINUX = os.path.join(HERE, 'linux')
spec = importlib.util.spec_from_file_location('build_crumpet_image', os.path.join(LINUX, 'build-crumpet-image.py'))
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


def text(*path):
    with open(os.path.join(LINUX, *path), encoding='utf-8') as f:
        return f.read()


def zimage(size=8192):
    z = bytearray(b'\x5a' * size)
    struct.pack_into('<I', z, build.ZIMAGE_MAGIC_AT, build.ZIMAGE_MAGIC)
    return bytes(z)


def boot(payload, **change):
    f = dict(ka=build.KERNEL_ADDR, ra=build.RAMDISK_ADDR, ta=build.TAGS_ADDR, page=build.PAGE, second=0, dt=0,
             mtk=build.MTK_MAGIC, size=len(payload))
    f.update(change)
    kernel = struct.pack('<2I', f['mtk'], f['size']).ljust(build.MTK_HDR, b'\xff') + payload
    head = b'ANDROID!' + struct.pack('<9I', len(kernel), f['ka'], 16, f['ra'], f['second'], 0, f['ta'], f['page'], f['dt'])
    return head.ljust(build.PAGE, b'\0') + build.pad(kernel) + build.pad(b'r' * 16)


class Image(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # A stub of ours: an ARM zImage header of its own, code, and a word of zeros at its end.
        stub = bytearray(b'\x11' * 0x180 + bytes(4))
        struct.pack_into('<I', stub, build.ZIMAGE_MAGIC_AT, build.ZIMAGE_MAGIC)
        struct.pack_into('<I', stub, build.ZIMAGE_END_AT, 0)
        self.stub = os.path.join(self.tmp.name, 'slot-entry.bin')
        with open(self.stub, 'wb') as f:
            f.write(stub)
        known = dict(build.STUBS)
        self.addCleanup(lambda: (build.STUBS.clear(), build.STUBS.update(known)))
        build.STUBS[hashlib.sha256(stub).hexdigest()] = 'test'

    def test_a_stock_boot_a_gets_the_stub_in_front_of_its_own_kernel(self):
        z = zimage()
        _, kernel = build.parse_boot(boot(z), 'boot_a')
        self.assertIsNone(build.stub_of(kernel[build.MTK_HDR:]))
        out = build.with_stub(kernel, self.stub)
        self.assertEqual(out[build.MTK_HDR + build.STUB_PAGE:], z)
        total = len(z) + build.STUB_PAGE
        self.assertEqual(struct.unpack_from('<2I', out), (build.MTK_MAGIC, total))
        self.assertEqual(struct.unpack_from('<I', out, build.MTK_HDR + build.ZIMAGE_END_AT)[0], total)
        self.assertEqual(build.stub_of(out[build.MTK_HDR:]), 'test')

    def test_a_kernel_with_the_stub_is_kept_as_it_is(self):
        _, kernel = build.parse_boot(boot(zimage()), 'boot_a')
        once = build.with_stub(kernel, self.stub)
        self.assertEqual(build.with_stub(once, None), once)
        self.assertEqual(build.with_stub(once, self.stub), once)

    def test_no_stub_and_an_unknown_one_are_refused(self):
        _, kernel = build.parse_boot(boot(zimage()), 'boot_a')
        with self.assertRaises(SystemExit) as e:
            build.with_stub(kernel, None)
        self.assertIn('--slot-entry', str(e.exception))
        other = os.path.join(self.tmp.name, 'other.bin')
        with open(other, 'wb') as f:
            f.write(b'\x22' * 64)
        with self.assertRaises(SystemExit):
            build.with_stub(kernel, other)

    def test_what_the_loader_does_not_boot_is_refused(self):
        z = zimage()
        for change in (dict(ka=0x40080000), dict(ra=0x45000000), dict(ta=0x40000100), dict(page=4096), dict(second=1),
                       dict(dt=1), dict(mtk=0), dict(size=len(z) - 4)):
            with self.assertRaises(SystemExit, msg=str(change)):
                build.parse_boot(boot(z, **change), 'boot_a')
        for image in (b'', b'\xff' * 8192, boot(b'\0' * 8192)):
            with self.assertRaises(SystemExit):
                build.parse_boot(image, 'boot_a')

    def test_the_image_reads_back(self):
        header, kernel = build.parse_boot(boot(zimage()), 'boot_a')
        kernel = build.with_stub(kernel, self.stub)
        image = build.boot_image(header, kernel, b'\x1f\x8b' * 1000)
        self.assertEqual(build.parse_boot(image, 'image')[1], kernel)
        self.assertEqual(struct.unpack_from('<I', image, 16)[0], 2000)
        self.assertEqual(len(image) % build.PAGE, 0)
        self.assertNotEqual(image[576:596], bytes(20))

    def test_the_limits_are_the_loaders(self):
        self.assertEqual((build.RAMDISK_MAX, build.BOOT_MAX), (4 << 20, 0xF40000))


class Scripts(unittest.TestCase):
    init = text('init-crumpet')
    boot_sh = text('rootfs-donut', 'etc', 'techo5', 'boot.sh')

    def test_they_parse(self):
        for path in (('init-crumpet',), ('rootfs-donut', 'etc', 'techo5', 'boot.sh'),
                     ('rootfs-donut', 'usr', 'local', 'sbin', 'to-android'),
                     ('rootfs-donut', 'usr', 'local', 'sbin', 'techo5-vendor-wake-adopt')):
            r = subprocess.run(['sh', '-n', os.path.join(LINUX, *path)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_ramdisk_never_writes_a_partition(self):
        # The loader's slot choice (misc), both boot volumes and Fire OS's system are never its to write.
        code = '\n'.join(l for l in self.init.split('\n') if not l.lstrip().startswith('#'))
        for word in ('/dev/mtd', 'mmcblk', 'ubiupdatevol', 'ubiformat', 'ubirmvol', 'system_a'):
            self.assertNotIn(word, code)
        self.assertEqual(re.findall(r'\bdd\b', code), [])

    def test_an_update_is_applied_before_the_slot_is_chosen(self):
        s = self.init
        self.assertLess(s.index('inplace-apply'), s.index('slotctl next 2>'))
        self.assertLess(s.index('inplace-apply'), s.index('$S/rescue ]'))
        self.assertIn('in-place install done', s)

    def test_boot_sh_reads_the_ramdisks_flags_before_run_is_hidden(self):
        self.assertIn('echo $BOARD > /newroot/run/techo5/board', self.init)
        self.assertIn('echo 1 > /newroot/run/techo5/inplace', self.init)
        s = self.boot_sh
        mount = s.index('mount -t tmpfs -o mode=0755 tmpfs /run')
        for flag in ('cat /run/techo5/board', 'cat /run/techo5/inplace', 'rm -f /run/techo5/board /run/techo5/inplace'):
            self.assertLess(s.index(flag), mount, flag)
        self.assertGreater(s.index('> /run/techo5/inplace'), mount)

    @unittest.skipIf(os.name == 'nt', 'needs a POSIX shell')
    def test_the_echo_3rd_gen_is_told_by_its_product_id(self):
        part = self.init[self.init.index('BOARD=crumpet'):self.init.index('LOGDIR=/tmp')]
        read = self.boot_sh[self.boot_sh.index('CRUMPET=\nPASCAL='):self.boot_sh.index('INPLACE=$(')]
        with tempfile.TemporaryDirectory() as t:
            for got, tree, board, flags in ((b'A3FX4UWTP28V1P\0', b'', 'pascal', '1 1'),
                                            (b'A1RABVCI4QCIKC \0', b'', 'crumpet', '1 '),
                                            (None, b'amzn,pascal-pvt\0amzn,pascal\0', 'pascal', '1 1'),
                                            (None, b'amzn,crumpet\0', 'crumpet', '1 ')):
                ident, mark, dt = os.path.join(t, 'id'), os.path.join(t, 'board'), os.path.join(t, 'compatible')
                with open(dt, 'wb') as f:
                    f.write(tree)
                if got is not None:
                    with open(ident, 'wb') as f:
                        f.write(got)
                elif os.path.exists(ident):
                    os.remove(ident)
                script = ('BB=\n' + part.replace('/proc/idme/device_type_id', ident).replace('/proc/device-tree/compatible', dt) + 'echo $BOARD > %s\n' % mark
                          + read.replace('/run/techo5/board', mark) + 'echo "$BOARD|$CRUMPET $PASCAL"\n')
                r = subprocess.run(['sh', '-c', script], capture_output=True, text=True)
                self.assertEqual(r.stdout.strip('\n'), '%s|%s' % (board, flags), r.stderr)

    def test_the_mute_latch_is_heard(self):
        s = self.boot_sh
        pull = s.index('echo "pullen 108 0"')
        only = s.rindex('if [ -n "$CRUMPET" ] && [ -z "$PASCAL" ]', 0, pull)
        self.assertNotIn('\nfi\n', s[only:pull])
        self.assertLess(s.index('mount -t sysfs'), pull)

    def test_rescue_finds_the_wpa_supplicant_boot_sh_keeps(self):
        self.assertEqual(build.RESCUE_NET, '/data/techo5-store/techo5/rescue-net')
        keep = self.boot_sh[self.boot_sh.index('keep_rescue_net() {'):]
        self.assertIn('d=$S/rescue-net', keep[:keep.index('\n}\n')])
        # A healthy boot leaves it, and puts the try count back in the store rather than in misc.
        healthy = self.boot_sh.index('tries_set "0 healthy"')
        self.assertLess(healthy, self.boot_sh.rindex('keep_rescue_net'))

    @unittest.skipIf(os.name == 'nt', 'needs a POSIX shell')
    def test_the_kept_files_are_links_to_the_slots(self):
        f = self.boot_sh[self.boot_sh.index('keep_rescue_net() {'):]
        f = f[:f.index('\n}\n') + 3]
        # The list of what to keep, without musl's loader: one program and one library behind a symlink.
        start, end = f.index('for f in /sbin/wpa_supplicant'), f.index('; do\n')
        with tempfile.TemporaryDirectory() as root:
            f = f[:start] + 'for f in "$R/sbin/wpa_supplicant" "$R/usr/lib/libx.so.3"' + f[end:]
            f = f.replace('$($BB readlink -f "$f")', '$($BB readlink -f "$f" | $BB sed "s#^$R##")')
            store = os.path.join(os.path.realpath(root), 'store')
            for slot, body in (('a', b'one'), ('b', b'two')):
                base = os.path.join(store, 'slots', slot)
                os.makedirs(os.path.join(base, 'sbin'))
                os.makedirs(os.path.join(base, 'usr', 'lib'))
                for name, data in (('sbin/wpa_supplicant', body), ('usr/lib/libx.so.3.1', b'library')):
                    with open(os.path.join(base, name), 'wb') as h:
                        h.write(data)
                os.symlink('libx.so.3.1', os.path.join(base, 'usr', 'lib', 'libx.so.3'))
            kept = os.path.join(store, 'rescue-net')

            def run(slot):
                # The system's own tools stand in for busybox's, with a stat that knows only `-c %i <file>`.
                script = ('say() { echo "$*"; }\nstat() { ls -di "$3" | awk "{print \\$1}"; }\n'
                          '%s\nkeep_rescue_net || :\n' % f)
                r = subprocess.run(['sh', '-c', script], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=True,
                                   env=dict(os.environ, BB='', S=store, SLOT=slot, R=os.path.join(store, 'slots', slot)))
                return r.stdout.decode()

            def same(name, slot, path):
                return os.path.samefile(os.path.join(kept, name), os.path.join(store, 'slots', slot, path))

            # A copy an earlier version made becomes a link, though it holds the same bytes.
            os.makedirs(kept)
            with open(os.path.join(kept, 'wpa_supplicant'), 'wb') as h:
                h.write(b'one')
            self.assertIn('2 files', run('a'))
            self.assertTrue(same('wpa_supplicant', 'a', 'sbin/wpa_supplicant'))
            self.assertTrue(same('libx.so.3', 'a', 'usr/lib/libx.so.3.1'))
            self.assertEqual(run('a'), '')
            # The other slot's take their place, and outlive it.
            self.assertIn('2 files', run('b'))
            shutil.rmtree(os.path.join(store, 'slots', 'b'))
            with open(os.path.join(kept, 'wpa_supplicant'), 'rb') as h:
                self.assertEqual(h.read(), b'two')
            self.assertEqual(sorted(os.listdir(kept)), ['libx.so.3', 'wpa_supplicant'])

    def test_the_applet_links_are_absolute(self):
        # `busybox --install -s` copies what /bin/busybox says into /usr/bin and /sbin: a relative one breaks there.
        self.assertIn("c.symlink('bin/busybox', '/bin/busybox.static')", text('build-crumpet-image.py'))


if __name__ == '__main__':
    unittest.main()
