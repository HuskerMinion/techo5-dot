"""Offline tests for install-churro.py's unit-state detection and its three paths (no Echo Pop attached).

Run: python3 -m unittest tools/test_install_churro_detect.py

Recorded and faked fastboot getvar answers and adb replies for each state: the path chosen, that a
locked unit (d) and a dry run write nothing, and that every path backs up and verifies before misc.
"""
import contextlib
import importlib.util
import io
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
_spec = importlib.util.spec_from_file_location('test_install_churro', os.path.join(HERE, 'test_install_churro.py'))
tc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tc)
ic = tc.ic
import techo5lib  # noqa: E402

SERIAL = tc.SERIAL
NI = "FAILED (remote: 'Variable not implemented')"

# What each state's fastboot answers, as `fastboot getvar <name>` prints it.
RECORDED = {
    # techo5-dot#141: an updated Pop after the USB upload, Amazon's own locked fastboot.
    'issue141-locked': {
        'product': 'product: churro\nFinished.',
        'version-bootloader': 'version-bootloader: U-Boot 2019.04-g0a0a16d\nFinished.',
        'secure': 'secure: yes\nFinished.',
        'unlock_status': 'getvar:unlock_status ' + NI,
        'unlocked': 'getvar:unlocked ' + NI,
        'fastboot_locked': 'getvar:fastboot_locked ' + NI,
        't5': 'getvar:t5 ' + NI,
        'bootimage_size': 'getvar:bootimage_size ' + NI,
    },
    'access-loader': {
        'product': 'product: churro\nFinished.',
        'version-bootloader': 'version-bootloader: U-Boot 2019.04-g566fab8\nFinished.',
        'secure': 'secure: yes\nFinished.',
        'unlock_status': 'unlock_status: true\nFinished.',
        'unlocked': 'getvar:unlocked ' + NI,
        'fastboot_locked': 'getvar:fastboot_locked ' + NI,
        't5': 'getvar:t5 ' + NI,
        'bootimage_size': 'bootimage_size: c1c000\nFinished.',
    },
    'unlocked-newer': {
        'product': 'product: churro\nFinished.',
        'version-bootloader': '(bootloader) version-bootloader: U-Boot 2019.04-g0a0a16d\nOKAY',
        'secure': 'secure: yes\nFinished.',
        'unlock_status': '(bootloader) unlock_status: true\nOKAY',
        'unlocked': 'getvar:unlocked ' + NI,
        'fastboot_locked': 'fastboot_locked: 0\nFinished.',
        't5': 'getvar:t5 ' + NI,
        'bootimage_size': 'getvar:bootimage_size ' + NI,
    },
    'locked-factory': {
        'product': 'product: churro\nFinished.',
        'version-bootloader': 'version-bootloader: U-Boot 2019.04-g566fab8\nFinished.',
        'secure': 'secure: yes\nFinished.',
        'unlock_status': 'unlock_status: false\nFinished.',
        'unlocked': 'getvar:unlocked ' + NI,
        'fastboot_locked': 'fastboot_locked: 1\nFinished.',
        't5': 'getvar:t5 ' + NI,
        'bootimage_size': 'getvar:bootimage_size ' + NI,
    },
    'techo5-uboot': {
        'product': 'product: churro\nFinished.',
        'version-bootloader': 'version-bootloader: U-Boot 2019.04-g566fab8\nFinished.',
        'secure': 'secure: yes\nFinished.',
        'unlock_status': 'unlock_status: true\nFinished.',
        'unlocked': 'getvar:unlocked ' + NI,
        'fastboot_locked': 'getvar:fastboot_locked ' + NI,
        't5': 't5: 2cnf\nFinished.',
        'bootimage_size': 'getvar:bootimage_size ' + NI,
    },
}


def facts_of(name, **over):
    answers = dict(RECORDED[name], **over)
    return ic.read_fastboot_facts(lambda var: (0, answers[var]))


