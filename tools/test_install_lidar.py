"""Tests for install-lidar.py against a simulated Echo Plus 2nd gen: its two fastboots, the unlock kit's reader
and its USB console. Nothing here touches a device.
Run: python3 tools/test_install_lidar.py"""
import argparse
import contextlib
import gzip
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import techo5lib  # noqa: E402

spec = importlib.util.spec_from_file_location('install_lidar', os.path.join(HERE, 'install-lidar.py'))
il = importlib.util.module_from_spec(spec)
spec.loader.exec_module(il)
Fail = techo5lib.Fail

SERIAL = 'G0TESTSERIAL0001'
SLOT_A = bytes.fromhex('0041424201fffe00')      # slot a: priority 15, 7 tries, started well
SLOT_B = bytes.fromhex('0041424201feff00')
A_NOT_GOOD = bytes.fromhex('00414242013f3e00')  # as LK writes a new record: 3 tries, no good start yet


def boot(kernel, dtb=b'\xd0\x0d\xfe\xedamzn,lidar-pvt\0', size=il.BOOT_SIZE):
    """An Android boot image as LK takes it, padded to size."""
    payload = gzip.compress(kernel, mtime=0) + dtb
    k = struct.pack('<II32s', 0x58881688, len(payload), b'KERNEL').ljust(512, b'\xff') + payload
    r = gzip.compress(b'070701 cpio', mtime=0)

    def pad(b):
        return b + bytes(-len(b) % 2048)
    head = struct.pack('<8s10I', b'ANDROID!', len(k), 0, len(r), 0, 0, 0, 0, 2048, 0, 0)
    return (pad(head) + pad(k) + pad(r)).ljust(size, b'\0')


STOCK = boot(b'arm64 Linux version 4.4.22 ' + bytes(range(256)) * 40)
UBOOT = boot(b'U-Boot 2026.10 lidar', size=8192)


def ext4():
    data = bytearray(64 << 10)
    data[1080:1082] = b'\x53\xef'
    return bytes(data)


# The simulated fastboot program. The Echo's state is echo.json beside it; every command is logged there.
FASTBOOT = r'''
import json, os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
P = os.path.join(HERE, 'echo.json')
e = json.load(open(P))
args = sys.argv[1:]
def done(code=0, text=''):
    json.dump(e, open(P, 'w'))
    print(text)
    sys.exit(code)
def failed(why='unknown command'):
    done(1, "FAILED (remote: '%s')\nfastboot: error: Command failed" % why)
def boots():
    """What starts when no button is held."""
    if e['record'][11:12] and int(e['record'][10:12], 16) & 15 < int(e['record'][12:14], 16) & 15:
        return 'fireos'
    if e['boot_a'] != 'uboot':
        return 'fireos'
    return 'techo5' if e['system_b'] == 'techo5' and e['env'].get('saved') == 'b' else 'uboot'
if args == ['devices']:
    if e['mode'] not in ('kaeru', 'uboot', 'phone') and e['hands']:
        e['mode'] = e['hands'].pop(0)  # the person at the Echo
    lines = {'kaeru': e['serial'] + '\tfastboot', 'uboot': '????????????\tAndroid Fastboot', 'phone': 'X1\tfastboot'}
    out = [lines[e['mode']]] if e['mode'] in lines else []
    done(0, '\n'.join(out + e['others']))
e['log'].append(args)
m = e['mode']
if m not in ('kaeru', 'uboot', 'phone'):
    done(1, 'fastboot: error: no devices')
if args[0] == 'getvar':
    v = dict(e[m + '_vars'])
    if args[1] in v:
        done(0, '%s: %s\nFinished. Total time: 0.001s' % (args[1], v[args[1]]))
    failed('unknown variable')
if args == ['reboot']:
    e['mode'] = boots()
    done()
if args[0] == 'oem' and m == 'kaeru':
    if args[1] == 'kaeru-version':
        done(0, '(bootloader) kaeru v2.0.0-g8d24a1a-dirty\nOKAY')
    if args[1] == 'partitions':
        done(0, '\n'.join('(bootloader) %-20s %9u %10u' % (n, a, b) for n, (a, b) in e['table'].items()))
    failed()
if args[0] == 'oem' and m == 'uboot':
    if args[1] == 'console':
        text, e['console'] = e['console'], ''
        done(0, text)
    if not args[1].startswith('run:'):
        failed()
    c = args[1][4:]
    e['ran'].append(c)
    env = e['env']
    if c.startswith('test '):
        done() if e['fdtfile'] in c else failed('')
    if c.startswith('part '):
        env[c.split()[-1]] = '0xd'
        done()
    if c == 'env default -a':
        e['env'] = {'saved': env.get('saved')}
        done()
    if c.startswith('setenv '):
        env[c.split()[1]] = c.split()[2]
        done()
    if c == 'saveenv':
        e['env'] = {'saved': env['lidar_slot'], 'kept': sorted(k for k in env if k not in ('saved', 'kept'))}
        done()
    if c.startswith('size '):
        name = c.rsplit('/', 1)[1]
        done() if name in e['files'] or name == 'extlinux.conf' and e['system_b'] == 'techo5' else failed('')
    if c.startswith('md.b') and e['shows_record']:
        r = e['record']
        e['console'] += '(bootloader) 44000360: ' + ' '.join(r[i:i + 2] for i in range(0, 16, 2)) + '  .ABB....\n'
        done()
    done()
if 'flash' in args:
    part, path = args[-2:]
    data = open(path, 'rb').read()
    e['writes'].append([m, part])
    if e['fail_flash']:
        e['fail_flash'] -= 1
        e[part] = 'broken'
        done(1, "Sending '%s'\nfastboot: error: Write to device failed (No such device) %s" % (part, e['serial']))
    if part == 'boot_a':
        e[part] = 'uboot' if data[:8] == b'ANDROID!' and len(data) < 100000 else 'stock'
    else:
        e[part] = 'techo5'
    done(0, 'Finished.')
failed()
'''

