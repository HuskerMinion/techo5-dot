"""Tests for install-ganache.py's rescue wpa_supplicant and console line checks, the binary check in
build-ganache-image.py, and that the two are ganache's and not brownie's (techo5-dot#112): nothing here
touches a device.
Run: python3 -m unittest tools/test_install_ganache.py"""
import importlib.util
import io
import hashlib
import os
import struct
import subprocess
import sys
import tarfile
import tempfile
import types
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


ig = _load('install_ganache', os.path.join(HERE, 'install-ganache.py'))
gbi = _load('build_ganache_image', os.path.join(HERE, 'linux', 'build-ganache-image.py'))
ib = _load('install_brownie', os.path.join(HERE, 'install-brownie.py'))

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


def firebreak_modules(devices):
    """firebreak's laser and ui modules as RamLoader.load uses them, without firebreak: devices() is what
    `fastboot devices` lists, and through_window only records that the preloader's window was used."""
    laser = types.ModuleType('firebreak.laser')
    laser.fastboot_devices = devices
    laser.through_window = mock.Mock()
    ui = types.ModuleType('firebreak.ui')

    class FatalError(Exception):
        message = ''
    ui.FatalError = FatalError
    pkg = types.ModuleType('firebreak')
    pkg.laser, pkg.ui = laser, ui
    return {'firebreak': pkg, 'firebreak.laser': laser, 'firebreak.ui': ui}


class MiscImage(unittest.TestCase):
    """misc's boot-control block, which decides the slot the LK boots, built here from a made-up block in
    place of firebreak's: the first 0x368 bytes kept, the rest of ganache's misc zeroed, and refused unless
    the slot asked for has the higher priority."""

    def block(self, a, b):
        block = bytearray(b'\xaa' * 0x400)
        struct.pack_into('<I', block, 0x360, ig.MISC_MAGIC)
        block[0x365], block[0x366] = a, b
        return bytes(block)

    def image(self, slot, block):
        modules = firebreak_modules(lambda: '')
        modules['firebreak.laser'].misc_image = lambda s: block
        with mock.patch.dict(sys.modules, modules):
            return ig.misc_image(slot)

    def test_each_slot_gets_its_block_and_the_rest_zeroed(self):
        for slot, (a, b) in (('a', (0x0f, 0x0e)), ('b', (0x0e, 0x0f))):
            block = self.block(a, b)
            image = self.image(slot, block)
            self.assertEqual(len(image), ig.MISC_SIZE)
            self.assertEqual(image[:0x368], block[:0x368])
            self.assertEqual(image[0x368:], bytes(ig.MISC_SIZE - 0x368))

    def test_a_block_that_would_boot_the_other_slot_stops(self):
        for slot, (a, b) in (('a', (0x0e, 0x0f)), ('b', (0x0f, 0x0e)), ('b', (0x0f, 0x0f))):
            with self.assertRaises(techo5lib.Fail):
                self.image(slot, self.block(a, b))

    def test_a_short_or_unmarked_block_stops(self):
        with self.assertRaises(techo5lib.Fail):
            self.image('b', self.block(0x0e, 0x0f)[:0x367])
        unmarked = bytearray(self.block(0x0e, 0x0f))
        unmarked[0x360:0x364] = bytes(4)
        with self.assertRaises(techo5lib.Fail):
            self.image('b', bytes(unmarked))


