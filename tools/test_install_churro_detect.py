"""Offline tests for install-churro.py's unit-state detection and its three paths (no Echo Pop attached).

Run: python3 -m unittest tools/test_install_churro_detect.py

Recorded and faked fastboot getvar answers and adb replies for each state: the path chosen; that a locked
unit (d), an ambiguous one and a dry run write nothing; that the per-session checks refuse another unit,
a relocked one or another version; that paths (a) and (b) select slot B (misc) only after the rest was
read back and the unit checked again; and path (b)'s own shell run on a fixture /sys and /dev.
"""
import contextlib
import importlib.util
import re
import io
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
_spec = importlib.util.spec_from_file_location('test_install_churro', os.path.join(HERE, 'test_install_churro.py'))
tc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tc)
ic = tc.ic
import techo5lib  # noqa: E402

REAL_RAMLOADER = ic.RamLoader
SERIAL = tc.SERIAL
SERIAL_TWO = tc.SERIAL_TWO
NI = "FAILED (remote: 'Variable not implemented')"
VER_NEW = 'U-Boot 2019.04-g0a0a16d'
VER_FACTORY = 'U-Boot 2019.04-g566fab8'

_BASE = {
    'product': 'product: churro\nFinished.',
    'secure': 'secure: yes\nFinished.',
    'unlocked': 'getvar:unlocked ' + NI,
    'fastboot_locked': 'getvar:fastboot_locked ' + NI,
    't5': 'getvar:t5 ' + NI,
    'bootimage_size': 'getvar:bootimage_size ' + NI,
    'current-slot': 'current-slot: a\nFinished.',
}
# What each state's fastboot answers, as `fastboot getvar <name>` prints it.
RECORDED = {
    # techo5-dot#141: an updated Pop after the USB upload, Amazon's own locked fastboot.
    'issue141-locked': dict(_BASE, **{
        'version-bootloader': 'version-bootloader: %s\nFinished.' % VER_NEW,
        'unlock_status': 'getvar:unlock_status ' + NI,
        'current-slot': 'getvar:current-slot ' + NI,
    }),
    # techo5-dot#141, 2026-12-28: our own RAM loader, left running after an earlier try on an updated Pop.
    'own-loader': dict(_BASE, **{
        'version-bootloader': 'version-bootloader: U-Boot 2019.04-tfffffff\nFinished.',
        'unlock_status': 'unlock_status: false\nFinished.',
        'fastboot_locked': 'fastboot_locked: yes\nFinished.',
        'current-slot': 'current-slot: _a\nFinished.',
    }),
    'access-loader': dict(_BASE, **{
        'version-bootloader': 'version-bootloader: %s\nFinished.' % VER_FACTORY,
        'unlock_status': 'unlock_status: true\nFinished.',
        'bootimage_size': 'bootimage_size: c1c000\nFinished.',
    }),
    'unlocked-factory': dict(_BASE, **{
        'version-bootloader': '(bootloader) version-bootloader: %s\nOKAY' % VER_FACTORY,
        'unlock_status': '(bootloader) unlock_status: true\nOKAY',
        'fastboot_locked': 'fastboot_locked: 0\nFinished.',
    }),
    'unlocked-newer': dict(_BASE, **{
        'version-bootloader': 'version-bootloader: %s\nFinished.' % VER_NEW,
        'unlock_status': 'unlock_status: true\nFinished.',
    }),
    'locked-factory': dict(_BASE, **{
        'version-bootloader': 'version-bootloader: %s\nFinished.' % VER_FACTORY,
        'unlock_status': 'unlock_status: false\nFinished.',
        'fastboot_locked': 'fastboot_locked: 1\nFinished.',
    }),
    'techo5-uboot': dict(_BASE, **{
        'version-bootloader': 'version-bootloader: %s\nFinished.' % VER_FACTORY,
        'unlock_status': 'unlock_status: true\nFinished.',
        't5': 't5: 2cnf\nFinished.',
    }),
}


def answers_of(name, **over):
    ans = dict(RECORDED[name])
    ans.update(over)
    return ans


def facts_of(name, **over):
    ans = answers_of(name, **over)
    return ic.read_fastboot_facts(lambda var: (1 if 'FAILED' in ans[var] else 0, ans[var]))


def fake_fastboot(units):
    """A _run_fb stand-in: units is a list of (serial, answers) currently on USB."""
    sent = []

    def run_fb(self_, args, timeout):
        sent.append(tuple(args))
        if args[0] == 'devices':
            return 0, ''.join('%s\tfastboot\n' % s for s, _ in units)
        if args[0] == 'getvar':
            if args[1].startswith('has-slot:'):
                return 1, 'getvar:%s %s' % (args[1], NI)
            if args[1] == 'max-download-size':
                return 0, 'max-download-size: 0x1e00000\nFinished.'
            ans = units[0][1][args[1]]
            if callable(ans):
                ans = ans()
            return (1 if 'FAILED' in ans else 0), ans
        return 0, 'OKAY\nFinished.'
    return run_fb, sent


class ClassifyFastboot(unittest.TestCase):
    def test_recorded_answers_choose_the_path(self):
        cases = {
            'issue141-locked': ('locked', 'd'),
            'access-loader': ('access-loader', 'c'),
            'unlocked-factory': ('unlocked', 'a'),
            'unlocked-newer': ('unlocked', 'a'),
            'locked-factory': ('locked-factory', 'c'),
            'techo5-uboot': ('techo5-uboot', 'stop'),
            'own-loader': ('own-loader', 'stop'),
        }
        for name, (state, path) in cases.items():
            got = ic.classify_fastboot(facts_of(name))
            self.assertEqual(got, state, name)
            self.assertEqual(ic.STATE_PATH[got], path, name)

    def test_inconsistent_unlock_answers_are_ambiguous_and_stop(self):
        """R7: unlock_status false + unlocked yes, the inverse, or fastboot_locked 1 is never 'unlocked'."""
        for over in (
            {'unlock_status': 'unlock_status: false\n', 'unlocked': 'unlocked: yes\n'},
            {'unlock_status': 'unlock_status: true\n', 'unlocked': 'unlocked: no\n'},
            {'fastboot_locked': 'fastboot_locked: 1\n'},
            {'unlock_status': 'unlock_status: maybe\n', 'unlocked': 'unlocked: yes\n'},
        ):
            st = ic.classify_fastboot(facts_of('unlocked-newer', **over))
            self.assertEqual(st, 'ambiguous', over)
            self.assertEqual(ic.STATE_PATH[st], 'stop')
            with self.assertRaises(techo5lib.Fail) as ctx:
                ic.refuse_state(ic.detection(st, facts=facts_of('unlocked-newer', **over)))
            self.assertIn('Nothing was written', str(ctx.exception))
        self.assertEqual(ic.classify_fastboot(facts_of('unlocked-newer', product='product: cannoli\n')),
                         'not-churro')

    def test_our_own_loader_left_running_is_named_and_asks_for_a_power_cycle(self):
        """techo5-dot#141: never Amazon's locked fastboot, and never the Pop's own unlocked one either."""
        for over in ({}, {'unlock_status': 'unlock_status: true\n', 'fastboot_locked': 'fastboot_locked: 0\n'}):
            st = ic.classify_fastboot(facts_of('own-loader', **over))
            self.assertEqual(st, 'own-loader', over)
            with self.assertRaises(techo5lib.Fail) as ctx:
                ic.refuse_state(ic.detection(st, facts=facts_of('own-loader', **over)))
            self.assertIn('Unplug the Pop\'s power, wait 5 seconds', str(ctx.exception))
            self.assertNotIn('Amazon', str(ctx.exception))
        self.assertEqual(ic.classify_fastboot(facts_of('own-loader', bootimage_size='bootimage_size: c1c000\n')),
                         'access-loader')
        self.assertIn(st, ic.RESULTS)

    def test_transport_failures_are_not_read_as_unsupported(self):
        """R7: a t5 query that fails without a bootloader answer stops the run."""
        for bad in ((1, 'fastboot: error: device not found'), (0, ''), (0, 'OKAY\nFinished.'), (-1, 'no answer')):
            ans = dict(RECORDED['unlocked-newer'])

            def gv(var, bad=bad):
                if var == 't5':
                    return bad
                return (1 if 'FAILED' in ans[var] else 0), ans[var]
            with self.assertRaises(techo5lib.Fail, msg=bad) as ctx:
                ic.read_fastboot_facts(gv)
            self.assertIn('getvar t5 gave no clear answer', str(ctx.exception))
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
        self.assertIn(VER_NEW, str(ctx.exception))


class ProbeUnit(unittest.TestCase):
    """probe_unit reads fastboot first, then adb; privilege changes only with --adb-root."""

    BASE = {
        ('devices',): 'List of devices attached\n%s\tdevice' % SERIAL,
        ('-s', SERIAL, 'shell', 'getprop ro.product.device'): 'churro',
        ('-s', SERIAL, 'shell', 'getprop ro.build.version.number'): '0000000000',
        ('-s', SERIAL, 'shell', 'getprop ro.boot.slot_suffix'): '_a',
        ('-s', SERIAL, 'shell', 'getprop ro.serialno'): SERIAL,
    }

    def _adb(self, replies):
        calls = []

        def fake(exe, args, timeout=20):
            calls.append((exe,) + tuple(args))
            if exe == 'fastboot':
                return ''
            return replies.get(tuple(args))
        return fake, calls

    def _which(self, exe):
        return '/usr/bin/' + exe

    def test_fastboot_unit_is_read_with_getvar_only(self):
        run_fb, sent = fake_fastboot([(SERIAL, RECORDED['unlocked-newer'])])
        with mock.patch.object(shutil, 'which', return_value='/usr/bin/fastboot'), \
                mock.patch.object(ic, '_adb_out', return_value='%s\tfastboot' % SERIAL), \
                mock.patch.object(ic, 'find_pop_fastboot_usb', return_value=[SERIAL]), \
                mock.patch.object(ic.RamLoader, '_run_fb', run_fb):
            det = ic.probe_unit()
        self.assertEqual((det['state'], det['path'], det['serial']), ('unlocked', 'a', SERIAL))
        self.assertEqual(det['facts']['version-bootloader'], VER_NEW)
        self.assertTrue(all(a[0] in ('devices', 'getvar') for a in sent), sent)

    def test_adb_states_and_root_changes_only_on_request(self):
        """R8: without --adb-root no su, no adb root, no wait-for-device."""
        for label, extra, allow, want_state, want_root in (
            ('adbd root', {('-s', SERIAL, 'shell', 'id -u'): '0'}, False, 'rooted', 'adbd'),
            ('su, not allowed', {('-s', SERIAL, 'shell', 'id -u'): '2000',
                                 ('-s', SERIAL, 'shell', "su -c 'id -u'"): '0'}, False, 'fireos', None),
            ('su, allowed', {('-s', SERIAL, 'shell', 'id -u'): '2000',
                             ('-s', SERIAL, 'shell', "su -c 'id -u'"): '0'}, True, 'rooted', 'su'),
            ('no root', {('-s', SERIAL, 'shell', 'id -u'): '2000'}, False, 'fireos', None),
        ):
            fake_out, calls = self._adb({**self.BASE, **extra})
            with mock.patch.object(shutil, 'which', side_effect=self._which), \
                    mock.patch.object(ic, '_adb_out', side_effect=fake_out):
                det = ic.probe_unit(allow_root_change=allow)
            self.assertEqual((det['state'], det['root']), (want_state, want_root), label)
            self.assertEqual(det['path'], 'b' if want_state == 'rooted' else 'c', label)
            flat = [' '.join(c) for c in calls]
            if not allow:
                self.assertFalse(any(f.endswith(' root') or 'su -c' in f or 'wait-for-device' in f for f in flat),
                                 (label, flat))
            for f in flat:
                self.assertNotIn('push', f)
                self.assertNotIn('ubiupdatevol', f)

        fake_out, _ = self._adb({('devices',): 'List of devices attached\n'})
        with mock.patch.object(shutil, 'which', side_effect=self._which), \
                mock.patch.object(ic, '_adb_out', side_effect=fake_out):
            self.assertEqual(ic.probe_unit()['path'], 'c')

        two = dict(self.BASE)
        two[('devices',)] = 'List of devices attached\n%s\tdevice\n%s\tdevice' % (SERIAL, SERIAL_TWO)
        two[('-s', SERIAL_TWO, 'shell', 'getprop ro.product.device')] = 'churro'
        fake_out, _ = self._adb(two)
        with mock.patch.object(shutil, 'which', side_effect=self._which), \
                mock.patch.object(ic, '_adb_out', side_effect=fake_out):
            with self.assertRaises(techo5lib.Fail):
                ic.probe_unit()


class UnitSessions(unittest.TestCase):
    """P2-5: the real UnitFastboot and RamLoader.load(detect=True) session checks with a faked fastboot."""

    def _unit(self, units, expected_serial=SERIAL):
        run_fb, sent = fake_fastboot(units)
        u = ic.UnitFastboot('fastboot', expected_serial=expected_serial)
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(ic.RamLoader, '_run_fb', run_fb))
        stack.enter_context(mock.patch.object(ic, 'find_pop_fastboot_usb', return_value=[s for s, _ in units]))
        self.addCleanup(stack.close)
        return u, sent

    def test_session_refuses_another_unit_a_relock_and_another_version(self):
        u, _ = self._unit([(SERIAL, RECORDED['unlocked-newer'])])
        u.verify_session(VER_NEW)
        self.assertEqual(u.last_facts['current-slot'], 'a')

        u, _ = self._unit([(SERIAL_TWO, RECORDED['unlocked-newer'])])
        with self.assertRaises(techo5lib.Fail) as ctx:
            u.verify_session(VER_NEW)
        self.assertIn('changed across phases', str(ctx.exception))

        u, _ = self._unit([(SERIAL, RECORDED['issue141-locked'])])
        with self.assertRaises(techo5lib.Fail):
            u.verify_session(VER_NEW)

        u, _ = self._unit([(SERIAL, RECORDED['unlocked-factory'])])
        with self.assertRaises(techo5lib.Fail) as ctx:
            u.verify_session(VER_NEW)
        self.assertIn('version-bootloader', str(ctx.exception))

        u, _ = self._unit([(SERIAL, RECORDED['unlocked-newer'])])
        with self.assertRaises(techo5lib.Fail):
            u.verify_session(None)

    def test_a_flash_rechecks_the_session_and_a_relocked_unit_is_never_written(self):
        u, _ = self._unit([(SERIAL, RECORDED['unlocked-newer'])])
        u.verify_session(VER_NEW)
        run_fb2, sent2 = fake_fastboot([(SERIAL, answers_of('unlocked-newer',
                                                             unlock_status='unlock_status: false\n'))])
        with mock.patch.object(ic.RamLoader, '_run_fb', run_fb2):
            with self.assertRaises(techo5lib.Fail):
                u.flash('misc', ic.build_misc_image('b'))
        self.assertFalse(any(a[0] == 'flash' for a in sent2))

    def test_reach_waits_for_the_owner_and_checks_the_session(self):
        u, _ = self._unit([(SERIAL, RECORDED['unlocked-newer'])])
        with mock.patch.dict(os.environ, {'TECHO5_NO_PROMPT': '1'}), mock.patch.object(ic.time, 'sleep'):
            u.reach(VER_NEW)
        self.assertEqual(u.expected_version, VER_NEW)

        u, _ = self._unit([(SERIAL_TWO, RECORDED['unlocked-newer'])])
        with mock.patch.dict(os.environ, {'TECHO5_NO_PROMPT': '1'}), mock.patch.object(ic.time, 'sleep'):
            with self.assertRaises(techo5lib.Fail):
                u.reach(VER_NEW)

        u, _ = self._unit([(SERIAL, RECORDED['unlocked-newer'])])
        with mock.patch.object(u, 'window') as win:
            u.reach(VER_NEW, access_bytes=b'loader')
        win.assert_called_once_with(b'loader')

    def test_load_detect_tells_our_loader_from_the_units_own(self):
        def loader(units):
            run_fb, _ = fake_fastboot(units)
            r = ic.RamLoader('fastboot')
            stack = contextlib.ExitStack()
            stack.enter_context(mock.patch.object(ic.RamLoader, '_run_fb', run_fb))
            stack.enter_context(mock.patch.object(ic, 'find_pop_fastboot_usb', return_value=[s for s, _ in units]))
            stack.enter_context(mock.patch.object(r, 'window'))
            self.addCleanup(stack.close)
            return r

        self.assertEqual(loader([(SERIAL, RECORDED['access-loader'])]).load(b'x', VER_FACTORY, detect=True),
                         'access-loader')
        marker = 'U-Boot 2019.04-tfffffff'
        self.assertEqual(loader([(SERIAL, RECORDED['issue141-locked'])]).load(b'x', marker, detect=True), 'locked')
        # P2-1: our own loader (its marker) with no bootimage_size: the newer-chain stop, never path (a).
        ours = answers_of('access-loader', bootimage_size='getvar:bootimage_size ' + NI,
                          **{'version-bootloader': 'version-bootloader: %s\nFinished.' % marker})
        with self.assertRaises(techo5lib.Fail) as ctx:
            loader([(SERIAL, ours)]).load(b'x', marker, detect=True)
        self.assertIn("TECHO5's RAM loader is running", str(ctx.exception))
        self.assertEqual(loader([(SERIAL, RECORDED['unlocked-factory'])]).load(b'x', VER_NEW, detect=True),
                         'unlocked')


