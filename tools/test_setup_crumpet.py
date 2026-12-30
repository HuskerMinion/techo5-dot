#!/usr/bin/env python3
"""Offline tests for setup-crumpet.py: whole runs, a person's answers and all, against the made-up Echo Dot of
test_install_crumpet.py, this time a locked one, and a stand-in for echo-mt8167-installer that asks what the real one
asks and unlocks it.

    python3 tools/test_setup_crumpet.py

The runs against that Dot need a Linux shell and are skipped elsewhere.
"""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import unittest
import zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import techo5lib  # noqa: E402
import test_install_crumpet as base  # noqa: E402
from test_install_crumpet import LINUX, PRELOADER, SERIAL, TEE1, read, write  # noqa: E402

ic = base.ic
spec = importlib.util.spec_from_file_location('setup_crumpet', os.path.join(HERE, 'setup-crumpet.py'))
sc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sc)
sc.ic = ic  # the one whose sizes and sums the made-up Dot's patches change

# What the unlock prints and asks on this way through it, in its words and order (install_echo.py 1.0.3).
WIZARD = r'''
import json, os, sys, time
root = os.environ['FAKE_DOT']
fault = lambda n: os.path.exists(root + '/faults/' + n)
def event(kind, **more):
    print(json.dumps(dict(event=kind, **more)), flush=True)
def stop(text, code=1):
    print(text, file=sys.stderr)
    sys.exit(code)
assert sys.argv[1:4] == ['--bootchain-only', '--no-block-ota', '--adb'], sys.argv
print('Python 3 and ADB are ready.')
if open(root + '/state').read() != 'rescue' or fault('lost'):
    if input('Press Enter to check again, or Q to quit: ') == 'q':
        stop('Fastboot and recovery: Cancelled.')
print('Optional full partition backup, including both slots, Userdata, and device data.')
if input('Back up to the PC before installation? Enter/Y = Yes, N = No: ') != 'y':
    stop('no backup')
print('Press Enter to use %s/private-backups/full-0' % root)
folder = input('New backup directory on the PC: ')
if fault('new-question'):
    assert input('Is it raining? ') == 'no'
print('Mode: Bootchain only (Amazon OTA blocking disabled).')
if input('Type YES to install bootchain support, or anything else to cancel: ') != 'YES':
    stop('Boot patch: Cancelled.')
os.mkdir(folder)
print('Backing up tee1: 5242880 bytes')
open(folder + '/tee1.bin', 'wb').write(b'x' * 100)
if fault('slow-copy'):
    time.sleep(30)
print('Verified tee1')
json.dump({'state': 'incomplete' if fault('half-copy') else 'complete',
           'partitions': [{'file': 'tee1.bin', 'size': 100}]}, open(folder + '/manifest.json', 'w'))
print('Partition backup completed: ' + folder)
if fault('unknown-firmware'):
    stop('Bootchain patch installation: installation requires the qualified stock preloader and TEE1')
parts = ['tee1-block0', 'tee1-block11', 'brhgptpl_0-block0']
event('write', region=parts[0])
if fault('slow-write'):
    open(root + '/writing', 'w').close()
    time.sleep(3)
if fault('dies'):
    sys.exit(1)
event('verified', region=parts[0])
for part in parts[1:]:
    event('write', region=part)
    if part != parts[-1]:
        event('verified', region=part)
if fault('rolls-back') or fault('no-way-back') or fault('dies-putting-back'):
    for part in reversed(parts):
        if part == parts[0] and not fault('rolls-back'):
            if fault('no-way-back'):
                stop('Bootchain patch installation: ROLLBACK FAILED; keep RAM recovery powered: ' + part)
            os.kill(os.getpid(), 9)
        event('rollback-verified', region=part)
    stop('Bootchain patch installation: readback mismatch: ' + parts[-1])
event('verified', region=parts[-1])
event('install-complete', reboot=False)
for name, part in (('unlocked-tee1', 'mtd12'), ('unlocked-preloader', 'mtd0')):
    open(root + '/dev/mtd/' + part, 'wb').write(open(root + '/' + name, 'rb').read())
if fault('stays-on'):
    stop('Finish and poweroff: Bootchain patch succeeded, but unmount/poweroff failed. Check RAM recovery')
open(root + '/state', 'w').write('off')
print('Bootchain patch is installed and verified.')
print('Disconnect power, then reconnect it without holding the Action button.')
'''