class WpaSupplicantCheck(unittest.TestCase):
    """build-ganache-image.py takes only a wpa_supplicant the Dot 4's rescue can run."""

    def test_armv7_musl_and_static_pass(self):
        self.assertIsNone(gbi.wpa_supplicant_problem(elf()))
        self.assertIsNone(gbi.wpa_supplicant_problem(elf(interp=None)))

    def test_wrong_builds_are_named(self):
        self.assertIn('not an ELF', gbi.wpa_supplicant_problem(b'#!/bin/sh\necho wpa_supplicant v2.11\n'))
        self.assertIn('not an ELF', gbi.wpa_supplicant_problem(b'\x7fELF'))
        self.assertIn('32-bit', gbi.wpa_supplicant_problem(elf(klass=2)))  # x86_64 or arm64 hosts
        self.assertIn('machine 3', gbi.wpa_supplicant_problem(elf(machine=3)))  # i386
        self.assertIn('ld-linux-armhf', gbi.wpa_supplicant_problem(elf(interp=b'/lib/ld-linux-armhf.so.3')))
        self.assertIn('wpa_supplicant', gbi.wpa_supplicant_problem(elf(body=b'busybox')))

    def test_cut_short_headers(self):
        data = elf()[:60]
        self.assertIn('cut short', gbi.wpa_supplicant_problem(data))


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
        path = ig.rootfs_wpa_supplicant(tb, os.path.join(self.out, 'wpa_supplicant'))
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), b'patched')
        self.assertTrue(os.access(path, os.X_OK))

    def test_missing_or_not_a_file_stops(self):
        for files in ([('etc/techo5-release', b'x')], [('sbin/wpa_supplicant', None)]):
            tb = os.path.join(self.tmp, 'rootfs.tar.gz')
            rootfs(tb, files)
            with self.assertRaises(techo5lib.Fail) as e:
                ig.rootfs_wpa_supplicant(tb, os.path.join(self.out, 'wpa_supplicant'))
            self.assertIn('no /sbin/wpa_supplicant', str(e.exception))

    def test_order_of_choice(self):
        tb = os.path.join(self.tmp, 'rootfs.tar.gz')
        rootfs(tb, [('sbin/wpa_supplicant', elf())])
        given = os.path.join(self.tmp, 'mine')
        with open(given, 'wb') as f:
            f.write(b'mine')
        with mock.patch.object(ig, 'note'):
            # --wpa-supplicant wins, then --rootfs's, else the builder's own default.
            self.assertEqual(ig.payload_wpa_supplicant(SimpleNamespace(wpa_supplicant=given, rootfs=tb), self.out),
                             os.path.abspath(given))
            path = ig.payload_wpa_supplicant(SimpleNamespace(wpa_supplicant=None, rootfs=tb), self.out)
            with open(path, 'rb') as f:
                self.assertIsNone(gbi.wpa_supplicant_problem(f.read()))
            self.assertIsNone(ig.payload_wpa_supplicant(SimpleNamespace(wpa_supplicant=None, rootfs=None), self.out))
            with self.assertRaises(techo5lib.Fail):
                ig.payload_wpa_supplicant(SimpleNamespace(wpa_supplicant=given + '-gone', rootfs=tb), self.out)

    def test_release_rootfs_wpa_supplicant_passes_the_check(self):
        """When a downloaded release tarball is at hand (TECHO5_BROWNIE_ROOTFS), its binary passes: the
        Echo Dot 4th gen with clock runs the Echo Dot 4th gen's root filesystem."""
        tb = os.environ.get('TECHO5_BROWNIE_ROOTFS')
        if not tb or not os.path.exists(tb):
            self.skipTest('set TECHO5_BROWNIE_ROOTFS to a techo5-brownie-rootfs-<version>.tar.gz')
        path = ig.rootfs_wpa_supplicant(tb, os.path.join(self.out, 'wpa_supplicant'))
        with open(path, 'rb') as f:
            self.assertIsNone(gbi.wpa_supplicant_problem(f.read()))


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
        ig.check_ssh_key_fits(ED25519)
        # An RSA key of 4096 bits is about 750 characters with its comment; 8192 bits about 1400.
        ig.check_ssh_key_fits('ssh-rsa ' + 'A' * 720 + ' someone@a-fairly-long-host-name.example')
        with self.assertRaises(techo5lib.Fail) as e:
            ig.check_ssh_key_fits('ssh-rsa ' + 'A' * 1390 + ' x')
        self.assertIn('--ssh-key', str(e.exception))

    def test_ssh_key_command_unchanged(self):
        cmd = ig.ssh_key_command(ED25519)
        self.assertIn("grep -qxF -- '%s'" % ED25519, cmd)
        self.assertIn('/data/techo5-linux/authorized_keys', cmd)