class SlotBLoaderGate(unittest.TestCase):
    """slot_b_loader_for_unlocked writes only on the factory BL2 with a stock factory uboot_a, slot A
    selected and running; the newer boot chain is never written (P1-1, R3)."""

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

    def _bdir(self, ua, ub, bl2s=None):
        b = tempfile.mkdtemp(dir=self.d)
        ff = b'\xff' * len(self.bl2)
        bl2s = bl2s or (self.bl2, self.bl2, ff, ff)
        for i, raw in enumerate(bl2s):
            pathlib.Path(b, 'brhgptlk_%d.img' % i).write_bytes(raw)
        pathlib.Path(b, 'uboot_a.img').write_bytes(ua)
        pathlib.Path(b, 'uboot_b.img').write_bytes(ub)
        return b

    def _gate(self, bdir, rec=ic.MISC_RECORD_A_DEFAULT.hex(), slot='a'):
        with mock.patch.dict(ic.UBOOT_BUILDS, self.table):
            return ic.slot_b_loader_for_unlocked(tc.FakeFitMod, tc.FakeImgMod, tc.FakeSigMod, bdir, self.stub,
                                                 rec, slot)

    def test_factory_bl2_with_stock_factory_uboot_a_builds_techo5b(self):
        vol, build, t5b = self._gate(self._bdir(self.ub_vol, self.ub_vol))
        self.assertEqual((vol, build, len(t5b)), ('uboot_a', '2023', ic.UBOOT_SLOT_SIZE))
        self.assertEqual(self._gate(self._bdir(self.ub_vol, b'\xff' * ic.UBOOT_SLOT_SIZE), slot='_a')[0], 'uboot_a')

    def test_only_bootable_b_is_never_overwritten(self):
        """R3: erased uboot_a and a stock uboot_b with misc on B (or on A) is refused, as is misc on B
        or a running slot other than A with a good uboot_a, and a non-stock uboot_a."""
        erased = b'\xff' * ic.UBOOT_SLOT_SIZE
        for rec in (ic.MISC_RECORD_B.hex(), ic.MISC_RECORD_A_DEFAULT.hex()):
            with self.assertRaises(techo5lib.Fail) as ctx:
                self._gate(self._bdir(erased, self.ub_vol), rec=rec)
            self.assertIn('nothing was written', str(ctx.exception).lower())
        with self.assertRaises(techo5lib.Fail):
            self._gate(self._bdir(self.ub_vol, self.ub_vol), rec=ic.MISC_RECORD_B.hex())
        for slot in ('b', '_b', None, ''):
            with self.assertRaises(techo5lib.Fail):
                self._gate(self._bdir(self.ub_vol, self.ub_vol), slot=slot)
        with self.assertRaises(techo5lib.Fail):
            self._gate(self._bdir(self.shadowed, self.ub_vol))

    def test_newer_boot_chain_is_never_written(self):
        newer = self.bl2 + b'fdt_check_range fail !\x00'
        ff = b'\xff' * len(newer)
        old = self.bl2.ljust(len(newer), b'\xff')
        for bl2s in ((newer, newer, ff, ff), (old, newer, ff, ff), (old, old, newer, ff)):
            for ua, ub in ((self.ub_vol, self.ub_vol), (self.shadowed, self.ub_vol)):
                with self.assertRaises(techo5lib.Fail) as ctx:
                    self._gate(self._bdir(ua, ub, bl2s))
                self.assertIn('newer boot chain', str(ctx.exception))

    def test_mixed_bl2_copies_are_refused(self):
        other = self.bl2[:-1] + b'\x00'
        ff = b'\xff' * len(self.bl2)
        for bl2s in ((self.bl2, other, ff, ff), (self.bl2, self.bl2, other, ff)):
            with self.assertRaises(techo5lib.Fail):
                self._gate(self._bdir(self.ub_vol, self.ub_vol, bl2s))


class MiscDrift(unittest.TestCase):
    """R5: misc rebuilt from an old backup must not write old bytes over current ones."""

    def test_drift_only_in_the_boot_record_is_allowed(self):
        with tempfile.TemporaryDirectory() as d:
            old = ic.build_misc_image('a')
            pathlib.Path(d, 'misc.img').write_bytes(old)
            pathlib.Path(d, 'cur.img').write_bytes(ic.build_misc_image('b', old))
            ic.misc_drift_outside_record(os.path.join(d, 'misc.img'), os.path.join(d, 'cur.img'), d, SERIAL)
            changed = bytearray(old)
            changed[0x10] ^= 0xFF
            pathlib.Path(d, 'cur.img').write_bytes(bytes(changed))
            with self.assertRaises(techo5lib.Fail) as ctx:
                ic.misc_drift_outside_record(os.path.join(d, 'misc.img'), os.path.join(d, 'cur.img'), d, SERIAL)
            self.assertIn('changed outside its boot record', str(ctx.exception))

    def test_back_up_unit_stops_on_misc_drift_outside_the_record(self):
        with tempfile.TemporaryDirectory() as d:
            dev = {}
            for mtd, name, sz in ic.RAW_MTD_PARTITIONS:
                dev['/dev/' + mtd] = bytes([len(name)]) * sz
            names = {}
            for i, v in enumerate(ic.BACKUP_UBI_VOLUMES):
                sz = ic.VOLMAX[v]
                dev['/dev/ubi0_%d' % i] = ic.build_misc_image('a') if v == 'misc' else bytes([i]) * sz
                names[v] = '/dev/ubi0_%d' % i

            class Side:
                def verify_serial(self):
                    pass

                def precheck(self, what):
                    pass

                def mtd_dev(self, m):
                    return '/dev/' + m

                def misc_record_script(self, devp):
                    return 'MISC ' + devp

                def run(self, script, what, timeout):
                    if what == 'listing UBI volumes':
                        return ''.join('%s %s %d\n' % (names[v][5:], v, ic.VOLMAX[v]) for v in ic.BACKUP_UBI_VOLUMES)
                    if what == 'listing raw MTD partitions':
                        return ''.join('%s %s %d\n' % r for r in ic.RAW_MTD_PARTITIONS)
                    if script.startswith('MISC '):
                        return dev[script[5:]][0x360:0x368].hex()
                    for k in sorted(dev, key=len, reverse=True):
                        if k in script:
                            return ic.sha(dev[k]) + '\n'
                    raise AssertionError(script)

                def pull(self, devp, size, dest, label):
                    pathlib.Path(dest).write_bytes(dev[devp])
                    return ic.sha(dev[devp])

            backups = os.path.join(d, 'b')
            ic.back_up_unit(Side(), SERIAL, backups)
            # A record-only change (a TECHO5 slot switch) passes; a change elsewhere stops before any write.
            dev[names['misc']] = ic.build_misc_image('b', ic.build_misc_image('a'))
            with mock.patch.object(ic.time, 'strftime', return_value='20261219-000000'):
                ic.back_up_unit(Side(), SERIAL, backups)
            changed = bytearray(dev[names['misc']])
            changed[0x20] ^= 0x01
            dev[names['misc']] = bytes(changed)
            with mock.patch.object(ic.time, 'strftime', return_value='20261219-000001'):
                with self.assertRaises(techo5lib.Fail) as ctx:
                    ic.back_up_unit(Side(), SERIAL, backups)
            self.assertIn('changed outside its boot record', str(ctx.exception))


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
            '--ssh-key', h.ssh_pub, '--name', 'Office Pop', '--force', '--untested-route',
        ]

    def _stand_ins(self, flashed, events, window_state='access-loader', window_facts=None):
        class Ram:
            def __init__(self, exe='fastboot', expected_serial=None):
                self.serial = expected_serial or SERIAL
                self.last_facts = dict(window_facts or {})
                events.append(('ram', expected_serial))

            def load(self, access_bytes, expected_version, detect=False):
                events.append(('window', 'access' if detect else 'unit-access'))
                return window_state if detect else 'access-loader'

            def boot_ram_fit(self, fit_path):
                events.append(('boot_ram_fit',))

            def flash(self, vol, src):
                assert ic.back_up_unit_ro.called, 'flash before backup'
                raw = pathlib.Path(src).read_bytes() if isinstance(src, str) else bytes(src)
                flashed.append((vol, len(raw), ic.sha(raw)))
                events.append(('flash', vol))
                return len(raw), ic.sha(raw)

        class Unit(Ram):
            def verify_session(self, expected_version):
                assert expected_version, 'no expected version'
                self.expected_version = expected_version
                self.last_facts = {'current-slot': 'a', 'version-bootloader': expected_version}
                events.append(('unit-session', self.serial, expected_version))

            def reach(self, expected_version, access_bytes=None):
                events.append(('reach', 'window' if access_bytes is not None else 'owner'))
                self.verify_session(expected_version)
        return Ram, Unit

    @contextlib.contextmanager
    def _main(self, det, window_state='access-loader', window_facts=None):
        events = []
        with self.h._patched_env() as (flashed, verified, pushed, _):
            ram, unit = self._stand_ins(flashed, events, window_state, window_facts)
            stub_verify = ic.verify_written_ro

            def verify(*args):
                events.append(('verify', args[5]))
                return stub_verify(*args)
            with mock.patch.object(ic, 'probe_unit', return_value=det), \
                    mock.patch.object(ic, 'RamLoader', ram), \
                    mock.patch.object(ic, 'UnitFastboot', unit), \
                    mock.patch.object(ic, 'verify_written_ro', side_effect=verify), \
                    mock.patch.object(ic, 'typed_confirm', return_value=True):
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
            (ic.detection('unlocked', serial=SERIAL, facts=facts_of('unlocked-factory')), 'path (a)'),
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

    def test_real_dry_run_probe_changes_no_privilege_and_bad_input_stops_before_any_probe(self):
        """R8: main --dry-run with the real probe_unit, even with --adb-root, sends no su, no adb root and
        no wait-for-device; and invalid input stops before anything is asked of a unit."""
        h = self.h
        real_probe = ic.probe_unit
        calls = []
        replies = dict(ProbeUnit.BASE)
        replies[('-s', SERIAL, 'shell', 'id -u')] = '2000'
        replies[('-s', SERIAL, 'shell', "su -c 'id -u'")] = '0'

        def fake(exe, args, timeout=20):
            calls.append(' '.join((exe,) + tuple(args)))
            return '' if exe == 'fastboot' else replies.get(tuple(args))
        with self._main(ic.detection('none')):
            with mock.patch.object(ic, 'probe_unit', real_probe), mock.patch.object(ic, '_adb_out', side_effect=fake):
                ic.main(h._base_args() + ['--ro-fit', h.ro_fit, '--boot-fit', h.boot_fit, '--rootfs', h.rootfs,
                                          '--dry-run', '--adb-root'])
                self.assertTrue(calls)
                self.assertFalse(any('su -c' in c or c.endswith(' root') or 'wait-for-device' in c for c in calls),
                                 calls)
                calls.clear()
                with self.assertRaises(techo5lib.Fail):
                    ic.main(h._base_args() + ['--ro-fit', h.ro_fit, '--rootfs', os.path.join(h.d, 'missing.tar.gz'),
                                              '--dry-run'])
                self.assertEqual(calls, [])

    def test_path_a_pins_the_detected_unit_and_version(self):
        """R1, P3-2: the sessions are bound to the serial and version found at detection."""
        det = ic.detection('unlocked', serial=SERIAL, facts=facts_of('unlocked-factory'))
        with self._main(det) as (_, _, _, events):
            ic.main(self._install_args())
        sessions = [e for e in events if e[0] == 'unit-session']
        self.assertTrue(sessions)
        self.assertTrue(all(e[1] == SERIAL and e[2] == VER_FACTORY for e in sessions), sessions)

        # The real UnitFastboot with another unit on USB than the one detected: no backup, no write.
        run_fb, sent = fake_fastboot([(SERIAL_TWO, RECORDED['unlocked-factory'])])
        with self.h._patched_env() as (flashed, verified, _, _):
            with mock.patch.object(ic, 'probe_unit', return_value=det), \
                    mock.patch.object(REAL_RAMLOADER, '_run_fb', run_fb), \
                    mock.patch.object(ic, 'typed_confirm', return_value=True), \
                    mock.patch.object(ic, 'find_pop_fastboot_usb', return_value=[SERIAL_TWO]):
                with self.assertRaises(techo5lib.Fail) as ctx:
                    ic.main(self._install_args())
                self.assertFalse(ic.back_up_unit_ro.called)
        self.assertIn('changed across phases', str(ctx.exception))
        self.assertEqual((flashed, verified), ([], []))
        self.assertFalse(any(a[0] in ('flash', 'boot') for a in sent))

    def test_path_a_selects_slot_b_only_after_the_read_back(self):
        """R6: boot_b, tee2, uboot_b, then a read-only read-back with misc still on A, then misc in a
        session of its own and the read-back again."""
        det = ic.detection('unlocked', serial=SERIAL, facts=facts_of('unlocked-factory'))
        with self._main(det) as (flashed, verified, pushed, events):
            ic.main(self._install_args())
        self.assertEqual([v for v, _, _ in flashed], ['boot_b', 'tee2', 'uboot_b', 'misc'])
        order = [e for e in events if e[0] in ('flash', 'verify', 'reach')]
        self.assertEqual(order, [
            ('reach', 'owner'), ('flash', 'boot_b'), ('flash', 'tee2'), ('flash', 'uboot_b'),
            ('verify', ic.MISC_RECORD_A_DEFAULT.hex()),
            ('reach', 'owner'), ('flash', 'misc'), ('verify', ic.MISC_RECORD_B.hex()),
        ])
        self.assertEqual(sorted(verified[-1][3]), ['boot_b', 'misc', 'tee2', 'uboot_b'])
        self.assertEqual(pushed, [('slot_a_and_b', tc.TEST_IP, 'Office Pop')])

    def test_path_a_on_the_newer_boot_chain_stops_after_the_backup(self):
        det = ic.detection('unlocked', serial=SERIAL, facts=facts_of('unlocked-newer'))
        with self._main(det) as (flashed, verified, _, events):
            bdir = os.path.join(self.h.backups, SERIAL)
            for name in ('brhgptlk_0', 'brhgptlk_1'):
                p = os.path.join(bdir, name + '.img')
                raw = pathlib.Path(p).read_bytes()
                pathlib.Path(p).write_bytes(raw[:-32] + b'fdt_check_range fail !'.ljust(32, b'\xff'))
            with self.assertRaises(techo5lib.Fail) as ctx:
                ic.main(self._install_args())
            self.assertTrue(ic.back_up_unit_ro.called)
        self.assertIn('newer boot chain', str(ctx.exception))
        self.assertEqual((flashed, verified), ([], []))

    def test_window_landing_in_unlocked_fastboot_goes_on_as_path_a_with_its_version(self):
        with self._main(ic.detection('none'), 'unlocked', facts_of('unlocked-factory')) as (flashed, verified, _, ev):
            ic.main(self._install_args())
        self.assertIn(('window', 'access'), ev)
        self.assertIn(('reach', 'window'), ev)
        self.assertNotIn(('window', 'unit-access'), ev)
        sessions = [e for e in ev if e[0] == 'unit-session']
        self.assertTrue(sessions and all(e[2] == VER_FACTORY for e in sessions), sessions)
        self.assertEqual([v for v, _, _ in flashed], ['boot_b', 'tee2', 'uboot_b', 'misc'])
        self.assertEqual(len(verified), 2)

    def test_window_landing_in_locked_fastboot_stops_with_nothing_written(self):
        for state, name in (('locked', 'issue141-locked'), ('locked-factory', 'locked-factory'),
                            ('techo5-uboot', 'techo5-uboot')):
            with self._main(ic.detection('none'), state, facts_of(name)) as (flashed, verified, _, events):
                with self.assertRaises(techo5lib.Fail) as ctx:
                    ic.main(self._install_args())
                self.assertFalse(ic.back_up_unit_ro.called)
            self.assertIn('Nothing was written', str(ctx.exception), state)
            self.assertEqual((flashed, verified), ([], []), state)
            self.assertEqual([e for e in events if e[0] != 'ram'], [('window', 'access')], state)

    def test_path_c_unchanged(self):
        with self._main(ic.detection('none')) as (flashed, verified, _, events):
            ic.main(self._install_args())
        self.assertIn(('window', 'access'), events)
        self.assertIn(('window', 'unit-access'), events)
        self.assertEqual([v for v, _, _ in flashed], ['boot_b', 'tee2', 'uboot_b', 'misc'])
        self.assertEqual(len(verified), 1)

    def _fireos(self, bl2_newer=False, slots=None):
        h = self.h
        written, events = [], []
        bdir = os.path.join(h.backups, SERIAL)
        slot_answers = list(slots or [])

        class Side:
            def __init__(self, root, serial):
                events.append(('side', root.mode, serial))

            def verify_serial(self):
                pass

            def check_ready(self, writing):
                events.append(('ready', writing))

            def running_slot(self):
                return slot_answers.pop(0) if slot_answers else '_a'

            def stop_updaters(self):
                events.append(('stop_updaters',))

            def claim(self):
                events.append(('claim',))

            def release(self):
                events.append(('release',))

            def write_volume(self, vol, src):
                assert ('backup',) in events, 'write before backup'
                raw = pathlib.Path(src).read_bytes() if isinstance(src, str) else bytes(src)
                written.append(vol)
                events.append(('write', vol))
                return len(raw), ic.sha(raw)

        def fake_backup(side, serial, backups_root, require_existing_stock=False, allow_misc_drift=False,
                        current_misc_out=None):
            events.append(('backup',))
            if bl2_newer:
                for name in ('brhgptlk_0', 'brhgptlk_1'):
                    p = os.path.join(bdir, name + '.img')
                    pathlib.Path(p).write_bytes(
                        pathlib.Path(p).read_bytes()[:-32] + b'fdt_check_range fail !'.ljust(32, b'\xff'))
            return bdir, ic.backup_complete(bdir) or {}, ic.MISC_RECORD_A_DEFAULT.hex()

        def fake_verify(side, backup_sums, misc_rec, meta, what='final'):
            events.append(('verify', misc_rec, tuple(sorted(meta))))

        def fake_finish(*args):
            events.append(('finish',))
        return written, events, Side, fake_backup, fake_verify, fake_finish

    @contextlib.contextmanager
    def _fireos_main(self, det, **kw):
        written, events, side, fb, fv, ff = self._fireos(**kw)
        with self._main(det) as (flashed, verified, _, ev2):
            with mock.patch.object(ic, 'FireOsSide', side), \
                    mock.patch.object(ic, 'back_up_unit', side_effect=fb), \
                    mock.patch.object(ic, 'verify_written_fireos', side_effect=fv), \
                    mock.patch.object(ic, 'finish_install', side_effect=ff):
                yield written, events, flashed, verified

    def test_path_b_checks_again_before_misc_and_verifies_after(self):
        det = ic.detection('rooted', serial=SERIAL, root='su')
        with self._fireos_main(det) as (written, events, flashed, verified):
            ic.main(self._install_args())
        self.assertEqual(written, ['boot_b', 'tee2', 'uboot_b', 'misc'])
        A, B = ic.MISC_RECORD_A_DEFAULT.hex(), ic.MISC_RECORD_B.hex()
        self.assertEqual(events, [
            ('side', 'su', SERIAL), ('ready', True), ('claim',), ('backup',), ('stop_updaters',),
            ('write', 'boot_b'), ('write', 'tee2'), ('write', 'uboot_b'), ('stop_updaters',),
            ('verify', A, ('boot_b', 'misc', 'tee2', 'uboot_b')),
            ('write', 'misc'),
            ('verify', B, ('boot_b', 'misc', 'tee2', 'uboot_b')),
            ('release',),
            ('finish',),
        ])
        self.assertEqual((flashed, verified), ([], []))

    def test_path_b_refusals_write_nothing_or_never_misc(self):
        det = ic.detection('rooted', serial=SERIAL, root='adbd')
        with self._fireos_main(det, bl2_newer=True) as (written, _, _, _):
            with self.assertRaises(techo5lib.Fail) as ctx:
                ic.main(self._install_args())
        self.assertIn('newer boot chain', str(ctx.exception))
        self.assertEqual(written, [])

        # Fire OS reporting another slot just before misc: misc is never written.
        with self._fireos_main(det, slots=['_a', '_a', '_b']) as (written, _, _, _):
            with self.assertRaises(techo5lib.Fail):
                ic.main(self._install_args())
        self.assertEqual(written, ['boot_b', 'tee2', 'uboot_b'])

        # Round 2 P1-2: another slot right after the backup, before the first write: nothing is written.
        with self._fireos_main(det, slots=['_a', '_b']) as (written, _, _, _):
            with self.assertRaises(techo5lib.Fail) as ctx:
                ic.main(self._install_args())
        self.assertEqual(written, [])
        self.assertIn('nothing was written', str(ctx.exception))

        h = self.h
        with self._main(det):
            with self.assertRaises(techo5lib.Fail):
                ic.main(h._base_args() + ['--ro-fit', h.ro_fit, '--wifi', 'TestNet', '--wifi-passphrase-file',
                                          h.pw_file, '--ssh-key', h.ssh_pub, '--select-a'])


