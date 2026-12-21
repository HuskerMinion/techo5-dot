"""Tests for tools/repack-rootfs.py. Run: python3 tools/test_repack_rootfs.py"""
import importlib.util
import io
import os
import shutil
import tarfile
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('repack_rootfs', os.path.join(HERE, 'repack-rootfs.py'))
repack_rootfs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(repack_rootfs)


def member(t, name, data=b'', mode=0o644, **kw):
    m = tarfile.TarInfo(name)
    m.size, m.mode, m.uid, m.gid, m.mtime = len(data), mode, 0, 0, 1000
    for k, v in kw.items():
        setattr(m, k, v)
    t.addfile(m, io.BytesIO(data) if m.isfile() else None)


class Repack(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.base = os.path.join(self.d, 'base.tar.gz')
        self.out = os.path.join(self.d, 'out.tar.gz')

    def write_base(self, with_daemon=True):
        with tarfile.open(self.base, 'w:gz', format=tarfile.GNU_FORMAT) as t:
            member(t, './usr', type=tarfile.DIRTYPE, mode=0o755)
            if with_daemon:
                member(t, './usr/local/bin/echod', b'\x7fELF old daemon', mode=0o755)
                member(t, './usr/local/bin/btbridge', type=tarfile.LNKTYPE, linkname='./usr/local/bin/echod')
            member(t, './etc/techo5-release', b'techo5-dot v1.0.111\n')
            member(t, './etc/hostname', b'techo5\n')
            member(t, './bin/sh', type=tarfile.SYMTYPE, linkname='busybox')

    def test_the_daemon_and_release_line_are_replaced_and_the_rest_kept(self):
        self.write_base()
        repack_rootfs.repack(self.base, b'\x7fELF new daemon', 'techo5-dot v1.0.112-custom.1', self.out)
        with tarfile.open(self.out) as t:
            names = t.getnames()
            self.assertEqual(names, ['./usr', './usr/local/bin/echod', './usr/local/bin/btbridge',
                                     './etc/techo5-release', './etc/hostname', './bin/sh'])
            echod = t.getmember('./usr/local/bin/echod')
            self.assertEqual(t.extractfile(echod).read(), b'\x7fELF new daemon')
            self.assertEqual((echod.mode, echod.uid, echod.gid), (0o755, 0, 0))
            self.assertEqual(t.extractfile('./etc/techo5-release').read(), b'techo5-dot v1.0.112-custom.1\n')
            self.assertEqual(t.extractfile('./etc/hostname').read(), b'techo5\n')
            link = t.getmember('./usr/local/bin/btbridge')
            self.assertTrue(link.islnk())
            self.assertEqual(link.linkname, './usr/local/bin/echod')
            self.assertTrue(t.getmember('./bin/sh').issym())

    def test_a_hard_link_runs_the_new_daemon_once_unpacked(self):
        self.write_base()
        repack_rootfs.repack(self.base, b'\x7fELF new daemon', 'x', self.out)
        dest = os.path.join(self.d, 'root')
        with tarfile.open(self.out) as t:
            t.extractall(dest, filter='tar') if hasattr(tarfile, 'tar_filter') else t.extractall(dest)
        with open(os.path.join(dest, 'usr/local/bin/btbridge'), 'rb') as f:
            self.assertEqual(f.read(), b'\x7fELF new daemon')

    def test_a_base_without_a_daemon_is_refused(self):
        self.write_base(with_daemon=False)
        with self.assertRaises(SystemExit) as e:
            repack_rootfs.repack(self.base, b'\x7fELF', 'x', self.out)
        self.assertIn('usr/local/bin/echod', str(e.exception))


if __name__ == '__main__':
    unittest.main()