class Techo5OnlyVendorWake(unittest.TestCase):
    def test_interactive_choice_and_noninteractive_default(self):
        with mock.patch.object(ig, 'note'), mock.patch.object(ig, 'interactive', return_value=True):
            for answer, expected in (('yes', True), ('n', False), ('', False)):
                with mock.patch('builtins.input', return_value=answer):
                    self.assertEqual(ig.ask_keep_vendor_wake(), expected)
        with mock.patch.object(ig, 'note'), mock.patch.object(ig, 'interactive', return_value=False), \
                mock.patch('builtins.input') as prompt:
            self.assertFalse(ig.ask_keep_vendor_wake())
            prompt.assert_not_called()

    def test_adoption_succeeds_before_conversion(self):
        console = mock.Mock()
        console.run.side_effect = ['vendor-wake: adopted\nVENDOR-WAKE-EXIT=0',
                                   'techo5-only: done\nTECHO5-ONLY-EXIT=0']
        with mock.patch.object(ig, 'note'):
            ig.convert_techo5_only(console, True)
        adopt, convert = console.run.call_args_list
        self.assertIn('/usr/local/sbin/techo5-vendor-wake-adopt', adopt.args[0])
        self.assertIn('test -s /store/techo5/vendor-wake/manifest.json', adopt.args[0])
        self.assertIn('techo5-only --yes', convert.args[0])

    def test_adoption_failure_leaves_fire_os_available(self):
        for result in ('no Amazon wake engine\nVENDOR-WAKE-EXIT=6', None, 'incomplete output'):
            console = mock.Mock()
            console.run.return_value = result
            with mock.patch.object(ig, 'note'), self.assertRaises(techo5lib.Fail) as error:
                ig.convert_techo5_only(console, True)
            self.assertIn('conversion was not attempted', str(error.exception))
            console.run.assert_called_once()
            self.assertNotIn('techo5-only --yes', console.run.call_args.args[0])

    def test_existing_copy_is_kept_and_new_copy_requires_manifest(self):
        # Exercise the actual shell condition against temporary files, with no unit or real adopter.
        console = mock.Mock()
        console.run.side_effect = ['VENDOR-WAKE-EXIT=0', 'TECHO5-ONLY-EXIT=0']
        with mock.patch.object(ig, 'note'):
            ig.convert_techo5_only(console, True)
        command = console.run.call_args_list[0].args[0]
        with tempfile.TemporaryDirectory() as tmp:
            store = os.path.join(tmp, 'store')
            wake = os.path.join(store, 'vendor-wake')
            lib = os.path.join(wake, 'system/lib')
            os.makedirs(lib)
            adopter = os.path.join(tmp, 'adopter')
            command = command.replace('/store/techo5', store).replace('/usr/local/sbin/techo5-vendor-wake-adopt', adopter)
            with open(adopter, 'w') as f:
                f.write('#!/bin/sh\necho adopter ran\nexit 0\n')
            os.chmod(adopter, 0o755)
            # A zero exit from the adopter alone is insufficient if it produced no store manifest.
            missing = subprocess.check_output(['sh', '-c', command], text=True)
            self.assertIn('adopter ran', missing)
            self.assertIn('VENDOR-WAKE-EXIT=1', missing)
            for path in (os.path.join(wake, 'manifest.json'), os.path.join(lib, 'libpryon.so')):
                with open(path, 'w') as f:
                    f.write('existing copy')
            existing = subprocess.check_output(['sh', '-c', command], text=True)
            self.assertNotIn('adopter ran', existing)
            self.assertIn('VENDOR-WAKE-EXIT=0', existing)

    def test_conversion_without_adoption(self):
        console = mock.Mock()
        console.run.return_value = 'techo5-only: done\nTECHO5-ONLY-EXIT=0'
        with mock.patch.object(ig, 'note'):
            ig.convert_techo5_only(console, False)
        console.run.assert_called_once_with('techo5-only --yes 2>&1; echo TECHO5-ONLY-EXIT=$?', 180)