class FireOsShellOnFixtures(unittest.TestCase):
    """FireOsSide's own shell (precheck, VOL_FUNCS_SH, od-based misc read, detached ubiupdatevol, read-back
    and the checks before and after misc) run with sh against a fixture /sys and /dev, as a rooted Fire
    OS would run it. In su mode, root and adb's shell user are told apart (R9)."""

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
        pathlib.Path(self.sys, 'class', 'mtd', 'mtd7', 'name').write_text('ubi0\n')
        self.raw = {}
        for mtd, name, _ in ic.RAW_MTD_PARTITIONS:
            p = os.path.join(self.dev, mtd)
            pathlib.Path(p).write_bytes(name.encode() * 4)
            self.raw[mtd] = p
        self.ebs = {}
        os.makedirs(os.path.join(self.sys, 'class', 'ubi', 'ubi0'))
        pathlib.Path(self.sys, 'class', 'ubi', 'ubi0', 'mtd_num').write_text('7\n')
        for n, (vol, ebs) in enumerate(self.VOLS):
            v = os.path.join(self.sys, 'class', 'ubi', 'ubi0', 'ubi0_%d' % n)
            os.makedirs(v)
            for k, val in (('name', vol), ('usable_eb_size', '4'), ('reserved_ebs', str(ebs)),
                           ('upd_marker', '0'), ('corrupted', '0')):
                pathlib.Path(v, k).write_text(val + '\n')
            pathlib.Path(self.dev, 'ubi0_%d' % n).write_bytes(b'\x00' * (4 * ebs))
            self.ebs[vol] = 4 * ebs
        pathlib.Path(self.dev, 'ubi0_3').write_bytes(ic.build_misc_image('a')[:1200])
        pathlib.Path(self.dev, 'ubi0_4').write_bytes(b'UA' + b'\xff' * 14)
        pathlib.Path(self.dev, 'ubi0_5').write_bytes(b'T1' + b'\xff' * 14)
        # A /proc of the fixture's own: a fixed boot ID, and a <pid>/comm entry for every fake writer while
        # it runs, so the 'nothing is writing' proof never sees the host's processes.
        self.proc = os.path.join(self.d, 'proc')
        os.makedirs(os.path.join(self.proc, 'sys', 'kernel', 'random'))
        self.boot_id = '11111111-2222-3333-4444-555555555555'
        pathlib.Path(self.proc, 'sys', 'kernel', 'random', 'boot_id').write_text(self.boot_id + '\n')
        pathlib.Path(self.proc, 'uptime').write_text('2000.00 4000.00\n')
        # One ordinary process, as the real /proc always has at least the reading shell.
        os.makedirs(os.path.join(self.proc, '1'))
        pathlib.Path(self.proc, '1', 'comm').write_text('init\n')
        self.upd_rc = os.path.join(self.d, 'upd_rc')
        pathlib.Path(self.upd_rc).write_text('0')
        upd = os.path.join(self.bin, 'ubiupdatevol')
        pathlib.Path(upd).write_text(
            '#!/bin/sh\nset -e\nmkdir -p "$T5_PROC/$$" && echo ubiupdatevol > "$T5_PROC/$$/comm"\n'
            'trap \'rm -rf "$T5_PROC/$$"\' EXIT\n[ "$(cat %s)" = 0 ] || exit 3\n'
            'dst="$T5_DEV/${1##*/}"\nn=$(cat "$T5_SYS/class/ubi/ubi0/${1##*/}/reserved_ebs")\n'
            'cat "$2" > "$dst"\nsz=$(wc -c < "$2")\n'
            'head -c $(( n * 4 - sz )) /dev/zero | tr "\\000" "\\377" >> "$dst"\n' % self.upd_rc)
        os.chmod(upd, 0o755)
        test = self
        self.calls = []

        class LocalRoot:
            serial = SERIAL

            def __init__(self, mode):
                self.mode = mode
                self.owner = {}

            def _sh(self, script, what, who):
                test.calls.append((who, script))
                env = dict(os.environ, T5_SYS=test.sys, T5_DEV=test.dev, T5_PROC=test.proc,
                           PATH=test.bin + ':' + os.environ['PATH'])
                script_run = script.replace('getprop ro.serialno', 'echo ' + SERIAL)
                r = subprocess.run(['sh', '-e', '-c', script_run], env=env, capture_output=True, text=True)
                if r.returncode != 0:
                    techo5lib.fail('%s failed on the Pop (%s)' % (what, r.stderr.strip()))
                if 'mkdir -p ' in script:
                    self.owner[script.split('mkdir -p ')[1].split()[0]] = who
                return r.stdout

            def run(self, script, what='x', timeout=0, detached=False):
                return self._sh(script, what, 'root')

            def run_plain(self, script, what='x', timeout=0):
                return self._sh(script, what, 'root' if self.mode == 'adbd' else 'shell')

            def push(self, local, remote, timeout=0):
                # adb push runs as adbd's user: root with adbd root, the shell user with su. A 0700 folder
                # made by root cannot be entered by the shell user.
                pusher = 'root' if self.mode == 'adbd' else 'shell'
                if pusher == 'shell' and self.owner.get(os.path.dirname(remote)) != 'shell':
                    techo5lib.fail('adb push to %s failed: Permission denied' % remote)
                shutil.copyfile(local, remote)
        self.LocalRoot = LocalRoot
        self.addCleanup(self._kill_writers)
        self.side = self._side('adbd')
        self.side.claim()

    def _kill_writers(self):
        """Stop every fake writer this test started (their pids are under the fixture /proc)."""
        for entry in os.listdir(self.proc) if os.path.isdir(self.proc) else ():
            if not entry.isdigit():
                continue
            with contextlib.suppress(OSError):
                # Only a process that really is one of this fixture's fake writers.
                cmd = pathlib.Path('/proc', entry, 'cmdline').read_bytes()
                if self.bin.encode() in cmd:
                    os.kill(int(entry), 9)

    def _side(self, mode, stage='stage'):
        s = ic.FireOsSide(self.LocalRoot(mode), SERIAL)
        s.stage = os.path.join(self.d, stage)
        s.claim_dir = os.path.join(self.d, 'claim')
        s.all_stages = [os.path.join(self.d, 'stage'), os.path.join(self.d, 'stage-su')]
        s.nodes = dict(self.raw)
        s.poll_s = 0.05
        return s

    def _write_three(self):
        meta = {}
        for vol, data in (('boot_b', b'BOOTB-IMG'), ('tee2', b'T5C'), ('uboot_b', b'UB')):
            with mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, **{vol: self.ebs[vol]})):
                meta[vol] = self.side.write_volume(vol, data)
        return meta

    def _sums(self):
        sums = {name + '.img': ic.sha_file(self.raw[mtd]) for mtd, name, _ in ic.RAW_MTD_PARTITIONS}
        sums['uboot_a.img'] = ic.sha(b'UA')
        sums['tee1.img'] = ic.sha(b'T1')
        return sums

    def _flag(self, vol_index, name, value):
        pathlib.Path(self.sys, 'class', 'ubi', 'ubi0', 'ubi0_%d' % vol_index, name).write_text(value + '\n')

    def test_write_check_before_misc_then_misc_then_final_check(self):
        meta = self._write_three()
        self.assertFalse(os.path.exists(self.side.stage))
        sums = self._sums()
        with mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, misc=self.ebs['misc'], uboot_a=2, tee1=2)):
            ic.verify_written_fireos(self.side, sums, ic.MISC_RECORD_A_DEFAULT.hex(), meta)
            meta['misc'] = self.side.write_volume('misc', ic.build_misc_image('b')[:1200])
            ic.verify_written_fireos(self.side, sums, ic.MISC_RECORD_B.hex(), meta)
            with self.assertRaises(techo5lib.Fail):
                ic.verify_written_fireos(self.side, sums, ic.MISC_RECORD_A_DEFAULT.hex(), meta)
            pathlib.Path(self.raw['mtd3']).write_bytes(b'changed')
            with self.assertRaises(techo5lib.Fail):
                ic.verify_written_fireos(self.side, sums, ic.MISC_RECORD_B.hex(), meta)
        # ubiupdatevol ran apart from the adb session (P2-2).
        self.assertTrue(any('nohup setsid sh -c' in s for _, s in self.calls))

    def test_corrupted_protected_volume_stops_before_any_write_and_before_misc(self):
        """R2: a corrupted (or mid-update) uboot_a is caught by the precheck that starts the backup, and a
        volume corrupted after the first writes is caught by the check before misc, so misc is never
        written."""
        for flag in ('corrupted', 'upd_marker'):
            self._flag(4, flag, '1')
            with self.assertRaises(techo5lib.Fail) as ctx:
                self.side.precheck('RO pre-backup check')
            self.assertIn('uboot_a', str(ctx.exception))
            self._flag(4, flag, '0')
        misc_before = pathlib.Path(self.dev, 'ubi0_3').read_bytes()
        meta = self._write_three()
        self._flag(4, 'corrupted', '1')
        with mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, uboot_a=2, tee1=2)):
            with self.assertRaises(techo5lib.Fail):
                ic.verify_written_fireos(self.side, self._sums(), ic.MISC_RECORD_A_DEFAULT.hex(), meta,
                                         what='check before writing misc')
        self.assertEqual(pathlib.Path(self.dev, 'ubi0_3').read_bytes(), misc_before)

    def test_ecc_failure_and_ubi_parent_are_checked_before_and_after(self):
        """R4: an ECC failure on mtd7 (ubi0's own partition), ubi0 attached elsewhere, or mtd7 not ubi0
        fails the precheck and the final check; the final check ends with the precheck again."""
        meta = self._write_three()
        sums = self._sums()
        for path, bad in ((('class', 'mtd', 'mtd7', 'ecc_failures'), '1'), (('class', 'ubi', 'ubi0', 'mtd_num'), '6'),
                          (('class', 'mtd', 'mtd7', 'name'), 'userdata')):
            p = pathlib.Path(self.sys, *path)
            good = p.read_text()
            p.write_text(bad + '\n')
            with self.assertRaises(techo5lib.Fail, msg=path):
                self.side.precheck('RO pre-backup check')
            with mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, uboot_a=2, tee1=2)):
                with self.assertRaises(techo5lib.Fail, msg=path):
                    ic.verify_written_fireos(self.side, sums, ic.MISC_RECORD_A_DEFAULT.hex(), meta)
            p.write_text(good)
        script = ic._fireos_check_script(self.side, sums, ic.MISC_RECORD_A_DEFAULT.hex(), meta)
        self.assertTrue(script.rstrip().endswith('echo FIREOS-VERIFY-PASS'))
        self.assertGreater(script.rindex('ecc_failures'), script.rindex('vol_check '))

    def test_su_stage_belongs_to_the_adb_user_and_hides_the_image(self):
        """R9: with su, root and adb's shell user differ. The folder adb push writes into is made by the
        shell user (0700), the staged image is made 0600 before anything reads it, and the folder is
        removed afterwards."""
        self.side.release()
        side = self._side('su')
        side.claim()
        self.side = side
        seen = {}
        orig_push = side.root.push

        def push(local, remote, timeout=0):
            orig_push(local, remote, timeout)
            seen['folder_mode'] = os.stat(os.path.dirname(remote)).st_mode & 0o777

        side.root.push = push
        orig_run = side.run

        def run(script, what, timeout):
            if what == 'hashing staged boot_b':
                seen['file_mode'] = os.stat(os.path.join(side.stage, 'boot_b.img')).st_mode & 0o777
            return orig_run(script, what, timeout)
        side.run = run
        with mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, boot_b=self.ebs['boot_b'])):
            side.write_volume('boot_b', b'BOOTB-IMG')
        self.assertEqual(seen, {'folder_mode': 0o700, 'file_mode': 0o600})
        self.assertFalse(os.path.exists(side.stage))
        self.assertIn(('shell', 'rm -rf %s && mkdir -p %s && chmod 700 %s' % ((side.stage,) * 3)), self.calls)

        # Had root made the folder, adb push as the shell user would be refused: the model holds.
        side.root.owner[side.stage] = 'root'
        os.makedirs(side.stage)
        with self.assertRaises(techo5lib.Fail):
            orig_push(__file__, os.path.join(side.stage, 'x'))

    def test_write_failures_say_what_was_written_and_cleanup_never_hides_them(self):
        """P2-2 / P3-4: a failed ubiupdatevol says whether misc was written; a failing cleanup keeps the
        original error."""
        pathlib.Path(self.upd_rc).write_text('1')
        with mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, boot_b=self.ebs['boot_b'])):
            with self.assertRaises(techo5lib.Fail) as ctx:
                self.side.write_volume('boot_b', b'BOOTB-IMG')
        self.assertIn('misc was not written', str(ctx.exception))
        self.assertIn('exited', str(ctx.exception))
        with mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, misc=self.ebs['misc'])):
            with self.assertRaises(techo5lib.Fail) as ctx:
                self.side.write_volume('misc', ic.build_misc_image('b')[:1200])
        self.assertIn('do NOT restart', str(ctx.exception))

        orig_run = self.side.root.run

        def run(script, what='x', timeout=0, detached=False):
            if script.startswith('rm -rf ') and '&&' not in script:
                techo5lib.fail('adb: device offline')
            return orig_run(script, what, timeout, detached)
        self.side.root.run = run
        with mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, boot_b=self.ebs['boot_b'])):
            with self.assertRaises(techo5lib.Fail) as ctx:
                self.side.write_volume('boot_b', b'BOOTB-IMG')
        self.assertIn('exited', str(ctx.exception))
        self.assertNotIn('device offline', str(ctx.exception))

    def test_staged_copy_that_differs_is_never_written(self):
        before = pathlib.Path(self.dev, 'ubi0_0').read_bytes()
        self.side.root.push = lambda local, remote, timeout=0: pathlib.Path(remote).write_bytes(b'tampered')
        with mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, boot_b=self.ebs['boot_b'])):
            with self.assertRaises(techo5lib.Fail):
                self.side.write_volume('boot_b', b'BOOTB-IMG')
        self.assertEqual(pathlib.Path(self.dev, 'ubi0_0').read_bytes(), before)

    def test_misc_record_script(self):
        rec = self.side.run(self.side.misc_record_script(os.path.join(self.dev, 'ubi0_3')), 'misc', 20).strip()
        self.assertEqual(rec, ic.MISC_RECORD_A_DEFAULT.hex())
        self.assertTrue(ic.misc_record_selects_a(rec))
        self.assertFalse(ic.misc_record_selects_a(ic.MISC_RECORD_B.hex()))


class FireOsReadyAndUpdaters(unittest.TestCase):
    """check_ready asks for write tools only when writing (P3-3) and refuses a device-tree serial that is
    not the adb serial before writing (P3-6); stop_updaters stops update/OTA services or refuses (P2-3)."""

    NODES = ''.join('mtd%d /dev/mtd%d\n' % (i, i) for i in range(7))

    def _side(self, answers):
        scripts = []

        class Root:
            mode = 'adbd'
            serial = SERIAL

            def run(self, script, what='x', timeout=0, detached=False):
                scripts.append(script)
                for key, out in answers:
                    if key in script:
                        return out() if callable(out) else out
                return ''
        side = ic.FireOsSide(Root(), SERIAL)
        side.poll_s = 0
        return side, scripts

    def test_check_ready_tools_and_device_tree_serial(self):
        ok = 'DEV=churro\nSLOT=_a\nDTSER=%s\n' % SERIAL
        side, scripts = self._side([('DTSER=', ok), ('for i in 0 1', self.NODES)])
        side.check_ready(writing=False)
        self.assertNotIn('ubiupdatevol', scripts[0])
        side, scripts = self._side([('DTSER=', ok), ('for i in 0 1', self.NODES)])
        side.check_ready(writing=True)
        self.assertIn('ubiupdatevol', scripts[0])

        other = 'DEV=churro\nSLOT=_a\nDTSER=%s\n' % SERIAL_TWO
        side, _ = self._side([('DTSER=', other), ('for i in 0 1', self.NODES)])
        side.check_ready(writing=False)
        side, _ = self._side([('DTSER=', other), ('for i in 0 1', self.NODES)])
        with self.assertRaises(techo5lib.Fail):
            side.check_ready(writing=True)
        side, _ = self._side([('DTSER=', 'DEV=churro\nSLOT=_b\nDTSER=%s\n' % SERIAL), ('for i in 0 1', self.NODES)])
        with self.assertRaises(techo5lib.Fail):
            side.check_ready(writing=False)

    def test_updaters_stop_by_exact_name_on_a_sample_getprop(self):
        """Round 2 P1-3 and P2: the exact services are read with `getprop init.svc.<name>` through a real
        sh and a getprop that serves sample output; look-alikes (rotationd, iotad, vendor.qotacore) are
        never touched; a failing getprop or an unclear state stops the run; a service that will not stop
        stops the run."""
        with tempfile.TemporaryDirectory() as d:
            props = os.path.join(d, 'props')
            stops = os.path.join(d, 'stops')
            gp = os.path.join(d, 'getprop')
            sp = os.path.join(d, 'setprop')
            pathlib.Path(gp).write_text(
                '#!/bin/sh\n[ -e %s.fail ] && exit 1\n'
                'sed -n "s/^\\[$1\\]: \\[\\(.*\\)\\]$/\\1/p" %s\n' % (props, props))
            pathlib.Path(sp).write_text(
                '#!/bin/sh\necho "$2" >> %s\n'
                '[ -e %s.sticky ] || sed -i "s/^\\[init.svc.$2\\]: \\[running\\]/[init.svc.$2]: [stopped]/" %s\n'
                % (stops, props, props))
            os.chmod(gp, 0o755)
            os.chmod(sp, 0o755)

            class Root:
                mode = 'adbd'
                serial = SERIAL

                def run(self, script, what='x', timeout=0, detached=False):
                    env = dict(os.environ, PATH=d + ':' + os.environ['PATH'])
                    r = subprocess.run(['sh', '-e', '-c', script], env=env, capture_output=True, text=True)
                    if r.returncode != 0:
                        techo5lib.fail('%s failed on the Pop' % what)
                    return r.stdout

            sample = ('[init.svc.update_engine]: [running]\n[init.svc.update_verifier]: [stopped]\n'
                      '[init.svc.rotationd]: [running]\n[init.svc.iotad]: [running]\n'
                      '[init.svc.vendor.qotacore]: [running]\n[ro.serialno]: [%s]\n' % SERIAL)

            def side_for(text):
                pathlib.Path(props).write_text(text)
                for extra in (stops, props + '.fail', props + '.sticky'):
                    if os.path.exists(extra):
                        os.remove(extra)
                side = ic.FireOsSide(Root(), SERIAL)
                side.poll_s = 0
                return side

            side = side_for(sample)
            side.stop_updaters()
            self.assertEqual(pathlib.Path(stops).read_text().split(), ['update_engine'])
            self.assertIn('[init.svc.rotationd]: [running]', pathlib.Path(props).read_text())
            self.assertIn('[init.svc.vendor.qotacore]: [running]', pathlib.Path(props).read_text())

            side = side_for('[ro.serialno]: [x]\n')
            side.stop_updaters()
            self.assertFalse(os.path.exists(stops))

            side = side_for(sample)
            pathlib.Path(props + '.fail').write_text('')
            with self.assertRaises(techo5lib.Fail):
                side.stop_updaters()

            side = side_for('[init.svc.update_engine]: [weird]\n')
            with self.assertRaises(techo5lib.Fail):
                side.stop_updaters()

            side = side_for(sample)
            pathlib.Path(props + '.sticky').write_text('')
            with self.assertRaises(techo5lib.Fail) as ctx:
                side.stop_updaters()
            self.assertIn('still running', str(ctx.exception))


