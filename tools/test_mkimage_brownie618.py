#!/usr/bin/env python3
"""Host tests for tools/linux/mkimage-brownie618.py (needs sqfstar and unsquashfs from squashfs-tools 4.6+)."""
import importlib.util
import io
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('mkimage', os.path.join(HERE, 'linux', 'mkimage-brownie618.py'))
mk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mk)

A64 = b'\x7fELF\x02\x01\x01' + b'\0' * 11 + (183).to_bytes(2, 'little') + b'\0' * 44
ARM32 = b'\x7fELF\x01\x01\x01' + b'\0' * 11 + (40).to_bytes(2, 'little') + b'\0' * 44


def add(t, name, data=None, mode=0o644, kind=None, link=None):
    ti = tarfile.TarInfo(name)
    ti.mode, ti.uid, ti.gid = mode, 0, 0
    if kind == 'dir':
        ti.type = tarfile.DIRTYPE
        t.addfile(ti)
    elif kind == 'sym':
        ti.type, ti.linkname = tarfile.SYMTYPE, link
        t.addfile(ti)
    else:
        ti.size = len(data)
        t.addfile(ti, io.BytesIO(data))


def make(path, drop=(), extra=None, busybox=A64, echod=A64, conf=None):
    with tarfile.open(path, 'w:gz') as t:
        for d in ('./', './bin', './sbin', './etc', './etc/techo5', './usr', './usr/local', './usr/local/bin'):
            add(t, d, kind='dir', mode=0o755)
        files = {'./bin/busybox.static': (busybox, 0o755), './usr/local/bin/echod': (echod, 0o755),
                 './sbin/init': (b'#!/bin/sh\n', 0o755), './etc/techo5/boot.sh': (b'#!/bin/sh\n', 0o755)}
        if conf is not None:
            files['./etc/techo5/device.conf'] = (conf, 0o644)
        for n, (d, m) in files.items():
            if n not in drop:
                add(t, n, d, m)
        for e in (extra or []):
            add(t, *e)


