"""Tests for install-cannoli.py, with no Echo Dot 5: its parsing and gating, and runs against
sim-cannoli-adb.py on a small made-up unit. Run: python3 -m unittest tools/test_install_cannoli.py"""
import hashlib
import importlib.util
import json
import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
spec = importlib.util.spec_from_file_location('install_cannoli', os.path.join(HERE, 'install-cannoli.py'))
ic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ic)
import techo5lib  # noqa: E402
from test_cannoli_module import CRCS, make_fit, make_kernel, make_ko, stock_ko  # noqa: E402

SIM = os.path.join(HERE, 'sim-cannoli-adb.py')
SERIAL = 'G0000TEST0000001'


def fit(body, pad=b'\xff' * 5000):
    """A blob that starts like a FIT of len(body) + 8 bytes, then a volume's unused bytes."""
    total = 8 + len(body)
    return b'\xd0\x0d\xfe\xed' + total.to_bytes(4, 'big') + body + pad


def make_rootfs(path, entries, release='techo5-cannoli v1.0.99 (test)\n'):
    """Build a small rootfs .tar.gz with etc/techo5-release and entries in order."""
    with tarfile.open(path, 'w:gz') as tf:
        all_entries = [('etc/techo5-release', release.encode())] + list(entries)
        for item in all_entries:
            if len(item) == 3 and item[1] == 'symlink':
                name, _, target = item
                info = tarfile.TarInfo(name)
                info.type = tarfile.SYMTYPE
                info.linkname = target
                tf.addfile(info)
            else:
                name, data = item
                info = tarfile.TarInfo(name)
                info.size = len(data)
                info.mode = 0o755
                tf.addfile(info, io.BytesIO(data))