def mark_newer_chain(bdir):
    """Give a seeded backup the newer BL2 and rewrite its SHA256SUMS so it stays a complete backup."""
    for name in ('brhgptlk_0', 'brhgptlk_1'):
        p = os.path.join(bdir, name + '.img')
        raw = pathlib.Path(p).read_bytes()
        pathlib.Path(p).write_bytes(raw[:-32] + b'fdt_check_range fail !'.ljust(32, b'\xff'))
    sums = {}
    for f in sorted(os.listdir(bdir)):
        if f.endswith('.img') and '-' not in f:
            sums[f] = ic.sha_file(os.path.join(bdir, f))
    os.remove(os.path.join(bdir, 'SHA256SUMS'))
    ic.write_private_exclusive(bdir, 'SHA256SUMS', ''.join('%s  %s\n' % (sums[k], k) for k in sorted(sums)))
    return sums


class RoundTwo(unittest.TestCase):
    """Round-2 findings, each reproduced and shown fixed."""

    setUp = MainPaths.setUp
    _install_args = MainPaths._install_args
    _stand_ins = MainPaths._stand_ins
    _main = MainPaths._main
    _fireos = MainPaths._fireos
    _fireos_main = MainPaths._fireos_main

    def _patched(self, det, live=None):
        """The mocked flow with the real UnitFastboot class replaced by a stand-in that records flashes."""
        events = []
        stack = contextlib.ExitStack()
        flashed, verified, pushed, wiped = stack.enter_context(self.h._patched_env(live_misc_rec=live))
        ram, unit = self._stand_ins(flashed, events)
        stack.enter_context(mock.patch.object(ic, 'probe_unit', return_value=det))
        stack.enter_context(mock.patch.object(ic, 'RamLoader', ram))
        stack.enter_context(mock.patch.object(ic, 'UnitFastboot', unit))
        stack.enter_context(mock.patch.object(ic, 'typed_confirm', return_value=True))
        return stack, flashed, verified, wiped, events

    def _mode_args(self, *mode):
        h = self.h
        return h._base_args() + ['--ro-fit', h.ro_fit, '--boot-fit', h.boot_fit, '--wifi', 'TestNet',
                                 '--wifi-passphrase-file', h.pw_file, '--ssh-key', h.ssh_pub, '--force',
                                 '--untested-route'] + list(mode)

    def test_p1_1_newer_chain_refused_in_every_mode_before_any_write_or_wipe(self):
        det = ic.detection('unlocked', serial=SERIAL, facts=facts_of('unlocked-newer'))
        pdir = ic.unit_private_dir(self.h.work, SERIAL)
        priv_hk, _ = ic.make_dropbear_ed25519_host_key(b'\x78' * 32)
        if not os.path.exists(os.path.join(pdir, 'dropbear_ed25519_host_key')):
            ic.write_private_exclusive(pdir, 'dropbear_ed25519_host_key', priv_hk)
        for mode, live in ((['--select-a'], None), (['--restore'], None),
                           (['--restore', '--wipe-userdata'], ic.MISC_RECORD_B), (['--update-kernel'], ic.MISC_RECORD_B)):
            stack, flashed, verified, wiped, _ = self._patched(det, live)
            with stack:
                sums = mark_newer_chain(os.path.join(self.h.backups, SERIAL))
                ic.back_up_unit_ro.return_value = (os.path.join(self.h.backups, SERIAL), sums,
                                                   (live or ic.MISC_RECORD_A_DEFAULT).hex())
                with self.assertRaises(techo5lib.Fail) as ctx:
                    ic.main(self._mode_args(*mode))
                self.assertTrue(ic.back_up_unit_ro.called, mode)
            self.assertIn('newer boot chain', str(ctx.exception), mode)
            self.assertEqual((flashed, verified, wiped), ([], [], []), mode)

    def test_p1_2_a_write_session_that_reports_slot_b_never_flashes(self):
        run_fb, sent = fake_fastboot([(SERIAL, RECORDED['unlocked-factory'])])
        u = ic.UnitFastboot('fastboot', expected_serial=SERIAL)
        with mock.patch.object(REAL_RAMLOADER, '_run_fb', run_fb), \
                mock.patch.object(ic, 'find_pop_fastboot_usb', return_value=[SERIAL]):
            u.verify_session(VER_FACTORY)
        u.require_slot_a = True
        now_b = answers_of('unlocked-factory', **{'current-slot': 'current-slot: b\nFinished.'})
        run_fb2, sent2 = fake_fastboot([(SERIAL, now_b)])
        with mock.patch.object(REAL_RAMLOADER, '_run_fb', run_fb2), \
                mock.patch.object(ic, 'find_pop_fastboot_usb', return_value=[SERIAL]):
            with self.assertRaises(techo5lib.Fail) as ctx:
                u.flash('boot_b', b'\x01' * 4096)
            self.assertIn("current-slot 'b'", str(ctx.exception))
            self.assertFalse(any(a[0] == 'flash' for a in sent2))
            # current-slot not reported at all is not slot A either.
            no_slot = answers_of('unlocked-factory', **{'current-slot': 'getvar:current-slot ' + NI})
            run_fb3, sent3 = fake_fastboot([(SERIAL, no_slot)])
            with mock.patch.object(REAL_RAMLOADER, '_run_fb', run_fb3):
                with self.assertRaises(techo5lib.Fail):
                    u.flash('boot_b', b'\x01' * 4096)
            self.assertFalse(any(a[0] == 'flash' for a in sent3))
        # Slot a: the flash goes ahead.
        run_fb4, sent4 = fake_fastboot([(SERIAL, RECORDED['unlocked-factory'])])
        with mock.patch.object(REAL_RAMLOADER, '_run_fb', run_fb4), \
                mock.patch.object(ic, 'find_pop_fastboot_usb', return_value=[SERIAL]):
            u.flash('boot_b', b'\x01' * 4096)
        self.assertTrue(any(a[0] == 'flash' for a in sent4))

    def test_p2_1_only_not_implemented_reads_as_absent(self):
        with self.assertRaises(techo5lib.Fail):
            facts_of('unlocked-factory', unlock_status="getvar:unlock_status FAILED (remote: 'Value not set')")
        with self.assertRaises(techo5lib.Fail):
            facts_of('unlocked-factory', t5="getvar:t5 FAILED (remote: 'unknown command')")
        # The two display-only variables become None instead of stopping (round 2 P3-b).
        f = facts_of('unlocked-factory', secure="getvar:secure FAILED (remote: 'Value not set')",
                     **{'current-slot': 'garbled'})
        self.assertEqual((f['secure'], f['current-slot']), (None, None))

    def test_p3_b_proven_route_is_not_stopped_by_an_odd_reply_it_does_not_need(self):
        odd = answers_of('access-loader', unlock_status="getvar:unlock_status FAILED (remote: 'Value not set')",
                         fastboot_locked='garbled')
        run_fb, _ = fake_fastboot([(SERIAL, odd)])
        r = ic.RamLoader('fastboot')
        with mock.patch.object(REAL_RAMLOADER, '_run_fb', run_fb), \
                mock.patch.object(ic, 'find_pop_fastboot_usb', return_value=[SERIAL]), \
                mock.patch.object(r, 'window'):
            self.assertEqual(r.load(b'x', VER_FACTORY, detect=True), 'access-loader')

    def test_p3_a_path_c_pins_only_a_serial_fastboot_reported(self):
        for det, want in ((ic.detection('fireos', serial='g000churrotest1', props={'ro.serialno': 'x'}), None),
                          (ic.detection('locked-factory', serial=SERIAL, facts=facts_of('locked-factory')), SERIAL)):
            stack, flashed, _, _, events = self._patched(det)
            with stack, mock.patch.object(ic, '_adb_out', return_value='CHECKED'):
                ic.main(self._install_args())
            self.assertEqual([e for e in events if e[0] == 'ram'][0], ('ram', want))

    def test_p2_3_path_b_checks_the_whole_current_misc_before_writing_misc(self):
        det = ic.detection('rooted', serial=SERIAL, root='su')
        written, events, side, fb, fv, ff = self._fireos()
        metas = []

        def fake_verify(side_, backup_sums, misc_rec, meta, what='final'):
            metas.append((misc_rec, dict(meta)))
        with self._main(det):
            with mock.patch.object(ic, 'FireOsSide', side), mock.patch.object(ic, 'back_up_unit', side_effect=fb), \
                    mock.patch.object(ic, 'verify_written_fireos', side_effect=fake_verify), \
                    mock.patch.object(ic, 'finish_install', side_effect=ff):
                ic.main(self._install_args())
        backup_misc = pathlib.Path(self.h.backups, SERIAL, 'misc.img').read_bytes()
        want = bytearray(backup_misc)
        want[0x360:0x368] = ic.MISC_RECORD_A_DEFAULT
        self.assertEqual(metas[0][1]['misc'], (ic.VOLMAX['misc'], ic.sha(bytes(want))))

    def test_p3_e_select_a_rebuilds_misc_from_the_current_copy(self):
        det = ic.detection('unlocked', serial=SERIAL, facts=facts_of('unlocked-factory'))
        stack, flashed, _, _, _ = self._patched(det, ic.MISC_RECORD_B)
        drifted = bytearray(ic.build_misc_image('b'))
        drifted[0x10] = 0x5A
        with stack:
            ret = ic.back_up_unit_ro.return_value
            cur = os.path.join(self.h.backups, SERIAL, 'misc-20261219-000000-abcd.img')
            pathlib.Path(cur).write_bytes(bytes(drifted))

            def backup(*args, **kw):
                self.assertTrue(kw.get('allow_misc_drift'))
                kw['current_misc_out'].append(cur)
                return ret
            ic.back_up_unit_ro.side_effect = backup
            ic.main(self._mode_args('--select-a'))
        self.assertEqual([v for v, _, _ in flashed], ['misc'])
        self.assertEqual(flashed[0][2], ic.sha(ic.build_misc_image('a', bytes(drifted))))


class RoundTwoBackup(unittest.TestCase):
    def test_p2_2_a_stale_misc_copy_beside_the_backup_is_never_used(self):
        with tempfile.TemporaryDirectory() as d:
            dev = {}
            for mtd, name, sz in ic.RAW_MTD_PARTITIONS:
                dev['/dev/' + mtd] = bytes([len(name)]) * sz
            names = {}
            for i, v in enumerate(ic.BACKUP_UBI_VOLUMES):
                dev['/dev/ubi0_%d' % i] = ic.build_misc_image('a') if v == 'misc' else bytes([i]) * ic.VOLMAX[v]
                names[v] = '/dev/ubi0_%d' % i

            class Side:
                def verify_serial(self):
                    pass

                def precheck(self, what):
                    pass

                def mtd_dev(self, m):
                    return '/dev/' + m

                def misc_record_script(self, devp):
                    return 'MISC ' + devp

                def run(self, script, what, timeout):
                    if what == 'listing UBI volumes':
                        return ''.join('%s %s %d\n' % (names[v][5:], v, ic.VOLMAX[v]) for v in ic.BACKUP_UBI_VOLUMES)
                    if what == 'listing raw MTD partitions':
                        return ''.join('%s %s %d\n' % r for r in ic.RAW_MTD_PARTITIONS)
                    if script.startswith('MISC '):
                        return dev[script[5:]][0x360:0x368].hex()
                    for k in sorted(dev, key=len, reverse=True):
                        if k in script:
                            return ic.sha(dev[k]) + '\n'
                    raise AssertionError(script)

                def pull(self, devp, size, dest, label):
                    pathlib.Path(dest).write_bytes(dev[devp])
                    return ic.sha(dev[devp])

            backups = os.path.join(d, 'b')
            ic.back_up_unit(Side(), SERIAL, backups)
            bdir = os.path.join(backups, SERIAL)
            # A copy that only differs in the record, left under the old name for this very second.
            stale = ic.build_misc_image('b', ic.build_misc_image('a'))
            pathlib.Path(bdir, 'misc-20261219-000001.img').write_bytes(stale)
            changed = bytearray(stale)
            changed[0x20] ^= 0x01
            dev[names['misc']] = bytes(changed)
            with mock.patch.object(ic.time, 'strftime', return_value='20261219-000001'):
                with self.assertRaises(techo5lib.Fail):
                    ic.back_up_unit(Side(), SERIAL, backups)
                out = []
                bdir2, _, _ = ic.back_up_unit(Side(), SERIAL, backups, allow_misc_drift=True, current_misc_out=out)
            self.assertEqual(len(out), 1)
            self.assertEqual(pathlib.Path(out[0]).read_bytes(), bytes(changed))


class RoundTwoStillWriting(unittest.TestCase):
    VOLS = FireOsShellOnFixtures.VOLS
    setUp = FireOsShellOnFixtures.setUp
    _side = FireOsShellOnFixtures._side
    _kill_writers = FireOsShellOnFixtures._kill_writers

    def test_p3_d_a_timed_out_write_never_suggests_a_rerun(self):
        upd = os.path.join(self.bin, 'ubiupdatevol')
        pathlib.Path(upd).write_text('#!/bin/sh\nsleep 3\n')
        orig = ic.FireOsSide._ubiupdatevol

        def short(self_, vol, node, remote, timeout=300):
            return orig(self_, vol, node, remote, timeout=0.3)
        with mock.patch.object(ic.FireOsSide, '_ubiupdatevol', short), \
                mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, boot_b=self.ebs['boot_b'])):
            with self.assertRaises(ic.StillWriting) as ctx:
                self.side.write_volume('boot_b', b'BOOTB-IMG')
        msg = str(ctx.exception)
        self.assertIn('may still be writing', msg)
        self.assertNotIn('run the installer again (its backup', msg)


class RoundThree(unittest.TestCase):
    """Round-3 findings, each reproduced and shown fixed."""

    setUp = MainPaths.setUp
    _install_args = MainPaths._install_args
    _stand_ins = MainPaths._stand_ins
    _main = MainPaths._main
    _patched = RoundTwo._patched
    _mode_args = RoundTwo._mode_args

    def test_p1_1_the_slot_is_enforced_on_the_facts_read_inside_flash(self):
        """A then B between the session check before flash and the one inside it: never flashed. And the
        read-back boot after misc selects B is not refused."""
        reads = {'n': 0}

        def slot():
            reads['n'] += 1
            return 'current-slot: %s\nFinished.' % ('a' if reads['n'] == 1 else 'b')
        units = [(SERIAL, answers_of('unlocked-factory', **{'current-slot': slot}))]
        run_fb, sent = fake_fastboot(units)
        u = ic.UnitFastboot('fastboot', expected_serial=SERIAL)
        with mock.patch.object(REAL_RAMLOADER, '_run_fb', run_fb), \
                mock.patch.object(ic, 'find_pop_fastboot_usb', return_value=[SERIAL]):
            u.verify_session(VER_FACTORY)
            self.assertEqual(u.last_facts['current-slot'], 'a')
            u.require_slot_a = True
            with self.assertRaises(techo5lib.Fail) as ctx:
                u.flash('boot_b', b'\x01' * 4096)
            self.assertIn("current-slot 'b'", str(ctx.exception))
            self.assertFalse(any(a[0] == 'flash' for a in sent))
            with tempfile.NamedTemporaryFile(suffix='.fit') as f:
                f.write(b'\xd0\x0d\xfe\xed' + b'\x00' * 60)
                f.flush()
                u.boot_ram_fit(f.name)
            self.assertTrue(any(a[0] == 'boot' for a in sent))

    def test_p2_path_a_checks_the_whole_misc_before_writing_it(self):
        det = ic.detection('unlocked', serial=SERIAL, facts=facts_of('unlocked-factory'))
        with self._main(det) as (flashed, verified, _, _):
            ic.main(self._install_args())
        backup_misc = pathlib.Path(self.h.backups, SERIAL, 'misc.img').read_bytes()
        want = bytearray(backup_misc)
        want[0x360:0x368] = ic.MISC_RECORD_A_DEFAULT
        self.assertEqual(verified[0][2], ic.MISC_RECORD_A_DEFAULT.hex())
        self.assertEqual(verified[0][3]['misc'], (ic.VOLMAX['misc'], ic.sha(bytes(want))))

    def test_p3_3_install_rebuilds_misc_from_the_current_copy(self):
        for det in (ic.detection('none'), ic.detection('unlocked', serial=SERIAL, facts=facts_of('unlocked-factory'))):
            stack, flashed, _, _, _ = self._patched(det)
            drifted = bytearray(ic.build_misc_image('a'))
            drifted[0x10] = 0x5A
            with stack:
                ret = ic.back_up_unit_ro.return_value
                cur = os.path.join(self.h.backups, SERIAL, 'misc-20261219-000000-beef.img')
                pathlib.Path(cur).write_bytes(bytes(drifted))

                def backup(*args, **kw):
                    self.assertTrue(kw.get('allow_misc_drift'))
                    kw['current_misc_out'].append(cur)
                    return ret
                ic.back_up_unit_ro.side_effect = backup
                ic.main(self._install_args())
            misc = [f for f in flashed if f[0] == 'misc']
            self.assertEqual(misc[0][2], ic.sha(ic.build_misc_image('b', bytes(drifted))), det['state'])

    def test_p3_4_an_odd_reply_in_amazons_fastboot_points_to_the_usb_route(self):
        odd = answers_of('issue141-locked', unlock_status="getvar:unlock_status FAILED (remote: 'Value not set')")
        run_fb, _ = fake_fastboot([(SERIAL, odd)])
        with mock.patch.object(shutil, 'which', return_value='/usr/bin/fastboot'), \
                mock.patch.object(ic, '_adb_out', return_value='%s\tfastboot' % SERIAL), \
                mock.patch.object(ic, 'find_pop_fastboot_usb', return_value=[SERIAL]), \
                mock.patch.object(REAL_RAMLOADER, '_run_fb', run_fb):
            with self.assertRaises(techo5lib.Fail) as ctx:
                ic.probe_unit()
        self.assertIn('path c', str(ctx.exception))
        self.assertIn('unplug its power', str(ctx.exception))


