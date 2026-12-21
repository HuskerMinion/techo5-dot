"""Tests for install-brownie.py's rescue wpa_supplicant and console line checks, and the binary check in
build-brownie-image.py (techo5-dot#119): nothing here touches a device.
Run: python3 -m unittest tools/test_install_brownie.py"""
import importlib.util
import io
import os
import struct
import sys
import tarfile
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import techo5lib  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ib = _load('install_brownie', os.path.join(HERE, 'install-brownie.py'))
bbi = _load('build_brownie_image', os.path.join(HERE, 'linux', 'build-brownie-image.py'))

ED25519 = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHk2mT1J7xv0s0nqvR8T0QeQ9b2lW6mQyR2l7bX0aYcD test'


def elf(machine=40, klass=1, interp=b'/lib/ld-musl-armhf.so.1', body=b'wpa_supplicant v%s\0'):
    """A minimal ELF header with one PT_INTERP (none when interp is None), then body."""
    phnum = 1 if interp is not None else 0
    ident = b'\x7fELF' + bytes([klass, 1, 1]) + b'\0' * 9
    head = ident + struct.pack('<HHIIIIIHHHHHH', 3, machine, 1, 0, 52, 0, 0, 52, 32, phnum, 40, 0, 0)
    ph = b''
    if interp is not None:
        ph = struct.pack('<IIIIIIII', 3, 84, 0, 0, len(interp) + 1, len(interp) + 1, 4, 1)
        return head + ph + interp + b'\0' + body
    return head + body


def rootfs(path, files):
    """A gzip tarball of (name, data or None for a symlink) entries, in order."""
    with tarfile.open(path, 'w:gz') as t:
        for name, data in files:
            ti = tarfile.TarInfo(name)
            if data is None:
                ti.type, ti.linkname = tarfile.SYMTYPE, '/bin/busybox'
                t.addfile(ti)
            else:
                ti.size, ti.mode = len(data), 0o755
                t.addfile(ti, io.BytesIO(data))


class WpaSupplicantCheck(unittest.TestCase):
    """build-brownie-image.py takes only a wpa_supplicant the Dot 4's rescue can run."""

    def test_armv7_musl_and_static_pass(self):
        self.assertIsNone(bbi.wpa_supplicant_problem(elf()))
        self.assertIsNone(bbi.wpa_supplicant_problem(elf(interp=None)))

    def test_wrong_builds_are_named(self):
        self.assertIn('not an ELF', bbi.wpa_supplicant_problem(b'#!/bin/sh\necho wpa_supplicant v2.11\n'))
        self.assertIn('not an ELF', bbi.wpa_supplicant_problem(b'\x7fELF'))
        self.assertIn('32-bit', bbi.wpa_supplicant_problem(elf(klass=2)))  # x86_64 or arm64 hosts
        self.assertIn('machine 3', bbi.wpa_supplicant_problem(elf(machine=3)))  # i386
        self.assertIn('ld-linux-armhf', bbi.wpa_supplicant_problem(elf(interp=b'/lib/ld-linux-armhf.so.3')))
        self.assertIn('wpa_supplicant', bbi.wpa_supplicant_problem(elf(body=b'busybox')))

    def test_cut_short_headers(self):
        data = elf()[:60]
        self.assertIn('cut short', bbi.wpa_supplicant_problem(data))