class Build(unittest.TestCase):
    """The build gate: 8349 and 8888 go on, the older builds take the upgrade, any other newer one stops."""

    def test_8349_from_the_display_id_or_the_number(self):
        self.assertEqual(ic.build_of({'ro.build.display.id': 'NS6575/8349'}), (8349, None))
        self.assertEqual(ic.build_of({'ro.build.version.number': '0013323246980'}), (None, 13323246980))
        self.assertEqual(ic.gate(8349, None), 'ok')
        self.assertEqual(ic.gate(None, 13323246980), 'ok')

    def test_older_builds_take_the_upgrade(self):
        for build in ic.OLDER_BUILDS:
            self.assertEqual(ic.gate(build, None), 'upgrade', build)
            self.assertEqual(ic.build_of({'ro.build.display.id': 'NS6574/%d' % build})[0], build)
        self.assertEqual(ic.gate(None, 12000000000), 'upgrade')

    def test_newer_or_unknown_stops(self):
        self.assertEqual(ic.gate(8350, None), 'newer')
        self.assertEqual(ic.gate(None, 13323246981), 'newer')
        self.assertEqual(ic.gate(None, None), 'unknown')
        self.assertEqual(ic.build_of({'ro.build.display.id': 'NS6575'}), (None, None))
        # Between 8349 and 8888, past 8888, or an unknown long number: stop, never the upgrade.
        for build in (8500, 8887, 8889, 9200):
            self.assertEqual(ic.gate(build, None), 'newer', build)
            self.assertEqual(ic.gate(*ic.build_of({'ro.build.display.id': 'NS65752/%d' % build})), 'newer', build)
        self.assertEqual(ic.gate(None, 13759592581), 'newer')
        self.assertEqual(ic.gate(None, 13500000000), 'newer')
        self.assertEqual(ic.build_text(8138, None), 'Fire OS 6574.1 (8138)')

    def test_8888_goes_on_and_is_never_upgraded(self):
        # A build name may have five digits: NS65751/8888. 8888 carries 8349's TEE: the upgrade would
        # write 8349's boot and system over it, a downgrade.
        self.assertEqual(ic.build_of({'ro.build.version.name': 'Fire OS (NS65751/8888)'}), (8888, None))
        self.assertEqual(ic.gate(*ic.build_of({'ro.build.version.name': 'Fire OS (NS65751/8888)'})), 'ok')
        self.assertEqual(ic.gate(*ic.build_of({'ro.build.version.number': '0013759592580'})), 'ok')
        self.assertEqual(ic.gate(8888, 13759592580), 'ok')
        self.assertEqual(ic.accepted(8888, None), 8888)
        self.assertEqual(ic.accepted(None, 13759592580), 8888)
        self.assertEqual(ic.build_text(8888, None), 'Fire OS 6575.1 (NS65751/8888)')
        self.assertEqual(ic.TARGET_BUILD, 8349)
        self.assertEqual(ic.TARGET_NAME, 'NS6575/8349')

    def test_8349_unchanged(self):
        self.assertEqual(ic.accepted(8349, 13323246980), 8349)
        self.assertEqual(ic.build_text(8349, None), 'Fire OS 6.5.7.5 (NS6575/8349)')
        self.assertEqual(ic.STOCK_BOOT_SHA256, '548dd73848cfcc76cb921ec5d8c68438c95886f4fc7187da9fa5f4b7efb8b201')
        self.assertEqual(ic.TARGET_NUMBER, 13323246980)

    def test_8149_still_upgrades(self):
        self.assertEqual(ic.gate(*ic.build_of({'ro.build.display.id': 'NS65741/8149'})), 'upgrade')
        self.assertIsNone(ic.accepted(8149, None))

    def test_one_table_of_builds_and_boot_fits(self):
        img = ic._load('cannoli_image', os.path.join(HERE, 'linux', 'build-cannoli-image.py'))
        self.assertIs(ic.FIRE_OS_BUILDS, ic.image_tool.FIRE_OS_BUILDS)
        self.assertEqual({k: v[3] for k, v in img.FIRE_OS_BUILDS.items()}, {
            8349: '548dd73848cfcc76cb921ec5d8c68438c95886f4fc7187da9fa5f4b7efb8b201',
            8888: '6b1f8adeded3860454deb2a8d39bb4c8b2f1e8d01945985f4143816eb3976b2b'})
        self.assertEqual(set(img.STOCK_BOOTS.values()), {8349, 8888})

    def test_the_image_builder_refuses_another_boot_fit(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        boot = os.path.join(d, 'boot_a.img')
        with open(boot, 'wb') as f:
            f.write(fit(b'not a stock boot' * 10))
        r = subprocess.run([sys.executable, os.path.join(HERE, 'linux', 'build-cannoli-image.py'), '--unit', d,
                            '--boot', boot, '--uboot', boot, '-o', os.path.join(d, 'out.img')],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(r.returncode, 1)
        self.assertIn(b'is not the stock boot.img of Fire OS NS6575/8349 or NS65751/8888', r.stdout)
        self.assertFalse(os.path.exists(os.path.join(d, 'out.img')))

    def test_the_id_wins_over_the_number(self):
        self.assertEqual(ic.gate(8344, 13323246980), 'upgrade')

    def test_fingerprint_and_incremental(self):
        self.assertEqual(ic.build_of({'ro.build.fingerprint': 'Amazon/cannoli/cannoli:7.1.2/NS6575_user_8349/x'})[0], 8349)
        self.assertEqual(ic.build_of({'ro.build.version.incremental': '8338'})[0], 8338)

    def test_the_pins(self):
        self.assertEqual(ic.OTA_MD5, '0bf96b3cd8fca30fdd12f61208e44d76')
        self.assertIn('8349', ic.OTA_NAME)
        self.assertEqual(ic.BRHGPTLK_LEN, 249856)


class State(unittest.TestCase):
    def test_states(self):
        self.assertEqual(ic.classify('recovery', {}, '0', False), 'twrp')
        self.assertEqual(ic.classify('device', {}, '0', True), 'rooted')
        self.assertEqual(ic.classify('device', {}, '2000', False), 'stock')
        self.assertEqual(ic.classify('device', {}, '2000', True), 'rooted-keyed')
        self.assertEqual(ic.classify('', {}, '', False), 'none')

    def test_ubi_and_mtd(self):
        self.assertEqual(ic.parse_ubi('ubi0_8 boot_b 13676544\nubi0_10 system_b 5\njunk\n'),
                         [(8, 'boot_b', 13676544), (10, 'system_b', 5)])
        mtd = ic.parse_mtd('dev:    size   erasesize  name\nmtd2: 00040000 00020000 "brhgptlk_2"\n')
        self.assertEqual(mtd, {'brhgptlk_2': (2, 0x40000)})


class Fit(unittest.TestCase):
    def test_cut_at_its_length_rounded_to_4k(self):
        cut = ic.fit_image(fit(b'x' * 100))
        self.assertEqual(len(cut), 4096)
        self.assertTrue(cut.startswith(b'\xd0\x0d\xfe\xed'))
        self.assertIsNone(ic.fit_image(b'ANDROID!'))

    def test_the_bundle_boot_is_the_volume_cut(self):
        # The same rule the builder uses: a whole boot_a volume cuts to the bundle's 8349 boot.img.
        img = ic._load('cannoli_image', os.path.join(HERE, 'linux', 'build-cannoli-image.py'))
        blob = fit(b'y' * 9000)
        self.assertEqual(img.fit_image(blob), ic.fit_image(blob))

    def test_not_ours(self):
        self.assertFalse(ic.is_techo5_fit(fit(b'z' * 64)))


class BootA(unittest.TestCase):
    """boot_a must be the stock boot FIT of the build the unit runs, not just any accepted build's."""

    def pinned(self, fits):
        # Made-up FITs stand in for the stock ones: the table's hashes are pointed at them.
        table = {k: v[:3] + (hashlib.sha256(fits[k]).hexdigest(),) for k, v in ic.FIRE_OS_BUILDS.items()}
        patcher = mock.patch.dict(ic.FIRE_OS_BUILDS, table)
        patcher.start()
        self.addCleanup(patcher.stop)

    def setUp(self):
        self.fits = {8349: ic.fit_image(fit(b'8349' * 50)), 8888: ic.fit_image(fit(b'8888' * 50))}
        self.pinned(self.fits)

    def test_8888_fit_on_an_8888_unit(self):
        ic.check_boot_a(self.fits[8888], *ic.build_of({'ro.build.display.id': 'NS65751/8888'}))
        ic.check_boot_a(self.fits[8888], None, 13759592580)

    def test_8888_fit_on_an_8349_unit_is_refused(self):
        with self.assertRaises(techo5lib.Fail) as e:
            ic.check_boot_a(self.fits[8888], 8349, None)
        self.assertIn("not Fire OS NS6575/8349's stock boot FIT", str(e.exception))
        self.assertIn("it is NS65751/8888's", str(e.exception))

    def test_8349_fit_on_an_8888_unit_is_refused(self):
        with self.assertRaises(techo5lib.Fail):
            ic.check_boot_a(self.fits[8349], 8888, None)

    def test_8349_fit_on_an_8349_unit(self):
        ic.check_boot_a(self.fits[8349], 8349, 13323246980)

    def test_no_fit_or_another_build(self):
        with self.assertRaises(techo5lib.Fail):
            ic.check_boot_a(None, 8349, None)
        with self.assertRaises(techo5lib.Fail):
            ic.check_boot_a(fit(b'other'), 8888, None)
        with self.assertRaises(techo5lib.Fail):
            ic.check_boot_a(self.fits[8349], 8149, None)


class Verdict(unittest.TestCase):
    def test_healthy_slot(self):
        self.assertEqual(ic.boot_verdict({'slot': 'a', 'tries': '0 healthy'}, True), 'healthy')
        self.assertEqual(ic.boot_verdict({'slot': 'a', 'tries': '1'}, True), 'booting')

    def test_rescue(self):
        self.assertEqual(ic.boot_verdict({'slot': '', 'release': 'techo5-cannoli rescue first'}, True), 'rescue')
        self.assertEqual(ic.boot_verdict({'slot': '', 'ip': '10.0.0.5', 'release': 'techo5-cannoli rescue'}, False), 'healthy')
        self.assertEqual(ic.boot_verdict({}, True), '')


class ConsoleContinuation(unittest.TestCase):
    """^C goes to a console only when its shell is at the continuation prompt (D#610)."""

    def test_continuation_prompt(self):
        self.assertTrue(techo5lib.at_continuation(b'\r\n> '))
        self.assertTrue(techo5lib.at_continuation(b'echo "half\r\n> \r\n> '))
        self.assertFalse(techo5lib.at_continuation(b'\r\n~ # '))
        self.assertFalse(techo5lib.at_continuation(b''))
        self.assertFalse(techo5lib.at_continuation(None))
        self.assertFalse(techo5lib.at_continuation(b'still running\r\n'))


class Firebreak(unittest.TestCase):
    def test_command(self):
        self.assertEqual(ic.firebreak_cmd('/fb', 'unlock', '--device', 'cannoli')[:5], ['uv', 'run', '--project', '/fb', 'firebreak'])
        self.assertEqual(ic.firebreak_cmd(None, 'unlock'), ['uvx', '--from', ic.FIREBREAK_PIN, 'firebreak', 'unlock'])
        self.assertRegex(ic.FIREBREAK_PIN, r'@[0-9a-f]{40}$')

    def run_fake(self, script, expect_fail=None, on_pty=False):
        """run_firebreak with a stand-in for firebreak: a Python script, on a pseudo-terminal or not."""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        fake = os.path.join(d, 'fake.py')
        with open(fake, 'w') as f:
            f.write(script)
        a = type('A', (), {'firebreak': None})()
        saved = ic.firebreak_cmd, ic.on_wsl
        ic.firebreak_cmd, ic.on_wsl = (lambda checkout, *args: [sys.executable, fake] + list(args)), (lambda: False)
        self.addCleanup(lambda: (setattr(ic, 'firebreak_cmd', saved[0]), setattr(ic, 'on_wsl', saved[1])))
        if on_pty:
            import pty
            return ic._firebreak_on_pty([sys.executable, fake], None, pty)
        return ic.run_firebreak(a, ['unlock'], False, expect_fail=expect_fail)

    @unittest.skipUnless(os.name == 'posix', 'pseudo-terminals are POSIX')
    def test_firebreak_sees_a_terminal_and_its_prompt_shows(self):
        # D#610: firebreak writes nothing unless its output is a terminal, and its power prompt has no newline.
        code, out = self.run_fake('import sys\nprint("tty", sys.stdout.isatty())\nsys.stdout.write("press Enter: ")\n'
                                  'sys.stdout.flush()\nsys.exit(3)\n', on_pty=True)
        self.assertEqual(code, 3)
        self.assertIn('tty True\n', out)
        self.assertTrue(out.endswith('press Enter: '), out)

    @unittest.skipUnless(os.name == 'posix', 'pseudo-terminals are POSIX')
    def test_ctrl_c_here_never_cuts_firebreak_short(self):
        # D#610 review: a SIGINT to the installer mid-run must not close firebreak's terminal or return early.
        import signal
        before = signal.getsignal(signal.SIGINT)
        # The stand-in sends it, once it runs: by then the installer ignores it, so the timing is fixed.
        code, out = self.run_fake('import os, signal, time\nprint("one", flush=True)\nos.kill(os.getppid(), signal.SIGINT)\n'
                                  'time.sleep(1)\nprint("two")\n', on_pty=True)
        self.assertEqual((code, out), (0, 'one\ntwo\n'))
        self.assertIs(signal.getsignal(signal.SIGINT), before)

    def test_output_is_prefixed_through_carriage_returns_and_split_utf8(self):
        p = ic.Prefixed()
        shown = p.feed(b'a\r\nStarting in 10 s.\rStarting in  9 s.\r') + p.feed(b'\nb \xe2\x80') + p.feed(b'\x94 c\n')
        self.assertEqual(shown, '   | a\n   | Starting in 10 s.\r   | Starting in  9 s.\n   | b \u2014 c\n')

    def test_an_expected_stop_it_cannot_read_stops_the_installer(self):
        # No terminal here (a test's own output), so firebreak's output is not kept: the expected stop on
        # launch firmware cannot be told from another, and the installer stops, pointing to TWRP.
        if sys.stdin.isatty() and sys.stdout.isatty():
            self.skipTest('run on a terminal')
        with self.assertRaises(techo5lib.Fail) as e:
            self.run_fake('import sys\nsys.exit(1)\n', expect_fail='Unsupported firmware prerequisite')
        self.assertIn('holding Volume-Up', str(e.exception))
        self.assertEqual(self.run_fake('import sys\nsys.exit(0)\n'), (0, None))

    def test_bundle_for_another_unit_is_refused(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        with open(os.path.join(d, 'bundle.json'), 'w') as f:
            json.dump({'product': 'cannoli', 'serial': 'OTHER', 'build': 'NS6575/8349', 'adb': 'keyless'}, f)
        with self.assertRaises(techo5lib.Fail):
            ic.check_bundle(d, SERIAL)
        with self.assertRaises(techo5lib.Fail):
            ic.check_bundle(os.path.join(d, 'none'), SERIAL)
        with open(os.path.join(d, 'bundle.json'), 'w') as f:
            json.dump({'product': 'cannoli', 'serial': SERIAL, 'build': 'NS6575/8349', 'adb': 'keyless'}, f)
        self.assertEqual(ic.check_bundle(d, SERIAL)['serial'], SERIAL)
        with open(os.path.join(d, 'bundle.json'), 'w') as f:
            json.dump({'product': 'cannoli', 'serial': SERIAL, 'build': 'NS65751/8888', 'adb': 'keyless'}, f)
        self.assertEqual(ic.check_bundle(d, SERIAL)['build'], 'NS65751/8888')
        with open(os.path.join(d, 'bundle.json'), 'w') as f:
            json.dump({'product': 'cannoli', 'serial': SERIAL, 'build': 'NS65741/8149', 'adb': 'keyless'}, f)
        with self.assertRaises(techo5lib.Fail):
            ic.check_bundle(d, SERIAL)

    def test_ota_parts_must_be_8349s(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        with self.assertRaises(techo5lib.Fail):
            ic.check_ota_parts(d)
        for p in ic.UPGRADE_PARTS:
            open(os.path.join(d, p), 'wb').close()
        with self.assertRaises(techo5lib.Fail):  # boot.img is not 8349's
            ic.check_ota_parts(d)


    def test_bl2_image_is_checked_before_the_question(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        p = os.path.join(d, 'brhgptlk_0.img')
        with self.assertRaises(techo5lib.Fail) as e:
            ic.check_bl2_image(p)
        self.assertIn('there is none', str(e.exception))
        with open(p, 'wb') as f:
            f.write(b'z' * ic.BRHGPTLK_LEN)
        with self.assertRaises(techo5lib.Fail) as e:
            ic.check_bl2_image(p)
        self.assertIn("not 8349's brhgptlk", str(e.exception))

    def test_another_device_is_refused(self):
        with self.assertRaises(techo5lib.Fail):
            ic.check_cannoli(SERIAL, {'ro.product.device': 'checkers', 'ro.build.product': 'checkers'})
        ic.check_cannoli(SERIAL, {'ro.product.device': 'cannoli'})

    def test_cheesecake_takes_its_own_images(self):
        pinned = ('BOARD',) + tuple(ic.CHEESECAKE)
        saved = {k: getattr(ic, k) for k in pinned}
        self.addCleanup(lambda: [setattr(ic, k, v) for k, v in saved.items()])
        ic.check_cannoli(SERIAL, {'ro.product.device': 'cheesecake'})
        self.assertEqual(ic.BOARD, 'cheesecake')
        for k, v in ic.CHEESECAKE.items():
            self.assertEqual(getattr(ic, k), v, k)
        self.assertNotEqual(ic.STOCK_BOOT_SHA256, saved['STOCK_BOOT_SHA256'])
        self.assertIn('cheesecake', ic.OTA_NAME)
        # Read again later in the same run: the same board passes, a cannoli would be another unit.
        ic.check_cannoli(SERIAL, {'ro.build.product': 'cheesecake'})
        with self.assertRaises(techo5lib.Fail) as e:
            ic.check_cannoli(SERIAL, {'ro.product.device': 'cannoli'})
        self.assertIn('not the cheesecake it was', str(e.exception))

    def test_cannoli_keeps_its_images(self):
        saved = {k: getattr(ic, k) for k in ('BOARD',) + tuple(ic.CHEESECAKE)}
        self.addCleanup(lambda: [setattr(ic, k, v) for k, v in saved.items()])
        ic.check_cannoli(SERIAL, {'ro.product.device': 'cannoli'})
        self.assertEqual(ic.BOARD, 'cannoli')
        self.assertEqual(ic.STOCK_BOOT_SHA256, saved['STOCK_BOOT_SHA256'])
        self.assertNotIn('cheesecake', ic.OTA_NAME)


def i2c(*lights, unbound=()):
    """What read_cheesecake_hwfixup() reads: each i2c device's uevent, those in unbound with no driver."""
    out = ['==', 'DRIVER=tas2764', 'OF_NAME=tas2764', 'OF_FULLNAME=/soc/i2c@11007000/tas2764@3e', '==', 'DEVTYPE=i2c_adapter']
    for n in lights + tuple(unbound):
        out += ['=='] + (['DRIVER=' + n.split('@')[0]] if n in lights else [])
        out += ['OF_NAME=' + n.split('@')[0], 'OF_FULLNAME=/soc/i2c@10019100/' + n, 'MODALIAS=x']
    return '\n'.join(out)


class ClockChips(unittest.TestCase):
    """The Dot with a clock comes with different light ring and display chips, on addresses they share."""

    def nodes(self, *lights, **kw):
        args = ic.cheesecake_hwfixup(i2c(*lights, **kw))
        return args and args[len('nodes='):].split(',')

    def test_the_mix_of_the_first_unit(self):
        self.assertEqual(self.nodes('aw21036@34', 'aw21036@35', 'aw21036@37', 'lp5036@31'), [
            '/soc/i2c@11007000/max98396@38|/soc/i2c@11007000/tas2764@3e',
            '/soc/i2c@11008000/tlv320adc5140@4c|/soc/i2c@11008000/ak5704@10',
            '/soc/i2c@10019100/lp5036@31', '/soc/i2c@10019100/aw21036@34', '/soc/i2c@10019100/aw21036@35',
            '/soc/i2c@10019100/aw21036@37'])

    def test_every_ring_with_every_display(self):
        for ring in ic.CHEESECAKE_RINGS:
            for display in ic.CHEESECAKE_DISPLAYS:
                got = self.nodes(*(display + (ring,)))
                self.assertEqual([n.rsplit('/', 1)[1] for n in got[2:]], [ring] + list(display))
                self.assertLessEqual(len(got), 8)  # cannoli_hwfixup.c's MAX_NODES

    def test_a_chip_without_a_driver_is_not_there(self):
        # The device tree lists parts of other units too: only one Fire OS drives counts.
        got = self.nodes('is31fl3246@31', 'lp5036@30', 'lp5036@32', 'lp5036@33', unbound=('lp5036@31', 'aw21036@34'))
        self.assertEqual(got[2], '/soc/i2c@10019100/is31fl3246@31')

    def test_what_is_not_one_ring_and_one_display_is_not_guessed(self):
        self.assertIsNone(self.nodes())
        self.assertIsNone(self.nodes('lp5036@31'))
        self.assertIsNone(self.nodes('lp5036@31', 'aw21036@34', 'aw21036@35'))
        self.assertIsNone(self.nodes('aw21036@34', 'aw21036@35', 'aw21036@37'))
        self.assertIsNone(self.nodes('lp5036@31', 'is31fl3246@31', 'aw21036@34', 'aw21036@35', 'aw21036@37'))

    def test_the_installer_stops_when_it_cannot_tell(self):
        adb = SimpleNamespace(sh=lambda cmd: i2c('lp5036@31', 'other@40'))
        with self.assertRaises(techo5lib.Fail) as e:
            ic.read_cheesecake_hwfixup(adb)
        self.assertIn('lp5036@31, other@40', str(e.exception))
        self.assertIn('--hwfixup-args', str(e.exception))

    def test_the_image_is_not_built_without_them(self):
        with tempfile.TemporaryDirectory() as d:
            ko = os.path.join(d, 'h.ko')
            open(ko, 'wb').close()
            for extra in ([], ['--hwfixup-args', 'ring=none']):
                r = subprocess.run([sys.executable, os.path.join(HERE, 'linux', 'build-cannoli-image.py'), '--unit', d,
                                    '--board', 'cheesecake', '--hwfixup', ko] + extra, capture_output=True, text=True)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn('--hwfixup-args', r.stderr)


class Manifest(unittest.TestCase):
    def test_round_trip_in_volume_order(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        p = os.path.join(d, 'ubi-sha256.txt')
        rows = {'u_10': ('system_b', 5, 'b' * 64), 'u_2': ('tee1', 3, 'a' * 64)}
        ic.write_manifest(p, rows)
        self.assertEqual(ic.read_manifest(p), rows)
        with open(p) as f:
            self.assertEqual([l.split('\t')[0] for l in f][1:], ['u_2', 'u_10'])


class Simulated(unittest.TestCase):
    """The installer against sim-cannoli-adb.py on a made-up unit: a few small volumes, the four BL2
    copies, the drivers and firmware."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.m0 = os.path.join(self.d, 'unit', 'm0')
        os.makedirs(os.path.join(self.m0, 'modules'))
        os.makedirs(os.path.join(self.m0, 'firmware'))
        for n in (1, 2, 7, 8):
            with open(os.path.join(self.m0, 'u_%d.bin' % n), 'wb') as f:
                # boot_a (7) has a kernel, which cannoli_hwfixup.ko is checked against.
                f.write(make_fit(make_kernel()) + b'\xff' * 5000 if n == 7 else fit(bytes([n]) * 300))
        for n in range(4):
            with open(os.path.join(self.m0, 'brhgptlk_%d.bin' % n), 'wb') as f:
                f.write(b'\x55' * 4096)
        for m in ic.MODULES:
            with open(os.path.join(self.m0, 'modules', m + '.ko'), 'wb') as f:
                f.write(stock_ko(name=m))
        with open(os.path.join(self.m0, 'firmware', 'bt.cfg'), 'wb') as f:
            f.write(b'cfg')
        self.inputs = os.path.join(self.d, 'inputs')
        os.makedirs(self.inputs)
        with open(os.path.join(self.inputs, 'busybox.static'), 'wb') as f:
            f.write(b'\x7fELF busybox')
        # A unit folder with its cannoli_hwfixup.ko, as a real run needs (#132).
        self.hwfixup = os.path.join(self.d, 'unit', 'builds', 'cannoli_hwfixup.ko')
        os.makedirs(os.path.dirname(self.hwfixup))
        with open(self.hwfixup, 'wb') as f:
            f.write(make_ko())
        self.env = dict(os.environ, TECHO5_SIM_M0=self.m0, TECHO5_SIM_SERIAL=SERIAL, TECHO5_SIM_DIR=os.path.join(self.d, 'sim'),
                        TECHO5_NO_PROMPT='1', TECHO5_BACKUPS=os.path.join(self.d, 'backups'))

    def sim_env(self):
        old = dict(os.environ)
        os.environ.update(self.env)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))

    def test_backup_matches_the_unit(self):
        self.sim_env()
        unit = ic.Unit(techo5lib.Adb(SERIAL, SIM), '/data/local/tmp/techo5')
        unit.setup_busybox(os.path.join(self.inputs, 'busybox.static'))
        out = os.path.join(self.d, 'backup')
        files = ic.back_up(unit, out, True)
        self.assertEqual(set(files), {'uboot_b', 'tee1', 'boot_a', 'boot_b'} | set(ic.BRHGPTLK))
        for name, path in files.items():
            n = os.path.basename(path)[:-4]
            with open(os.path.join(self.m0, n + '.bin'), 'rb') as a, open(path, 'rb') as b:
                self.assertEqual(a.read(), b.read(), name)
        rows = ic.read_manifest(os.path.join(out, 'ubi-sha256.txt'))
        self.assertEqual(rows['u_7'][0], 'boot_a')
        with open(files['boot_a'], 'rb') as f:
            self.assertEqual(rows['u_7'][2], hashlib.sha256(f.read()).hexdigest())
        self.assertEqual(sorted(os.listdir(os.path.join(out, 'modules'))), sorted(m + '.ko' for m in ic.MODULES))
        self.assertEqual(os.listdir(os.path.join(out, 'firmware')), ['bt.cfg'])
        # A second run copies nothing and keeps the manifest.
        before = os.path.getmtime(files['boot_a'])
        ic.back_up(unit, out, True)
        self.assertEqual(os.path.getmtime(files['boot_a']), before)

    def test_volume_that_changed_is_kept_beside(self):
        self.sim_env()
        unit = ic.Unit(techo5lib.Adb(SERIAL, SIM), '/data/local/tmp/techo5')
        unit.setup_busybox(os.path.join(self.inputs, 'busybox.static'))
        out = os.path.join(self.d, 'backup')
        ic.back_up(unit, out, False)
        with open(os.path.join(self.m0, 'u_8.bin'), 'ab') as f:
            f.write(b'changed')
        files = ic.back_up(unit, out, False)
        self.assertRegex(os.path.basename(files['boot_b']), r'^u_8-\d{8}-\d{6}\.bin$')
        self.assertTrue(os.path.exists(os.path.join(out, 'u_8.bin')))

    def boot_b_unit(self, **env):
        self.sim_env()
        os.environ.update(env)
        unit = ic.Unit(techo5lib.Adb(SERIAL, SIM), '/data/local/tmp/techo5')
        unit.setup_busybox(os.path.join(self.inputs, 'busybox.static'))
        image = os.path.join(self.d, 'twrp-boot_b.img')
        with open(image, 'wb') as f:
            f.write(fit(b'B' * 200))
        return unit, image, os.path.join(self.env['TECHO5_SIM_DIR'], 'ubi0_8.bin')

    def test_boot_b_goes_through_memory_on_a_full_userdata(self):
        # A reinstall over TECHO5: its store leaves /data/local/tmp no room for TWRP's 13 MB.
        unit, image, written = self.boot_b_unit(TECHO5_SIM_NO_SPACE=r'/data/.*boot_b')
        ic.write_boot_b(unit, image, image)
        with open(image, 'rb') as a, open(written, 'rb') as b:
            self.assertEqual(a.read(), b.read())

    def test_boot_b_with_too_little_memory_writes_nothing(self):
        unit, image, written = self.boot_b_unit(TECHO5_SIM_RAM_FREE_KB='1024')
        with self.assertRaises(techo5lib.Fail) as e:
            ic.write_boot_b(unit, image, image)
        self.assertIn('nothing written', str(e.exception))
        self.assertFalse(os.path.exists(written))

    def test_a_push_with_no_room_is_not_retried(self):
        unit, image, written = self.boot_b_unit(TECHO5_SIM_NO_SPACE=r'/dev/.*boot_b')
        start = time.time()
        with self.assertRaises(techo5lib.Fail) as e:
            ic.write_boot_b(unit, image, image)
        self.assertIn('no room', str(e.exception))
        self.assertLess(time.time() - start, 8)  # a retry waits 10 s first
        self.assertFalse(os.path.exists(written))

    @unittest.skipUnless(os.name == 'posix', 'SIGINT to oneself is POSIX')
    def test_ctrl_c_does_not_cut_a_boot_b_write(self):
        # Release review: a Ctrl-C mid-ubiupdatevol stopped the installer and adb with it, boot_b half written.
        import signal
        unit, image, written = self.boot_b_unit()
        before = signal.getsignal(signal.SIGINT)
        real, seen = unit.adb.run, []

        def run(*args):
            if any('ubiupdatevol' in str(x) for x in args):
                seen.append((signal.getsignal(signal.SIGINT), unit.adb.stdin))
                os.kill(os.getpid(), signal.SIGINT)
            return real(*args)
        unit.adb.run = run
        ic.write_boot_b(unit, image, image)
        self.assertEqual(seen, [(signal.SIG_IGN, subprocess.DEVNULL)])
        with open(image, 'rb') as a, open(written, 'rb') as b:
            self.assertEqual(a.read(), b.read())
        self.assertIs(signal.getsignal(signal.SIGINT), before)
        self.assertIsNone(unit.adb.stdin)

    def bundle(self, **over):
        bundle = os.path.join(self.d, 'unit', 'bundle')
        os.makedirs(bundle, exist_ok=True)
        m = dict({'product': 'cannoli', 'serial': SERIAL, 'build': 'NS6575/8349', 'adb': 'keyless'}, **over)
        with open(os.path.join(bundle, 'bundle.json'), 'w') as f:
            json.dump({k: v for k, v in m.items() if v is not None}, f)

    def run_installer(self, state, *extra, build='NS6575/8349', number='0013323246980', name='Test', product='cannoli'):
        env = dict(self.env, TECHO5_SIM_STATE=state, TECHO5_SIM_BUILD=build, TECHO5_SIM_NUMBER=number,
                   TECHO5_SIM_PRODUCT=product)
        r = subprocess.run([sys.executable, os.path.join(HERE, 'install-cannoli.py'), '--adb', SIM, '--serial', SERIAL,
                            '--unit', os.path.join(self.d, 'unit'), '--inputs', self.inputs, '--firebreak', self.d,
                            '--dry-run'] + (['--name', name] if name else []) + list(extra),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
        return r.returncode, r.stdout.decode('utf-8', 'replace')

    def test_newer_build_stops_with_nothing_written(self):
        code, out = self.run_installer('rooted', build='NS6575/8400')
        self.assertEqual(code, 1, out)
        self.assertIn('newer than NS6575/8349', out)
        self.assertIn('off Wi-Fi', out)
        self.assertFalse(os.path.exists(os.path.join(self.d, 'backups')), out)

    def test_the_one_with_a_clock_is_sent_to_firebreaks_own_route(self):
        # Never cannoli's unlock or its one-way upgrade: stock on any build, or rooted on an older one.
        for state, build, number in (('stock', 'NS6575/8349', '0013323246980'), ('stock', 'NS65751/8888', '0013759592580'),
                                     ('stock', 'NS6574/8149', ''), ('rooted', 'NS6574/8149', '')):
            code, out = self.run_installer(state, build=build, number=number, product='cheesecake')
            self.assertEqual(code, 1, out)
            self.assertIn('firebreak unlock --device cheesecake', out)
            self.assertNotIn('--device cannoli', out)
            self.assertNotIn('ONE-WAY', out)
            self.assertFalse(os.path.exists(os.path.join(self.d, 'backups')), out)

    def test_stock_unit_is_unlocked_by_firebreak_without_bundle(self):
        code, out = self.run_installer('stock')
        self.assertEqual(code, 0, out)
        self.assertIn('stock Fire OS', out)
        self.assertRegex(out, r'firebreak: ANDROID_SERIAL=' + SERIAL + r' uv run --project \S+ firebreak unlock --device cannoli\b')
        self.assertNotIn('--bundle', out)
        self.assertIn('Nothing was written', out)

    def test_older_stock_build_is_unlocked_before_any_upgrade(self):
        # 6574.1/8149 and 8138 already carry 8349's TEE: firebreak's unlock decides, not the build number.
        code, out = self.run_installer('stock', build='NS6575/8344')
        self.assertEqual(code, 0, out)
        self.assertIn('Fire OS 6.5.7.5 (8344)', out)
        self.assertRegex(out, r'firebreak unlock --device cannoli\b')
        self.assertIn('if firebreak finds a TEE older than 8349', out)
        self.assertNotIn('ONE-WAY', out)

    def twrp(self, system_a):
        ubiblock = os.path.join(self.d, 'ubiblock')
        with open(ubiblock, 'wb') as f:
            f.write(b' ELF')
        env = dict(self.env)
        if system_a:
            self.env['TECHO5_SIM_SYSTEM_A'] = system_a
        try:
            return self.run_installer('recovery', '--ubiblock', ubiblock)
        finally:
            self.env = env

    def test_twrp_older_build_in_system_a_names_the_efuse(self):
        code, out = self.twrp('NS6574/8149')
        self.assertEqual(code, 0, out)
        self.assertIn('system_a: Fire OS 6574.1 (8149)', out)
        self.assertIn('ONE-WAY', out)
        self.assertRegex(out, r'firebreak unlock --device cannoli\b')

    def test_twrp_newer_build_in_system_a_stops(self):
        # A build newer than any accepted one may have a newer TEE: the upgrade would take it back.
        code, out = self.twrp('NS65752/9200')
        self.assertEqual(code, 1, out)
        self.assertIn('newer than NS6575/8349', out)
        self.assertIn('NS6575/8349 or NS65751/8888', out)
        self.assertNotIn('UPGRADE', out)
        self.assertFalse(os.path.exists(os.path.join(self.d, 'backups')), out)

    def test_twrp_8888_in_system_a_is_never_upgraded(self):
        # 8888 carries 8349's TEE; the made-up unit's is not, so it stops, and never with the upgrade.
        code, out = self.twrp('NS65751/8888')
        self.assertEqual(code, 1, out)
        self.assertIn('system_a: Fire OS 6575.1 (NS65751/8888)', out)
        self.assertIn('protected volumes are not 8349', out)
        self.assertNotIn('UPGRADE', out)
        self.assertNotIn('ONE-WAY', out)
        self.assertFalse(os.path.exists(os.path.join(self.d, 'backups')), out)

    def test_stock_8888_unit_stops_before_firebreaks_unlock(self):
        # The pinned firebreak unlock writes 8349's boot and a rooted 8349 system into slot A: a stock 8888
        # unit stops before it, with nothing written, pointed at firebreak's own 8888 route.
        code, out = self.run_installer('stock', build='NS65751/8888', number='0013759592580')
        self.assertEqual(code, 1, out)
        self.assertIn('runs Fire OS 6575.1 (NS65751/8888)', out)
        self.assertIn('would put Fire OS NS6575/8349 in slot A', out)
        self.assertIn('To keep NS65751/8888, root the unit first', out)
        self.assertIn(ic.FIREBREAK_8888_GUIDE, out)
        self.assertIn('Nothing was written', out)
        self.assertNotIn('firebreak: ', out)
        self.assertNotIn('unlock with firebreak', out)
        self.assertNotIn('ONE-WAY', out)
        self.assertFalse(os.path.exists(os.path.join(self.d, 'backups')), out)

    def test_stock_8349_unit_still_goes_to_firebreak(self):
        code, out = self.run_installer('stock')
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r'firebreak unlock --device cannoli\b')
        self.assertNotIn(ic.FIREBREAK_8888_GUIDE, out)

    def main_rooted(self, build, number, fits, *extra, dry_run=True):
        """main() in this process on a rooted unit with 8349's protected volumes, the table's boot FITs
        pointed at fits ({build: FIT}), up to the slot-B image build, which stands in by raising."""
        self.sim_env()
        os.environ.update(TECHO5_SIM_STATE='rooted', TECHO5_SIM_BUILD=build, TECHO5_SIM_NUMBER=number)
        table = {k: v[:3] + (hashlib.sha256(fits[k]).hexdigest(),) for k, v in ic.FIRE_OS_BUILDS.items()}
        built = self.built = []

        class Built(Exception):
            pass

        def run_tool(cmd, what):
            built.append(cmd)
            raise Built()
        argv = ['install-cannoli.py', '--adb', SIM, '--serial', SERIAL, '--unit', os.path.join(self.d, 'unit'),
                '--inputs', self.inputs, '--firebreak', self.d, '--name', 'Test',
                '--backups', os.path.join(self.d, 'backups')] + (['--dry-run'] if dry_run else []) + list(extra)
        with mock.patch.dict(ic.FIRE_OS_BUILDS, table), \
                mock.patch.object(ic, 'prerequisites_8349', lambda unit: {k: True for k in ic.PREREQUISITES}), \
                mock.patch.object(ic, 'check_bl2_image', lambda path: None), \
                mock.patch.object(ic, 'run_tool', run_tool), \
                mock.patch.object(ic, 'repo_root', lambda: os.path.join(self.d, 'repo')), \
                mock.patch.object(sys, 'argv', argv):
            try:
                ic.main()
            except Built:
                pass
        return built

    def unit_boot_a(self):
        with open(os.path.join(self.m0, 'u_7.bin'), 'rb') as f:
            return ic.fit_image(f.read())

    def test_rooted_8888_unit_reaches_the_slot_b_build_with_its_own_boot_a(self):
        other = ic.fit_image(fit(b'other build' * 30))
        built = self.main_rooted('NS65751/8888', '0013759592580', {8888: self.unit_boot_a(), 8349: other})
        self.assertEqual(len(built), 1)
        cmd = built[0]
        self.assertTrue(cmd[1].endswith('build-cannoli-image.py'), cmd)
        self.assertEqual(os.path.basename(cmd[cmd.index('--boot') + 1]), 'u_7.bin')

    def test_rooted_8888_unit_with_8349s_boot_a_is_refused(self):
        other = ic.fit_image(fit(b'other build' * 30))
        with self.assertRaises(techo5lib.Fail) as e:
            self.main_rooted('NS65751/8888', '0013759592580', {8349: self.unit_boot_a(), 8888: other})
        self.assertIn("boot_a is not Fire OS NS65751/8888's stock boot FIT", str(e.exception))
        self.assertIn("it is NS6575/8349's", str(e.exception))

    def test_the_id_wins_over_a_mismatched_long_number(self):
        # Display id 8888 with 8349's long number: the id decides, so boot_a must be 8888's.
        other = ic.fit_image(fit(b'other build' * 30))
        self.assertEqual(ic.accepted(8888, 13323246980), 8888)
        built = self.main_rooted('NS65751/8888', '0013323246980', {8888: self.unit_boot_a(), 8349: other})
        self.assertEqual(len(built), 1)
        with self.assertRaises(techo5lib.Fail) as e:
            self.main_rooted('NS65751/8888', '0013323246980', {8349: self.unit_boot_a(), 8888: other})
        self.assertIn("not Fire OS NS65751/8888's stock boot FIT", str(e.exception))

    def test_slot_b_build_takes_wpa_supplicant_from_rootfs(self):
        rootfs = os.path.join(self.d, 'rootfs.tar.gz')
        make_rootfs(rootfs, [('sbin/wpa_supplicant', b'OLD-ALPINE'), ('./sbin/wpa_supplicant', b'PATCHED-WPA')])
        work = os.path.join(self.d, 'work')
        other = ic.fit_image(fit(b'other build' * 30))
        built = self.main_rooted('NS6575/8349', '0013323246980', {8349: self.unit_boot_a(), 8888: other},
                                 '--rootfs', rootfs, '--work', work)
        cmd = built[0]
        self.assertIn('--wpa-supplicant', cmd)
        used = cmd[cmd.index('--wpa-supplicant') + 1]
        with open(used, 'rb') as f:
            self.assertEqual(f.read(), b'PATCHED-WPA')
        self.assertTrue(os.stat(used).st_mode & 0o111)

    def test_slot_b_build_keeps_explicit_wpa_supplicant(self):
        rootfs = os.path.join(self.d, 'rootfs.tar.gz')
        make_rootfs(rootfs, [('sbin/wpa_supplicant', b'FROM-ROOTFS')])
        mine = os.path.join(self.d, 'my-wpa')
        with open(mine, 'wb') as f:
            f.write(b'MY-OWN-WPA')
        work = os.path.join(self.d, 'work')
        other = ic.fit_image(fit(b'other build' * 30))
        built = self.main_rooted('NS6575/8349', '0013323246980', {8349: self.unit_boot_a(), 8888: other},
                                 '--rootfs', rootfs, '--wpa-supplicant', mine, '--work', work)
        cmd = built[0]
        used = cmd[cmd.index('--wpa-supplicant') + 1]
        self.assertEqual(used, os.path.abspath(mine))
        with open(used, 'rb') as f:
            self.assertEqual(f.read(), b'MY-OWN-WPA')

    def test_missing_wpa_supplicant_stops_before_touching_the_unit(self):
        code, out = self.run_installer('stock', '--wpa-supplicant', os.path.join(self.d, 'missing-wpa'))
        self.assertEqual(code, 1, out)
        self.assertIn('--wpa-supplicant', out)
        self.assertIn('Nothing was written', out)
        self.assertNotIn('firebreak: ', out)
        self.assertFalse(os.path.exists(os.path.join(self.d, 'backups')), out)

    def test_rescue_only_leaves_builders_default_wpa_supplicant(self):
        work = os.path.join(self.d, 'work')
        other = ic.fit_image(fit(b'other build' * 30))
        built = self.main_rooted('NS6575/8349', '0013323246980', {8349: self.unit_boot_a(), 8888: other},
                                 '--rescue-only', '--work', work)
        self.assertNotIn('--wpa-supplicant', built[0])

        mine = os.path.join(self.d, 'my-wpa')
        with open(mine, 'wb') as f:
            f.write(b'MY-OWN-WPA')
        built = self.main_rooted('NS6575/8349', '0013323246980', {8349: self.unit_boot_a(), 8888: other},
                                 '--rescue-only', '--wpa-supplicant', mine, '--work', work)
        cmd = built[0]
        self.assertEqual(cmd[cmd.index('--wpa-supplicant') + 1], os.path.abspath(mine))

    def test_cheesecake_slot_b_build_takes_wpa_supplicant_from_rootfs(self):
        saved = {k: ic.__dict__[k] for k in ('BOARD',) + tuple(ic.CHEESECAKE)}
        self.addCleanup(ic.__dict__.update, saved)
        # main_rooted's own cleanup puts back the environment as it found it, with this in it.
        self.addCleanup(os.environ.pop, 'TECHO5_SIM_PRODUCT', None)
        rootfs = os.path.join(self.d, 'rootfs.tar.gz')
        make_rootfs(rootfs, [('sbin/wpa_supplicant', b'ALPINE'), ('./sbin/wpa_supplicant', b'CLOCK-WPA')])
        work = os.path.join(self.d, 'work')
        other = ic.fit_image(fit(b'other build' * 30))
        fits = {8349: self.unit_boot_a(), 8888: other}
        table = {k: v[:3] + (hashlib.sha256(fits[k]).hexdigest(),) for k, v in ic.CHEESECAKE['FIRE_OS_BUILDS'].items()}
        with mock.patch.dict(os.environ, {'TECHO5_SIM_PRODUCT': 'cheesecake'}), \
                mock.patch.dict(ic.CHEESECAKE, {'FIRE_OS_BUILDS': table}):
            built = self.main_rooted('NS6575/8349', '0013323246980', fits,
                                     '--rootfs', rootfs, '--hwfixup-args', 'nodes=/soc/i2c@10019100/lp5036@31',
                                     '--work', work)
        cmd = built[0]
        self.assertEqual(cmd[cmd.index('--board') + 1], 'cheesecake')
        used = cmd[cmd.index('--wpa-supplicant') + 1]
        with open(used, 'rb') as f:
            self.assertEqual(f.read(), b'CLOCK-WPA')

    def test_rooted_8888_unit_goes_past_the_gate(self):
        # Its build passes; the made-up unit's tee1 is not 8349's (as an 8888 unit's is), so that stops it.
        code, out = self.run_installer('rooted', build='NS65751/8888')
        self.assertEqual(code, 1, out)
        self.assertNotIn('newer than', out)
        self.assertIn('says Fire OS 6575.1 (NS65751/8888) but its protected volumes are not 8349', out)
        self.assertNotIn('ONE-WAY', out)

    def test_twrp_unreadable_system_a_stops(self):
        code, out = self.twrp(None)
        self.assertEqual(code, 1, out)
        self.assertIn('cannot be read', out)
        self.assertIn('take a newer TEE back', out)
        self.assertFalse(os.path.exists(os.path.join(self.d, 'backups')), out)

    def test_rooted_unit_without_8349_volumes_is_refused(self):
        # The made-up unit's tee1 is not 8349's, whatever its props say.
        code, out = self.run_installer('rooted')
        self.assertEqual(code, 1, out)
        self.assertIn("protected volumes are not 8349", out)
        self.assertFalse(os.path.exists(os.path.join(self.d, 'backups')), out)

    def test_explicit_bundle_from_before_keyless_adb_is_refused_up_front(self):
        self.bundle(adb=None)
        code, out = self.run_installer('stock', '--bundle', os.path.join(self.d, 'unit', 'bundle'))
        self.assertEqual(code, 1, out)
        self.assertIn('Rebuild the bundle with cannoli-os-builder (no --adb-key', out)
        self.assertNotIn('firebreak: ', out)  # said before firebreak is ever started

    def test_gift_on_a_stock_unit_with_no_saved_network(self):
        # A factory-reset unit: stock Fire OS in setup mode, no network saved, nothing named.
        code, out = self.run_installer('stock', '--for-someone-else', name=None)
        self.assertEqual(code, 0, out)
        self.assertIn('firebreak unlock --device cannoli', out)
        self.assertNotIn('--wifi', out)

    def test_gift_cannot_be_combined_with_name_wifi_or_key(self):
        for extra in (['--name', 'Kitchen'], ['--wifi', 'Net'], ['--wifi-passphrase-file', 'p.txt'],
                      ['--key-file', 'k.key'], ['--ssh-key', 'k.pub']):
            code, out = self.run_installer('stock', '--for-someone-else', *extra, name=None)
            self.assertEqual(code, 1, (extra, out))
            self.assertIn('--for-someone-else', out, extra)
            self.assertIn(extra[0], out, extra)

    def test_a_missing_ssh_key_file_is_said_plainly(self):
        code, out = self.run_installer('stock', '--ssh-key', '/no/such/key.pub')
        self.assertEqual(code, 1, out)
        self.assertIn('nothing at /no/such/key.pub', out)
        self.assertNotIn('Traceback', out)

    def test_unauthorized_stock_unit_goes_to_the_unlock(self):
        # A factory-reset unit: stock adb is secure and nothing can accept this computer's key.
        for state in ('unauthorized', 'offline'):
            code, out = self.run_installer(state)
            self.assertEqual(code, 0, (state, out))
            self.assertIn('adb lists it as %s' % state, out)
            self.assertIn('cannot be read over adb', out)
            self.assertRegex(out, r'firebreak: ANDROID_SERIAL=' + SERIAL + r' uv run --project \S+ firebreak unlock --device cannoli\b')
            self.assertNotIn('adb does not see', out)
            self.assertIn('Nothing was written', out)

    def test_unauthorized_dry_run_says_the_8349_question_and_asks_nothing(self):
        for state in ('unauthorized', 'offline'):
            code, out = self.run_installer(state)
            self.assertEqual(code, 0, (state, out))
            self.assertIn("puts Fire OS NS6575/8349 in slot A whatever the unit runs", out)
            self.assertIn('would be taken back to 8349', out)
            self.assertIn(ic.FIREBREAK_8888_GUIDE, out)
            self.assertIn('a run asks for 8349 to be typed here (or --accept-8349)', out)
            self.assertFalse(os.path.exists(os.path.join(self.d, 'backups')), out)

    def test_unauthorized_with_nobody_at_the_terminal_stops_before_firebreak(self):
        # No --dry-run, no --accept-8349, TECHO5_NO_PROMPT: firebreak never starts.
        env = dict(self.env, TECHO5_SIM_STATE='unauthorized')
        r = subprocess.run([sys.executable, os.path.join(HERE, 'install-cannoli.py'), '--adb', SIM, '--serial', SERIAL,
                            '--unit', os.path.join(self.d, 'unit'), '--inputs', self.inputs, '--firebreak', self.d,
                            '--name', 'Test'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
        out = r.stdout.decode('utf-8', 'replace')
        self.assertEqual(r.returncode, 1, out)
        self.assertIn('Nobody is at the terminal to accept that', out)
        self.assertIn('--accept-8349', out)
        self.assertIn('firebreak was not run', out)
        self.assertNotIn('firebreak: ', out)
        self.assertNotIn('unlock with firebreak', out)
        self.assertFalse(os.path.exists(os.path.join(self.d, 'backups')), out)

    def main_locked(self, *extra, tty=False, answer=None):
        """main() in this process on an unauthorized unit, run for real (no --dry-run); firebreak's unlock
        stands in by recording and raising, so nothing past it runs."""
        self.sim_env()
        os.environ['TECHO5_SIM_STATE'] = 'unauthorized'
        ran = self.ran = []

        class Ran(Exception):
            pass

        def run_firebreak(a, args, dry_run, **kw):
            ran.append(args)
            raise Ran()

        def ask(prompt=''):
            if isinstance(answer, BaseException):
                raise answer
            return answer
        argv = ['install-cannoli.py', '--adb', SIM, '--serial', SERIAL, '--unit', os.path.join(self.d, 'unit'),
                '--inputs', self.inputs, '--firebreak', self.d, '--name', 'Test',
                '--backups', os.path.join(self.d, 'backups')] + list(extra)
        with mock.patch.object(ic, 'run_firebreak', run_firebreak), \
                mock.patch.object(ic, 'interactive', lambda: tty), \
                mock.patch('builtins.input', ask), \
                mock.patch.object(sys, 'argv', argv):
            try:
                ic.main()
            except Ran:
                pass
        return ran

    def hwfixup_args(self, dry_run=False):
        return SimpleNamespace(hwfixup=None, no_hwfixup=False, hwfixup_args='', dry_run=dry_run, unit=os.path.join(self.d, 'unit'))

    def test_hwfixup_is_found_in_build_then_the_unit_folder(self):
        repo = os.path.join(self.d, 'repo')
        self.assertEqual(ic.find_hwfixup(self.hwfixup_args(), repo), self.hwfixup)
        built = os.path.join(repo, 'build', 'cannoli-hwfixup', 'cannoli_hwfixup.ko')
        os.makedirs(os.path.dirname(built))
        open(built, 'wb').close()
        self.assertEqual(ic.find_hwfixup(self.hwfixup_args(), repo), built)

    def rootfs(self, module, name='rootfs.tar.gz'):
        path = os.path.join(self.d, name)
        make_rootfs(path, [('sbin/wpa_supplicant', b'WPA')] + ([('./' + ic.ROOTFS_HWFIXUP, module)] if module is not None else []))
        return path

    def fits(self):
        return {8349: self.unit_boot_a(), 8888: ic.fit_image(fit(b'other build' * 30))}

    def used(self, *extra, **kw):
        cmd = self.main_rooted('NS6575/8349', '0013323246980', self.fits(), *extra, **kw)[0]
        return cmd[cmd.index('--hwfixup') + 1]

    def test_the_release_module_is_the_default(self):
        # The root filesystem's, over a build of the owner's; and with nothing built at all.
        module = make_ko() + b'release'
        rootfs = self.rootfs(module)
        for _ in range(2):
            path = self.used('--rootfs', rootfs, '--accept-bl2', dry_run=False)
            self.assertEqual(path, os.path.join(self.d, 'backups', SERIAL, 'builds', 'cannoli_hwfixup.from-rootfs.ko'))
            with open(path, 'rb') as f:
                self.assertEqual(f.read(), module)
            if os.path.exists(self.hwfixup):
                os.remove(self.hwfixup)

    def test_the_flags_win_over_the_release_module(self):
        rootfs = self.rootfs(make_ko())
        mine = os.path.join(self.d, 'mine.ko')
        with open(mine, 'wb') as f:
            f.write(make_ko() + b'mine')
        self.assertEqual(self.used('--rootfs', rootfs, '--hwfixup', mine), mine)
        self.assertTrue(self.used('--rootfs', rootfs, '--no-hwfixup').endswith('no-hwfixup.ko'))

    def test_a_release_without_the_module_leaves_a_build_of_the_owners(self):
        self.assertEqual(self.used('--rootfs', self.rootfs(None)), self.hwfixup)

    def test_an_8888_unit_takes_the_same_module(self):
        with open(os.path.join(self.m0, 'u_7.bin'), 'wb') as f:
            f.write(make_fit(make_kernel(release='-ab0013759592448')) + b'\xff' * 5000)
        for m in ic.MODULES:
            with open(os.path.join(self.m0, 'modules', m + '.ko'), 'wb') as f:
                f.write(stock_ko(8888, m))
        fits = {8888: self.unit_boot_a(), 8349: ic.fit_image(fit(b'other build' * 30))}
        cmd = self.main_rooted('NS65751/8888', '0013759592580', fits, '--rootfs', self.rootfs(make_ko()))[0]
        self.assertTrue(cmd[cmd.index('--hwfixup') + 1].endswith('from-rootfs.ko'))

    def test_a_module_that_does_not_fit_stops_before_slot_b(self):
        good = make_ko()
        for bad, text in ((make_ko(crcs=dict(CRCS, module_layout=1)), 'module_layout'),
                          (make_ko(vermagic='5.4.86-ab0013323246848 SMP mod_unload ARMv7 '), 'is built for kernel'),
                          (good[:len(good) // 2], 'cut short'), (b'<html>', 'not a kernel module'), (b'', 'not a kernel module')):
            mine = os.path.join(self.d, 'mine.ko')
            with open(mine, 'wb') as f:
                f.write(bad)
            for extra in (['--rootfs', self.rootfs(bad, 'bad.tar.gz')], ['--rootfs', self.rootfs(good), '--hwfixup', mine]):
                for dry in (True, False):
                    with self.assertRaises(techo5lib.Fail) as e:
                        self.main_rooted('NS6575/8349', '0013323246980', self.fits(), *extra, dry_run=dry)
                    for part in (text, "does not fit this Dot's kernel", 'Slot B was not written'):
                        self.assertIn(part, str(e.exception))
                    self.assertEqual(self.built, [])

    def test_a_cut_root_filesystem_stops_before_touching_the_unit(self):
        path = self.rootfs(os.urandom(200000))
        with open(path, 'r+b') as f:
            f.truncate(os.path.getsize(path) // 2)
        with self.assertRaises(techo5lib.Fail) as e:
            self.main_rooted('NS6575/8349', '0013323246980', self.fits(), '--rootfs', path)
        self.assertIn('not a readable tarball', str(e.exception))
        self.assertFalse(os.path.exists(os.path.join(self.d, 'backups')))

    def test_rescue_only_does_not_need_the_root_filesystem(self):
        self.assertEqual(self.used('--rescue-only', '--rootfs', self.rootfs(make_ko())), self.hwfixup)

    def test_without_hwfixup_it_is_said_up_front(self):
        os.remove(self.hwfixup)
        for dry, then in ((False, 'This run stops once the backup is taken'), (True, 'This dry run goes on without it')):
            with mock.patch('sys.stdout', io.StringIO()) as out:
                self.assertIsNone(ic.find_hwfixup(self.hwfixup_args(dry_run=dry), os.path.join(self.d, 'repo')))
            for text in ('no cannoli_hwfixup.ko', 'no speaker, microphones, wake word or LED ring', 'techo5-cannoli-rootfs-<version>.tar.gz',
                         'tools/linux/build-cannoli-hwfixup.sh', '--hwfixup <file>', then):
                self.assertIn(text, out.getvalue())

    def test_a_real_run_without_hwfixup_stops_after_the_backup_before_slot_b(self):
        # #132: a slot B built without the module boots with no sound card and no ring, and the image builder
        # only notes it. A real run stops once the backup the module is built from is taken.
        os.remove(self.hwfixup)
        fits = {8349: self.unit_boot_a(), 8888: ic.fit_image(fit(b'other build' * 30))}
        with mock.patch.object(ic, 'repo_root', lambda: os.path.join(self.d, 'repo')), \
                mock.patch('sys.stdout', io.StringIO()):
            with self.assertRaises(techo5lib.Fail) as e:
                self.main_rooted('NS6575/8349', '0013323246980', fits, dry_run=False)
        for text in ('no cannoli_hwfixup.ko', 'tools/linux/build-cannoli-hwfixup.sh', '--no-hwfixup',
                     os.path.join(self.d, 'backups', SERIAL, 'm0'), 'Slot B was not written'):
            self.assertIn(text, str(e.exception))
        self.assertEqual(self.built, [])
        self.assertTrue(os.path.exists(os.path.join(self.d, 'backups', SERIAL, 'm0', 'ubi-sha256.txt')))
        # A dry run goes on to the build.
        built = self.main_rooted('NS6575/8349', '0013323246980', fits)
        self.assertEqual(len(built), 1)

    def test_no_hwfixup_is_the_explicit_way_without_it(self):
        os.remove(self.hwfixup)
        a = self.hwfixup_args()
        a.no_hwfixup = True
        with mock.patch('sys.stdout', io.StringIO()) as out:
            self.assertIsNone(ic.find_hwfixup(a, os.path.join(self.d, 'repo')))
        self.assertIn('no speaker, microphones, wake word or LED ring', out.getvalue())
        a.hwfixup = os.path.join(self.d, 'h.ko')
        with self.assertRaises(techo5lib.Fail) as e:
            ic.find_hwfixup(a, os.path.join(self.d, 'repo'))
        self.assertIn('cannot go together', str(e.exception))

    def test_no_hwfixup_with_hwfixup_args_is_refused(self):
        os.remove(self.hwfixup)
        a = self.hwfixup_args()
        a.no_hwfixup = True
        a.hwfixup_args = 'ring=none'
        with self.assertRaises(techo5lib.Fail) as e:
            ic.find_hwfixup(a, os.path.join(self.d, 'repo'))
        self.assertIn('give one or the other', str(e.exception))

    def test_a_missing_hwfixup_file_is_refused(self):
        a = self.hwfixup_args()
        a.hwfixup = os.path.join(self.d, 'nothing.ko')
        with self.assertRaises(techo5lib.Fail) as e:
            ic.find_hwfixup(a, os.path.join(self.d, 'repo'))
        self.assertIn('nothing.ko (--hwfixup)', str(e.exception))

    def test_the_slot_b_build_gets_the_module_or_is_pointed_at_nothing(self):
        fits = {8349: self.unit_boot_a(), 8888: ic.fit_image(fit(b'other build' * 30))}
        built = self.main_rooted('NS6575/8349', '0013323246980', fits)
        cmd = built[0]
        self.assertEqual(cmd[cmd.index('--hwfixup') + 1], self.hwfixup)
        os.remove(self.hwfixup)
        built = self.main_rooted('NS6575/8349', '0013323246980', fits, '--no-hwfixup')
        cmd = built[0]
        # build-cannoli-image.py would take build/cannoli-hwfixup/ by itself: --no-hwfixup must reach it.
        self.assertTrue(cmd[cmd.index('--hwfixup') + 1].endswith('no-hwfixup.ko'), cmd)
        self.assertNotIn('--hwfixup-args', cmd)

    def test_unauthorized_typed_8349_goes_to_firebreak(self):
        self.assertEqual(self.main_locked(tty=True, answer=' 8349 '), [['unlock', '--device', 'cannoli']])

    def test_unauthorized_flag_goes_to_firebreak(self):
        self.assertEqual(self.main_locked('--accept-8349'), [['unlock', '--device', 'cannoli']])

    def test_a_cut_short_accept_flag_is_not_consent(self):
        # argparse would take a unique prefix of --accept-8349; the parser turns that off.
        for flag in ('--accept-8', '--accept'):
            with self.assertRaises(SystemExit):
                with mock.patch('sys.stderr', io.StringIO()):
                    self.main_locked(flag)
            self.assertEqual(self.ran, [], flag)

    def test_unauthorized_generic_yes_or_anything_else_stops(self):
        for answer in ('yes', 'y', '', '8888', 'UPGRADE'):
            with self.assertRaises(techo5lib.Fail) as e:
                self.main_locked(tty=True, answer=answer)
            self.assertIn('firebreak was not run', str(e.exception), answer)
            self.assertEqual(self.ran, [], answer)

    def test_unauthorized_end_of_input_stops(self):
        with self.assertRaises(techo5lib.Fail) as e:
            self.main_locked(tty=True, answer=EOFError())
        self.assertIn('Fire OS 8349 was not accepted', str(e.exception))
        self.assertEqual(self.ran, [])

    def test_unauthorized_no_terminal_stops(self):
        with self.assertRaises(techo5lib.Fail) as e:
            self.main_locked(tty=False)
        self.assertIn('--accept-8349', str(e.exception))
        self.assertEqual(self.ran, [])

    def test_readable_units_are_not_asked_about_8349(self):
        code, out = self.run_installer('stock')
        self.assertEqual(code, 0, out)
        self.assertNotIn('8349 to be typed', out)
        code, out = self.run_installer('stock', build='NS6575/8344')
        self.assertEqual(code, 0, out)
        self.assertNotIn('8349 to be typed', out)

    def test_unit_not_on_adb_gets_the_unlock_to_run_by_hand(self):
        # D#610: a factory unit on the launch firmware need not show on adb at all.
        code, out = self.run_installer('none')
        self.assertEqual(code, 1, out)
        self.assertIn('adb does not see', out)
        self.assertRegex(out, r'ANDROID_SERIAL=' + SERIAL + r' uv run --project \S+ firebreak unlock --device cannoli\b')
        self.assertIn('That unlock puts Fire OS 8349 in slot A whatever the unit runs', out)
        self.assertIn(ic.FIREBREAK_8888_GUIDE, out)
        self.assertIn('Nothing was written', out)
        self.assertFalse(os.path.exists(os.path.join(self.d, 'backups')), out)

    def test_no_serial_and_nothing_on_adb_names_the_factory_unit(self):
        env = dict(self.env, TECHO5_SIM_STATE='none')
        r = subprocess.run([sys.executable, os.path.join(HERE, 'install-cannoli.py'), '--adb', SIM,
                            '--unit', os.path.join(self.d, 'unit'), '--inputs', self.inputs, '--dry-run'],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
        out = r.stdout.decode('utf-8', 'replace')
        self.assertEqual(r.returncode, 1, out)
        self.assertIn('no unit is on adb', out)
        self.assertIn('firebreak unlock --device cannoli', out)

    def test_gift_needs_the_root_filesystem(self):
        code, out = self.run_installer('stock', '--for-someone-else', '--rescue-only', name=None)
        self.assertEqual(code, 1, out)
        self.assertIn('needs the root filesystem', out)


class Rootfs(unittest.TestCase):
    """The root filesystem onto the unit, in parts that fit, each checked: a copy cut short over USB, a
    tar that stops early and a slot without its symlinks are each caught (the first unit's exec-in stream
    lost its tail, and busybox's tar, which makes symlinks last, left 334 of 455 out)."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.env = dict(TECHO5_SIM_SERIAL=SERIAL, TECHO5_SIM_DIR=os.path.join(self.d, 'sim'), TECHO5_SIM_M0=self.d)
        old = dict(os.environ)
        os.environ.update(self.env)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        self.work = os.path.join(self.d, 'work')
        os.makedirs(self.work)
        self.unit = ic.Unit(techo5lib.Adb(SERIAL, SIM), '/data/local/tmp/techo5')

    def tarball(self, links=True, blobs=3):
        import io
        import tarfile
        path = os.path.join(self.d, 'rootfs.tar.gz')
        with tarfile.open(path, 'w:gz') as t:
            def add(name, data=b'', kind=None, target=''):
                m = tarfile.TarInfo(name)
                if kind:
                    m.type, m.linkname = kind, target
                    t.addfile(m)
                else:
                    m.size = len(data)
                    t.addfile(m, io.BytesIO(data))
            for d in ('bin', 'sbin', 'etc', 'etc/techo5', 'usr', 'usr/local', 'usr/local/bin', 'big'):
                add(d, kind=tarfile.DIRTYPE)
            add('bin/busybox.static', b'bb')
            add('etc/techo5/boot.sh', b'#!/bin/sh\n')
            add('usr/local/bin/echod', b'echod')
            add('etc/techo5-release', b'techo5-cannoli test\n')
            for i in range(blobs):
                add('big/blob%d' % i, os.urandom(1 << 20))  # incompressible, so the parts are real
            if links:
                add('bin/sh', kind=tarfile.SYMTYPE, target='/bin/busybox')
                add('sbin/init', kind=tarfile.SYMTYPE, target='/bin/busybox')
            else:
                add('sbin/init', b'init')
        return path

    def free_kb(self, rootfs, extra):
        names, size = ic.rootfs_names(rootfs)
        return str((size + 4096 * len(names) + ic.SPARE + extra) // 1024)

    def test_whole_tarball_when_it_fits(self):
        rootfs = self.tarball()
        ic.unpack_rootfs(self.unit, rootfs, self.work, '/data/local/tmp/techo5')

    def test_parts_when_room_is_short(self):
        rootfs = self.tarball()
        os.environ['TECHO5_SIM_FREE_KB'] = self.free_kb(rootfs, ic.MIN_PART + (512 << 10))
        ic.unpack_rootfs(self.unit, rootfs, self.work, '/data/local/tmp/techo5')

    def test_slot_b_goes_when_it_leaves_no_room(self):
        # A reinstall over TECHO5 on the Dot 5 whose slot b leaves too little room for slot a beside it.
        rootfs = self.tarball()
        os.environ.update(TECHO5_SIM_SLOT_B='1', TECHO5_SIM_FREE_KB=self.free_kb(rootfs, 0),
                          TECHO5_SIM_FREE_KB_WITHOUT_B=self.free_kb(rootfs, 8 << 20))
        ic.unpack_rootfs(self.unit, rootfs, self.work, '/data/local/tmp/techo5', drop_b=True)
        self.assertTrue(os.path.exists(os.path.join(self.env['TECHO5_SIM_DIR'], 'slot-b.removed')))

    def test_slot_b_is_kept_without_an_answer(self):
        rootfs = self.tarball()
        os.environ.update(TECHO5_SIM_SLOT_B='1', TECHO5_SIM_FREE_KB=self.free_kb(rootfs, 0), TECHO5_NO_PROMPT='1')
        with self.assertRaises(techo5lib.Fail) as e:
            ic.unpack_rootfs(self.unit, rootfs, self.work, '/data/local/tmp/techo5')
        self.assertIn('--force', str(e.exception))
        self.assertFalse(os.path.exists(os.path.join(self.env['TECHO5_SIM_DIR'], 'slot-b.removed')))

    def test_slot_b_stays_when_there_is_room(self):
        os.environ['TECHO5_SIM_SLOT_B'] = '1'
        ic.unpack_rootfs(self.unit, self.tarball(), self.work, '/data/local/tmp/techo5')
        self.assertFalse(os.path.exists(os.path.join(self.env['TECHO5_SIM_DIR'], 'slot-b.removed')))

    def test_split_keeps_every_path_in_order(self):
        import tarfile
        rootfs = self.tarball()
        parts = ic.split_rootfs(rootfs, os.path.join(self.d, 'parts'), 1 << 20)
        self.assertGreater(len(parts), 2)
        got = []
        for p in parts:
            with tarfile.open(p, 'r:gz') as t:
                got += [m.name for m in t]
        with tarfile.open(rootfs, 'r:gz') as t:
            self.assertEqual(got, [m.name for m in t])

    def test_a_copy_cut_short_is_caught_before_tar(self):
        os.environ['TECHO5_SIM_TRUNCATE'] = '1'
        with self.assertRaises(techo5lib.Fail) as e:
            ic.unpack_rootfs(self.unit, self.tarball(), self.work, '/data/local/tmp/techo5')
        self.assertIn('cut short', str(e.exception))

    def test_tar_failing_is_said_with_its_errors(self):
        os.environ['TECHO5_SIM_TAR_FAIL'] = '1'
        with self.assertRaises(techo5lib.Fail) as e:
            ic.unpack_rootfs(self.unit, self.tarball(), self.work, '/data/local/tmp/techo5')
        self.assertIn('rc=1', str(e.exception))
        self.assertIn('tar: short read', str(e.exception))

    def slot_state(self):
        p = os.path.join(self.env['TECHO5_SIM_DIR'], 'slot-a.state')
        return open(p).read() if os.path.exists(p) else None

    def test_an_unpack_cut_short_leaves_slot_a_bad(self):
        os.environ['TECHO5_SIM_TAR_FAIL'] = '1'
        with self.assertRaises(techo5lib.Fail):
            ic.unpack_rootfs(self.unit, self.tarball(), self.work, '/data/local/tmp/techo5')
        self.assertEqual(self.slot_state(), 'bad')
        del os.environ['TECHO5_SIM_TAR_FAIL']
        ic.unpack_rootfs(self.unit, self.tarball(), self.work, '/data/local/tmp/techo5')
        self.assertEqual(self.slot_state(), 'good')

    def test_a_slot_without_its_symlinks_is_not_made_active(self):
        with self.assertRaises(techo5lib.Fail) as e:
            ic.unpack_rootfs(self.unit, self.tarball(links=False), self.work, '/data/local/tmp/techo5')
        self.assertIn('/bin/sh link', str(e.exception))

    def test_too_little_room_writes_nothing(self):
        rootfs = self.tarball()
        os.environ['TECHO5_SIM_FREE_KB'] = self.free_kb(rootfs, 0)
        with self.assertRaises(techo5lib.Fail) as e:
            ic.unpack_rootfs(self.unit, rootfs, self.work, '/data/local/tmp/techo5')
        self.assertIn('Nothing of the root filesystem was written', str(e.exception))

    def test_another_boards_rootfs_is_refused(self):
        import io
        import tarfile
        self.assertIsNone(ic.push.board_error(self.tarball(blobs=0)))
        path = os.path.join(self.d, 'donut.tar.gz')
        with tarfile.open(path, 'w:gz') as t:
            m = tarfile.TarInfo('./etc/techo5-release')
            data = b'techo5-donut v0.1.0 (abc)'
            m.size = len(data)
            t.addfile(m, io.BytesIO(data))
        self.assertIn("'techo5-donut v0.1.0 (abc)'", ic.push.board_error(path))
        with tarfile.open(path, 'w:gz') as t:
            t.addfile(tarfile.TarInfo('./etc'))
        self.assertIn('no etc/techo5-release', ic.push.board_error(path))

    def test_slot_done_checks_count_and_links(self):
        self.assertIn('[ -L $S/slots/a/bin/sh ]', ic.SLOT_DONE)
        self.assertIn('"$HAVE" -ge "$WANT"', ic.SLOT_DONE)


class FakeAdb:
    """What identity() asks the unit: here, a factory-reset one with no network saved and no name."""

    def __init__(self):
        self.asked = []

    def sh(self, command):
        self.asked.append(command)
        return ''


class FakeBL2Unit:
    """A unit in TWRP whose four brhgptlk copies are not 8349's yet: flash_image makes each one so."""

    def __init__(self, on_flash):
        self.adb = techo5lib.Adb(SERIAL, 'adb')
        self.adb.push = lambda local, remote: None
        self.stage, self.bb, self.written, self.on_flash = '/tmp/stage', '/tmp/stage/busybox', set(), on_flash

    def sha256(self, path, length=None):
        return ic.BRHGPTLK_SHA256

    def sh(self, command):
        name = command.split()[1]
        self.on_flash(name)
        self.written.add(name)
        return ''

    def checked(self, command, what):
        return (ic.BRHGPTLK_SHA256 if what in self.written else '0' * 64) + '  -'


class Uninterrupted(unittest.TestCase):
    @unittest.skipUnless(os.name == 'posix', 'SIGINT to oneself is POSIX')
    def test_ctrl_c_does_not_cut_the_bl2_writes(self):
        # Release review: a Ctrl-C between or during the flash_image writes stopped the installer, a copy
        # half written or the rest not; now it waits, and adb reads no terminal meanwhile.
        import signal
        before = signal.getsignal(signal.SIGINT)
        seen = []

        def on_flash(name):
            seen.append((name, signal.getsignal(signal.SIGINT), unit.adb.stdin))
            os.kill(os.getpid(), signal.SIGINT)
        unit = FakeBL2Unit(on_flash)
        image = os.path.join(tempfile.mkdtemp(), 'brhgptlk_0.img')
        self.addCleanup(shutil.rmtree, os.path.dirname(image))
        ic.flash_brhgptlk(unit, image, False)
        self.assertEqual([n for n, _, _ in seen], list(ic.BRHGPTLK))
        self.assertTrue(all(h == signal.SIG_IGN and i == subprocess.DEVNULL for _, h, i in seen), seen)
        self.assertIs(signal.getsignal(signal.SIGINT), before)
        self.assertIsNone(unit.adb.stdin)

    def test_the_handler_is_put_back_when_a_write_fails(self):
        import signal
        before = signal.getsignal(signal.SIGINT)
        adb = techo5lib.Adb(SERIAL, 'adb')
        with self.assertRaises(techo5lib.Fail):
            with ic.uninterrupted(adb):
                ic.fail('read back wrong')
        self.assertIs(signal.getsignal(signal.SIGINT), before)
        self.assertEqual((adb.stdin, adb.spawn), (None, {}))


class PushText(unittest.TestCase):
    """What goes onto the unit as text (a Wi-Fi passphrase, the Home Assistant key) passes through a file
    only this user can read, gone after the push, whether it worked or not."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_the_file_is_private_and_removed(self):
        modes, asked = [], []

        class A:
            def push(self, local, remote):
                modes.append(os.stat(local).st_mode & 0o777)
                with open(local, encoding='utf-8') as f:
                    asked.append(f.read())

            def sh(self, command):
                asked.append(command)
        ic.push_text_file(A(), self.tmp, 'secret', '/data/misc/echolocal/psk')
        if os.name == 'posix':
            self.assertEqual(modes, [0o600])
        self.assertEqual(asked, ['secret', 'chmod 600 /data/misc/echolocal/psk'])
        self.assertEqual(os.listdir(self.tmp), [])

    def test_a_failed_push_leaves_nothing(self):
        class A:
            def push(self, local, remote):
                ic.fail('adb push failed')

            def sh(self, command):
                raise AssertionError('chmod after a failed push')
        with open(os.path.join(self.tmp, 'wifi.conf'), 'w') as f:
            f.write('left from before')
        with self.assertRaises(techo5lib.Fail):
            ic.push_text_file(A(), self.tmp, 'network={psk="x"}', '/data/linux/wifi.conf')
        self.assertEqual(os.listdir(self.tmp), [])


class Gift(unittest.TestCase):
    def args(self, **kw):
        import argparse
        d = dict(for_someone_else=False, wifi_ssid=None, wifi_copied=None, wifi_passphrase_file=None, key_file=None, name=None,
                 serial=SERIAL)
        d.update(kw)
        return argparse.Namespace(**d)

    def test_gift_asks_and_writes_nothing(self):
        adb = FakeAdb()
        self.assertEqual(ic.identity(self.args(for_someone_else=True), adb, tempfile.gettempdir()),
                         (None, None, None, None, None))
        self.assertEqual(adb.asked, [])

    def test_no_saved_network_without_a_person_names_the_ways_out(self):
        os.environ['TECHO5_NO_PROMPT'] = '1'
        self.addCleanup(os.environ.pop, 'TECHO5_NO_PROMPT')
        with self.assertRaises(techo5lib.Fail) as e:
            ic.identity(self.args(), FakeAdb(), tempfile.gettempdir())
        self.assertIn('--wifi', str(e.exception))
        self.assertIn('--for-someone-else', str(e.exception))

    def test_marker_and_clearing(self):
        self.assertEqual(ic.FIRSTRUN_MARKER, '/data/misc/echolocal/firstrun')
        self.assertNotIn('network', ic.EMPTY_WIFI_CONF)
        with open(os.path.join(HERE, 'install-cannoli.py'), encoding='utf-8') as f:
            src = f.read()
        self.assertIn("push_text('', FIRSTRUN_MARKER)", src)
        self.assertIn("push_text(EMPTY_WIFI_CONF, LINUX_DIR + '/wpa_supplicant.conf')", src)
        self.assertIn("rm -f %s/name %s/psk %s/wifi.conf", src)


class RingId(unittest.TestCase):
    """cannoli_hwfixup's ring check (#780), built on the host: an LP5036 by its registers, from reads alone."""

    def test_the_lp5036_and_the_is31fl3246_apart(self):
        cc = shutil.which('cc') or shutil.which('gcc')
        if not cc:
            self.skipTest('no C compiler')
        hdr = os.path.join(HERE, 'linux', 'cannoli-hwfixup', 'ring_id.h')
        cases = [
            ((0x00, 0x3c, 0x00), 1),    # an LP5036 from power-on
            ((0x40, 0x3f, 0x00), 1),    # one Fire OS's lp50xx drove (#780's unit)
            ((0x40, 0x3d, 0x0f), 1),
            ((0x00, 0x00, 0x00), 0),    # an IS31FL3246 from power-on: its PWM bytes are 0
            ((0x01, 0x3c, 0x00), 0),    # a reserved bit set is not an LP5036
            ((0x00, 0x7c, 0x00), 0),
            ((0x00, 0x3c, 0x10), 0),
            ((0x00, 0x38, 0x00), 0),
            ((-5, 0x3c, 0x00), 0),      # a read that failed
            ((0x00, -6, 0x00), 0),
        ]
        body = ''.join('printf("%%d\\n", ring_is_lp5036(%d, %d, %d));\n' % c for c, _ in cases)
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, 't.c')
            with open(src, 'w') as f:
                f.write('#include <stdio.h>\n#include "%s"\nint main(void) {\n%sreturn 0;\n}\n' % (hdr, body))
            exe = os.path.join(d, 't')
            subprocess.run([cc, '-Wall', '-Werror', '-o', exe, src], check=True)
            got = subprocess.run([exe], check=True, capture_output=True, text=True).stdout.split()
        self.assertEqual([int(g) for g in got], [w for _, w in cases])

    def test_nothing_is_written_to_the_ring_before_its_driver(self):
        with open(os.path.join(HERE, 'linux', 'cannoli-hwfixup', 'cannoli_hwfixup.c')) as f:
            src = f.read()
        self.assertNotIn('I2C_SMBUS_WRITE', src)
        self.assertNotIn('i2c_smbus_write', src)
        self.assertNotIn('i2c_transfer', src)

    def test_the_image_takes_only_the_modules_parameters(self):
        spec = importlib.util.spec_from_file_location('cannoli_image_t', os.path.join(HERE, 'linux', 'build-cannoli-image.py'))
        img = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(img)
        self.assertEqual(img.hwfixup_args(' ring=/soc/i2c@10019100/lp5036@31 '), 'ring=/soc/i2c@10019100/lp5036@31')
        self.assertEqual(img.hwfixup_args('ring=none nodes=/a@1,/b@2'), 'ring=none nodes=/a@1,/b@2')
        # The Echo Dot 5th gen with clock names alternatives with '|' and its display's three chips.
        clock = ic.cheesecake_hwfixup(i2c('lp5036@31', 'aw21036@34', 'aw21036@35', 'aw21036@37'))
        self.assertEqual(img.hwfixup_args(clock), clock)
        self.assertEqual(img.BOARDS['cheesecake'][1], 'cheesecake-pvt-recovery')
        self.assertEqual(img.BOARDS['cannoli'], (img.FIRE_OS_BUILDS, img.CONFIG))
        self.assertEqual(sorted(img.BOARDS['cheesecake'][0]), sorted(img.FIRE_OS_BUILDS))
        for bad in ('ring=x;reboot', 'ring=$(id)', 'foo=1', 'ring'):
            with self.assertRaises(Exception):
                img.hwfixup_args(bad)


class BootDefault(unittest.TestCase):
    """The installer says which button boots what from uboot_a's hash: firebreak's root-a boots Fire OS
    without a button, cannoli-boot-default.py's image boots TECHO5."""

    class FakeUnit:
        def __init__(self, h):
            self.h = h

        def volumes(self):
            return [(0, 'uboot_a', 1032192), (8, 'boot_b', 13676544)]

        def sha256(self, path, length=None):
            assert path == '/dev/ubi0_0' and length == 1032192, (path, length)
            return self.h

    def tearDown(self):
        ic.BOOT['default'] = 'fireos'

    def test_root_a_boots_fireos_without_a_button(self):
        tool = ic.boot_default_tool()
        self.assertEqual(ic.read_boot_default(self.FakeUnit(tool.ROOT_A_SHA256)), 'fireos')
        self.assertIn('hold Volume-Up', ic.slot_b_power_on())
        self.assertIn('without Volume-Up', ic.fireos_power_on())

    def test_the_turned_hook_boots_techo5_without_a_button(self):
        tool = ic.boot_default_tool()
        self.assertEqual(ic.read_boot_default(self.FakeUnit(tool.TECHO5_SHA256)), 'techo5')
        self.assertIn('no button', ic.slot_b_power_on())
        self.assertNotIn('Volume-Up', ic.slot_b_power_on())
        self.assertIn('with Volume-Up held', ic.fireos_power_on())
        self.assertEqual(ic.slot_b_button(), 'with no button')

    def test_the_one_with_a_clock_is_read_the_same(self):
        clock = ic.boot_default_tool().CHEESECAKE
        self.assertEqual(ic.read_boot_default(self.FakeUnit(clock.root_a)), 'fireos')
        self.assertEqual(ic.read_boot_default(self.FakeUnit(clock.pins['techo5'])), 'techo5')

    def test_an_unknown_uboot_a_is_taken_as_firebreaks(self):
        self.assertEqual(ic.read_boot_default(self.FakeUnit('0' * 64)), 'fireos')


class RescueWpaSupplicant(unittest.TestCase):
    """Taking /sbin/wpa_supplicant from the root filesystem for slot B's rescue."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.dest = os.path.join(self.d, 'wpa_supplicant')

    def test_last_entry_wins_and_is_executable(self):
        rootfs = os.path.join(self.d, 'rootfs.tar.gz')
        make_rootfs(rootfs, [('sbin/wpa_supplicant', b'ALPINE'), ('./sbin/wpa_supplicant', b'PATCHED')])
        out = techo5lib.rootfs_wpa_supplicant(rootfs, self.dest, 'Echo Dot 5th gen')
        self.assertEqual(out, self.dest)
        with open(out, 'rb') as f:
            self.assertEqual(f.read(), b'PATCHED')
        self.assertEqual(os.stat(out).st_mode & 0o777, 0o755)

    def test_missing_or_symlink_fails_with_board_name(self):
        missing = os.path.join(self.d, 'missing.tar.gz')
        make_rootfs(missing, [('sbin/init', b'init')])
        with self.assertRaises(techo5lib.Fail) as e:
            techo5lib.rootfs_wpa_supplicant(missing, self.dest, 'Echo Dot 5th gen')
        self.assertIn('Echo Dot 5th gen', str(e.exception))
        self.assertIn('sbin/wpa_supplicant', str(e.exception))

        link = os.path.join(self.d, 'link.tar.gz')
        make_rootfs(link, [('sbin/wpa_supplicant', 'symlink', '/bin/true')])
        with self.assertRaises(techo5lib.Fail) as e:
            techo5lib.rootfs_wpa_supplicant(link, self.dest, 'Echo Dot 5th gen with clock')
        self.assertIn('Echo Dot 5th gen with clock', str(e.exception))

    def test_precedence_and_cheesecake_board_label(self):
        rootfs = os.path.join(self.d, 'rootfs.tar.gz')
        make_rootfs(rootfs, [('sbin/wpa_supplicant', b'FROM-ROOTFS')])
        mine = os.path.join(self.d, 'mine')
        with open(mine, 'wb') as f:
            f.write(b'EXPLICIT')

        got = ic.rescue_wpa_supplicant(SimpleNamespace(wpa_supplicant=mine), rootfs, self.d)
        self.assertEqual(got, os.path.abspath(mine))

        with self.assertRaises(techo5lib.Fail):
            ic.rescue_wpa_supplicant(SimpleNamespace(wpa_supplicant=os.path.join(self.d, 'nope')), rootfs, self.d)

        got = ic.rescue_wpa_supplicant(SimpleNamespace(wpa_supplicant=None), rootfs, self.d)
        self.assertEqual(got, self.dest)
        with open(got, 'rb') as f:
            self.assertEqual(f.read(), b'FROM-ROOTFS')

        self.assertIsNone(ic.rescue_wpa_supplicant(SimpleNamespace(wpa_supplicant=None), None, self.d))

        old_board = ic.BOARD
        ic.BOARD = 'cheesecake'
        self.addCleanup(setattr, ic, 'BOARD', old_board)
        empty = os.path.join(self.d, 'empty.tar.gz')
        make_rootfs(empty, [('sbin/init', b'init')])
        with self.assertRaises(techo5lib.Fail) as e:
            ic.rescue_wpa_supplicant(SimpleNamespace(wpa_supplicant=None), empty, self.d)
        self.assertIn('Echo Dot 5th gen with clock', str(e.exception))


if __name__ == '__main__':
    unittest.main()