class RoundThreeWrites(unittest.TestCase):
    """P1-2 and P3-1: a start whose answer is lost is waited on, never started again; an unfinished write
    keeps its status folder; nothing else is written while it may be running, in this run or the next."""

    VOLS = FireOsShellOnFixtures.VOLS
    setUp = FireOsShellOnFixtures.setUp
    _side = FireOsShellOnFixtures._side
    _kill_writers = FireOsShellOnFixtures._kill_writers

    def _slow_writer(self, seconds):
        log = os.path.join(self.d, 'starts')
        pids = os.path.join(self.d, 'writer-pids')
        upd = os.path.join(self.bin, 'ubiupdatevol')

        def stop_writers():
            # A writer left sleeping would make the next test's 'no ubiupdatevol runs' proof fail.
            if os.path.exists(pids):
                for line in pathlib.Path(pids).read_text().split():
                    with contextlib.suppress(OSError, ValueError):
                        os.kill(int(line), 9)
        if not getattr(self, '_stop_writers_added', False):
            self.addCleanup(stop_writers)
            self._stop_writers_added = True
        pathlib.Path(upd).write_text(
            '#!/bin/sh\necho $$ >> ' + pids + '\nmkdir -p "$T5_PROC/$$" && echo ubiupdatevol > "$T5_PROC/$$/comm"\n'
            'trap \'rm -rf "$T5_PROC/$$"\' EXIT\necho start >> %s\nsleep %s\n'
            'dst="$T5_DEV/${1##*/}"\nn=$(cat "$T5_SYS/class/ubi/ubi0/${1##*/}/reserved_ebs")\n'
            'cat "$2" > "$dst"\nsz=$(wc -c < "$2")\n'
            'head -c $(( n * 4 - sz )) /dev/zero | tr "\\000" "\\377" >> "$dst"\n' % (log, seconds))
        return log

    def _lose_start_answer(self, side):
        orig = side.run

        def run(script, what, timeout):
            out = orig(script, what, timeout)
            if what.startswith('starting ubiupdatevol'):
                techo5lib.fail('adb: device offline')
            return out
        side.run = run

    def test_lost_start_answer_is_waited_on_not_restarted(self):
        log = self._slow_writer(0.3)
        self._lose_start_answer(self.side)
        with mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, boot_b=self.ebs['boot_b'])):
            self.side.write_volume('boot_b', b'BOOTB-IMG')
        self.assertEqual(pathlib.Path(log).read_text().split(), ['start'])
        self.assertIsNone(self.side.pending)
        self.assertFalse(os.path.exists(self.side.stage))

    def test_unfinished_write_keeps_its_status_and_blocks_further_writes(self):
        log = self._slow_writer(2)
        self._lose_start_answer(self.side)
        orig = ic.FireOsSide._ubiupdatevol

        def short(self_, vol, node, remote, timeout=300):
            return orig(self_, vol, node, remote, timeout=0.4)
        with mock.patch.object(ic.FireOsSide, '_ubiupdatevol', short), \
                mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, boot_b=self.ebs['boot_b'], tee2=self.ebs['tee2'])):
            with self.assertRaises(ic.StillWriting) as ctx:
                self.side.write_volume('boot_b', b'BOOTB-IMG')
            msg = str(ctx.exception)
            self.assertIn('may still be writing', msg)
            self.assertIn('PENDING', msg)
            self.assertNotIn('backed-up misc back', msg)
            self.assertNotIn('run the installer again (its backup', msg)
            self.assertTrue(os.path.exists(os.path.join(self.side.stage, 'PENDING')))
            # This run writes nothing more while it may be running.
            with self.assertRaises(techo5lib.Fail) as ctx2:
                self.side.write_volume('tee2', b'T5C')
            self.assertIn('may still be running', str(ctx2.exception))
            # Nor does a new run (a fresh side): the claim is still held.
            fresh = self._side('adbd')
            with self.assertRaises(techo5lib.Fail) as ctx3:
                fresh.claim()
            self.assertIn('holds the claim', str(ctx3.exception))
        self.assertEqual(pathlib.Path(log).read_text().split(), ['start'])
        # The status the message points to does appear, and the writer clears PENDING itself.
        for _ in range(60):
            if os.path.exists(os.path.join(self.side.stage, 'boot_b.rc')):
                break
            time.sleep(0.1)
        self.assertEqual(pathlib.Path(self.side.stage, 'boot_b.rc').read_text().strip(), '0')
        for _ in range(20):
            if not os.path.exists(os.path.join(self.side.stage, 'PENDING')):
                break
            time.sleep(0.1)
        self.assertFalse(os.path.exists(os.path.join(self.side.stage, 'PENDING')))
        # Once finished, a new run still meets the claim and stops; after a power-cycle (which clears the
        # claim kept in memory under /dev) it may write again.
        with mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, tee2=self.ebs['tee2'])):
            self._slow_writer(0)
            fresh = self._side('adbd')
            fresh_claim_fails = False
            try:
                fresh.claim()
            except techo5lib.Fail as e:
                fresh_claim_fails = 'Leave the Pop powered' in str(e)
            self.assertTrue(fresh_claim_fails)
            shutil.rmtree(self.side.claim_dir)
            fresh.claim()
            fresh.write_volume('tee2', b'T5C')


class RoundFourClaim(unittest.TestCase):
    """One claim on the unit shared by both root modes, taken before the backup and never set aside by
    another run; every stage change, start and cleanup reads it back."""

    VOLS = FireOsShellOnFixtures.VOLS
    setUp = FireOsShellOnFixtures.setUp
    _side = FireOsShellOnFixtures._side
    _kill_writers = FireOsShellOnFixtures._kill_writers
    _slow_writer = RoundThreeWrites._slow_writer

    def _short(self):
        orig = ic.FireOsSide._ubiupdatevol

        def short(self_, vol, node, remote, timeout=300):
            return orig(self_, vol, node, remote, timeout=0.4)
        return mock.patch.object(ic.FireOsSide, '_ubiupdatevol', short)

    def _vols(self):
        return mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, boot_b=self.ebs['boot_b'], tee2=self.ebs['tee2']))

    def _wait_gone(self, path, seconds=6):
        for _ in range(int(seconds * 10)):
            if not os.path.exists(path):
                return
            time.sleep(0.1)

    def test_a_second_run_in_either_mode_is_refused_while_a_write_is_pending(self):
        """A slow boot_b pending, then tee2 from another adbd run sharing the stage, and from an su run with
        a stage of its own: both stop at the claim, before any staging folder is touched; one writer only;
        the pending image is untouched."""
        log = self._slow_writer(6)
        first = self.side
        with self._short(), self._vols():
            with self.assertRaises(ic.StillWriting):
                first.write_volume('boot_b', b'BOOTB-IMG')
            staged = os.path.join(first.stage, 'boot_b.img')
            for other in (self._side('adbd'), self._side('su', stage='stage-su')):
                with self.assertRaises(techo5lib.Fail) as ctx:
                    other.claim()
                self.assertIn('holds the claim', str(ctx.exception))
                # A write is pending: leave it powered, never 'power-cycle' or 'slot A starts'.
                self.assertIn('do not restart', str(ctx.exception))
                self.assertNotIn('power-cycl', str(ctx.exception))
                self.assertNotIn('starts slot A', str(ctx.exception))
                with self.assertRaises(techo5lib.Fail):
                    other.write_volume('tee2', b'T5C')
                self.assertTrue(os.path.exists(staged), other.root.mode)
                self.assertFalse(os.path.exists(os.path.join(self.d, 'stage-su')))
        self.assertEqual(pathlib.Path(log).read_text().split(), ['start'])
        self._wait_gone(os.path.join(first.stage, 'PENDING'), seconds=10)

    def test_a_run_between_volumes_cannot_claim_even_when_nothing_is_writing(self):
        """The interleaving reported against the takeover: A writes boot_b, and between A's volumes B (su)
        tries to claim while nothing is writing. B is refused; A goes on to tee2; one start per volume."""
        log = self._slow_writer(0)
        with self._vols():
            self.side.write_volume('boot_b', b'BOOTB-IMG')
            b = self._side('su', stage='stage-su')
            with self.assertRaises(techo5lib.Fail) as ctx:
                b.claim()
            self.assertIn('holds the claim', str(ctx.exception))
            self.assertFalse(b.claimed)
            self.side.write_volume('tee2', b'T5C')
        self.assertEqual(pathlib.Path(log).read_text().split(), ['start', 'start'])
        self.assertEqual(pathlib.Path(self.side.claim_dir, 'owner').read_text().split()[0], self.side.token)

    def test_a_claim_is_never_set_aside_by_another_run_and_only_its_owner_releases_it(self):
        two = self._side('su', stage='stage-su')
        with self.assertRaises(techo5lib.Fail):
            two.claim()
        two.release()
        self.assertTrue(os.path.isdir(self.side.claim_dir))
        # Not even one recorded from another boot: under /dev a restart clears it, so if it is there,
        # its run may be alive.
        pathlib.Path(self.side.claim_dir, 'owner').write_text('deadbeefdeadbeef 00000000-0000-0000-0000-000000000000\n')
        with self.assertRaises(techo5lib.Fail) as ctx:
            two.claim()
        self.assertIn('before the Pop last restarted', str(ctx.exception))
        self.assertIn('Leave the Pop powered', str(ctx.exception))

    def test_every_stage_change_start_and_cleanup_reads_the_claim_back(self):
        """If the claim no longer holds this run's token, the run stops before touching the stage."""
        self._slow_writer(0)
        pathlib.Path(self.side.claim_dir, 'owner').write_text('0123456789abcdef x\n')
        before = sorted(os.listdir(self.d))
        with self._vols():
            with self.assertRaises(techo5lib.Fail) as ctx:
                self.side.write_volume('boot_b', b'BOOTB-IMG')
        self.assertIn('no longer holds the claim', str(ctx.exception))
        self.assertEqual(sorted(os.listdir(self.d)), before)
        self.assertFalse(os.path.exists(os.path.join(self.d, 'starts')))
        # Release never removes another run's claim.
        self.side.release()
        self.assertTrue(os.path.isdir(self.side.claim_dir))

    def test_stale_pending_in_su_stage_after_a_restart_is_cleared(self):
        self.side.release()
        side = self._side('su', stage='stage-su')
        side.claim()
        os.makedirs(side.stage, exist_ok=True)
        pathlib.Path(side.stage, 'PENDING').write_text('boot_b 00000000-0000-0000-0000-000000000000\n')
        side.root.owner[side.stage] = 'shell'
        with mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, tee2=self.ebs['tee2'])):
            self._slow_writer(0)
            side.write_volume('tee2', b'T5C')

    def test_pending_from_this_boot_with_a_live_writer_is_refused(self):
        side = self.side
        os.makedirs(side.stage)
        pathlib.Path(side.stage, 'PENDING').write_text('boot_b %s othertoken\n' % self.boot_id)
        pathlib.Path(side.stage, 'PENDING.pid').write_text('4242\n')
        os.makedirs(os.path.join(self.proc, '4242'))
        pathlib.Path(self.proc, '4242', 'comm').write_text('sh\n')
        with mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, tee2=self.ebs['tee2'])):
            with self.assertRaises(techo5lib.Fail) as ctx:
                side.write_volume('tee2', b'T5C')
        self.assertIn('still there', str(ctx.exception))
        shutil.rmtree(os.path.join(self.proc, '4242'))
        with mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, tee2=self.ebs['tee2'])):
            self._slow_writer(0)
            side.write_volume('tee2', b'T5C')

    def test_a_failed_status_publish_keeps_pending_and_blocks_reuse(self):
        """mv failing leaves .rc.tmp and no .rc; PENDING stays, the run waits (no rerun advice), this run
        writes nothing more and a fresh run stops at the claim until the Pop is power-cycled."""
        self._slow_writer(0)
        mv = os.path.join(self.bin, 'mv')
        pathlib.Path(mv).write_text('#!/bin/sh\nexit 1\n')
        os.chmod(mv, 0o755)
        side = self.side
        with self._short(), self._vols():
            with self.assertRaises(ic.StillWriting):
                side.write_volume('boot_b', b'BOOTB-IMG')
            time.sleep(0.5)
            self.assertTrue(os.path.exists(os.path.join(side.stage, 'PENDING')))
            self.assertTrue(os.path.exists(os.path.join(side.stage, 'boot_b.rc.tmp')))
            self.assertFalse(os.path.exists(os.path.join(side.stage, 'boot_b.rc')))
            with self.assertRaises(techo5lib.Fail):
                side.write_volume('tee2', b'T5C')
            side.release()
            self.assertTrue(os.path.isdir(side.claim_dir))
            fresh = self._side('adbd')
            with self.assertRaises(techo5lib.Fail):
                fresh.claim()
            # A power-cycle clears /dev (claim); the leftover PENDING has no writer and nothing writes.
            os.remove(mv)
            shutil.rmtree(side.claim_dir)
            fresh.claim()
            fresh.write_volume('tee2', b'T5C')

    def test_a_writer_only_clears_a_pending_marker_carrying_its_own_token(self):
        self._slow_writer(1)
        with self._short(), self._vols():
            with self.assertRaises(ic.StillWriting):
                self.side.write_volume('boot_b', b'BOOTB-IMG')
        marker = os.path.join(self.side.stage, 'PENDING')
        self.assertEqual(pathlib.Path(marker).read_text().split()[2], self.side.token)
        pathlib.Path(marker).write_text('tee2 %s someoneelse\n' % self.boot_id)
        for _ in range(40):
            if os.path.exists(os.path.join(self.side.stage, 'boot_b.rc')):
                break
            time.sleep(0.1)
        time.sleep(0.3)
        self.assertTrue(os.path.exists(os.path.join(self.side.stage, 'boot_b.rc')))
        self.assertEqual(pathlib.Path(marker).read_text().split()[2], 'someoneelse')

    def test_misc_failure_points_to_the_misc_this_run_started_from(self):
        upd = os.path.join(self.bin, 'ubiupdatevol')
        pathlib.Path(upd).write_text('#!/bin/sh\nexit 4\n')
        self.side.misc_source = 'backups/<serial>/misc-20261219-000000-abcd.img'
        with mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, misc=self.ebs['misc'])):
            with self.assertRaises(techo5lib.Fail) as ctx:
                self.side.write_volume('misc', ic.build_misc_image('b')[:1200])
        self.assertIn('misc-20261219-000000-abcd.img', str(ctx.exception))
        self.assertNotIn('backups/<serial>/misc.img', str(ctx.exception))

    def test_a_volume_left_mid_update_gets_a_plain_stop(self):
        pathlib.Path(self.sys, 'class', 'ubi', 'ubi0', 'ubi0_0', 'upd_marker').write_text('1\n')
        with self.assertRaises(techo5lib.Fail) as ctx:
            self.side.precheck('RO pre-backup check')
        self.assertIn('ubiupdatevol --truncate', str(ctx.exception))
        self.assertIn('slot A', str(ctx.exception))
        for label, want in (('boot_b', 'ubiupdatevol --truncate'), ('misc', 'not a slot-B volume')):
            with self.assertRaises(techo5lib.Fail) as ctx:
                ic.one_sha('', label)
            self.assertIn(want, str(ctx.exception))
        self.assertEqual(ic.one_sha('x\n' + 'a' * 64 + '\n', 'boot_b'), 'a' * 64)


class RoundFiveInstallOrder(unittest.TestCase):
    """Two path (b) installs against one Pop: the claim comes before the backup, so the second stops
    before it reads anything that a first install may change."""

    setUp = MainPaths.setUp
    _install_args = MainPaths._install_args
    _stand_ins = MainPaths._stand_ins
    _main = MainPaths._main
    _fireos = MainPaths._fireos
    _fireos_main = MainPaths._fireos_main

    def test_claim_comes_before_the_backup_and_a_second_install_stops_there(self):
        det = ic.detection('rooted', serial=SERIAL, root='su')
        with self._fireos_main(det) as (written, events, _, _):
            ic.main(self._install_args())
        self.assertLess(events.index(('claim',)), events.index(('backup',)))
        self.assertGreater(events.index(('release',)), events.index(('write', 'misc')))

        written, events, side, fb, fv, ff = self._fireos()

        class Held(side):
            def claim(self):
                events.append(('claim',))
                techo5lib.fail('another install holds the claim on this Pop; this run wrote nothing')
        with self._main(det):
            with mock.patch.object(ic, 'FireOsSide', Held), mock.patch.object(ic, 'back_up_unit', side_effect=fb), \
                    mock.patch.object(ic, 'verify_written_fireos', side_effect=fv), \
                    mock.patch.object(ic, 'finish_install', side_effect=ff):
                with self.assertRaises(techo5lib.Fail):
                    ic.main(self._install_args())
        self.assertNotIn(('backup',), events)
        self.assertIn(('release',), events)
        self.assertEqual(written, [])
        # --backup-only also reads under the claim, and gives it back.
        with self._fireos_main(det) as (written, events, _, _):
            h = self.h
            ic.main(h._base_args() + ['--wifi', 'TestNet', '--wifi-passphrase-file', h.pw_file,
                                      '--ssh-key', h.ssh_pub, '--backup-only'])
        self.assertEqual([e[0] for e in events if e[0] in ('claim', 'backup', 'release')],
                         ['claim', 'backup', 'release'])