class RescueWpaSupplicant(unittest.TestCase):
    """The rescue payload gets the root filesystem's wpa_supplicant, not one the user had to build."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.out = os.path.join(self.tmp, 'out')
        os.makedirs(self.out)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp)

    def test_takes_the_last_entry_of_the_name(self):
        tb = os.path.join(self.tmp, 'rootfs.tar.gz')
        rootfs(tb, [('sbin/wpa_supplicant', b'alpine'), ('etc/techo5-release', b'techo5-brownie v1\n'),
                    ('./sbin/wpa_supplicant', b'patched')])
        path = ib.rootfs_wpa_supplicant(tb, os.path.join(self.out, 'wpa_supplicant'))
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), b'patched')
        self.assertTrue(os.access(path, os.X_OK))

    def test_missing_or_not_a_file_stops(self):
        for files in ([('etc/techo5-release', b'x')], [('sbin/wpa_supplicant', None)]):
            tb = os.path.join(self.tmp, 'rootfs.tar.gz')
            rootfs(tb, files)
            with self.assertRaises(techo5lib.Fail) as e:
                ib.rootfs_wpa_supplicant(tb, os.path.join(self.out, 'wpa_supplicant'))
            self.assertIn('no /sbin/wpa_supplicant', str(e.exception))

    def test_order_of_choice(self):
        tb = os.path.join(self.tmp, 'rootfs.tar.gz')
        rootfs(tb, [('sbin/wpa_supplicant', elf())])
        given = os.path.join(self.tmp, 'mine')
        with open(given, 'wb') as f:
            f.write(b'mine')
        with mock.patch.object(ib, 'note'):
            # --wpa-supplicant wins, then --rootfs's, else the builder's own default.
            self.assertEqual(ib.payload_wpa_supplicant(SimpleNamespace(wpa_supplicant=given, rootfs=tb), self.out),
                             os.path.abspath(given))
            path = ib.payload_wpa_supplicant(SimpleNamespace(wpa_supplicant=None, rootfs=tb), self.out)
            with open(path, 'rb') as f:
                self.assertIsNone(bbi.wpa_supplicant_problem(f.read()))
            self.assertIsNone(ib.payload_wpa_supplicant(SimpleNamespace(wpa_supplicant=None, rootfs=None), self.out))
            with self.assertRaises(techo5lib.Fail):
                ib.payload_wpa_supplicant(SimpleNamespace(wpa_supplicant=given + '-gone', rootfs=tb), self.out)

    def test_release_rootfs_wpa_supplicant_passes_the_check(self):
        """When a downloaded release tarball is at hand (TECHO5_BROWNIE_ROOTFS), its binary passes."""
        tb = os.environ.get('TECHO5_BROWNIE_ROOTFS')
        if not tb or not os.path.exists(tb):
            self.skipTest('set TECHO5_BROWNIE_ROOTFS to a techo5-brownie-rootfs-<version>.tar.gz')
        path = ib.rootfs_wpa_supplicant(tb, os.path.join(self.out, 'wpa_supplicant'))
        with open(path, 'rb') as f:
            self.assertIsNone(bbi.wpa_supplicant_problem(f.read()))


class ConsoleLineLength(unittest.TestCase):
    """The rescue's BusyBox ash drops a typed line past about 2 KB: such a command stops plainly, unsent."""

    def test_short_commands_pass(self):
        techo5lib.check_console_line('cat /etc/techo5-release')
        techo5lib.check_console_line('x' * (techo5lib.CONSOLE_LINE_MAX - 100))

    def test_long_command_stops_before_the_console_is_opened(self):
        with mock.patch.object(techo5lib, 'SerialPort') as sp:
            with self.assertRaises(techo5lib.Fail) as e:
                techo5lib.console_exchange('/dev/ttyACM0', 'echo ' + 'A' * 2048 + ' >> /tmp/f.b64', 5)
            sp.assert_not_called()
        self.assertIn('nothing was sent', str(e.exception))
        self.assertNotIn('AAAA', str(e.exception))

    def test_console_run_checks_the_guarded_line(self):
        c = techo5lib.Console('G' * 16, techo5lib.CONSOLE_TECHO5)
        with mock.patch.dict(os.environ, {'TECHO5_CONSOLE_SIM': '/nonexistent-sim'}), \
                mock.patch.object(techo5lib.subprocess, 'run') as run:
            with self.assertRaises(techo5lib.Fail):
                c.run('echo ' + 'A' * 1900)
            run.assert_not_called()

    def test_ssh_key_checked_before_the_dot_is_touched(self):
        ib.check_ssh_key_fits(ED25519)
        # An RSA key of 4096 bits is about 750 characters with its comment; 8192 bits about 1400.
        ib.check_ssh_key_fits('ssh-rsa ' + 'A' * 720 + ' someone@a-fairly-long-host-name.example')
        with self.assertRaises(techo5lib.Fail) as e:
            ib.check_ssh_key_fits('ssh-rsa ' + 'A' * 1390 + ' x')
        self.assertIn('--ssh-key', str(e.exception))

    def test_ssh_key_command_unchanged(self):
        cmd = ib.ssh_key_command(ED25519)
        self.assertIn("grep -qxF -- '%s'" % ED25519, cmd)
        self.assertIn('/data/techo5-linux/authorized_keys', cmd)




class KeptKeyIsRead(unittest.TestCase):
    """dot#153: the unit's psk is written with printf %s (no newline). The console matches its end marker as a
    whole line, so the read must end the key's line itself, or it times out and a rerun makes a new key."""

    def test_the_psk_read_ends_its_line(self):
        import subprocess
        seen = []

        class Stop(Exception):
            pass

        class FakeConsole:
            def run(self, command, wait=8):
                seen.append(command)
                raise Stop()

        a = SimpleNamespace(key_file=None, work=tempfile.gettempdir())
        with mock.patch.object(ib, 'wait_rescue', lambda *a, **k: None):
            with self.assertRaises(Stop):
                ib.rescue_setup(a, 'SER', FakeConsole(), ED25519, 'Kitchen')
        cmd = seen[0]
        self.assertIn('/psk', cmd)
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'psk'), 'w') as f:
                f.write('A' * 43 + '=')  # as printf %s leaves it: no newline
            out = subprocess.run(['sh', '-c', cmd.replace(ib.STATE, d)], capture_output=True, text=True).stdout
        self.assertTrue(out.endswith('\n'), repr(out))
        self.assertEqual(out.strip(), 'A' * 43 + '=')

if __name__ == '__main__':
    unittest.main()