FASTBOOT = base.ENTER.replace("assert '--bundle'", r'''
if '--detect-board' in sys.argv:
    said = root + '/faults/board'
    said = open(said).read() if os.path.exists(said) else 'crumpet'
    if state != 'fastboot':
        said = 'Fastboot device 0bb4:0c01 not found'
    if ' ' in said:
        sys.stderr.write(json.dumps({'success': False, 'error': 'RuntimeError', 'detail': said}, indent=2))
        sys.exit(1)
    print(json.dumps({'success': True, 'board': said, 'fastboot': {'board': said}}, indent=2))
    sys.exit(0)
''' + "assert '--bundle'")
compile(FASTBOOT, 'run_echo_fastboot.py', 'exec')
assert '--detect-board' in FASTBOOT


class Person(unittest.TestCase):
    """The made-up Dot, and somebody who answers."""

    setUp_ = base.Bench.setUp
    wait_for = base.Bench.wait_for

    def setUp(self):
        self.setUp_()
        write(self.mt8167 + '/tools/run_echo_fastboot.py', FASTBOOT)
        write(self.mt8167 + '/tools/install_echo.py', WIZARD)
        self.asked, self.waits = [], []
        self.answers = {'Do you have all that': 'y', 'Type UNLOCK': 'UNLOCK', 'Type ERASE': 'ERASE',
                        'Let Home Assistant add it': ''}
        self.starts = 'fastboot'
        for p in (mock.patch.object(sc, 'WIZARD_SHA256', hashlib.sha256(WIZARD.encode()).hexdigest()),
                  mock.patch.object(sc, 'prepare_unlock', lambda folder, python: None),
                  mock.patch.object(sc, 'get_python', lambda a, folder: sys.executable),
                  mock.patch.object(sc, 'keep_awake', lambda pid: None), mock.patch.object(sc, 'right_python', lambda: None), mock.patch.object(sc, 'interactive', lambda: True),
                  mock.patch.object(ic, 'interactive', lambda: True), mock.patch.object(techo5lib, 'interactive', lambda: True),
                  mock.patch.object(sc, 'wait_for', self.waiting), mock.patch.object(sc, 'serial_access_problems', lambda: []),
                  mock.patch.object(ic, 'check_serial_access', lambda must: None),
                  mock.patch.object(ic, 'wait_healthy', lambda serial: True), mock.patch('builtins.input', self.person)):
            p.start()
            self.addCleanup(p.stop)

    def dot(self, name='dot', locked=True, **kw):
        if locked:
            kw.update(tee1=b'T' * len(TEE1), preloader=b'P' * len(PRELOADER))
        d = self.d = base.Bench.dot(self, name, **kw)
        write(d.root + '/unlocked-tee1', TEE1)
        write(d.root + '/unlocked-preloader', PRELOADER)
        write(d.root + '/state', 'off')
        return d

    def person(self, question):
        self.asked.append(question)
        for words, answer in self.answers.items():
            if words in question:
                return answer(self) if callable(answer) else answer
        raise AssertionError('nobody told the person what to say to: ' + question)

    def waiting(self, what, seconds, test, every=5, hint=None):
        """Waiting for the Dot is when the person does what they were asked with the plug."""
        self.waits.append(what)
        if test():
            return
        write(self.d.root + '/state', 'off' if 'unplugged' in what else 'fastboot')
        for _ in range(3):
            if test():
                return
        self.hint = hint and hint()
        techo5lib.fail('timed out waiting for ' + what)

    def go(self, *args):
        """(what it printed, why it stopped or None)."""
        cmd = ['setup-crumpet.py', '--mt8167', self.mt8167, '--adb', self.adb, '--backups', self.tmp + '/backups', '--work',
               self.tmp + '/work', '--rootfs', self.rootfs, '--inputs', self.tmp, '--name', 'Kitchen', '--wifi', 'Casa',
               '--wifi-passphrase-file', self.tmp + '/pass'] + list(args)
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', cmd), contextlib.redirect_stdout(out):
            try:
                sc.main()
            except techo5lib.Fail as e:
                return out.getvalue(), str(e)
        return out.getvalue(), None

    def unlocked(self):
        return read(self.d.part('tee1')) == TEE1