class RoundFourBackupAndMisc(unittest.TestCase):
    def test_existing_backup_with_an_unreadable_volume_stops_plainly(self):
        """An empty hash answer during the drift check is a plain stop naming the volume,
        not an IndexError."""
        with tempfile.TemporaryDirectory() as d:
            dev = {}
            for mtd, name, sz in ic.RAW_MTD_PARTITIONS:
                dev['/dev/' + mtd] = bytes([len(name)]) * sz
            names = {}
            for i, v in enumerate(ic.BACKUP_UBI_VOLUMES):
                dev['/dev/ubi0_%d' % i] = ic.build_misc_image('a') if v == 'misc' else bytes([i]) * ic.VOLMAX[v]
                names[v] = '/dev/ubi0_%d' % i
            broken = set()

            class Side:
                def verify_serial(self):
                    pass

                def precheck(self, what):
                    pass

                def mtd_dev(self, m):
                    return '/dev/' + m

                def misc_record_script(self, devp):
                    return 'MISC ' + devp

                def run(self, script, what, timeout):
                    if what == 'listing UBI volumes':
                        return ''.join('%s %s %d\n' % (names[v][5:], v, ic.VOLMAX[v]) for v in ic.BACKUP_UBI_VOLUMES)
                    if what == 'listing raw MTD partitions':
                        return ''.join('%s %s %d\n' % r for r in ic.RAW_MTD_PARTITIONS)
                    if script.startswith('MISC '):
                        return dev[script[5:]][0x360:0x368].hex()
                    for k in sorted(dev, key=len, reverse=True):
                        if k in script:
                            return '' if k in broken else ic.sha(dev[k]) + '\n'
                    raise AssertionError(script)

                def pull(self, devp, size, dest, label):
                    pathlib.Path(dest).write_bytes(dev[devp])
                    return ic.sha(dev[devp])

            backups = os.path.join(d, 'b')
            ic.back_up_unit(Side(), SERIAL, backups)
            broken.add(names['boot_b'])
            with self.assertRaises(techo5lib.Fail) as ctx:
                ic.back_up_unit(Side(), SERIAL, backups)
            self.assertIn('boot_b', str(ctx.exception))
            self.assertIn('ubiupdatevol --truncate', str(ctx.exception))

    def test_a_kept_recovery_command_is_shown(self):
        misc = bytearray(ic.build_misc_image('a'))
        self.assertIsNone(ic.misc_boot_command(bytes(misc)))
        misc[0:13] = b'boot-recovery'
        misc[64:64 + 22] = b'recovery\n--wipe_data\n\x00'
        cmd = ic.misc_boot_command(bytes(misc))
        self.assertIn('boot-recovery', cmd)
        self.assertIn('--wipe_data', cmd)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ic.note_kept_boot_command(bytes(misc))
        self.assertIn('may boot into recovery', out.getvalue())


DEFAULT_WORDS = 'Leave the Pop powered and do not restart it'


class RoundSixAdvice(unittest.TestCase):
    """Advice is decided in one fail-closed place: a run refused at the claim (held by a live install, so
    never a verified state) always gets the default; only a unit that passes every common check can get
    more, and then only the two verified states."""

    VOLS = FireOsShellOnFixtures.VOLS
    setUp = FireOsShellOnFixtures.setUp
    _side = FireOsShellOnFixtures._side
    _kill_writers = FireOsShellOnFixtures._kill_writers
    _slow_writer = RoundThreeWrites._slow_writer
    _short = RoundFourClaim._short

    def _refused(self):
        fresh = self._side('su', stage='stage-su')
        with self.assertRaises(techo5lib.Fail) as ctx:
            fresh.claim()
        return str(ctx.exception)

    def _assert_default(self, text):
        self.assertIn(DEFAULT_WORDS, text)
        self.assertIn('--check-pop', text)
        self.assertNotIn('power-cycling the Pop starts', text)
        self.assertNotIn('next start of the Pop is', text)
        self.assertNotIn('misc.img', text)
        self.assertNotIn('--backup-only', text)

    def _partial_writer(self, seconds, nbytes, rc):
        pids = os.path.join(self.d, 'writer-pids')
        upd = os.path.join(self.bin, 'ubiupdatevol')
        pathlib.Path(upd).write_text(
            '#!/bin/sh\necho $$ >> %s\nmkdir -p "$T5_PROC/$$" && echo ubiupdatevol > "$T5_PROC/$$/comm"\n'
            'trap \'rm -rf "$T5_PROC/$$"\' EXIT\nsleep %s\n'
            'head -c %d "$2" > "$T5_DEV/${1##*/}"\nexit %d\n' % (pids, seconds, nbytes, rc))

    def test_refused_runs_get_the_default_whatever_the_misc(self):
        self._slow_writer(1.6)
        with self._short(), mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, misc=self.ebs['misc'])):
            with self.assertRaises(ic.StillWriting) as ctx:
                self.side.write_volume('misc', ic.build_misc_image('b')[:1200])
        self._assert_default(str(ctx.exception))
        self.side.release()
        self._assert_default(self._refused())
        marker = os.path.join(self.side.stage, 'PENDING')
        for _ in range(60):
            if not os.path.exists(marker):
                break
            time.sleep(0.1)
        text = self._refused()
        self._assert_default(text)
        self.assertIn('holds the claim', text)

    def test_partial_misc_write_gets_the_default(self):
        self._partial_writer(0.9, 872, 1)
        with self._short(), mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, misc=self.ebs['misc'])):
            with self.assertRaises(ic.StillWriting):
                self.side.write_volume('misc', ic.build_misc_image('b')[:1200])
        self.side.release()
        self._assert_default(self._refused())

    def test_review_case_boot_command_with_a_marked_slot_b_volume(self):
        misc = bytearray(pathlib.Path(self.dev, 'ubi0_3').read_bytes())
        misc[:14] = b'boot-recovery\x00'
        misc[64:86] = b'recovery\n--wipe_data\n\x00'
        pathlib.Path(self.dev, 'ubi0_3').write_bytes(bytes(misc))
        pathlib.Path(self.sys, 'class', 'ubi', 'ubi0', 'ubi0_0', 'upd_marker').write_text('1\n')
        self._assert_default(self._refused())

    def test_review_case_corrupted_slot_a_volume(self):
        pathlib.Path(self.sys, 'class', 'ubi', 'ubi0', 'ubi0_4', 'corrupted').write_text('1\n')
        text = self._refused()
        self._assert_default(text)
        self.assertIn('uboot_a marked corrupted', text)

    def test_review_case_marked_misc_names_no_image(self):
        pathlib.Path(self.sys, 'class', 'ubi', 'ubi0', 'ubi0_3', 'upd_marker').write_text('1\n')
        text = self._refused()
        self._assert_default(text)
        self.assertIn('misc marked mid-update', text)
        self.assertNotIn('backups/', text)

    def test_review_case_pending_from_this_boot_without_a_pid(self):
        self.side.release()
        os.makedirs(os.path.join(self.d, 'stage-su'))
        pathlib.Path(self.d, 'stage-su', 'PENDING').write_text('boot_b %s tok\n' % self.boot_id)
        side = self._side('su', stage='stage-su')
        text = side.state_advice()
        self._assert_default(text)
        self.assertIn('PENDING in', text)

    def test_a_claim_whose_answer_or_read_back_is_lost_is_still_given_back(self):
        self.side.release()
        for lost in ('claiming the unit', 'reading the claim back'):
            side = self._side('su', stage='stage-su')
            orig = side.run

            def run(script, what, timeout, lost=lost, orig=orig):
                out = orig(script, what, timeout)
                if what == lost:
                    techo5lib.fail('adb: device offline')
                return out
            side.run = run
            with self.assertRaises(techo5lib.Fail):
                side.claim()
            self.assertTrue(os.path.isdir(side.claim_dir), lost)
            side.run = orig
            side.release()
            self.assertFalse(os.path.exists(side.claim_dir), lost)
        holder = self._side('adbd')
        holder.claim()
        other = self._side('su', stage='stage-su')
        with self.assertRaises(techo5lib.Fail):
            other.claim()
        other.release()
        self.assertTrue(os.path.isdir(holder.claim_dir))


def advise_of(side):
    return ic.advise(side.pop_state(), ic.known_misc_images(side.backup_dir))


class RoundEightVerifiedStates(unittest.TestCase):
    """The two verified states, read from the fixture unit as --check-pop reads it, and what spoils them."""

    VOLS = FireOsShellOnFixtures.VOLS
    setUp = FireOsShellOnFixtures.setUp
    _side = FireOsShellOnFixtures._side
    _kill_writers = FireOsShellOnFixtures._kill_writers

    def _check(self, misc, backup_misc=None):
        self.side.release()
        pathlib.Path(self.dev, 'ubi0_3').write_bytes(misc)
        bdir = tempfile.mkdtemp(dir=self.d)
        if backup_misc is not None:
            pathlib.Path(bdir, 'misc.img').write_bytes(backup_misc)
        side = self._side('su', stage='stage-su')
        side.backup_dir = bdir
        return advise_of(side)

    def test_slot_a_and_slot_b_are_the_only_verified_states(self):
        a_img = ic.build_misc_image('a')
        b_img = ic.build_misc_image('b', a_img)
        ok, text = self._check(a_img, a_img)
        self.assertTrue(ok)
        self.assertIn('power-cycling the Pop starts slot A', text)
        ok, text = self._check(b_img, a_img)
        self.assertTrue(ok)
        self.assertIn('next start of the Pop tries slot B', text)
        ok, text = self._check(a_img, None)
        self.assertFalse(ok)
        self.assertIn(DEFAULT_WORDS, text)
        odd = bytearray(b_img)
        odd[0x500] ^= 1
        ok, _ = self._check(bytes(odd), a_img)
        self.assertFalse(ok)

    def test_round9_unreadable_process_blocks_the_verified_state(self):
        a_img = ic.build_misc_image('a')
        os.makedirs(os.path.join(self.proc, '4242'))
        pathlib.Path(self.proc, '4242', 'comm').write_text('ubiupdatevol\n')
        ok, _ = self._check(a_img, a_img)
        self.assertFalse(ok)
        shim = os.path.join(self.bin, 'cat')
        pathlib.Path(shim).write_text('#!/bin/sh\ncase "$1" in */4242/comm) exit 1 ;; esac\nexec /bin/cat "$@"\n')
        os.chmod(shim, 0o755)
        ok, text = self._check(a_img, a_img)
        self.assertFalse(ok, text)
        self.assertIn('processes not checked', text)
        # A process that is gone (its folder removed) does not block.
        shutil.rmtree(os.path.join(self.proc, '4242'))
        ok, _ = self._check(a_img, a_img)
        self.assertTrue(ok)

    def test_round9_a_truncated_boot_id_counts_as_this_boot(self):
        a_img = ic.build_misc_image('a')
        os.makedirs(os.path.join(self.d, 'stage-su'))
        pathlib.Path(self.d, 'stage-su', 'PENDING').write_text('boot_b %s t\n' % self.boot_id[:10])
        ok, text = self._check(a_img, a_img)
        self.assertFalse(ok, text)
        self.assertFalse(ic.other_boot(self.boot_id[:10], self.boot_id))
        self.assertFalse(ic.other_boot('00000000-0000-0000-0000-000000000000', 'garbage'))
        self.assertTrue(ic.other_boot('00000000-0000-0000-0000-000000000000', self.boot_id))

    def test_round9_only_generated_slot_b_images_are_known(self):
        a_img = ic.build_misc_image('a')
        b = bytearray(ic.build_misc_image('b', a_img))
        b[0x365] = 0x0d
        ok, text = self._check(bytes(b), bytes(b))
        self.assertFalse(ok, text)
        self.assertNotIn('tries slot B', text)

    def test_round9_each_slot_b_guard_holds_on_its_own(self):
        """known_misc_images never takes a kept copy that already selects B; and advise() needs the exact
        slot-B record even for an image it is told is known."""
        a_img = ic.build_misc_image('a')
        b = bytearray(ic.build_misc_image('b', a_img))
        b[0x365] = 0x0d
        bdir = tempfile.mkdtemp(dir=self.d)
        pathlib.Path(bdir, 'misc.img').write_bytes(bytes(b))
        known = ic.known_misc_images(bdir)
        self.assertNotIn(ic.sha(bytes(b)), known['b'])
        f = {'boot': self.boot_id, 'running': False, 'pending': [], 'claim': [], 'marked': [], 'corrupted': [],
             'misc_head': bytes(b[:1024]), 'misc_sha': ic.sha(bytes(b))}
        ok, _ = ic.advise(f, {'a': set(), 'b': {ic.sha(bytes(b))}})
        self.assertFalse(ok)

    def _claim_with_beat(self, beat):
        os.makedirs(os.path.join(self.d, 'claim'), exist_ok=True)
        pathlib.Path(self.d, 'claim', 'owner').write_text('deadbeefdeadbeef %s %s\n' % (self.boot_id, beat))

    def test_heartbeat_stale_claim_gives_slot_a_only_with_closing_the_installer(self):
        a_img = ic.build_misc_image('a')
        self.side.release()
        bdir = tempfile.mkdtemp(dir=self.d)
        pathlib.Path(bdir, 'misc.img').write_bytes(a_img)
        pathlib.Path(self.dev, 'ubi0_3').write_bytes(a_img)
        side = self._side('su', stage='stage-su')
        side.backup_dir = bdir
        self._claim_with_beat('100.00')                     # uptime 2000: 1900 s without a heartbeat
        ok, text = advise_of(side)
        self.assertEqual(ok, ic.AFTER_STEPS, text)
        self.assertIn('1. Stop the installer on every computer', text)
        self.assertIn('Do not power-cycle on the strength of this result', text)
        self.assertNotIn('power-cycling the Pop is safe', text)
        self.assertTrue(os.path.isdir(os.path.join(self.d, 'claim')))   # advice only: the claim stays
        for beat in ('1500.00', '', 'garbage'):              # fresh, or not readable: the default
            self._claim_with_beat(beat)
            ok, text = advise_of(side)
            self.assertFalse(ok, beat)
            self.assertIn(DEFAULT_WORDS, text)
        # A stale heartbeat never lets slot B be advised.
        self._claim_with_beat('100.00')
        pathlib.Path(self.dev, 'ubi0_3').write_bytes(ic.build_misc_image('b', a_img))
        ok, _ = advise_of(side)
        self.assertFalse(ok)
        # A run is still refused by such a claim.
        with self.assertRaises(techo5lib.Fail):
            side.claim()

    def test_a_live_holder_refreshes_its_heartbeat(self):
        owner = pathlib.Path(self.side.claim_dir, 'owner')
        self.assertEqual(owner.read_text().split()[2], '2000.00')
        pathlib.Path(self.proc, 'uptime').write_text('2100.00 0\n')
        self.side.run('true', 'nothing', 10)                 # within HEARTBEAT_S: no refresh yet
        self.assertEqual(owner.read_text().split()[2], '2000.00')
        self.side._last_beat -= ic.HEARTBEAT_S
        self.side.run('true', 'nothing', 10)
        self.assertEqual(owner.read_text().split(), [self.side.token, self.boot_id, '2100.00'])
        # While waiting on a slow writer the polls keep it fresh.
        RoundThreeWrites._slow_writer(self, 1)
        beats = []
        orig = self.side.beat

        def counting():
            beats.append(1)
            orig()
        self.side.beat = counting
        with mock.patch.object(ic, 'HEARTBEAT_S', 0.2), \
                mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, tee2=self.ebs['tee2'])):
            self.side.write_volume('tee2', b'T5C')
        self.assertGreaterEqual(len(beats), 3)
        # A claim that is no longer this run's is never refreshed.
        owner.write_text('0123456789abcdef %s 1.00\n' % self.boot_id)
        orig()
        self.assertEqual(owner.read_text().split()[0], '0123456789abcdef')

    def test_no_backup_for_the_serial_is_said(self):
        self.side.release()
        side = self._side('su', stage='stage-su')
        side.backup_dir = os.path.join(self.d, 'backups', SERIAL)
        ok, text = advise_of(side)
        self.assertFalse(ok)
        self.assertIn('no backup found for <serial> under <backups dir>', text)
        self.assertNotIn(SERIAL, text)
        self.assertNotIn(self.d, text)

    def test_a_process_scan_that_sees_no_process_proves_nothing(self):
        a_img = ic.build_misc_image('a')
        shutil.rmtree(os.path.join(self.proc, '1'))
        ok, text = self._check(a_img, a_img)
        self.assertFalse(ok)
        self.assertIn('processes not checked', text)

    def test_round10_a_stale_heartbeat_result_never_allows_a_power_cycle_by_itself(self):
        """The owner still holds the claim (heartbeat at uptime 2000); a checker at uptime 2901 sees it stale
        and gets ordered steps, not a power-cycle. Then the owner resumes and starts a slow write: a fresh
        check now gives the default, which is why only a check made after stopping every installer counts."""
        a_img = ic.build_misc_image('a')
        owner = self.side
        pathlib.Path(self.dev, 'ubi0_3').write_bytes(a_img)
        bdir = tempfile.mkdtemp(dir=self.d)
        pathlib.Path(bdir, 'misc.img').write_bytes(a_img)
        checker = self._side('su', stage='stage-su')
        checker.backup_dir = bdir
        pathlib.Path(self.proc, 'uptime').write_text('2901.00 0\n')
        ok, text = advise_of(checker)
        self.assertEqual(ok, ic.AFTER_STEPS, text)
        self.assertIn('Do not power-cycle on the strength of this result', text)
        i1 = text.index('1. Stop the installer on every computer')
        i2 = text.index('2. Run `python3 tools/install-churro.py --check-pop`')
        i3 = text.index('3. Power-cycle the Pop only if that new check')
        self.assertLess(i1, i2)
        self.assertLess(i2, i3)
        self.assertNotIn('power-cycling the Pop is safe', text)
        # The owner resumes before being stopped.
        owner._last_beat -= 901
        RoundThreeWrites._slow_writer(self, 2)
        with RoundFourClaim._short(self), \
                mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, boot_b=self.ebs['boot_b'])):
            with self.assertRaises(ic.StillWriting):
                owner.write_volume('boot_b', b'BOOTB-IMG')
        owner.release()
        ok, text = advise_of(checker)
        self.assertFalse(ok)
        self.assertIn(DEFAULT_WORDS, text)

    def test_round10_a_live_holder_keeps_its_heartbeat_fresh_end_to_end(self):
        """Timed, with shortened intervals: while a live holder pushes slowly and then waits on a slow
        writer, its heartbeat (measured in the Pop's uptime) never gets older than the stale limit."""
        import threading
        owner = self.side
        uptime = pathlib.Path(self.proc, 'uptime')
        claim_owner = pathlib.Path(owner.claim_dir, 'owner')
        start = time.monotonic()
        stop = threading.Event()
        ages = []

        def clock_and_watch():
            while not stop.is_set():
                now = 1000 + (time.monotonic() - start)
                uptime.write_text('%.2f 0\n' % now)
                try:
                    beat = float(claim_owner.read_text().split()[2])
                    ages.append(now - beat)
                except (OSError, IndexError, ValueError):
                    pass
                time.sleep(0.05)
        uptime.write_text('1000.00 0\n')
        owner.beat()
        t = threading.Thread(target=clock_and_watch)
        t.start()
        try:
            orig_push = owner.root.push

            def slow_push(local, remote, timeout=0):
                time.sleep(1.0)
                orig_push(local, remote, timeout)
            owner.root.push = slow_push
            RoundThreeWrites._slow_writer(self, 2)
            with mock.patch.object(ic, 'HEARTBEAT_S', 0.2), \
                    mock.patch.object(ic, 'VOLMAX', dict(ic.VOLMAX, tee2=self.ebs['tee2'])):
                owner.write_volume('tee2', b'T5C')
        finally:
            stop.set()
            t.join()
        self.assertGreater(time.monotonic() - start, 3.0)
        self.assertTrue(ages)
        # The longest gap is the slow push (about 1 s) plus one refresh interval: well under a stale limit
        # scaled the same way (2.5 s here for 900 s on a unit).
        self.assertLess(max(ages), 2.5, max(ages))

    def test_round9_state_two_does_not_promise_techo5(self):
        a_img = ic.build_misc_image('a')
        ok, text = self._check(ic.build_misc_image('b', a_img), a_img)
        self.assertTrue(ok)
        self.assertIn('the next start of the Pop tries slot B', text)
        self.assertIn('does not verify what slot B holds', text)
        self.assertIn('--select-a', text)
        self.assertNotIn('is slot B (TECHO5)', text)

    def test_old_boot_pending_is_set_aside_but_this_boot_is_not(self):
        a_img = ic.build_misc_image('a')
        os.makedirs(os.path.join(self.d, 'stage-su'))
        pathlib.Path(self.d, 'stage-su', 'PENDING').write_text('boot_b 00000000-0000-0000-0000-000000000000 t\n')
        ok, _ = self._check(a_img, a_img)
        self.assertTrue(ok)
        pathlib.Path(self.d, 'stage-su', 'PENDING').write_text('boot_b %s t\n' % self.boot_id)
        ok, _ = self._check(a_img, a_img)
        self.assertFalse(ok)

    def test_misc_staged_but_never_written_reads_as_slot_a(self):
        """A host stopped after misc.img was pushed but before ubiupdatevol started (no PENDING), or
        staged leftovers from an earlier boot: misc is still whole and the starting image, so slot A."""
        a_img = ic.build_misc_image('a')
        for stage in ('stage', 'stage-su'):
            os.makedirs(os.path.join(self.d, stage), exist_ok=True)
            pathlib.Path(self.d, stage, 'misc.img').write_bytes(ic.build_misc_image('b', a_img))
            pathlib.Path(self.d, stage, 'misc.rc').write_text('1\n')
        ok, text = self._check(a_img, a_img)
        self.assertTrue(ok, text)
        self.assertIn('starts slot A', text)