class ClassifyFastboot(unittest.TestCase):
    def test_recorded_answers_choose_the_path(self):
        cases = {
            'issue141-locked': ('locked', 'd'),
            'access-loader': ('access-loader', 'c'),
            'unlocked-newer': ('unlocked', 'a'),
            'locked-factory': ('locked-factory', 'c'),
            'techo5-uboot': ('techo5-uboot', 'stop'),
        }
        for name, (state, path) in cases.items():
            got = ic.classify_fastboot(facts_of(name))
            self.assertEqual(got, state, name)
            self.assertEqual(ic.STATE_PATH[got], path, name)

    def test_contradictions_and_other_products_refuse(self):
        self.assertEqual(ic.classify_fastboot(facts_of('unlocked-newer', fastboot_locked='fastboot_locked: 1\n')),
                         'locked')
        self.assertEqual(ic.classify_fastboot(facts_of('unlocked-newer', unlock_status='unlock_status: false\n')),
                         'locked')
        self.assertEqual(ic.classify_fastboot(facts_of('unlocked-newer', product='product: cannoli\n')),
                         'not-churro')
        self.assertEqual(ic.classify_fastboot(facts_of('issue141-locked', unlocked='unlocked: yes\n')), 'unlocked')
        self.assertIsNone(ic.parse_getvar('getvar:x ' + NI, 'x'))
        self.assertEqual(ic.parse_getvar('(bootloader) x: 1\nOKAY', 'x'), '1')

    def test_refusals_say_nothing_was_written_and_point_to_the_docs(self):
        for name in ('issue141-locked', 'techo5-uboot', 'locked-factory'):
            st = ic.classify_fastboot(facts_of(name))
            with self.assertRaises(techo5lib.Fail) as ctx:
                ic.refuse_state(ic.detection(st, facts=facts_of(name)))
            msg = str(ctx.exception)
            self.assertIn('Nothing was written', msg)
            self.assertIn('docs/install-churro.md', msg)
        with self.assertRaises(techo5lib.Fail) as ctx:
            ic.refuse_state(ic.detection('locked', facts=facts_of('issue141-locked')))
        self.assertIn('U-Boot 2019.04-g0a0a16d', str(ctx.exception))


class ProbeUnit(unittest.TestCase):
    """probe_unit reads fastboot first, then adb, and asks nothing that writes."""

    def _adb(self, replies):
        calls = []

        def fake(exe, args, timeout=20):
            calls.append((exe,) + tuple(args))
            return replies.get(tuple(args))
        return fake, calls

    def test_fastboot_unit_is_read_with_getvar_only(self):
        sent = []

        def fake_run_fb(self_, args, timeout):
            sent.append(tuple(args))
            if args[0] == 'devices':
                return 0, '%s\tfastboot\n' % SERIAL
            return 0, RECORDED['unlocked-newer'][args[1]]

        fake_out, _ = self._adb({('devices',): '%s\tfastboot' % SERIAL})
        with mock.patch.object(shutil, 'which', return_value='/usr/bin/fastboot'), \
                mock.patch.object(ic, '_adb_out', side_effect=fake_out), \
                mock.patch.object(ic, 'find_pop_fastboot_usb', return_value=[SERIAL]), \
                mock.patch.object(ic.RamLoader, '_run_fb', fake_run_fb):
            det = ic.probe_unit()
        self.assertEqual((det['state'], det['path'], det['serial']), ('unlocked', 'a', SERIAL))
        self.assertTrue(all(a[0] in ('devices', 'getvar') for a in sent), sent)

    def test_adb_states(self):
        base = {
            ('devices',): 'List of devices attached\n%s\tdevice' % SERIAL,
            ('-s', SERIAL, 'shell', 'getprop ro.product.device'): 'churro',
            ('-s', SERIAL, 'shell', 'getprop ro.build.version.number'): '0000000000',
            ('-s', SERIAL, 'shell', 'getprop ro.boot.slot_suffix'): '_a',
            ('-s', SERIAL, 'shell', 'getprop ro.serialno'): SERIAL,
        }
        which = lambda exe: None if exe == 'fastboot' else '/usr/bin/' + exe  # noqa: E731
        for label, extra, want_state, want_root in (
            ('adbd root', {('-s', SERIAL, 'shell', 'id -u'): '0'}, 'rooted', 'adbd'),
            ('su', {('-s', SERIAL, 'shell', 'id -u'): '2000',
                    ('-s', SERIAL, 'shell', "su -c 'id -u'"): '0'}, 'rooted', 'su'),
            ('no root', {('-s', SERIAL, 'shell', 'id -u'): '2000'}, 'fireos', None),
        ):
            fake_out, calls = self._adb({**base, **extra})
            with mock.patch.object(shutil, 'which', side_effect=which), \
                    mock.patch.object(ic, '_adb_out', side_effect=fake_out):
                det = ic.probe_unit()
            self.assertEqual((det['state'], det['root']), (want_state, want_root), label)
            self.assertEqual(det['path'], 'b' if want_state == 'rooted' else 'c', label)
            for c in calls:
                self.assertNotIn('push', c)
                self.assertFalse(any('ubiupdatevol' in str(x) or 'flash' in str(x) for x in c), c)

        # No unit anywhere: the USB route decides after the upload.
        fake_out, _ = self._adb({('devices',): 'List of devices attached\n'})
        with mock.patch.object(shutil, 'which', side_effect=which), \
                mock.patch.object(ic, '_adb_out', side_effect=fake_out):
            self.assertEqual(ic.probe_unit()['path'], 'c')

        # Two Pops on adb: refuse rather than guess.
        two = dict(base)
        two[('devices',)] = 'List of devices attached\n%s\tdevice\n%s\tdevice' % (SERIAL, tc.SERIAL_TWO)
        two[('-s', tc.SERIAL_TWO, 'shell', 'getprop ro.product.device')] = 'churro'
        fake_out, _ = self._adb(two)
        with mock.patch.object(shutil, 'which', side_effect=which), \
                mock.patch.object(ic, '_adb_out', side_effect=fake_out):
            with self.assertRaises(techo5lib.Fail):
                ic.probe_unit()