@unittest.skipUnless(LINUX, 'needs a Linux shell')
class Whole(Person):
    def test_from_locked_to_techo5(self):
        d = self.dot()
        fire_os = read(d.part('boot_a')), read(d.root + '/dev/ubi1_0')
        out, stopped = self.go()
        self.assertIsNone(stopped, out)
        self.assertTrue(self.unlocked())
        self.assertEqual(d.slots(), (0x8e, 0x8f))
        self.assertEqual((read(d.part('boot_a')), read(d.root + '/dev/ubi1_0')), fire_os)
        self.assertTrue(os.path.exists(d.file('misc/echolocal/adopt-on-first-start')))
        # The button was asked for twice: for the unlock, and for the install.
        self.assertEqual(self.waits, ['the Dot', 'the Dot'])
        # The unlock's own questions were answered for the person, and its events said in words.
        self.assertFalse([q for q in self.asked if 'YES' in q or 'Back up' in q])
        self.assertIn('copying tee1 (5 MB)', out)
        self.assertIn('writing tee1-block0', out)
        self.assertNotIn('{"event"', out)
        self.assertNotIn('without holding', out)
        copies = [f for f in os.listdir(self.tmp + '/backups') if f.startswith('crumpet-full-')]
        self.assertEqual(len(copies), 1)
        self.assertIn('the copy of the Dot is whole', out)
        self.assertFalse(os.path.exists(self.tmp + '/work/crumpet-unlock.pid'))
        # What it warned of came before the question.
        self.assertLess(out.index('dead for good'), out.index('copying tee1'))
        self.assertEqual([out.index('Step %d' % n) for n in range(1, 7)], sorted(out.index('Step %d' % n) for n in range(1, 7)))

    def test_a_dot_unlocked_before(self):
        self.dot(locked=False)
        out, stopped = self.go()
        self.assertIsNone(stopped, out)
        self.assertIn('unlocked already', out)
        self.assertFalse([q for q in self.asked if 'UNLOCK' in q])
        self.assertEqual(self.waits, ['the Dot'])

    def test_run_again_after_the_unlock(self):
        d = self.dot()
        self.answers['Type ERASE'] = 'not now'
        self.assertIn('stopped', self.go()[1])
        self.assertTrue(self.unlocked())
        self.assertEqual(d.slots(), (0x8f, 0x8e))
        self.answers['Type ERASE'] = 'ERASE'
        self.asked.clear()
        # The Dot is still in the rescue: no button.
        self.waits.clear()
        out, stopped = self.go()
        self.assertIsNone(stopped, out)
        self.assertEqual(self.waits, [])
        self.assertFalse([q for q in self.asked if 'UNLOCK' in q])
        self.assertEqual(d.slots(), (0x8e, 0x8f))

    def test_with_a_key(self):
        d = self.dot()
        self.answers['Let Home Assistant add it'] = 'n'
        out, stopped = self.go()
        self.assertIsNone(stopped, out)
        self.assertIn(read(d.file('misc/echolocal/psk')).decode().strip(), out)

    def misc_b(self):
        record = bytearray(b'\xff' * 2097152)
        record[0x360:0x367] = b'\0ABB\1\x8e\x8f'
        return bytes(record)

    def test_fire_os_in_slot_b(self):
        d = self.dot(misc=self.misc_b())
        seen = []

        def started(person):
            seen.append((d.slots(), read(d.root + '/state')))
            return 'y'
        self.answers.update({'switch it to the first copy': 'y', 'Did Fire OS start': started})
        out, stopped = self.go()
        self.assertIsNone(stopped, out)
        # Asked with slot A selected and the Dot out of the rescue.
        self.assertEqual(seen, [((0x8f, 0x8e), b'off')])
        self.assertEqual(d.slots(), (0x8e, 0x8f))
        self.assertEqual(self.waits, ['the Dot', 'the Dot', 'the Dot to be unplugged', 'the Dot'])

    def test_fire_os_does_not_start_from_slot_a(self):
        d = self.dot(misc=self.misc_b())
        before = d.fingerprint(but=('tee1', 'brhgptpl_0', 'misc'))
        self.answers.update({'switch it to the first copy': 'y', 'Did Fire OS start': 'n'})
        out, stopped = self.go()
        self.assertIn('second copy again', stopped)
        self.assertEqual(d.slots(), (0x8e, 0x8f))
        self.assertEqual(d.fingerprint(but=('tee1', 'brhgptpl_0', 'misc')), before)
        self.assertNotIn('Installed', out)

    def test_slot_a_never_started(self):
        misc = bytearray(self.misc_b())
        misc[0x365] = 0x0e
        d = self.dot(misc=bytes(misc))
        self.assertIn('no way back', self.go()[1])
        self.assertEqual(d.slots(), (0x0e, 0x8f))