class RoundEightAdviseTable(unittest.TestCase):
    """advise() over combinations of the facts: only all-clear plus a known slot-A image, or all-clear plus
    the slot-B image the installer writes, gives anything but the default."""

    def test_only_two_states_are_ever_advised(self):
        import itertools
        base_a = ic.build_misc_image('a')
        imgs = {'A': base_a, 'B': ic.build_misc_image('b', base_a)}
        known = {'a': {ic.sha(base_a)}, 'b': {ic.sha(imgs['B'])}}
        boot = '11111111-2222-3333-4444-555555555555'
        flags = ('running', 'running_unknown', 'pending_this_boot', 'pending_no_boot', 'pending_unknown',
                 'claim_live', 'claim_unknown', 'marked', 'corrupted', 'ubi_unknown', 'boot_cmd',
                 'unknown_image', 'misc_unread', 'boot_unknown')
        count = 0
        for slot in ('A', 'B'):
            for bits in itertools.product((False, True), repeat=len(flags)):
                on = dict(zip(flags, bits))
                img = bytearray(imgs[slot])
                if on['boot_cmd']:
                    img[:13] = b'boot-recovery'
                f = {
                    'boot': None if on['boot_unknown'] else boot,
                    'running': None if on['running_unknown'] else on['running'],
                    'pending': None if on['pending_unknown'] else (
                        ([['/s', 'boot_b', boot, 't']] if on['pending_this_boot'] else [])
                        + ([['/s']] if on['pending_no_boot'] else [])
                        + [['/old', 'boot_b', '99999999-9999-9999-9999-999999999999', 't']]),
                    'claim': None if on['claim_unknown'] else ([['tok', boot]] if on['claim_live'] else
                                                                 [['tok', '99999999-9999-9999-9999-999999999999']]),
                    'marked': None if on['ubi_unknown'] else (['boot_b'] if on['marked'] else []),
                    'corrupted': None if on['ubi_unknown'] else (['uboot_a'] if on['corrupted'] else []),
                    'misc_head': None if on['misc_unread'] else bytes(img[:1024]),
                    'misc_sha': None if on['misc_unread'] else (
                        '0' * 64 if on['unknown_image'] else ic.sha(bytes(img))),
                }
                kn = {'a': set(known['a']), 'b': set(known['b'])}
                if on['boot_cmd']:
                    # Even an image the backup accounts for (a misc kept with Fire OS's command in it).
                    kn['a' if slot == 'A' else 'b'].add(ic.sha(bytes(img)))
                ok, text = ic.advise(f, kn)
                all_clear = not any(on.values())
                self.assertEqual(ok, all_clear, (slot, on))
                if not ok:
                    self.assertIn(DEFAULT_WORDS, text)
                    self.assertIn('--check-pop', text)
                    self.assertNotIn('starts slot A', text)
                    self.assertNotIn('is slot B', text)
                count += 1
        self.assertEqual(count, 2 * 2 ** len(flags))


class RoundEightCheckPop(unittest.TestCase):
    """--check-pop never reaches fastboot, detection or the USB route, whatever adb shows, and its exit
    status says which of the three outcomes it is: 0 verified, 3 the default, 4 nothing could be read."""

    def _run(self, replies, extra=()):
        calls = []

        def fake(exe, args, timeout=20):
            calls.append(tuple(args))
            return replies.get(tuple(args))

        def boom(*a, **k):
            raise AssertionError('the USB route or fastboot was reached')
        err = io.StringIO()
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(ic, '_adb_out', side_effect=fake), \
                mock.patch.object(ic, 'RamLoader', side_effect=boom), \
                mock.patch.object(ic, 'UnitFastboot', side_effect=boom), \
                mock.patch.object(ic, 'probe_unit', side_effect=boom), \
                mock.patch.object(ic, 'load_os_builder', side_effect=boom), \
                contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            with self.assertRaises(SystemExit) as ctx:
                ic.main(['--check-pop', '--backups', d, '--work', os.path.join(d, 'w')] + list(extra))
        return ctx.exception.code, err.getvalue() + out.getvalue(), calls

    READY = {('devices',): 'List of devices attached\n%s\tdevice' % SERIAL,
             ('-s', SERIAL, 'shell', 'getprop ro.product.device'): 'churro',
             ('-s', SERIAL, 'shell', 'id -u'): '0'}

    def test_no_pop_to_read_exits_4_with_the_default(self):
        dev = ('-s', SERIAL, 'shell', 'getprop ro.product.device')
        for label, replies, extra in (
            ('adb silent', {}, ()),
            ('offline', {('devices',): 'List of devices attached\n%s\toffline' % SERIAL}, ()),
            ('unauthorized', {('devices',): 'List of devices attached\n%s\tunauthorized' % SERIAL}, ()),
            ('none', {('devices',): 'List of devices attached\n'}, ()),
            ('not a pop', {('devices',): 'List of devices attached\n%s\tdevice' % SERIAL, dev: 'cannoli'}, ()),
            ('no root', {('devices',): 'List of devices attached\n%s\tdevice' % SERIAL, dev: 'churro',
                         ('-s', SERIAL, 'shell', 'id -u'): '2000'}, ('--adb-root',)),
        ):
            code, text, calls = self._run(replies, extra)
            self.assertEqual(code, ic.CHECK_EXIT_NOT_READ, label)
            self.assertIn('Leave the Pop powered', text, label)
            for c in calls:
                self.assertNotIn('root', c[-1:], label)
                self.assertNotIn('push', c, label)

    def test_round10_check_pop_output_is_shareable(self):
        bid = '11111111-2222-3333-4444-555555555555'
        facts = {'boot': bid, 'uptime': 3000.0, 'running': False, 'marked': [], 'corrupted': [],
                 'claim': [['abcdef0123456789', bid, '100.0']],
                 'pending': [['/data/local/tmp/techo5-churro', 'boot_b', bid, 'fedcba9876543210']],
                 'misc_sha': '0' * 64, 'misc_head': ic.build_misc_image('a')[:1024]}
        with mock.patch.object(ic.FireOsSide, 'pop_state', return_value=facts):
            code, text, _ = self._run(self.READY)
        self.assertEqual(code, ic.CHECK_EXIT_DEFAULT)
        for secret in (SERIAL, 'abcdef0123456789', 'fedcba9876543210', bid):
            self.assertNotIn(secret, text, secret)
        # No host path (the --backups folder lives under the host's temp folder here).
        import re as _re
        self.assertIsNone(_re.search(r'(^|[\s(])' + _re.escape(tempfile.gettempdir()) + '/', text))
        self.assertIn('<serial>', text)
        self.assertIn('<backups dir>', text)

    def _run_in(self, replies, d, extra=()):
        err, out = io.StringIO(), io.StringIO()
        with mock.patch.object(ic, '_adb_out', side_effect=lambda exe, args, timeout=20: replies.get(tuple(args))), \
                contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            with self.assertRaises(SystemExit) as ctx:
                ic.main(['--check-pop', '--backups', d, '--work', os.path.join(d, 'w')] + list(extra))
        return ctx.exception.code, err.getvalue() + out.getvalue()

    def _clean_facts(self, head):
        return {'boot': '11111111-2222-3333-4444-555555555555', 'uptime': 10.0, 'running': False, 'marked': [],
                'corrupted': [], 'claim': [], 'pending': [], 'misc_sha': ic.sha(head), 'misc_head': head[:1024]}

    def test_round11_a_boot_command_is_reported_but_never_shown(self):
        head = bytearray(ic.build_misc_image('a'))
        head[:14] = b'boot-recovery\x00'
        args = b'recovery\n--update_package=/cache/%s/update.zip\n\x00' % SERIAL.encode()
        head[64:64 + len(args)] = args
        with mock.patch.object(ic.FireOsSide, 'pop_state', return_value=self._clean_facts(bytes(head))):
            code, text, _ = self._run(self.READY)
        self.assertEqual(code, ic.CHECK_EXIT_DEFAULT)
        self.assertIn('Fire OS left a boot command in misc', text)
        for secret in (SERIAL, '--update_package', 'boot-recovery', '/cache/'):
            self.assertNotIn(secret, text, secret)

    def test_round11_an_unreadable_backup_is_unverified_and_redacted(self):
        a_img = ic.build_misc_image('a')
        with tempfile.TemporaryDirectory() as d:
            bdir = os.path.join(d, SERIAL)
            os.makedirs(bdir)
            copy = os.path.join(bdir, 'misc.img')
            pathlib.Path(copy).write_bytes(a_img)
            os.chmod(copy, 0)
            try:
                if os.access(copy, os.R_OK):
                    self.skipTest('running with permissions that read a mode-000 file')
                with mock.patch.object(ic.FireOsSide, 'pop_state', return_value=self._clean_facts(a_img)):
                    code, text = self._run_in(self.READY, d)
            finally:
                os.chmod(copy, 0o600)
            self.assertEqual(code, ic.CHECK_EXIT_DEFAULT)
            self.assertIn('could not be read', text)
            for secret in (SERIAL, d, 'Permission', 'Errno'):
                self.assertNotIn(secret, text, secret)
            # A folder that cannot be listed: the same.
            os.chmod(bdir, 0)
            try:
                with mock.patch.object(ic.FireOsSide, 'pop_state', return_value=self._clean_facts(a_img)):
                    code, text = self._run_in(self.READY, d)
            finally:
                os.chmod(bdir, 0o700)
            self.assertEqual(code, ic.CHECK_EXIT_DEFAULT)
            self.assertNotIn(SERIAL, text)

    def test_round11_a_stale_claim_slot_a_result_exits_5_not_0(self):
        a_img = ic.build_misc_image('a')
        facts = self._clean_facts(a_img)
        facts['uptime'] = 2000.0
        facts['claim'] = [['abcdef0123456789', facts['boot'], '100.00']]
        with mock.patch.object(ic.FireOsSide, 'pop_state', return_value=facts), \
                mock.patch.object(ic, 'known_misc_images', return_value={'a': {ic.sha(a_img)}, 'b': set()}):
            code, text, _ = self._run(self.READY)
        self.assertEqual(code, ic.CHECK_EXIT_AFTER_STEPS)
        self.assertNotEqual(code, 0)
        self.assertIn('1. Stop the installer on every computer', text)

    def test_round11_installer_output_shows_the_home_folder_as_a_tilde(self):
        with tempfile.TemporaryDirectory() as home:
            with mock.patch.dict(os.environ, {'HOME': home}):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    ic.note('backup complete in %s/techo5-dot/backups/<serial>' % home)
                    ic.step('done; key in %s/x/assistant.key' % home)
                self.assertNotIn(home, out.getvalue())
                self.assertIn('~/techo5-dot/backups/<serial>', out.getvalue())
                with self.assertRaises(techo5lib.Fail) as ctx:
                    ic.fail('backup folder %s/backups/G0/ is incomplete' % home)
                self.assertNotIn(home, str(ctx.exception))
                self.assertIn('~/backups/G0/', str(ctx.exception))

    def test_round11_an_unexpected_error_is_redacted_and_exits_4(self):
        def boom(self_):
            raise RuntimeError('/home/someone/backups/%s/misc.img' % SERIAL)
        with mock.patch.object(ic.FireOsSide, 'pop_state', boom):
            code, text, _ = self._run(self.READY)
        self.assertEqual(code, ic.CHECK_EXIT_NOT_READ)
        self.assertIn('unexpected RuntimeError', text)
        self.assertNotIn(SERIAL, text)
        self.assertNotIn('/home/someone', text)

    def test_exit_status_3_for_the_default_and_0_for_a_verified_state(self):
        unknown = {'boot': None, 'uptime': None, 'running': None, 'marked': None, 'corrupted': None,
                   'claim': None, 'pending': None, 'misc_sha': None, 'misc_head': None}
        with mock.patch.object(ic.FireOsSide, 'pop_state', return_value=unknown):
            code, text, _ = self._run(self.READY)
        self.assertEqual(code, ic.CHECK_EXIT_DEFAULT)
        self.assertIn(DEFAULT_WORDS, text)
        a_img = ic.build_misc_image('a')
        clean = dict(unknown, boot='11111111-2222-3333-4444-555555555555', uptime=10.0, running=False, marked=[],
                     corrupted=[], claim=[], pending=[], misc_sha=ic.sha(a_img), misc_head=a_img[:1024])
        with mock.patch.object(ic.FireOsSide, 'pop_state', return_value=clean), \
                mock.patch.object(ic, 'known_misc_images', return_value={'a': {ic.sha(a_img)}, 'b': set()}):
            code, text, _ = self._run(self.READY)
        self.assertEqual(code, ic.CHECK_EXIT_VERIFIED)
        self.assertIn('power-cycling the Pop starts slot A', text)


class RoundSevenLostRoot(unittest.TestCase):
    """A rerun that does not find root again (no --adb-root) sees Fire OS without root and would take the
    USB route, which asks for the power to be pulled. If the unit shows an earlier install's claim or
    marker, or cannot be checked, it stops before any of that."""

    setUp = MainPaths.setUp
    _install_args = MainPaths._install_args
    _stand_ins = MainPaths._stand_ins
    _main = MainPaths._main

    def _run(self, answer):
        det = ic.detection('fireos', serial=SERIAL, props={'ro.serialno': SERIAL})
        calls = []

        def fake(exe, args, timeout=20):
            calls.append(tuple(args))
            return answer
        with self._main(det) as (flashed, verified, _, events):
            with mock.patch.object(ic, '_adb_out', side_effect=fake):
                try:
                    ic.main(self._install_args())
                    err = None
                except techo5lib.Fail as e:
                    err = str(e)
        return err, events, flashed, calls

    def test_a_pending_from_before_a_restart_does_not_block_the_usb_route(self):
        """su mode's PENDING survives restarts; one recorded under another boot ID is named as safe to
        delete and does not stop path (c). One from this boot, or with no boot ID readable, still does."""
        stale = ('BOOT 11111111-2222-3333-4444-555555555555\n'
                 'SEEN /data/local/tmp/techo5-churro/PENDING boot_b 00000000-0000-0000-0000-000000000000 t\nCHECKED')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            err, events, flashed, _ = self._run(stale)
        self.assertIsNone(err)
        self.assertIn('safe to delete', out.getvalue())
        self.assertIn(('window', 'access'), events)
        same = ('BOOT 11111111-2222-3333-4444-555555555555\n'
                'SEEN /data/local/tmp/techo5-churro/PENDING boot_b 11111111-2222-3333-4444-555555555555 t\nCHECKED')
        err, events, _, _ = self._run(same)
        self.assertIsNotNone(err)
        self.assertEqual(events, [])
        unknown = 'BOOT \nSEEN /data/local/tmp/techo5-churro/PENDING boot_b 0000 t\nCHECKED'
        err, events, _, _ = self._run(unknown)
        self.assertIsNotNone(err)

    def test_round9_a_truncated_boot_id_still_blocks_the_usb_route(self):
        bid = '11111111-2222-3333-4444-555555555555'
        out = 'BOOT %s\nSEEN /data/local/tmp/techo5-churro/PENDING boot_b %s t\nCHECKED' % (bid, bid[:10])
        err, events, _, _ = self._run(out)
        self.assertIsNotNone(err)
        self.assertEqual(events, [])

    def test_lost_root_rerun_stops_before_the_usb_route(self):
        for answer in ('SEEN /dev/techo5-churro.claim\nCHECKED',
                       'SEEN /data/local/tmp/techo5-churro/PENDING\nCHECKED', None, ''):
            err, events, flashed, calls = self._run(answer)
            self.assertIsNotNone(err, answer)
            self.assertIn('--adb-root', err)
            self.assertEqual((events, flashed), ([], []), answer)
            self.assertTrue(all(c[2] == 'shell' and 'ubiupdatevol' not in c[3] and 'rm ' not in c[3] for c in calls))
        err, events, flashed, _ = self._run('CHECKED')
        self.assertIsNone(err)
        self.assertIn(('window', 'access'), events)