class SlotBLoaderGate(unittest.TestCase):
    """slot_b_loader_for_unlocked builds techo5b only where BL2 is known to take a shadowed U-Boot."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.bl2, self.ub_fit, self.pay = tc.make_test_bl2_and_uboot('2023')
        self.ub_vol = self.ub_fit + b'\xff' * (ic.UBOOT_SLOT_SIZE - len(self.ub_fit))
        self.stub = b'\x1f\x20\x03\xd5' * 64 + bytes.fromhex('e0039fd6')
        self.table = {'2023': dict(ic.UBOOT_BUILDS['2023'], payload_sha256=ic.sha(self.pay),
                                   access_sha256=None, techo5b_sha256=None)}
        with mock.patch.dict(ic.UBOOT_BUILDS, self.table):
            _, _, _, self.shadowed = ic.build_loaders_from_bytes(
                tc.FakeFitMod, tc.FakeImgMod, tc.FakeSigMod, self.ub_fit, self.bl2, self.stub)

    def _bdir(self, bl2, ua, ub):
        b = tempfile.mkdtemp(dir=self.d)
        pathlib.Path(b, 'brhgptlk_0.img').write_bytes(bl2)
        pathlib.Path(b, 'uboot_a.img').write_bytes(ua)
        pathlib.Path(b, 'uboot_b.img').write_bytes(ub)
        return b

    def _gate(self, bdir, rec=ic.MISC_RECORD_A_DEFAULT.hex()):
        with mock.patch.dict(ic.UBOOT_BUILDS, self.table):
            return ic.slot_b_loader_for_unlocked(tc.FakeFitMod, tc.FakeImgMod, tc.FakeSigMod, bdir, self.stub, rec)

    def test_factory_bl2_with_factory_uboot_builds_techo5b(self):
        vol, build, t5b = self._gate(self._bdir(self.bl2, self.ub_vol, self.ub_vol))
        self.assertEqual((vol, build, len(t5b)), ('uboot_a', '2023', ic.UBOOT_SLOT_SIZE))

    def test_newer_bl2_needs_a_shadowed_uboot_a_it_already_starts(self):
        newer = self.bl2 + b'fdt_check_range fail !\x00'
        with self.assertRaises(techo5lib.Fail) as ctx:
            self._gate(self._bdir(newer, self.ub_vol, self.ub_vol))
        self.assertIn('not proven', str(ctx.exception))
        vol, _, _ = self._gate(self._bdir(newer, self.shadowed, self.ub_vol))
        self.assertEqual(vol, 'uboot_b')
        with self.assertRaises(techo5lib.Fail):
            self._gate(self._bdir(newer, self.shadowed, self.ub_vol), rec=ic.MISC_RECORD_B.hex())
        with self.assertRaises(techo5lib.Fail):
            self._gate(self._bdir(newer, self.shadowed, self.shadowed))
        with self.assertRaises(techo5lib.Fail):
            self._gate(self._bdir(newer, b'\xff' * ic.UBOOT_SLOT_SIZE, self.ub_vol))


class MainPaths(unittest.TestCase):
    """main() through each detected path, with the existing mocked flows underneath."""

    def setUp(self):
        self.h = tc.EndToEndMockedFlows('test_dry_run_builds_8349_loaders_and_touches_no_unit')
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)

    def _install_args(self):
        h = self.h
        return h._base_args() + [
            '--ro-fit', h.ro_fit, '--boot-fit', h.boot_fit, '--rootfs', h.rootfs,
            '--wifi', 'TestNet', '--wifi-passphrase-file', h.pw_file,
            '--ssh-key', h.ssh_pub, '--name', 'Office Pop', '--force',
        ]

    def _stand_ins(self, flashed, events, window_state='access-loader', window_facts=None):
        class Ram:
            def __init__(self, exe='fastboot', expected_serial=None):
                self.serial = expected_serial or SERIAL
                self.last_facts = dict(window_facts or {})

            def load(self, access_bytes, expected_version, detect=False):
                events.append(('window', 'access' if detect else 'unit-access'))
                return window_state if detect else 'access-loader'

            def boot_ram_fit(self, fit_path):
                events.append(('boot_ram_fit',))

            def flash(self, vol, src):
                assert ic.back_up_unit_ro.called, 'flash before backup'
                raw = pathlib.Path(src).read_bytes() if isinstance(src, str) else bytes(src)
                flashed.append((vol, len(raw), ic.sha(raw)))
                return len(raw), ic.sha(raw)

        class Unit(Ram):
            def verify_session(self, expected_version=None):
                self.expected_version = 'U-Boot 2019.04-g0a0a16d'
                events.append(('unit-session',))

            def reach(self, expected_version, access_bytes=None):
                events.append(('reach', 'window' if access_bytes is not None else 'owner'))
                self.verify_session(expected_version)
        return Ram, Unit

    @contextlib.contextmanager
    def _main(self, det, window_state='access-loader', window_facts=None):
        events = []
        with self.h._patched_env() as (flashed, verified, pushed, _):
            ram, unit = self._stand_ins(flashed, events, window_state, window_facts)
            with mock.patch.object(ic, 'probe_unit', return_value=det), \
                    mock.patch.object(ic, 'RamLoader', ram), \
                    mock.patch.object(ic, 'UnitFastboot', unit):
                yield flashed, verified, pushed, events

    def test_locked_newer_unit_d_writes_nothing_and_touches_no_loader(self):
        det = ic.detection('locked', serial=SERIAL, facts=facts_of('issue141-locked'))
        with self._main(det) as (flashed, verified, pushed, events):
            with self.assertRaises(techo5lib.Fail) as ctx:
                ic.main(self._install_args())
            self.assertFalse(ic.back_up_unit_ro.called)
        self.assertIn('Nothing was written', str(ctx.exception))
        self.assertEqual((flashed, verified, pushed, events), ([], [], [], []))

    def test_dry_run_shows_each_path_and_writes_nothing(self):
        h = self.h
        for det, word in (
            (ic.detection('unlocked', serial=SERIAL, facts=facts_of('unlocked-newer')), 'path (a)'),
            (ic.detection('rooted', serial=SERIAL, root='su'), 'path (b)'),
            (ic.detection('none'), 'path (c)'),
        ):
            out = io.StringIO()
            with self._main(det) as (flashed, verified, pushed, events), contextlib.redirect_stdout(out):
                ic.main(h._base_args() + ['--ro-fit', h.ro_fit, '--boot-fit', h.boot_fit,
                                          '--rootfs', h.rootfs, '--dry-run'])
                self.assertFalse(ic.back_up_unit_ro.called)
            self.assertEqual((flashed, verified, events), ([], [], []), word)
            self.assertIn(word, out.getvalue())
        det = ic.detection('locked', facts=facts_of('issue141-locked'))
        with self._main(det) as (flashed, _, _, events):
            with self.assertRaises(techo5lib.Fail):
                ic.main(h._base_args() + ['--dry-run'])
        self.assertEqual((flashed, events), ([], []))

    def test_path_a_backs_up_writes_misc_last_and_verifies_through_own_fastboot(self):
        det = ic.detection('unlocked', serial=SERIAL, facts=facts_of('unlocked-newer'))
        with self._main(det) as (flashed, verified, pushed, events):
            ic.main(self._install_args())
        self.assertEqual([v for v, _, _ in flashed], ['boot_b', 'tee2', 'uboot_b', 'misc'])
        self.assertEqual(len(verified), 1)
        self.assertEqual(verified[0][2], ic.MISC_RECORD_B.hex())
        self.assertEqual(sorted(verified[0][3]), ['boot_b', 'misc', 'tee2', 'uboot_b'])
        self.assertNotIn(('window', 'access'), events)
        self.assertIn(('reach', 'owner'), events)
        self.assertEqual(pushed, [('slot_a_and_b', tc.TEST_IP, 'Office Pop')])

    def test_window_landing_in_unlocked_fastboot_goes_on_as_path_a(self):
        det = ic.detection('none')
        with self._main(det, 'unlocked', facts_of('unlocked-newer')) as (flashed, verified, _, events):
            ic.main(self._install_args())
        self.assertEqual(events[0], ('window', 'access'))
        self.assertIn(('reach', 'window'), events)
        self.assertNotIn(('window', 'unit-access'), events)
        self.assertEqual([v for v, _, _ in flashed], ['boot_b', 'tee2', 'uboot_b', 'misc'])
        self.assertEqual(len(verified), 1)

    def test_window_landing_in_locked_fastboot_stops_with_nothing_written(self):
        for state, name in (('locked', 'issue141-locked'), ('locked-factory', 'locked-factory'),
                            ('techo5-uboot', 'techo5-uboot')):
            with self._main(ic.detection('none'), state, facts_of(name)) as (flashed, verified, _, events):
                with self.assertRaises(techo5lib.Fail) as ctx:
                    ic.main(self._install_args())
                self.assertFalse(ic.back_up_unit_ro.called)
            self.assertIn('Nothing was written', str(ctx.exception), state)
            self.assertEqual((flashed, verified, events), ([], [], [('window', 'access')]), state)

    def test_path_c_unchanged(self):
        with self._main(ic.detection('none')) as (flashed, verified, _, events):
            ic.main(self._install_args())
        self.assertEqual(events[0], ('window', 'access'))
        self.assertIn(('window', 'unit-access'), events)
        self.assertEqual([v for v, _, _ in flashed], ['boot_b', 'tee2', 'uboot_b', 'misc'])

    def _fireos(self, bl2_newer=False):
        h = self.h
        written, events = [], []
        bdir = os.path.join(h.backups, SERIAL)

        class Side:
            def __init__(self, root, serial):
                events.append(('side', root.mode, serial))

            def verify_serial(self):
                pass

            def check_ready(self):
                events.append(('ready',))

            def write_volume(self, vol, src):
                assert ('backup',) in events, 'write before backup'
                raw = pathlib.Path(src).read_bytes() if isinstance(src, str) else bytes(src)
                written.append(vol)
                return len(raw), ic.sha(raw)

        def fake_backup(side, serial, backups_root, require_existing_stock=False):
            events.append(('backup',))
            if bl2_newer:
                p = os.path.join(bdir, 'brhgptlk_0.img')
                pathlib.Path(p).write_bytes(
                    pathlib.Path(p).read_bytes()[:-32] + b'fdt_check_range fail !'.ljust(32, b'\xff'))
            return bdir, ic.backup_complete(bdir) or {}, ic.MISC_RECORD_A_DEFAULT.hex()

        def fake_verify(side, backup_sums, misc_rec, meta):
            events.append(('verify', misc_rec, tuple(sorted(meta))))

        def fake_finish(*args):
            events.append(('finish',))
        return written, events, Side, fake_backup, fake_verify, fake_finish

    def test_path_b_rooted_fireos_backs_up_writes_misc_last_and_verifies(self):
        det = ic.detection('rooted', serial=SERIAL, root='su')
        written, events, side, fb, fv, ff = self._fireos()
        with self._main(det) as (flashed, verified, _, ev2):
            with mock.patch.object(ic, 'FireOsSide', side), \
                    mock.patch.object(ic, 'back_up_unit', side_effect=fb), \
                    mock.patch.object(ic, 'verify_written_fireos', side_effect=fv), \
                    mock.patch.object(ic, 'finish_install', side_effect=ff):
                ic.main(self._install_args())
        self.assertEqual(written, ['boot_b', 'tee2', 'uboot_b', 'misc'])
        self.assertEqual([e[0] for e in events], ['side', 'ready', 'backup', 'verify', 'finish'])
        self.assertEqual(events[3], ('verify', ic.MISC_RECORD_B.hex(), ('boot_b', 'misc', 'tee2', 'uboot_b')))
        self.assertEqual((flashed, verified, ev2), ([], [], []))

    def test_path_b_refuses_newer_boot_chain_with_stock_uboot_and_other_modes(self):
        det = ic.detection('rooted', serial=SERIAL, root='adbd')
        written, events, side, fb, fv, ff = self._fireos(bl2_newer=True)
        with self._main(det):
            with mock.patch.object(ic, 'FireOsSide', side), \
                    mock.patch.object(ic, 'back_up_unit', side_effect=fb), \
                    mock.patch.object(ic, 'verify_written_fireos', side_effect=fv), \
                    mock.patch.object(ic, 'finish_install', side_effect=ff):
                with self.assertRaises(techo5lib.Fail) as ctx:
                    ic.main(self._install_args())
        self.assertIn('not proven', str(ctx.exception))
        self.assertEqual(written, [])
        h = self.h
        with self._main(det):
            with self.assertRaises(techo5lib.Fail):
                ic.main(h._base_args() + ['--ro-fit', h.ro_fit, '--wifi', 'TestNet', '--wifi-passphrase-file',
                                          h.pw_file, '--ssh-key', h.ssh_pub, '--select-a'])


class FireOsShellOnFixtures(unittest.TestCase):
    """FireOsSide's own shell (VOL_FUNCS_SH, od-based misc read, ubiupdatevol, read-back and the final
    check) run with sh against a fixture /sys and /dev, as a rooted Fire OS would run it."""

    VOLS = (('boot_b', 8), ('tee2', 4), ('uboot_b', 4), ('misc', 300), ('uboot_a', 4), ('tee1', 4))

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.sys = os.path.join(self.d, 'sys')
        self.dev = os.path.join(self.d, 'dev')
        self.bin = os.path.join(self.d, 'bin')
        for p in (self.dev, self.bin):
            os.makedirs(p)
        for i in range(8):
            m = os.path.join(self.sys, 'class', 'mtd', 'mtd%d' % i)
            os.makedirs(m)
            pathlib.Path(m, 'ecc_failures').write_text('0\n')
        self.raw = {}
        for mtd, name, _ in ic.RAW_MTD_PARTITIONS:
            p = os.path.join(self.dev, mtd)
            pathlib.Path(p).write_bytes(name.encode() * 4)
            self.raw[mtd] = p
        self.ebs = {}
        for n, (vol, ebs) in enumerate(self.VOLS):
            v = os.path.join(self.sys, 'class', 'ubi', 'ubi0', 'ubi0_%d' % n)
            os.makedirs(v)
            for k, val in (('name', vol), ('usable_eb_size', '4'), ('reserved_ebs', str(ebs)),
                           ('upd_marker', '0'), ('corrupted', '0')):
                pathlib.Path(v, k).write_text(val + '\n')
            pathlib.Path(self.dev, 'ubi0_%d' % n).write_bytes(b'\x00' * (4 * ebs))
            self.ebs[vol] = 4 * ebs
        pathlib.Path(self.dev, 'ubi0_4').write_bytes(b'UA' + b'\xff' * 14)
        pathlib.Path(self.dev, 'ubi0_5').write_bytes(b'T1' + b'\xff' * 14)
        upd = os.path.join(self.bin, 'ubiupdatevol')
        pathlib.Path(upd).write_text(
            '#!/bin/sh\nset -e\ndst="$T5_DEV/${1##*/}"\nn=$(cat "$T5_SYS/class/ubi/ubi0/${1##*/}/reserved_ebs")\n'
            'cat "$2" > "$dst"\nsz=$(wc -c < "$2")\n'
            'head -c $(( n * 4 - sz )) /dev/zero | tr "\\000" "\\377" >> "$dst"\n')
        os.chmod(upd, 0o755)
        test = self

        class LocalRoot:
            mode = 'adbd'
            serial = SERIAL

            def run(self, script, what='x', timeout=0, detached=False):
                env = dict(os.environ, T5_SYS=test.sys, T5_DEV=test.dev, PATH=test.bin + ':' + os.environ['PATH'])
                r = subprocess.run(['sh', '-e', '-c', script.replace('getprop ro.serialno', 'echo ' + SERIAL)],
                                   env=env, capture_output=True, text=True)
                if r.returncode != 0:
                    techo5lib.fail('%s failed on the Pop (%s)' % (what, r.stderr.strip()))
                return r.stdout

            def push(self, local, remote, timeout=0):
                shutil.copyfile(local, remote)

        self.side = ic.FireOsSide(LocalRoot(), SERIAL)
        self.side.stage = os.path.join(self.d, 'stage')
        self.side.nodes = dict(self.raw)

    def test_write_read_back_and_final_check(self):
        misc = ic.build_misc_image('b')[:1200]
        meta = {}
        for vol, data in (('boot_b', b'BOOTB-IMG'), ('tee2', b'T5C'), ('uboot_b', b'UB'), ('misc', misc)):
            with mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, **{vol: self.ebs[vol]})):
                meta[vol] = self.side.write_volume(vol, data)
        self.assertFalse(os.path.exists(self.side.stage))
        sums = {name + '.img': ic.sha_file(self.raw[mtd]) for mtd, name, _ in ic.RAW_MTD_PARTITIONS}
        sums['uboot_a.img'] = ic.sha(b'UA')
        sums['tee1.img'] = ic.sha(b'T1')
        with mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, uboot_a=2, tee1=2)):
            ic.verify_written_fireos(self.side, sums, ic.MISC_RECORD_B.hex(), meta)
            # misc record read with od must be the slot-B one, so a slot-A expectation fails closed.
            with self.assertRaises(techo5lib.Fail):
                ic.verify_written_fireos(self.side, sums, ic.MISC_RECORD_A_DEFAULT.hex(), meta)
            # A changed raw partition fails closed.
            pathlib.Path(self.raw['mtd3']).write_bytes(b'changed')
            with self.assertRaises(techo5lib.Fail):
                ic.verify_written_fireos(self.side, sums, ic.MISC_RECORD_B.hex(), meta)

    def test_misc_record_script_and_staged_mismatch(self):
        pathlib.Path(self.dev, 'ubi0_3').write_bytes(ic.build_misc_image('a')[:1200])
        rec = self.side.run(self.side.misc_record_script(os.path.join(self.dev, 'ubi0_3')), 'misc', 20).strip()
        self.assertEqual(rec, ic.MISC_RECORD_A_DEFAULT.hex())
        self.assertTrue(ic.misc_record_selects_a(rec))
        self.assertFalse(ic.misc_record_selects_a(ic.MISC_RECORD_B.hex()))

        # A staged copy that differs from the built image is never written.
        before = pathlib.Path(self.dev, 'ubi0_0').read_bytes()
        orig_push = self.side.root.push
        self.side.root.push = lambda local, remote, timeout=0: pathlib.Path(remote).write_bytes(b'tampered')
        with mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, boot_b=self.ebs['boot_b'])):
            with self.assertRaises(techo5lib.Fail):
                self.side.write_volume('boot_b', b'BOOTB-IMG')
        self.side.root.push = orig_push
        self.assertEqual(pathlib.Path(self.dev, 'ubi0_0').read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
