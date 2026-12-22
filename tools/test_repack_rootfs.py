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


def elf(machine=40, cls=1, rest=b''):
    """An ELF header: e_ident (class, little-endian, version), e_type EXEC, e_machine (40 is ARM)."""
    return b'\x7fELF' + bytes([cls, 1, 1]) + bytes(9) + (2).to_bytes(2, 'little') + machine.to_bytes(2, 'little') + rest


NEW = elf(rest=b' new daemon')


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

    def write_base(self, with_daemon=True, busybox=elf(rest=b' busybox'), extra=()):
        with tarfile.open(self.base, 'w:gz', format=tarfile.GNU_FORMAT) as t:
            member(t, './usr', type=tarfile.DIRTYPE, mode=0o755)
            if busybox is not None:
                member(t, './bin/busybox.static', busybox, mode=0o755)
                member(t, './bin/busybox', type=tarfile.LNKTYPE, linkname='./bin/busybox.static')
            if with_daemon:
                member(t, './usr/local/bin/echod', elf(rest=b' old daemon'), mode=0o755)
                member(t, './usr/local/bin/btbridge', type=tarfile.LNKTYPE, linkname='./usr/local/bin/echod')
            member(t, './etc/techo5-release', b'techo5-dot v1.0.111\n')
            member(t, './etc/hostname', b'techo5\n')
            member(t, './bin/sh', type=tarfile.SYMTYPE, linkname='busybox')
            for name, kw in extra:
                member(t, name, **kw)

    def refused(self, daemon=NEW):
        with self.assertRaises(SystemExit) as e:
            repack_rootfs.repack(self.base, daemon, 'x', self.out)
        self.assertFalse(os.path.exists(self.out), 'nothing is written when the base is refused')
        return str(e.exception)

    def test_the_daemon_and_release_line_are_replaced_and_the_rest_kept(self):
        self.write_base()
        repack_rootfs.repack(self.base, NEW, 'techo5-dot v1.0.112-custom.1', self.out)
        with tarfile.open(self.out) as t:
            names = t.getnames()
            self.assertEqual(names, ['./usr', './bin/busybox.static', './bin/busybox', './usr/local/bin/echod',
                                     './usr/local/bin/btbridge', './etc/techo5-release', './etc/hostname', './bin/sh'])
            echod = t.getmember('./usr/local/bin/echod')
            self.assertEqual(t.extractfile(echod).read(), NEW)
            self.assertEqual((echod.mode, echod.uid, echod.gid), (0o755, 0, 0))
            self.assertEqual(t.extractfile('./etc/techo5-release').read(), b'techo5-dot v1.0.112-custom.1\n')
            self.assertEqual(t.extractfile('./etc/hostname').read(), b'techo5\n')
            link = t.getmember('./usr/local/bin/btbridge')
            self.assertTrue(link.islnk())
            self.assertEqual(link.linkname, './usr/local/bin/echod')
            self.assertTrue(t.getmember('./bin/sh').issym())

    def test_a_hard_link_runs_the_new_daemon_once_unpacked(self):
        self.write_base()
        repack_rootfs.repack(self.base, NEW, 'x', self.out)
        dest = os.path.join(self.d, 'root')
        with tarfile.open(self.out) as t:
            t.extractall(dest, filter='tar') if hasattr(tarfile, 'tar_filter') else t.extractall(dest)
        with open(os.path.join(dest, 'usr/local/bin/btbridge'), 'rb') as f:
            self.assertEqual(f.read(), NEW)

    def test_a_base_without_a_daemon_is_refused(self):
        self.write_base(with_daemon=False)
        self.assertIn('usr/local/bin/echod', self.refused())

    def test_a_member_name_with_dot_dot_is_refused(self):
        self.write_base(extra=[('./etc/../../outside', {})])
        self.assertIn("'..'", self.refused())

    def test_a_member_name_with_a_leading_slash_is_refused(self):
        self.write_base(extra=[('/etc/passwd', {})])
        self.assertIn("leading '/'", self.refused())

    def test_a_hard_link_to_outside_the_root_is_refused(self):
        self.write_base(extra=[('./usr/local/bin/x', {'type': tarfile.LNKTYPE, 'linkname': '../../etc/shadow'})])
        self.assertIn('hard link target', self.refused())

    def test_a_symlink_with_dot_dot_in_its_target_is_kept(self):
        # Symlink targets are resolved on the unit, inside its root: ../lib is ordinary in a root filesystem.
        self.write_base(extra=[('./usr/lib/x', {'type': tarfile.SYMTYPE, 'linkname': '../../lib/x'})])
        repack_rootfs.repack(self.base, NEW, 'x', self.out)
        with tarfile.open(self.out) as t:
            self.assertEqual(t.getmember('./usr/lib/x').linkname, '../../lib/x')

    def test_a_daemon_for_another_machine_is_refused(self):
        self.write_base()
        msg = self.refused(daemon=elf(machine=183, cls=2))
        self.assertIn('AArch64 (64-bit', msg)
        self.assertIn('ARM (32-bit', msg)

    def test_a_daemon_that_is_not_elf_is_refused(self):
        self.write_base()
        self.assertIn('not a Linux program', self.refused(daemon=b'#!/bin/sh\n'))

    def test_a_base_without_busybox_is_refused(self):
        self.write_base(busybox=None)
        self.assertIn('bin/busybox', self.refused())


if __name__ == '__main__':
    unittest.main()