@unittest.skipUnless(shutil.which('sqfstar') and shutil.which('unsquashfs'), 'needs squashfs-tools 4.6+')
class MkImage(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.tgz = os.path.join(self.d, 'r.tar.gz')
        self.img = os.path.join(self.d, 'r.sqfs')

    def tearDown(self):
        shutil.rmtree(self.d)

    def run_mk(self, *extra):
        try:
            mk.main([self.tgz, '-o', self.img] + list(extra))
            return None
        except SystemExit as e:
            return str(e.code)

    def cat(self, name):
        return subprocess.run(['unsquashfs', '-cat', self.img, name], capture_output=True).stdout

    def listing(self):
        out = subprocess.run(['unsquashfs', '-lls', self.img], capture_output=True, text=True).stdout
        return out

    def test_good_image(self):
        make(self.tgz)
        self.assertIsNone(self.run_mk())
        with open(self.img, 'rb') as f:
            self.assertEqual(f.read(4), b'hsqs')
        self.assertEqual(self.cat('etc/techo5/device.conf'), b'T5_ROOTFS_KEY=arm64-brownie618\nT5_MIN_KERNEL_ABI=1\n')
        ls = self.listing()
        for d in ('squashfs-root/.t5/lower', 'squashfs-root/.t5/upper'):
            self.assertRegex(ls, r'drwxr-xr-x root/root +\d+ [^\n]* %s\n' % d.replace('.', r'\.'))
        self.assertFalse(os.path.exists(self.img + '.part'))
        self.assertRegex(ls.splitlines()[0], r'^drwxr-xr-x root/root +\d+ [^ ]+ [^ ]+ squashfs-root$')

    def test_existing_conf_kept_and_key_lines_replaced(self):
        make(self.tgz, conf=b'BT_SC=off\nT5_ROOTFS_KEY=wrong\nT5_MIN_KERNEL_ABI=9\nKERNEL_UPDATE=1\n')
        self.assertIsNone(self.run_mk('--min-kernel-abi', '2'))
        self.assertEqual(self.cat('etc/techo5/device.conf'),
                         b'BT_SC=off\nKERNEL_UPDATE=1\nT5_ROOTFS_KEY=arm64-brownie618\nT5_MIN_KERNEL_ABI=2\n')
        self.assertEqual(self.listing().count('etc/techo5/device.conf'), 1)

    def test_refusals_write_nothing(self):
        cases = [
            dict(busybox=ARM32), dict(echod=ARM32), dict(drop=('./usr/local/bin/echod',)),
            dict(drop=('./sbin/init',)), dict(drop=('./etc/techo5/boot.sh',)),
            dict(extra=[('./etc/techo5-payload', b'x')]),
            dict(extra=[('./.t5', b'not a dir')]),
        ]
        for c in cases:
            with self.subTest(c=c):
                make(self.tgz, **c)
                err = self.run_mk()
                self.assertIsNotNone(err)
                self.assertFalse(os.path.exists(self.img))

    def test_non_executable_init_refused(self):
        make(self.tgz, drop=('./sbin/init',), extra=[('./sbin/init', b'#!/bin/sh\n', 0o644)])
        self.assertIn('/sbin/init', self.run_mk())

    def test_symlinked_init_accepted(self):
        make(self.tgz, drop=('./sbin/init',), extra=[('./sbin/init', None, 0o777, 'sym', '/bin/busybox.static')])
        self.assertIsNone(self.run_mk())

    def test_last_entry_of_a_name_wins(self):
        # a later 32-bit echod over an earlier AArch64 one is what an unpack would leave: refused
        make(self.tgz, extra=[('./usr/local/bin/echod', ARM32, 0o755)])
        self.assertIn('echod', self.run_mk())

    def test_identity_parity(self):
        # ELF class 1 with machine 0xB7, a dangling /sbin/init link, a non-executable init target, a payload child
        cls1 = b'\x7fELF\x01\x01\x01' + b'\0' * 11 + (183).to_bytes(2, 'little') + b'\0' * 44
        cases = [dict(echod=cls1),
                 dict(drop=('./sbin/init',), extra=[('./sbin/init', None, 0o777, 'sym', 'nowhere')]),
                 dict(drop=('./sbin/init',), extra=[('./etc/rc', b'x', 0o644), ('./sbin/init', None, 0o777, 'sym', '../etc/rc')]),
                 dict(extra=[('./etc/techo5-payload/x', b'x')])]
        for c in cases:
            with self.subTest(c=c):
                make(self.tgz, **c)
                self.assertIsNotNone(self.run_mk())
                self.assertFalse(os.path.exists(self.img))
        # a relative symlink to an executable is fine
        make(self.tgz, drop=('./sbin/init',), extra=[('./sbin/init', None, 0o777, 'sym', '../bin/busybox.static')])
        self.assertIsNone(self.run_mk())

    def test_hard_link_to_rewritten_name_refused(self):
        make(self.tgz, conf=b'X=1\n')
        with tarfile.open(self.tgz, 'a:gz') if False else tarfile.open(self.tgz, 'r:gz') as t:
            ms = [(m, t.extractfile(m).read() if m.isfile() else None) for m in t.getmembers()]
        with tarfile.open(self.tgz, 'w:gz') as t:
            for m, d in ms:
                t.addfile(m, io.BytesIO(d) if d is not None else None)
            ti = tarfile.TarInfo('./etc/conf-link'); ti.type = tarfile.LNKTYPE; ti.linkname = './etc/techo5/device.conf'
            t.addfile(ti)
        self.assertIn('hard link', self.run_mk())

    def test_reproducible(self):
        make(self.tgz)
        self.assertIsNone(self.run_mk())
        first = open(self.img, 'rb').read()
        import time; time.sleep(1.1)
        os.remove(self.img)
        self.assertIsNone(self.run_mk())
        self.assertEqual(open(self.img, 'rb').read(), first)

    def test_bad_abi(self):
        make(self.tgz)
        self.assertIsNotNone(self.run_mk('--min-kernel-abi', '0'))


if __name__ == '__main__':
    unittest.main(verbosity=1)