@unittest.skipUnless(LINUX, 'needs a Linux shell')
class Stops(Person):
    """What can go wrong, and that what it says is so."""

    def stops(self, *words, untouched=True, args=()):
        before = self.d.fingerprint()
        out, stopped = self.go(*args)
        self.assertIsNotNone(stopped, out)
        for w in words:
            self.assertIn(w, stopped)
        if untouched:
            self.assertEqual(self.d.fingerprint(), before)
        self.assertNotIn('Installed', out)
        return out, stopped

    def test_the_person_is_not_ready(self):
        self.dot()
        self.answers['Do you have all that'] = 'n'
        out, stopped = self.go()
        self.assertIsNone(stopped)
        self.assertNotIn('Step 1', out)

    def test_the_person_does_not_want_the_risk(self):
        for said in ('', 'yes', 'unlock'):
            self.dot('dot' + said)
            self.answers['Type UNLOCK'] = said
            self.stops('nothing was changed')

    def test_the_release_is_not_for_this_dot(self):
        self.dot()
        base.rootfs(self.rootfs, {k: v for k, v in base.FILES.items() if 'crumpet' not in k})
        self.stops('has not been touched', 'next one')
        self.assertEqual(self.waits, [])

    def test_the_dot_with_a_clock(self):
        self.dot().fault('board', 'doebrite')
        self.stops('with a clock', 'Nothing was written')

    def test_a_fire_os_the_unlock_does_not_know(self):
        self.dot().fault('board', "Unexpected crumpet LK build: 'OKAY1' (expected OKAY2)")
        self.stops('does not know this Dot', 'Unexpected crumpet LK')

    def test_no_dot(self):
        self.dot().fault('board', 'Fastboot device 0bb4:0c01 not found')
        self.stops('timed out')
        self.assertIn('TM5', self.hint)

    def test_linux_says_no(self):
        self.dot().fault('board', '[Errno 13] Access denied (insufficient permissions)')
        self.stops('timed out')
        self.assertIn('udevadm', self.hint)

    def test_the_dot_goes_away_before_the_unlock(self):
        self.dot().fault('lost')
        self.stops('before writing anything')

    def test_a_firmware_the_unlock_refuses(self):
        self.dot().fault('unknown-firmware')
        self.stops('before writing anything', 'qualified stock')

    def test_a_failed_unlock_that_was_put_back(self):
        self.dot().fault('rolls-back')
        out, stopped = self.stops('put the Dot back as it was', 'readback mismatch')
        for part in ('tee1-block0', 'tee1-block11', 'brhgptpl_0-block0'):
            self.assertIn('put back ' + part, out)
        self.assertNotIn('DO NOT UNPLUG', stopped)

    def test_a_failed_unlock_that_was_not(self):
        for fault in ('no-way-back', 'dies', 'dies-putting-back'):
            self.dot(fault).fault(fault)
            out, stopped = self.stops('DO NOT UNPLUG THE DOT', args=('--backups', self.tmp + '/backups-' + fault,
                                                                     '--work', self.tmp + '/work-' + fault))
            self.assertNotIn('You can unplug', stopped)

    def test_run_again_after_one_that_was_not(self):
        d = self.dot()
        d.fault('dies-putting-back')
        self.stops('DO NOT UNPLUG THE DOT')
        os.remove(d.root + '/faults/dies-putting-back')
        self.answers['Has that Dot been unplugged'] = 'n'
        self.waits.clear()
        self.stops('DO NOT UNPLUG THE DOT', 'crumpet-unlock-')
        self.assertEqual(self.waits, [])  # nobody was told to touch the plug
        self.answers['Has that Dot been unplugged'] = 'y'
        out, stopped = self.go('--backups', self.tmp + '/backups-2')
        self.assertIsNone(stopped, out)
        self.assertTrue(self.unlocked())

    def test_unlocked_and_still_on(self):
        self.dot().fault('stays-on')
        self.stops('is unlocked', 'run this again', untouched=False)
        self.waits.clear()
        self.assertIsNone(self.go()[1])

    def test_an_unlock_that_does_not_show(self):
        d = self.dot()
        write(d.root + '/unlocked-tee1', b'T' * len(TEE1))
        self.stops('is not on this Dot', untouched=False)
        self.assertEqual(d.slots(), (0x8f, 0x8e))

    def test_a_copy_that_is_not_whole(self):
        self.dot().fault('half-copy')
        out, stopped = self.go()
        self.assertIsNone(stopped, out)
        self.assertIn('is not whole', out)
        self.assertNotIn('the copy of the Dot is whole', out)

    def test_a_question_this_does_not_know(self):
        self.dot().fault('new-question')
        self.answers['Is it raining'] = 'no'
        out, stopped = self.go()
        self.assertIsNone(stopped, out)
        self.assertIn('Is it raining? ', self.asked[2])
        self.assertIn('does not know', out)

    def test_a_phone_is_connected_too(self):
        self.dot()
        phones = [[('PHONE', 'device', 'Pixel')], [('PHONE', 'device', 'Pixel')], []]
        real = sc.adb_devices
        self.answers['Unplug it (a phone'] = ''
        with mock.patch.object(sc, 'adb_devices', lambda adb: real(adb) + (phones.pop(0) if phones else [])):
            out, stopped = self.go()
        self.assertIsNone(stopped, out)
        self.assertIn('Pixel', out)

    def test_an_old_adb_that_does_not_see_the_rescue(self):
        d = self.dot(locked=False)
        restarted = []
        first = [techo5lib.Fail('the rescue does not start')]
        real = ic.enter_rescue

        def enter(*args):
            if first:
                write(d.root + '/state', 'off')
                raise first.pop()
            real(*args)

        def restart(adb):
            restarted.append(adb)
            write(d.root + '/state', 'rescue')
        with mock.patch.object(ic, 'enter_rescue', enter), mock.patch.object(sc, 'restart_adb', restart):
            out, stopped = self.go()
        self.assertIsNone(stopped, out)
        self.assertEqual(restarted, [self.adb])