# The simulated console: TECHO5 on the Echo, once it runs.
CONSOLE = r'''
import json, os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
P = os.path.join(HERE, 'echo.json')
e = json.load(open(P))
c = sys.argv[2]
if e['mode'] != 'techo5':
    sys.exit(1)
e['typed'].append(c)
out = ''
if 'cat /etc/techo5-release' in c: out = 'techo5-lidar v1.0.120 (daemon echod version v1.6.92)'
elif 'IS-THE-UNIT' in c: out = 'IS-THE-UNIT'
elif 'READY' in c: out = 'READY'
elif 'wlan0 && echo yes' in c: out = 'yes' if e['wlan'] else ''
elif c.startswith('cat ') and 'psk' in c: out = e.get('psk', '')
elif 'wifi-set' in c or 'techo5-net' in c or 'ifconfig' in c: out = '198.51.100.7' if e['joins'] else 'not associated'
elif 'pidof echod' in c: out = '412'
if 'TECHO5-OK' in c: out += '\nTECHO5-OK'
json.dump(e, open(P, 'w'))
print(out)
'''


class Clock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        self.now += 0.01
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.work = os.path.join(self.dir, 'work')
        for name, text in (('fastboot.py', FASTBOOT), ('console.py', CONSOLE)):
            with open(os.path.join(self.dir, name), 'w') as f:
                f.write(text)
        self.uboot = self.file('uboot.img', UBOOT)
        self.system = self.file('system.ext4.gz', gzip.compress(ext4()))
        self.dump = self.file('dump.bin', STOCK)
        self.wifi = self.file('pass.txt', b'correct horse\n')
        self.echo(mode='fireos', hands=['kaeru'], serial=SERIAL, boot_a='stock', system_b='fireos', env={}, others=[],
                  log=[], ran=[], writes=[], typed=[], console='', fail_flash=0, shows_record=True, wlan=True, joins=True,
                  record=SLOT_A.hex(), files=list(il.FIRE_OS_FILES), fdtfile='mediatek/mt8516-amazon-lidar.dtb',
                  table=il.LAYOUT, phone_vars={'version-bootloader': 'x'},
                  kaeru_vars={'unlock_status': 'true', 'product': 'LIDAR', 'partition-size:boot_a': '1000000'},
                  uboot_vars={'version-bootloader': 'U-Boot 2026.10', 'current-slot': 'a',
                              'partition-size:system_b': '0x000000004c800000'})
        clock = Clock()
        for p in (mock.patch.object(il, 'time', clock), mock.patch.object(il.ib, 'time', clock),
                  mock.patch.dict(os.environ, {'TECHO5_CONSOLE_SIM': os.path.join(self.dir, 'console.py'),
                                               'TECHO5_SKIP_SERIAL_CHECK': '1', 'TECHO5_NO_PROMPT': '1'})):
            p.start()
            self.addCleanup(p.stop)

    def file(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def echo(self, **changes):
        """The simulated Echo's state, after changing what is given."""
        path = os.path.join(self.dir, 'echo.json')
        state = {}
        if os.path.exists(path):
            with open(path) as f:
                state = json.load(f)
        state.update(changes)
        with open(path, 'w') as f:
            json.dump(state, f)
        return state

    def run_tool(self, *args, install=True):
        """Runs main with the usual switches: (the reason it stopped or '', what it printed)."""
        argv = ['install-lidar.py', '--work', self.work, '--fastboot', os.path.join(self.dir, 'fastboot.py'), '--force']
        if install:
            argv += ['--uboot', self.uboot, '--system', self.system, '--name', 'Kitchen',
                     '--wifi', 'My network', '--wifi-passphrase-file', self.wifi]
        out, why = io.StringIO(), ''
        with mock.patch.object(sys, 'argv', argv + list(args)), contextlib.redirect_stdout(out):
            try:
                il.main()
            except Fail as e:
                why = str(e)
        self.said = out.getvalue()
        self.assertNotIn(SERIAL, self.said + why)
        return why, self.said


class Install(Base):
    def test_all_of_it(self):
        why, said = self.run_tool('--boot-a', self.dump)
        self.assertEqual(why, '')
        e = self.echo()
        self.assertEqual(e['writes'], [['kaeru', 'boot_a'], ['uboot', 'system_b']])
        self.assertEqual(e['env'], {'saved': 'b', 'kept': ['lidar_slot']})
        self.assertEqual(e['ran'][-3:], ['env default -a', 'setenv lidar_slot b', 'saveenv'])
        self.assertIn('healthy at 198.51.100.7', said)
        typed = '\n'.join(e['typed'])
        self.assertIn('wifi-set --hex ' + 'My network'.encode().hex(), typed)
        self.assertNotIn('correct horse', typed + said)
        with open(os.path.join(self.work, 'techo5-assistant.key')) as f:
            key = f.read().strip()
        self.assertTrue(techo5lib.valid_api_key(key))
        self.assertIn(key, typed)
        self.assertNotIn(key, said)

    def test_no_serial_in_any_file_or_name(self):
        self.run_tool('--boot-a', self.dump)
        for folder, _, names in os.walk(self.work):
            for n in names:
                self.assertNotIn(SERIAL, n)
                with open(os.path.join(folder, n), 'rb') as f:
                    self.assertNotIn(SERIAL.encode(), f.read())

    def test_no_backup_no_write(self):
        why, _ = self.run_tool()
        self.assertIn('no way back', why)
        self.assertEqual(self.echo()['log'], [])

    def test_a_backup_that_changed_stops_it(self):
        self.run_tool('--boot-a', self.dump, '--backup-only')
        with open(os.path.join(self.work, 'backup', 'boot_a.img'), 'r+b') as f:
            f.seek(5000)
            f.write(b'zz')
        why, _ = self.run_tool()
        self.assertIn('does not match its checksum', why)
        self.assertEqual(self.echo()['writes'], [])

    def test_asks_before_writing(self):
        argv = ['x', '--work', self.work, '--fastboot', os.path.join(self.dir, 'fastboot.py'), '--uboot', self.uboot,
                '--system', self.system, '--name', 'K', '--wifi', 'n', '--wifi-passphrase-file', self.wifi,
                '--boot-a', self.dump]
        with mock.patch.object(sys, 'argv', argv), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(Fail) as e:
                il.main()
        self.assertIn('--force', str(e.exception))
        self.assertEqual(self.echo()['writes'], [])

    def test_wrong_files_never_reach_the_echo(self):
        for args, want in ((('--uboot', self.dump), 'not U-Boot'), (('--uboot', self.wifi), 'cannot be used'),
                           (('--system', self.wifi), 'no ext4'),
                           (('--system', self.file('cut.gz', gzip.compress(os.urandom(4000))[:-900])), 'does not unpack')):
            why, _ = self.run_tool('--boot-a', self.dump, *args)
            self.assertIn(want, why)
        self.assertEqual(self.echo()['log'], [])

    def test_image_too_large_for_system_b(self):
        self.echo(uboot_vars={'version-bootloader': 'U-Boot 2026.10', 'partition-size:system_b': '0x100'})
        why, _ = self.run_tool('--boot-a', self.dump)
        self.assertIn('does not fit', why)
        self.assertEqual(self.echo()['writes'], [['kaeru', 'boot_a']])


class WhichDevice(Base):
    def stops(self, want, **changes):
        self.echo(**changes)
        why, _ = self.run_tool('--boot-a', self.dump)
        self.assertIn(want, why)
        self.assertEqual(self.echo()['writes'], [])

    def test_locked(self):
        self.stops('not unlocked', kaeru_vars={'unlock_status': 'false', 'product': 'LIDAR'})

    def test_another_board_with_kaeru(self):
        self.stops('not on an Echo Plus', kaeru_vars={'unlock_status': 'true', 'product': 'DONUT'})

    def test_another_phone(self):
        self.stops('not an Echo Plus', mode='phone')

    def test_two_devices(self):
        self.stops('more than one', others=['X2\tfastboot'])

    def test_no_permission(self):
        self.stops('udev', others=['no permissions; see [http://developer.android.com]\tfastboot'])

    def test_another_u_boot(self):
        self.stops('not for an Echo Plus', hands=['uboot'], fdtfile='other.dtb')

    def test_nothing_there(self):
        self.stops('did not show up', hands=[])

    def test_boot_a_of_another_size(self):
        self.stops('another size', kaeru_vars={'unlock_status': 'true', 'product': 'LIDAR',
                                              'partition-size:boot_a': '2000000'})

    def test_told_by_its_partitions_without_a_product_name(self):
        self.echo(kaeru_vars={'unlock_status': 'true'})
        self.assertEqual(self.run_tool('--boot-a', self.dump)[0], '')

    def test_other_partitions_without_a_product_name(self):
        self.stops('not on an Echo Plus', kaeru_vars={'unlock_status': 'true'},
                   table=dict(il.LAYOUT, boot_a=(1, 32768)))


class FireOsSlot(Base):
    def kept(self, want, **changes):
        """It stops with system_b as it was."""
        self.echo(**changes)
        why, _ = self.run_tool('--boot-a', self.dump)
        self.assertIn(want, why)
        self.assertEqual(self.echo()['system_b'], 'fireos')

    def test_from_slot_b_u_boot_never_comes_up(self):
        self.kept('did not show up', record=SLOT_B.hex())

    def test_the_record_says_b(self):
        self.kept('Fire OS runs from slot B', record=SLOT_B.hex(), hands=['kaeru', 'uboot'])

    def test_slot_a_not_marked_good(self):
        self.kept('Start Fire OS once', record=A_NOT_GOOD.hex())

    def test_wi_fi_files_missing(self):
        self.kept('has no EEPROM_MT7668.bin', files=['WIFI_RAM_CODE_MT7668.bin'])

    def test_record_not_shown(self):
        self.kept('--backup-only', shows_record=False)

    def test_record_not_shown_but_read_before(self):
        misc = bytes(il.SLOT_AT) + SLOT_A
        il.save_backup(self.work, {'misc.img': misc})
        self.echo(shows_record=False)
        self.assertEqual(self.run_tool('--boot-a', self.dump)[0], '')

    def test_record(self):
        self.assertEqual(il.slot_record(SLOT_A), ('a', True))
        self.assertEqual(il.slot_record(SLOT_B), ('b', True))
        self.assertEqual(il.slot_record(A_NOT_GOOD), ('a', False))
        self.assertEqual(il.slot_record(bytes.fromhex('00414242010fbe00')), ('b', True))  # a: out of tries
        self.assertIsNone(il.slot_record(bytes(8)))
        self.assertIsNone(il.slot_record(bytes.fromhex('0041424201ffff00')))
        self.assertIsNone(il.slot_record(b''))


class Interrupted(Base):
    def test_boot_a_write_fails_then_again(self):
        self.echo(fail_flash=1)
        why, _ = self.run_tool('--boot-a', self.dump)
        self.assertIn('writing boot_a failed', why)
        self.echo(mode='off', hands=['kaeru'])
        self.assertEqual(self.run_tool()[0], '')

    def test_system_b_write_fails_then_goes_on_there(self):
        with mock.patch.object(il.Unit, 'select_b', side_effect=Fail('pulled')):
            self.run_tool('--boot-a', self.dump)
        self.assertEqual(self.echo()['env'].get('saved'), None)
        self.echo(mode='off', hands=['uboot'], system_b='broken')
        self.assertEqual(self.run_tool()[0], '')
        self.assertEqual([w[1] for w in self.echo()['writes']], ['boot_a', 'system_b', 'system_b'])

    def test_wi_fi_fails_then_only_the_settings_again(self):
        self.echo(joins=False)
        why, _ = self.run_tool('--boot-a', self.dump)
        self.assertIn('address on Wi-Fi', why)
        self.echo(joins=True)
        before = self.echo()['writes']
        with open(os.path.join(self.work, 'techo5-assistant.key')) as f:
            key = f.read()
        self.assertEqual(self.run_tool()[0], '')
        self.assertEqual(self.echo()['writes'], before)
        with open(os.path.join(self.work, 'techo5-assistant.key')) as f:
            self.assertEqual(f.read(), key)

    def test_wrong_button(self):
        out = io.StringIO()
        with mock.patch.object(il.Unit, 'which', side_effect=['uboot', 'kaeru']), contextlib.redirect_stdout(out):
            il.Unit('fastboot.py', self.work).wait('kaeru', 'HOW')
        self.assertIn("U-Boot's fastboot", out.getvalue())
        self.assertIn('HOW', out.getvalue())

    def test_no_wi_fi_hardware(self):
        self.echo(wlan=False)
        self.assertIn('Wi-Fi hardware', self.run_tool('--boot-a', self.dump)[0])


class OnlyTwoPartitions(Base):
    """The proof that nothing else is ever written: what fastboot may be asked, and what a whole run asked."""

    def test_the_list_of_commands(self):
        ok = il.Unit.allowed
        self.assertTrue(ok(('flash', 'boot_a', 'x')))
        self.assertTrue(ok(('-S', '64M', 'flash', 'system_b', 'x')))
        for part in ('boot_b', 'system_a', 'system_b', 'lk_a', 'lk_b', 'tee1', 'tee2', 'expdb', 'kb', 'dkb', 'misc',
                     'persist', 'userdata', 'boot0', 'mmc0', 'swdl', 'boot', 'system', 'boot_a:', ''):
            self.assertFalse(ok(('flash', part, 'x')), part)
        for part in ('boot_a', 'system_a', 'misc', 'userdata', 'system'):
            self.assertFalse(ok(('-S', '64M', 'flash', part, 'x')), part)
        for args in (('erase', 'boot_a'), ('erase', 'userdata'), ('format', 'system_b'), ('update', 'x'), ('flashall',),
                     ('flashing', 'unlock'), ('flashing', 'lock'), ('set_active', 'b'), ('boot', 'x'), ('-w',),
                     ('oem', 'relock'), ('oem', 'flags', 'x'), ('oem', 'mem write 0 0'), ('oem', 'idme'),
                     ('oem', 'run:mmc write 0x44000000 0 1'), ('oem', 'run:saveenv; mmc erase 0 1'),
                     ('oem', 'run:gpt write mmc 0 x'), ('flash', 'boot_a', 'x', 'y'), ('--slot', 'all', 'flash', 'boot_a', 'x'),
                     ('--set-active=b',), ('reboot', 'bootloader')):
            self.assertFalse(ok(args), args)

    def test_u_boots_commands_write_nothing_but_its_settings(self):
        for c in il.UBOOT_COMMANDS:
            self.assertRegex(c, r'^(test |part (number|start) |setenv |size |mmc dev 0$|mmc read |md\.b |env default -a$|saveenv$)')
            self.assertNotRegex(c, r'[;&|]')
            self.assertLessEqual(len('oem run:' + c), 64, c)

    def test_a_refused_command_does_not_run(self):
        unit = il.Unit(os.path.join(self.dir, 'fastboot.py'), self.work)
        with self.assertRaises(Fail):
            unit.call('flash', 'misc', self.uboot)
        with self.assertRaises(Fail):
            unit.flash('system_a', self.system, '')
        self.assertEqual(self.echo()['log'], [])

    def test_every_fastboot_goes_through_the_list(self):
        with open(os.path.join(HERE, 'install-lidar.py'), encoding='utf-8') as f:
            text = f.read()
        self.assertEqual(text.count('subprocess.run('), 2)  # Unit.call, and the reader for the backup
        self.assertEqual(len(re.findall(r'self\.base\b', text)), 2)
        self.assertNotIn('Popen', text)
        self.assertNotIn('os.system', text)

    def test_a_whole_run(self):
        self.run_tool('--boot-a', self.dump)
        self.echo(mode='off', hands=['kaeru'])
        self.run_tool('--restore', install=False)
        for args in self.echo()['log']:
            self.assertTrue(il.Unit.allowed(tuple(args)), args)
        self.assertEqual({w[1] for w in self.echo()['writes']}, set(il.WRITABLE))

    def test_flash_checks_again_by_itself(self):
        unit = il.Unit(os.path.join(self.dir, 'fastboot.py'), self.work)
        sha = il.hash_file(self.uboot)
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(Fail, 'without a checked copy'):
                unit.flash('boot_a', self.uboot, sha)
            il.import_backup(self.work, self.dump)
            with self.assertRaisesRegex(Fail, 'changed since'):
                unit.flash('boot_a', self.uboot, 'x')
            self.echo(mode='uboot')
            with self.assertRaisesRegex(Fail, 'not in the fastboot'):
                unit.flash('boot_a', self.uboot, sha)
            self.echo(mode='kaeru')
            with self.assertRaisesRegex(Fail, 'not in the fastboot'):
                unit.flash('system_b', self.uboot, sha)
        self.assertEqual(self.echo()['writes'], [])


class Restore(Base):
    def test_back(self):
        self.run_tool('--boot-a', self.dump)
        self.echo(mode='off', hands=['kaeru'], writes=[])
        why, said = self.run_tool('--restore', install=False)
        self.assertEqual(why, '')
        self.assertIn('not been tried', said)
        e = self.echo()
        self.assertEqual((e['writes'], e['boot_a'], e['mode']), ([['kaeru', 'boot_a']], 'stock', 'fireos'))
        self.assertEqual(il.load_state(self.work), {})

    def test_without_a_copy(self):
        self.assertIn('no copy', self.run_tool('--restore', install=False)[0])
        self.assertEqual(self.echo()['log'], [])


class Dumps(Base):
    def refused(self, data, want):
        why, _ = self.run_tool('--boot-a', self.file('d', data), '--backup-only')
        self.assertIn(want, why)
        self.assertIsNone(il.load_backup(self.work))

    def test_no_good(self):
        self.refused(UBOOT.ljust(il.BOOT_SIZE, b'\0'), 'holds U-Boot')
        self.refused(STOCK[:-512], 'whole boot_a partition')
        self.refused(STOCK + b'\0', 'whole boot_a partition')
        self.refused(bytes(il.BOOT_SIZE), 'not an Android boot image')
        self.refused(boot(b'Linux version', dtb=b'amzn,donut'), 'not Fire OS')
        bad = bytearray(STOCK)
        bad[2048 + 512 + 60] ^= 0xFF
        self.refused(bytes(bad), 'damaged')

    def test_another_echos_copy(self):
        self.run_tool('--boot-a', self.dump, '--backup-only')
        other = self.file('o', boot(b'Linux version 4.4.23'))
        self.assertIn('another copy', self.run_tool('--boot-a', other, '--backup-only')[0])


class FakeDev:
    """The unlock kit's reader, on an Echo in BROM mode."""

    def __init__(self, boot_a=STOCK, record=SLOT_A, dies=None, lies=None):
        self.boot_a, self.record, self.dies, self.lies = boot_a, record, dies, lies
        self.reads, self.wrote, self.seen = 0, [], set()

    def emmc_switch(self, part):
        assert part == 0

    def kick_watchdog(self):
        pass

    def emmc_write(self, *args):
        self.wrote.append(args)

    def emmc_read(self, n):
        self.reads += 1
        if self.dies and self.reads > self.dies:
            raise RuntimeError('read fail')
        for name, disk in (('boot_a', self.boot_a), ('misc', (bytes(il.SLOT_AT) + self.record).ljust(1024 * 512, b'\0'))):
            first, count = il.LAYOUT[name]
            if first <= n < first + count:
                at = (n - first) * 512
                block = disk[at:at + 512]
                if n in self.seen and n == self.lies:
                    return bytes(512)
                self.seen.add(n)
                return block
        raise AssertionError('read outside boot_a and misc: %d' % n)


def gpt(parts, guid=b'\1'):
    entries = b''
    for name, (first, count) in parts.items():
        entries += guid * 16 + guid * 16 + struct.pack('<QQQ', first, first + count - 1, 0) \
            + name.encode('utf-16le').ljust(72, b'\0')
    return types.SimpleNamespace(read_gpt=lambda dev: (guid * 512, entries.ljust(16384, b'\0')))


class Brom(Base):
    def read(self, dev, table=il.LAYOUT, guid=b'\1'):
        with contextlib.redirect_stdout(io.StringIO()):
            il.brom_backup(dev, gpt(table, guid), self.work)

    def test_reads_and_keeps(self):
        dev = FakeDev()
        self.read(dev)
        path = il.load_backup(self.work)
        self.assertEqual(il.hash_file(path), hashlib.sha256(STOCK).hexdigest())
        self.assertEqual(il.saved_record(self.work), ('a', True))
        self.assertEqual(dev.wrote, [])
        self.assertFalse(os.path.exists(path + '.part'))
        if os.name == 'posix':
            self.assertEqual(os.stat(path).st_mode & 0o77, 0)

    def test_the_readers_write_is_taken_away(self):
        dev = FakeDev()
        self.read(dev)
        with self.assertRaises(RuntimeError):
            dev.emmc_write(0, bytes(512))
        self.assertEqual(dev.wrote, [])

    def test_goes_on_after_a_lost_connection(self):
        with self.assertRaises(RuntimeError):
            self.read(FakeDev(dies=9000))
        self.assertIsNone(il.load_backup(self.work))
        dev = FakeDev()
        self.read(dev)
        self.assertLess(dev.reads, 32768 - 6000)
        self.assertTrue(il.load_backup(self.work))

    def test_never_completed_from_another_echo(self):
        with self.assertRaises(RuntimeError):
            self.read(FakeDev(dies=9000))
        with self.assertRaisesRegex(Fail, 'another Echo'):
            self.read(FakeDev(), guid=b'\2')

    def test_slot_b_stops_before_the_long_read(self):
        dev = FakeDev(record=SLOT_B)
        with self.assertRaisesRegex(Fail, 'slot B'):
            self.read(dev)
        self.assertLess(dev.reads, 2000)

    def test_two_reads_that_differ(self):
        with self.assertRaisesRegex(Fail, 'two reads'):
            self.read(FakeDev(lies=il.LAYOUT['boot_a'][0]))
        self.assertIsNone(il.load_backup(self.work))

    def test_read_after_an_install(self):
        with self.assertRaisesRegex(Fail, 'holds U-Boot'):
            self.read(FakeDev(boot_a=UBOOT.ljust(il.BOOT_SIZE, b'\0')))
        self.assertIsNone(il.load_backup(self.work))

    def test_another_board(self):
        with self.assertRaisesRegex(Fail, 'not where'):
            self.read(FakeDev(), table=dict(il.LAYOUT, boot_a=(84993, 32768)))

    def test_through_the_kit(self):
        """The whole way: main, the kit's folder, its modules in a second Python."""
        kit = os.path.join(self.dir, 'kit')
        modules = os.path.join(kit, 'third_party', 'kamakiri', 'modules')
        os.makedirs(modules)
        os.makedirs(os.path.join(kit, 'tools'))
        self.file('kit/tools/install_lidar_bootchain.py', (
            "VERSION = '0.2.1'\nFILES = {'stage1': ('p/stage1.bin', ''), 'stage2': ('p/stage2.bin', '')}\n"
            'import sys\nsys.path.insert(0, %r)\nimport test_install_lidar as t\nread_gpt = t.gpt(t.il.LAYOUT).read_gpt\n'
            'def windows_usb_runtime(): pass\ndef validate_assets(): pass\n' % HERE).encode())
        self.file('kit/third_party/kamakiri/modules/load_payload.py',
                  b"def load_payload_file(p): assert p.endswith('stage1.bin') and 'kit' in p, p\n"
                  b"def load_payload(dev): load_payload_file('../brom-payload/stage1/stage1.bin')\n")
        self.file('kit/third_party/kamakiri/modules/device.py',
                  b'import test_install_lidar as t\nclass Device(t.FakeDev):\n    def find(self): return self\n')
        why, said = self.run_tool('--unlock-kit', kit)
        self.assertEqual(why, '')
        self.assertIn('healthy', said)

    def test_not_the_kit(self):
        self.assertIn('is not the unpacked', self.run_tool('--unlock-kit', self.dir)[0])


class Downloads(Base):
    def test_from_the_signed_release(self):
        got = []

        class FakeRelease:
            version = 'v1.0.120'

            def __init__(s, repo, tag, work):
                self.assertEqual((repo, tag), ('HuskerMinion/techo5-dot', 'latest'))

            def asset(s, name):
                got.append(name)
                return self.uboot if 'uboot' in name else self.system
        with mock.patch.object(il, 'Release', FakeRelease):
            why, _ = self.run_tool('--dry-run', install=False)
        self.assertEqual(why, '')
        self.assertEqual(got, ['techo5-lidar-uboot-v1.0.120.img', 'techo5-lidar-system-v1.0.120.ext4.gz'])
        self.assertEqual(self.echo()['log'], [])


class ConsoleFinding(unittest.TestCase):
    def test_two_echos(self):
        with mock.patch.object(il, 'list_consoles', return_value=[('A', ''), ('B', '')]), \
                mock.patch.object(il, 'console_exchange', return_value='IS-THE-UNIT'):
            with self.assertRaisesRegex(Fail, 'two Echo Plus'):
                il.LidarConsole().find()

    def test_another_techo5_on_usb_is_left_alone(self):
        with mock.patch.object(il, 'list_consoles', return_value=[('A', ''), ('B', '')]), \
                mock.patch.object(il, 'console_exchange', side_effect=lambda p, c, w: 'IS-THE-UNIT' if p == 'B' else ''):
            self.assertEqual(il.LidarConsole().find(), 'B')


if __name__ == '__main__':
    unittest.main()