class GanacheNotBrownie(unittest.TestCase):
    """install-ganache.py and build-ganache-image.py are brownie's with ganache's numbers: the OTA, the
    images, the loaders and the product are ganache's, and the unit is checked before anything is written."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp)

    def test_the_ota_and_its_images_are_ganaches(self):
        self.assertIn('ganache_mt8512_nand', ig.OTA_NAME)
        self.assertIn('/com.amazon.ganache.android.os/', ig.OTA_PAGE)
        self.assertNotEqual(ig.OTA_SHA256, ib.OTA_SHA256)
        self.assertEqual(set(ig.STOCK), set(ib.STOCK))
        for name in ig.STOCK:  # every signed image differs from brownie's (firebreak's devices.md)
            self.assertNotEqual(ig.STOCK[name], ib.STOCK[name], name)
        # Slot B's boot image is built from the boot.img the installer takes out of the OTA.
        self.assertEqual(ig.STOCK['boot.img'], gbi.STOCK_BOOT_SHA256)
        self.assertEqual(gbi.CONFIG, 'ganache-mt8512-nand-recovery')

    def fetch(self, answers):
        """fetch_ota with urlopen answering per URL: bytes, or an exception to raise. Returns the URLs asked."""
        asked = []

        def urlopen(req, timeout=None):
            asked.append(req.full_url)
            got = answers[req.full_url]
            if isinstance(got, Exception):
                raise got
            return io.BytesIO(got)
        with mock.patch.object(ig.urllib.request, 'urlopen', urlopen), mock.patch.object(ig, 'note'), \
                mock.patch.object(ig, 'OTA_SHA256', hashlib.sha256(b'the ota').hexdigest()):
            try:
                path = ig.fetch_ota(self.tmp)
            finally:
                self.assertFalse([n for n in os.listdir(self.tmp) if n != ig.OTA_NAME and not n.endswith('.part')])
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), b'the ota')
        return asked

    def test_the_ota_comes_from_amazons_cdn_when_ftvdb_fails(self):
        self.assertTrue(ig.OTA_CDN.startswith('https://') and ig.OTA_CDN.endswith('/' + ig.OTA_NAME))
        link = 'https://files.example/' + ig.OTA_NAME
        page = ('<a href="%s">x</a>' % link).encode()
        self.assertEqual(self.fetch({ig.OTA_PAGE: page, link: b'the ota'}), [ig.OTA_PAGE, link])
        os.remove(os.path.join(self.tmp, ig.OTA_NAME))
        for answers in ({ig.OTA_PAGE: OSError('SSL: WRONG_VERSION_NUMBER')}, {ig.OTA_PAGE: b'<a href="/x">none</a>'},
                        {ig.OTA_PAGE: page, link: b'half'}):
            asked = self.fetch(dict(answers, **{ig.OTA_CDN: b'the ota'}))
            self.assertEqual(asked[-1], ig.OTA_CDN)
            os.remove(os.path.join(self.tmp, ig.OTA_NAME))

    def test_an_ota_with_the_wrong_hash_is_never_kept(self):
        with self.assertRaises(techo5lib.Fail):
            self.fetch({ig.OTA_PAGE: OSError('down'), ig.OTA_CDN: b'something else'})
        self.assertEqual(os.listdir(self.tmp), [])

    def test_the_loaders_patch_the_same_instructions_in_ganaches_uboot(self):
        self.assertEqual(set(ig.LOADERS), set(ib.LOADERS))
        self.assertEqual(ig.KEY_FIT, ib.KEY_FIT)
        for name, (patches, want) in ig.LOADERS.items():
            theirs, brownies = ib.LOADERS[name]
            self.assertEqual([p[1:] for p in patches], [p[1:] for p in theirs], name)
            # Built from brownie's U-Boot, a loader carries brownie's signature, which ganache's
            # preloader does not take (techo5-dot#112).
            self.assertNotEqual(want, brownies, name)

    def test_the_volumes_are_the_surveyed_ones_and_slot_a_is_never_written(self):
        self.assertEqual(ig.PARTITIONS, ib.PARTITIONS)
        self.assertEqual(ig.MISC_SIZE, ig.PARTITIONS['misc'])
        self.assertLessEqual(ig.WRITABLE, set(ig.PARTITIONS))
        self.assertFalse([p for p in ig.WRITABLE if p.endswith('_a')])
        for part in ('boot_a', 'uboot_a', 'system_a', 'userdata'):
            with self.assertRaises(techo5lib.Fail) as e:
                ig.RamLoader().fastboot('flash', part, '/nonexistent')
            self.assertIn('refusing to write ' + part, str(e.exception))

    def load(self, product='ganache', sizes=None, attached=''):
        """RamLoader.load against a loader that answers product and partition-size:<name> as given."""
        sizes = dict(ig.PARTITIONS, **(sizes or {}))
        window = []
        modules = firebreak_modules(lambda: attached or ('G0TESTSERIAL\tfastboot\n' if window else ''))
        self.window = modules['firebreak.laser'].through_window
        self.window.side_effect = lambda *a, **k: window.append(1)

        def fastboot(loader, *args):
            name = args[1]
            if name == 'product':
                return 'product: %s' % product
            return '%s: 0x%x' % (name, sizes[name.split(':', 1)[1]])
        access = os.path.join(self.tmp, 'access.img')
        with open(access, 'wb') as f:
            f.write(b'loader')
        loader = ig.RamLoader()
        with mock.patch.dict(sys.modules, modules), mock.patch.object(ig.RamLoader, 'fastboot', fastboot), \
                mock.patch.object(ig, 'interactive', return_value=False), mock.patch.object(ig, 'note'):
            loader.load(access)
        return loader

    def test_a_ganache_with_the_surveyed_volumes_is_taken(self):
        self.assertEqual(self.load().serial, 'G0TESTSERIAL')
        self.window.assert_called_once()

    def test_a_brownie_is_refused_before_any_write(self):
        with self.assertRaises(techo5lib.Fail) as e:
            self.load(product='brownie')
        self.assertIn('not an Echo Dot 4th gen with clock (product brownie)', str(e.exception))

    def test_another_volume_size_stops_before_any_write(self):
        with self.assertRaises(techo5lib.Fail) as e:
            self.load(sizes={'system_b': ig.PARTITIONS['system_b'] + 0x1000})
        self.assertIn('system_b is not the size surveyed on ganache', str(e.exception))

    def test_another_fastboot_device_stops_before_the_window(self):
        # A Dot still in a loader from an earlier run counts too: the installer stops before it listens.
        with self.assertRaises(techo5lib.Fail) as e:
            self.load(attached='G0OTHERSERIAL\tfastboot\n')
        self.assertIn('another fastboot device is attached (G0OTHERSERIAL', str(e.exception))
        self.window.assert_not_called()




class KeptKeyIsRead(unittest.TestCase):
    """dot#153, as on the Echo Dot 4th gen: the psk has no newline, so the console read must end its line."""

    def test_the_psk_read_ends_its_line(self):
        import subprocess
        import tempfile
        seen = []

        class Stop(Exception):
            pass

        class FakeConsole:
            def run(self, command, wait=8):
                seen.append(command)
                raise Stop()

        a = SimpleNamespace(key_file=None, work=tempfile.gettempdir())
        with mock.patch.object(ig, 'wait_rescue', lambda *a, **k: None):
            with self.assertRaises(Stop):
                ig.rescue_setup(a, 'SER', FakeConsole(), ED25519, 'Kitchen')
        cmd = seen[0]
        self.assertIn('/psk', cmd)
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'psk'), 'w') as f:
                f.write('B' * 43 + '=')
            out = subprocess.run(['sh', '-c', cmd.replace(ig.STATE, d)], capture_output=True, text=True).stdout
        self.assertTrue(out.endswith('\n'), repr(out))
        self.assertEqual(out.strip(), 'B' * 43 + '=')

if __name__ == '__main__':
    unittest.main()