class Runner(unittest.TestCase):
    """The unlock's stand-in under the runner alone, with the person at the keyboard in a hurry."""

    def setUp(self):
        tmp = base.tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        for name, data in (('state', 'rescue'), ('unlocked-tee1', 'x'), ('unlocked-preloader', 'x'), ('wizard.py', WIZARD),
                           ('dev/mtd/mtd0', ''), ('dev/mtd/mtd12', '')):
            write(os.path.join(self.tmp, name), data)
        p = mock.patch.dict(os.environ, {'FAKE_DOT': self.tmp})
        p.start()
        self.addCleanup(p.stop)
        self.pid = self.tmp + '/pid'
        self.w = sc.Wizard([sys.executable, self.tmp + '/wizard.py', '--bootchain-only', '--no-block-ota', '--adb', 'adb'],
                           self.tmp + '/log', self.pid, [(sc.ASK_BACKUP, 'y'), (sc.ASK_BACKUP_FOLDER, self.tmp + '/copy'),
                                                         (sc.ASK_GO, 'YES')] + [(q, 'q') for q in sc.ASK_LOST])

    def interrupt_when(self, test):
        def later():
            for _ in range(400):
                if test():
                    os.kill(os.getpid(), signal.SIGINT)
                    return
                time.sleep(0.02)
        threading.Thread(target=later, daemon=True).start()

    def run_it(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = self.w.run()
        return code, out.getvalue()

    def test_the_computer_stays_awake_for_as_long_as_the_unlock_runs(self):
        kept = []
        with mock.patch.object(sc, 'keep_awake', lambda pid: kept.append((pid, int(read(self.tmp + '/self'))))):
            self.w.cmd[1:1] = ['-c', 'import os, runpy, sys; open(%r, "w").write(str(os.getpid())); sys.argv = sys.argv[1:]; '
                                     'runpy.run_path(sys.argv[0])' % (self.tmp + '/self')]
            real = subprocess.Popen

            def popen(*args, **kw):
                p = real(*args, **kw)
                while not (os.path.exists(self.tmp + '/self') and read(self.tmp + '/self')):
                    time.sleep(0.02)
                return p
            with mock.patch.object(sc.subprocess, 'Popen', popen):
                self.assertEqual(self.run_it()[0], 0)
        self.assertEqual([a for a, _ in kept], [b for _, b in kept])
        self.assertEqual(len(kept), 1)

    def test_what_keeps_it_awake_follows_that_process(self):
        for mac in (True, False):
            with mock.patch.object(sc, 'IS_MACOS', mac), mock.patch.object(sc.shutil, 'which', lambda name: name), \
                    mock.patch.object(sc.subprocess, 'Popen') as popen:
                sc.keep_awake(4321)
            self.assertIn('4321' if mac else '--pid=4321', popen.call_args[0][0])

    def test_nobody_else_can_read_the_copy(self):
        before = os.umask(0o022)
        self.addCleanup(os.umask, before)
        self.assertEqual(self.run_it()[0], 0)
        self.assertEqual(os.stat(self.tmp + '/copy').st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(self.tmp + '/copy/tee1.bin').st_mode & 0o777, 0o600)

    def test_what_a_cut_short_unlock_left(self):
        def said(*events):
            return ''.join(json.dumps(dict(event=e, **({'region': r} if r else {}))) + '\n' for e, r in events)
        a, b = 'tee1-block0', 'tee1-block11'
        for events, half in (((), False),
                             ((('write', a),), True),
                             ((('write', a), ('verified', a)), True),
                             ((('write', a), ('verified', a), ('write', b), ('rollback-verified', b)), True),
                             ((('write', a), ('write', b), ('rollback-verified', b), ('rollback-verified', a)), False),
                             ((('write', a), ('verified', a), ('install-complete', None)), False)):
            self.assertEqual(sc.half_changed(said(*events)), half, events)
        whole = said(('write', a), ('rollback-verified', a))
        self.assertTrue(sc.half_changed(whole + '{"event": "write", "regi'))
        self.assertTrue(sc.half_changed(said(('write', a)) + '{"event": "rollback-verified", "region": "tee1-bl'))
        self.assertTrue(sc.half_changed(whole + 'ROLLBACK FAILED; keep RAM recovery powered'))

    def test_ctrl_c_while_it_copies_stops_it(self):
        write(self.tmp + '/faults/slow-copy', '')
        self.interrupt_when(lambda: os.path.exists(self.tmp + '/copy/tee1.bin'))
        started = time.time()
        with self.assertRaises(KeyboardInterrupt):
            self.run_it()
        self.assertLess(time.time() - started, 15)
        self.assertNotIn(b'"event"', read(self.tmp + '/log'))

    def test_ctrl_c_while_it_writes_does_not(self):
        write(self.tmp + '/faults/slow-write', '')
        self.interrupt_when(lambda: os.path.exists(self.tmp + '/writing'))
        code, out = self.run_it()
        self.assertEqual(code, 0, out)
        self.assertIn('Not now', out)
        self.assertEqual(read(self.tmp + '/dev/mtd/mtd0'), b'x')

    def test_it_ends_by_itself_when_the_window_closes(self):
        write(self.tmp + '/faults/slow-write', '')
        body = ('import importlib.util, os, sys; sys.path.insert(0, %r)\n'
                's = importlib.util.spec_from_file_location("sc", %r); m = importlib.util.module_from_spec(s); '
                's.loader.exec_module(m)\nm.Wizard(%r, %r, %r, %r).run()\n'
                % (HERE, os.path.join(HERE, 'setup-crumpet.py'), self.w.cmd, self.w.log, self.pid, list(self.w.answers.items())))
        p = subprocess.Popen([sys.executable, '-c', body], stdout=subprocess.PIPE, start_new_session=True)
        for _ in range(500):
            if os.path.exists(self.tmp + '/writing'):
                break
            time.sleep(0.02)
        os.killpg(p.pid, signal.SIGHUP)
        p.wait()
        p.stdout.close()
        pid = int(read(self.pid))
        with contextlib.suppress(OSError):
            for _ in range(500):
                os.kill(pid, 0)
                time.sleep(0.02)
        self.assertIn(b'is installed and verified', read(self.tmp + '/log'))
        self.assertEqual(read(self.tmp + '/dev/mtd/mtd0'), b'x')

    @unittest.skipUnless(techo5lib.shutil.which('ps'), 'needs ps')
    def test_a_second_run_waits_for_the_first(self):
        write(self.tmp + '/install_echo.py', 'import time; time.sleep(60)')
        p = subprocess.Popen([sys.executable, self.tmp + '/install_echo.py'])
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        write(self.tmp + '/crumpet-unlock.pid', str(p.pid))
        waited = []

        def wait_for(what, seconds, test, every=5, hint=None):
            waited.append(test())
            p.kill()
            p.wait()
            waited.append(test())
        with mock.patch.object(sc, 'wait_for', wait_for), contextlib.redirect_stdout(io.StringIO()):
            sc.wait_for_an_unlock(mock.Mock(work=self.tmp))
            self.assertEqual(waited, [False, True])
            sc.wait_for_an_unlock(mock.Mock(work=self.tmp))
        self.assertEqual(len(waited), 2)


class Computer(unittest.TestCase):
    def setUp(self):
        tmp = base.tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.a = mock.Mock(work=self.tmp, backups=self.tmp + '/b', adb=None, mt8167=None, python=None)

    def said(self, fn, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                fn(*args)
            except techo5lib.Fail as e:
                return out.getvalue() + str(e)
        return out.getvalue()

    def test_another_version_of_the_unlock(self):
        write(self.tmp + '/mine/tools/install_echo.py', 'print()')
        self.a.mt8167 = self.tmp + '/mine'
        self.assertIn('is not version ' + sc.UNLOCK_VERSION, self.said(sc.get_unlock, self.a))
        self.a.mt8167 = self.tmp
        self.assertIn('is not echo-mt8167-installer', self.said(sc.get_unlock, self.a))

    def test_the_unlock_is_unpacked_whole_or_not_at_all(self):
        def download(url, out, digest, algo='sha256'):
            with zipfile.ZipFile(out, 'w') as z:
                z.writestr('tools/install_echo.py', 'print()')
        with mock.patch.object(sc, 'download_checked', download), \
                mock.patch.object(sc, 'WIZARD_SHA256', hashlib.sha256(b'print()').hexdigest()):
            with mock.patch.object(sc.os, 'replace', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                self.said(sc.get_unlock, self.a)
            self.assertFalse([f for f in os.listdir(self.tmp) if f.endswith(sc.UNLOCK_VERSION)])
            self.assertIn('echo-mt8167-installer ' + sc.UNLOCK_VERSION, self.said(sc.get_unlock, self.a))

    def test_no_adb_and_no_terms(self):
        with mock.patch.object(sc.shutil, 'which', lambda n: None), mock.patch.object(sc, 'IS_MACOS', True), \
                mock.patch('builtins.input', lambda q: 'n'), \
                mock.patch.object(sc, 'download_checked', side_effect=AssertionError('not asked for')):
            out = self.said(sc.get_adb, self.a)
        self.assertIn(sc.ADB_TERMS, out)
        self.assertIn('adb is needed', out)

    def test_adb_is_downloaded_after_a_yes(self):
        def download(url, out, digest, algo='sha256'):
            self.assertEqual((algo, len(digest)), ('sha1', 40))
            with zipfile.ZipFile(out, 'w') as z:
                z.writestr('platform-tools/adb', '#!/bin/sh\n')
        with mock.patch.object(sc.shutil, 'which', lambda n: None), mock.patch.object(sc, 'IS_MACOS', True), \
                mock.patch('builtins.input', lambda q: 'y'), mock.patch.object(sc, 'download_checked', download), \
                contextlib.redirect_stdout(io.StringIO()):
            path = sc.get_adb(self.a)
        self.assertTrue(os.access(path, os.X_OK))

    def test_no_room(self):
        with mock.patch.object(sc.shutil, 'disk_usage', lambda f: mock.Mock(free=10 ** 9)), \
                mock.patch.object(sc, 'right_python', lambda: None):
            self.assertIn('make room', self.said(sc.check_computer, self.a))

    def test_windows_and_old_pythons(self):
        with mock.patch.object(sc, 'IS_WINDOWS', True):
            self.assertIn('Windows', self.said(sc.check_computer, self.a))
        with mock.patch.object(sc.sys, 'version_info', (3, 9, 6)), mock.patch.object(sc, 'newer_python', lambda: None):
            self.assertIn('3.10', self.said(sc.check_computer, self.a))

    def test_it_goes_on_in_a_newer_python(self):
        with mock.patch.object(sc.sys, 'version_info', (3, 9, 6)), mock.patch.object(sc, 'newer_python', lambda: '/new/python3'), \
                mock.patch.object(sc.os, 'execv', side_effect=SystemExit) as execv, \
                mock.patch.object(sys, 'argv', ['setup-crumpet.py', '--prepare']), self.assertRaises(SystemExit):
            sc.main()
        self.assertEqual(execv.call_args[0], ('/new/python3', ['/new/python3', os.path.join(HERE, 'setup-crumpet.py'), '--prepare']))

    def test_which_python_is_newer(self):
        for name, version in (('python3.12', 12), ('python3.11', 11), ('python3', 9)):
            write(self.tmp + '/bin/' + name, '#!/bin/sh\nexit %d\n' % (version < 10))
            os.chmod(self.tmp + '/bin/' + name, 0o755)
        with mock.patch.dict(os.environ, PATH=self.tmp + '/bin'), mock.patch.object(sc.glob, 'glob', lambda p: []):
            found = sc.newer_python()
        self.assertGreaterEqual(int(re.search(r'python3\.(\d+)$', found)[1]), 12)

    def test_a_python_that_trusts_nobody(self):
        write(self.tmp + '/cert.pem', 'x')
        nothing = mock.Mock(cafile=None, capath=None)
        for paths, mac, want in ((nothing, True, self.tmp + '/cert.pem'), (nothing, False, None),
                                 (mock.Mock(cafile='/there', capath=None), True, None)):
            with mock.patch.object(sc.ssl, 'get_default_verify_paths', lambda: paths), mock.patch.object(sc, 'IS_MACOS', mac), \
                    mock.patch.object(sc, 'MAC_CERTIFICATES', self.tmp + '/cert.pem'), mock.patch.dict(os.environ):
                os.environ.pop('SSL_CERT_FILE', None)
                sc.find_certificates()
                self.assertEqual(os.environ.get('SSL_CERT_FILE'), want)

    def test_a_tag_is_asked_for_as_it_is_published(self):
        with mock.patch.object(ic, 'get_release', lambda a: ('r', 'i', 'v1.0.114')):
            self.assertEqual(sc.get_techo5(self.a), 'dot-v1.0.114')

    def test_every_package_is_pinned(self):
        for text in (sc.PACKAGES, sc.KEYSTONE):
            for package in re.split(r'\n(?=\w)', text.strip()):
                self.assertRegex(package, r'^[\w-]+==[\d.]+ \\\n( +--hash=sha256:[0-9a-f]{64}( \\\n)?)+$')

    def test_keystone_for_an_apple_chip(self):
        library = b'the library for this chip'

        def download(url, out, digest, algo='sha256'):
            with zipfile.ZipFile(out, 'w') as z:
                z.writestr('keystone/__init__.py', 'x = 1')
                z.writestr('keystone/libkeystone.dylib', 'the one for Intel')
        bottle = io.BytesIO()
        with base.tarfile.open(fileobj=bottle, mode='w:gz') as t:
            m = base.tarfile.TarInfo('keystone/0.9.2_1/lib/libkeystone.0.dylib')
            m.size = len(library)
            t.addfile(m, io.BytesIO(library))
        sent = []

        def urlopen(request, timeout):
            sent.append(request)
            return io.BytesIO(bottle.getvalue())
        with mock.patch.object(sc, 'download_checked', download), mock.patch.object(sc, 'IS_MACOS', True), \
                mock.patch.object(sc, 'fetch_json', lambda url: {'token': 'T'}), \
                mock.patch.object(sc.urllib.request, 'urlopen', urlopen):
            self.assertIn('did not arrive whole', self.said(sc.keystone_for_arm, self.a, self.tmp + '/keystone'))
            self.assertFalse(os.path.exists(self.tmp + '/keystone'))
            with mock.patch.dict(sc.KEYSTONE_LIBRARIES, darwin=hashlib.sha256(bottle.getvalue()).hexdigest()):
                self.assertEqual(self.said(sc.keystone_for_arm, self.a, self.tmp + '/keystone'), '')
        self.assertEqual(read(self.tmp + '/keystone/libkeystone.dylib'), library)
        self.assertEqual(read(self.tmp + '/keystone/__init__.py'), b'x = 1')
        # The token goes to GitHub, and not to wherever it sends the download on to.
        self.assertEqual(sent[0].unredirected_hdrs, {'Authorization': 'Bearer T'})
        self.assertNotIn('Authorization', sent[0].headers)

    def test_yes_and_no(self):
        said = iter(['', 'maybe', 'Y'])
        with mock.patch('builtins.input', lambda q: next(said)), contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(sc.yes('?'))
        with mock.patch('builtins.input', lambda q: ''):
            self.assertIs(sc.yes('?', True), True)
            self.assertIs(sc.yes('?', False), False)
        with mock.patch('builtins.input', side_effect=EOFError):
            self.assertIn('nobody is at the terminal', self.said(sc.yes, '?'))


if __name__ == '__main__':
    unittest.main()