class UntestedRouteGate(unittest.TestCase):
    """Paths (a) and (b) write only with --untested-route; without it a detected unit gets the message and
    nothing is written, while a dry run and --backup-only go on and say the route is flag-gated."""

    setUp = MainPaths.setUp
    _stand_ins = MainPaths._stand_ins
    _main = MainPaths._main
    _fireos = MainPaths._fireos
    _fireos_main = MainPaths._fireos_main

    def _args(self, *extra):
        h = self.h
        return h._base_args() + ['--ro-fit', h.ro_fit, '--boot-fit', h.boot_fit, '--rootfs', h.rootfs,
                                 '--wifi', 'TestNet', '--wifi-passphrase-file', h.pw_file,
                                 '--ssh-key', h.ssh_pub, '--name', 'Office Pop', '--force'] + list(extra)

    def test_without_the_flag_paths_a_and_b_write_nothing(self):
        det_a = ic.detection('unlocked', serial=SERIAL, facts=facts_of('unlocked-factory'))
        with self._main(det_a) as (flashed, verified, _, events):
            with self.assertRaises(techo5lib.Fail) as ctx:
                ic.main(self._args())
            self.assertFalse(ic.back_up_unit_ro.called)
        self.assertIn('has not been tested on a real unit yet', str(ctx.exception))
        self.assertIn('--untested-route', str(ctx.exception))
        self.assertIn('--check-pop', str(ctx.exception))
        self.assertEqual((flashed, verified, events), ([], [], []))

        det_b = ic.detection('rooted', serial=SERIAL, root='su')
        with self._fireos_main(det_b) as (written, events, flashed, _):
            with self.assertRaises(techo5lib.Fail) as ctx:
                ic.main(self._args())
        self.assertIn('path (b)', str(ctx.exception))
        self.assertEqual((written, events, flashed), ([], [], []))

        # The USB route landing in an unlocked fastboot (c -> a) stops before its backup too.
        with self._main(ic.detection('none'), 'unlocked', facts_of('unlocked-factory')) as (flashed, verified, _, ev):
            with self.assertRaises(techo5lib.Fail):
                ic.main(self._args())
            self.assertFalse(ic.back_up_unit_ro.called)
        self.assertEqual((flashed, verified), ([], []))

    def test_dry_run_and_backup_only_say_the_route_is_flag_gated(self):
        h = self.h
        det_a = ic.detection('unlocked', serial=SERIAL, facts=facts_of('unlocked-factory'))
        out = io.StringIO()
        with self._main(det_a), contextlib.redirect_stdout(out):
            ic.main(h._base_args() + ['--dry-run'])
        self.assertIn('needs --untested-route', out.getvalue())
        self.assertIn('path (a)', out.getvalue())
        det_b = ic.detection('rooted', serial=SERIAL, root='su')
        out = io.StringIO()
        with self._fireos_main(det_b) as (written, events, _, _), contextlib.redirect_stdout(out):
            ic.main(h._base_args() + ['--wifi', 'TestNet', '--wifi-passphrase-file', h.pw_file,
                                      '--ssh-key', h.ssh_pub, '--backup-only'])
        self.assertIn('needs --untested-route', out.getvalue())
        self.assertIn(('backup',), events)
        self.assertEqual(written, [])

    def test_with_the_flag_a_warning_comes_before_any_write(self):
        det_a = ic.detection('unlocked', serial=SERIAL, facts=facts_of('unlocked-factory'))
        out = io.StringIO()
        with self._main(det_a) as (flashed, _, _, _), contextlib.redirect_stdout(out):
            ic.main(self._args('--untested-route'))
        text = out.getvalue()
        self.assertIn('WARNING: --untested-route', text)
        self.assertLess(text.index('WARNING: --untested-route'), text.index('flashing'))
        self.assertEqual([v for v, _, _ in flashed], ['boot_b', 'tee2', 'uboot_b', 'misc'])



class VersionMarkerAndCommands(unittest.TestCase):
    """The 8349 RAM loader answers a same-length TECHO5 marker (following a test on techo5-dot#141), the
    installer stops before any kernel boot when that loader runs without its boot settings, the typed
    UNTESTED is required even with --force, and every command a message or the guide suggests parses."""

    def test_the_8349_loader_carries_the_marker_and_nothing_else_changes(self):
        stub = b'\x1f\x20\x03\xd5' * 64 + bytes.fromhex('e0039fd6')
        for build_id, stock_ver, want in (('8349', 'U-Boot 2019.04-g71f44a240c', 'U-Boot 2019.04-tffffffffff'),
                                          ('2023', 'U-Boot 2019.04-g566fab8', 'U-Boot 2019.04-g566fab8')):
            bl2, ub, pay = tc.make_test_bl2_and_uboot(build_id)
            table = dict(ic.UBOOT_BUILDS[build_id], payload_sha256=ic.sha(pay), access_sha256=None,
                         techo5b_sha256=None)
            with mock.patch.dict(ic.UBOOT_BUILDS, {build_id: table}):
                got_id, ver, access, techo5b = ic.build_loaders_from_bytes(
                    tc.FakeFitMod, tc.FakeImgMod, tc.FakeSigMod, ub, bl2, stub)
            self.assertEqual(ver, want, build_id)
            payload = tc.FakeFit(access[:struct_total(access)]).prop(tc.FakeSigMod.IMAGE, 'data')
            self.assertEqual(ic.loader_version_of(payload), want)
            self.assertEqual(stock_ver.encode() in payload, build_id == '2023')
        self.assertEqual(ic.loader_marker('U-Boot 2019.04-g0a0a16d'), 'U-Boot 2019.04-tfffffff')
        # Marking refuses to touch anything but the version string.
        buf = bytearray(b'\x00U-Boot 2019.04-g0a0a16d\x00' + b'x' * 32)
        ic.mark_loader_version(buf, '8349')
        self.assertEqual(bytes(buf), b'\x00U-Boot 2019.04-tfffffff\x00' + b'x' * 32)

    def _loader(self, answers):
        run_fb, sent = fake_fastboot([(SERIAL, answers)])
        r = ic.RamLoader('fastboot')
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(REAL_RAMLOADER, '_run_fb', run_fb))
        stack.enter_context(mock.patch.object(ic, 'find_pop_fastboot_usb', return_value=[SERIAL]))
        stack.enter_context(mock.patch.object(r, 'window'))
        self.addCleanup(stack.close)
        return r, sent

    def test_marker_without_boot_settings_is_the_newer_chain_stop(self):
        marker = 'U-Boot 2019.04-tfffffff'
        ours = answers_of('issue141-locked', **{'version-bootloader': 'version-bootloader: %s\nFinished.' % marker})
        r, sent = self._loader(ours)
        with self.assertRaises(techo5lib.Fail) as ctx:
            r.load(b'x', marker, detect=True)
        msg = str(ctx.exception)
        self.assertIn("TECHO5's RAM loader is running", msg)
        self.assertIn('Nothing was written and nothing was booted', msg)
        self.assertNotIn('XDA', msg)
        self.assertNotIn("Amazon's own", msg)
        self.assertFalse(any(a[0] == 'boot' for a in sent))
        # Stock answers (no marker) are Amazon's own locked fastboot: the old stop, path (d).
        r, sent = self._loader(RECORDED['issue141-locked'])
        self.assertEqual(r.load(b'x', marker, detect=True), 'locked')
        with self.assertRaises(techo5lib.Fail) as ctx:
            ic.refuse_state(ic.detection('locked', facts=facts_of('issue141-locked')))
        self.assertIn("Amazon's own", str(ctx.exception))

    def test_typed_untested_is_required_even_with_force(self):
        h_case = MainPaths('test_path_c_unchanged')
        h_case.setUp()
        self.addCleanup(h_case.doCleanups)
        args = h_case._install_args()          # carries --force and --untested-route
        self.assertIn('--force', args)
        cases = (
            ('a', ic.detection('unlocked', serial=SERIAL, facts=facts_of('unlocked-factory')), None),
            ('usb->a', ic.detection('none'), ('unlocked', facts_of('unlocked-factory'))),
        )
        for label, det, window in cases:
            kw = {} if window is None else {'window_state': window[0], 'window_facts': window[1]}
            with h_case._main(det, **kw) as (flashed, verified, _, _), \
                    mock.patch.object(ic, 'typed_confirm', return_value=False):
                with self.assertRaises(techo5lib.Fail) as ctx:
                    ic.main(args)
                self.assertFalse(ic.back_up_unit_ro.called, label)
            self.assertIn('UNTESTED typed', str(ctx.exception), label)
            self.assertEqual((flashed, verified), ([], []), label)
        det_b = ic.detection('rooted', serial=SERIAL, root='su')
        with h_case._fireos_main(det_b) as (written, events, _, _), \
                mock.patch.object(ic, 'typed_confirm', return_value=False):
            with self.assertRaises(techo5lib.Fail):
                ic.main(args)
        self.assertEqual((written, events), ([], []))
        # The real typed_confirm: no terminal or a wrong word is a no.
        with mock.patch.dict(os.environ, {'TECHO5_NO_PROMPT': '1'}):
            self.assertFalse(ic.typed_confirm('UNTESTED'))
        with mock.patch.object(ic, 'interactive', return_value=True), \
                mock.patch('builtins.input', return_value='untested'):
            self.assertFalse(ic.typed_confirm('UNTESTED'))
        with mock.patch.object(ic, 'interactive', return_value=True), \
                mock.patch('builtins.input', return_value='UNTESTED'):
            self.assertTrue(ic.typed_confirm('UNTESTED'))

    def test_every_suggested_command_parses(self):
        import shlex
        prefix = 'python3 tools/install-churro.py'
        cmds = [ic.CHECK_POP_CMD, ic.CHECK_POP_CMD + ' --adb-root', ic.CHECK_POP_CMD + ' --backups /x',
                ic.DRY_RUN_CMD]
        guide = ''.join(pathlib.Path(HERE, '..', 'docs', page).read_text()
                        for page in ('install-churro.md', 'churro-details.md'))
        joined = guide.replace('\\\n', ' ')
        for line in joined.splitlines():
            line = line.strip().strip('`')
            if line.startswith(prefix):
                cmds.append(re.sub(r'\s+', ' ', line))
        self.assertGreater(len(cmds), 8)
        for cmd in cmds:
            self.assertTrue(cmd.startswith(prefix), cmd)
            argv = shlex.split(cmd[len(prefix):])
            try:
                with contextlib.redirect_stderr(io.StringIO()):
                    ic.parse_args(argv)
            except SystemExit:
                self.fail('does not parse: %s' % cmd)

    def test_the_dry_run_lines_to_post_carry_no_path(self):
        h_case = MainPaths('test_path_c_unchanged')
        h_case.setUp()
        self.addCleanup(h_case.doCleanups)
        h = h_case.h
        out = io.StringIO()
        with h_case._main(ic.detection('none')), contextlib.redirect_stdout(out):
            ic.main(h._base_args() + ['--dry-run'])
        text = out.getvalue()
        shared = [l for l in text.splitlines() if l.startswith('== unit state') or 'chosen:' in l
                  or l.startswith('result:') or l.startswith('== dry run')]
        self.assertTrue(shared)
        for l in shared:
            self.assertNotIn(h.d, l)
            self.assertNotIn('/', l.replace('path (', ''), l) if 'docs/' not in l else None


def struct_total(img):
    import struct as _s
    return _s.unpack('>I', img[4:8])[0]



class ShareableResultLine(unittest.TestCase):
    """Every run ends with one fixed-text 'result:' line; with the '== unit state' block and the 'chosen:'
    line it is all a person is asked to post, and none of them carries a path, serial or token, also when
    the run fails (checked on the real stdout and stderr through run_main)."""

    setUp = MainPaths.setUp
    _stand_ins = MainPaths._stand_ins
    _main = MainPaths._main
    _install_args = MainPaths._install_args

    def _run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                ic.run_main(lambda: ic.main(argv))
                code = 0
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def _shared(self, text):
        """Every line a person is asked to post: each whole '== unit state' block through its 'chosen:'
        line, and the 'result:' line."""
        out, inside = [], False
        for l in text.splitlines():
            if l.startswith('== unit state'):
                inside = True
            if inside:
                out.append(l)
                if l.lstrip().startswith('chosen:'):
                    inside = False
            elif l.startswith('result:'):
                out.append(l)
        return out

    def _assert_clean(self, text):
        shared = self._shared(text)
        results = [l for l in shared if l.startswith('result:')]
        self.assertEqual(len(results), 1, text)
        for l in shared:
            self.assertNotIn(self.h.d, l)
            self.assertNotIn(SERIAL, l)
            self.assertNotIn(tempfile.gettempdir() + '/', l)
            self.assertNotIn(os.path.expanduser('~'), l) if os.path.expanduser('~') != '/' else None
        return results[0]

    def test_missing_checkout_gives_the_other_line(self):
        h = self.h
        missing = os.path.join(h.d, 'no-such-firebreak')
        env = {k: v for k, v in os.environ.items() if k not in ('TECHO5_CHURRO_NO_REEXEC', 'TECHO5_CHURRO_REEXEC')}
        with mock.patch.dict(os.environ, env, clear=True):
            code, out, err = self._run_main(['--firebreak', missing, '--laser-os-builder', missing, '--echo64', missing,
                                             '--dry-run'])
        self.assertEqual(code, 1)
        self.assertIn(missing, err)                        # the error line has the path: not for posting
        self.assertEqual(self._assert_clean(out + err), 'result: ' + ic.RESULTS['other'])

    def test_symlinked_work_folder_gives_the_other_line(self):
        h = self.h
        real = os.path.join(h.d, 'real-work')
        os.makedirs(real)
        link = os.path.join(h.d, 'linked-work')
        os.symlink(real, link)
        with self._main(ic.detection('none')):
            code, out, err = self._run_main(h._base_args() + ['--dry-run', '--work', link])
        self.assertEqual(code, 1)
        self.assertIn('chosen:', out)
        self.assertEqual(self._assert_clean(out + err), 'result: ' + ic.RESULTS['other'])

    def test_known_stops_and_finishes_have_their_fixed_lines(self):
        h = self.h
        # #141: TECHO5's loader answers its marker without its boot settings.
        def load(self_, access_bytes, expected_version, detect=False):
            ans = answers_of('issue141-locked', **{'version-bootloader': 'version-bootloader: %s\nFinished.'
                                                   % expected_version})
            run_fb, _ = fake_fastboot([(SERIAL, ans)])
            with mock.patch.object(REAL_RAMLOADER, '_run_fb', run_fb), \
                    mock.patch.object(ic, 'find_pop_fastboot_usb', return_value=[SERIAL]), \
                    mock.patch.object(REAL_RAMLOADER, 'window', lambda self__, b: None):
                return real_load(self_, access_bytes, expected_version, detect)
        real_load = REAL_RAMLOADER.load
        with self.h._patched_env():
            with mock.patch.object(ic, 'RamLoader', REAL_RAMLOADER), mock.patch.object(REAL_RAMLOADER, 'load', load):
                code, out, err = self._run_main(h._base_args() + ['--ro-fit', h.ro_fit, '--wifi', 'N',
                                                                  '--wifi-passphrase-file', h.pw_file,
                                                                  '--ssh-key', h.ssh_pub, '--backup-only'])
        self.assertEqual(code, 1)
        self.assertEqual(self._assert_clean(out + err), 'result: ' + ic.RESULTS['newer-chain'])
        # Path (d), the untested-route stop, and a dry run that finishes.
        det_d = ic.detection('locked', serial=SERIAL, facts=facts_of('issue141-locked'))
        with self._main(det_d):
            _, out, err = self._run_main(h._base_args() + ['--dry-run'])
        self.assertEqual(self._assert_clean(out + err), 'result: ' + ic.RESULTS['locked'])
        det_a = ic.detection('unlocked', serial=SERIAL, facts=facts_of('unlocked-factory'))
        with self._main(det_a):
            _, out, err = self._run_main([x for x in self._install_args() if x != '--untested-route'])
        self.assertEqual(self._assert_clean(out + err), 'result: ' + ic.RESULTS['untested-a'])
        with self._main(ic.detection('none')):
            code, out, err = self._run_main(h._base_args() + ['--dry-run'])
        self.assertEqual(code, 0)
        self.assertEqual(self._assert_clean(out + err), 'result: ' + ic.RESULTS['dry-run-c'])

    def test_the_unit_state_block_never_shows_a_serial(self):
        mac = '00:11:22:33:44:55'
        for det in (
            ic.detection('rooted', serial=SERIAL, root='adbd',
                         props={'ro.serialno': SERIAL, 'ro.product.device': 'churro',
                                'ro.build.version.number': '0000000000', 'ro.boot.slot_suffix': '_a'}),
            ic.detection('fireos', serial=SERIAL, props={'ro.serialno': SERIAL, 'ro.product.device': 'churro'}),
            ic.detection('techo5-uboot', serial=SERIAL, facts=dict(facts_of('techo5-uboot'), t5='2cnf (%s)' % SERIAL,
                                                                    product='churro %s' % mac)),
            ic.detection('locked', serial=SERIAL, facts=facts_of('issue141-locked')),
        ):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                ic.show_detection(det)
            block = self._shared(out.getvalue())
            self.assertTrue(block and block[-1].lstrip().startswith('chosen:'), block)
            for line in block:
                self.assertNotIn(SERIAL, line, det['state'])
                self.assertNotIn(mac, line, det['state'])
                self.assertNotIn('ro.serialno', line, det['state'])
        # The internal identity check still has the serial.
        det = ic.detection('rooted', serial=SERIAL, root='adbd', props={'ro.serialno': SERIAL})
        self.assertEqual(det['props']['ro.serialno'], SERIAL)

    def test_every_result_line_is_fixed_text(self):
        for key, text in ic.RESULTS.items():
            self.assertNotIn('%', text, key)
            self.assertNotIn('/', text.replace('(a)', '').replace('(b)', ''), key)



if __name__ == '__main__':
    unittest.main()
