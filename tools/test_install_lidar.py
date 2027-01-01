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


def fdt(name):
    return b'\xd0\x0d\xfe\xed' + (64).to_bytes(4, 'big') + name.ljust(56, b'\0')


def boot(kernel, dtb=fdt(b'amzn,lidar-pvt'), size=il.BOOT_SIZE, ramdisk=gzip.compress(b'070701 cpio', mtime=0)):
    """An Android boot image as LK takes it, padded to size."""
    payload = gzip.compress(kernel, mtime=0) + dtb
    k = struct.pack('<II32s', 0x58881688, len(payload), b'KERNEL').ljust(512, b'\xff') + payload
    r = ramdisk

    def pad(b):
        return b + bytes(-len(b) % 2048)
    head = struct.pack('<8s10I', b'ANDROID!', len(k), 0, len(r), 0, 0, 0, 0, 2048, 0, 0)
    return (pad(head) + pad(k) + pad(r)).ljust(size, b'\0')


STOCK = boot(b'arm64 Linux version 4.4.22 ' + bytes(range(256)) * 40)
UBOOT = boot(b'U-Boot 2026.10 lidar', size=8192)


def ext4():
    data = bytearray(64 << 10)
    struct.pack_into('<I', data, 1024 + 4, 64)  # blocks, of 1024 bytes
    data[1080:1082] = b'\x53\xef'
    return bytes(data)


# The simulated fastboot program. The Echo's state is echo.json beside it; every command is logged there.
FASTBOOT = r'''
import json, os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
P = os.path.join(HERE, 'echo.json')
e = json.load(open(P))
args = sys.argv[1:]
if args[0] == '-s':
    assert args[1] == e['serial']
    args = args[2:]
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
if 'device/cid' in c: out = e['cid']
elif c.endswith('/random/boot_id'): out = '01234567-89ab-cdef-0123-%012d' % e['boots']
elif 'sync; reboot' in c: e['boots'] += e['restarts']
elif 'random/boot_id' in c and '%012d' % e['boots'] in c: out = ''  # not restarted yet
elif 'cat /etc/techo5-release' in c: out = 'techo5-lidar v1.0.120 (daemon echod version v1.6.92)'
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
                  cid='ab' * 16, boots=1, restarts=1, log=[], ran=[], writes=[], typed=[], console='', fail_flash=0, shows_record=True, wlan=True, joins=True,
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

    def test_a_system_image_cut_short(self):
        why, _ = self.run_tool('--boot-a', self.dump, '--system', self.file('cut.ext4', ext4()[:-1024]))
        self.assertIn('cut short', why)

    def test_nothing_left_of_a_bad_download(self):
        self.run_tool('--boot-a', self.dump, '--system', self.file('cut.gz', gzip.compress(os.urandom(4000))[:-900]))
        self.assertFalse(os.path.exists(os.path.join(self.work, 'system.ext4.new')))

    def test_a_file_named_like_a_switch(self):
        self.file('-w', UBOOT)
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(self.dir)
        self.assertEqual(self.run_tool('--boot-a', self.dump, '--uboot=-w')[0], '')
        flashed = [args[-1] for args in self.echo()['log'] if 'boot_a' in args and 'flash' in args]
        self.assertEqual(flashed, [os.path.join(os.path.realpath(self.dir), '-w')])

    def test_files_others_could_read(self):
        if os.name != 'posix':
            return
        self.run_tool('--boot-a', self.dump, '--backup-only')
        key = os.path.join(self.work, 'techo5-assistant.key')
        with open(key, 'w') as f:
            f.write('x')
        folder = os.path.join(self.work, 'backup')
        os.chmod(key, 0o644)
        os.chmod(folder, 0o755)
        self.assertEqual(self.run_tool('--boot-a', self.dump)[0], '')
        self.assertEqual(os.stat(key).st_mode & 0o77, 0)
        self.assertEqual(os.stat(folder).st_mode & 0o77, 0)

    def test_damaged_checksums(self):
        self.run_tool('--boot-a', self.dump, '--backup-only')
        with open(os.path.join(self.work, 'backup', 'SHA256SUMS'), 'w') as f:
            f.write('cut\n')
        self.assertIn('SHA256SUMS is damaged', self.run_tool()[0])
        self.assertEqual(self.echo()['writes'], [])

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
        self.kept('did not show which slot', shows_record=False)

    def test_an_older_record_in_the_backup_does_not_count(self):
        il.save_backup(self.work, {'misc.img': bytes(il.SLOT_AT) + SLOT_A})
        self.kept('did not show which slot', shows_record=False)

    def test_record(self):
        self.assertEqual(il.slot_record(SLOT_A), ('a', True))
        self.assertEqual(il.slot_record(SLOT_B), ('b', True))
        self.assertEqual(il.slot_record(A_NOT_GOOD), ('a', False))
        self.assertEqual(il.slot_record(bytes.fromhex('00414242010fbe00')), ('b', True))  # a: out of tries
        # b is out of tries and a has priority 0: a is not a slot that will start for good
        self.assertEqual(il.slot_record(bytes.fromhex('0041424201800f00')), ('a', False))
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
        self.echo(mode='off', hands=['kaeru'], system_b='broken')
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

    def test_a_restart_that_did_not_happen(self):
        self.echo(restarts=0)
        self.assertIn('TECHO5 to start again', self.run_tool('--boot-a', self.dump)[0])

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
        for args in (('flash', 'boot_a', '-w'), ('-S', '64M', 'flash', 'system_b', '--slot=all'), ('erase', 'boot_a'), ('erase', 'userdata'), ('format', 'system_b'), ('update', 'x'), ('flashall',),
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
            self.echo(mode='kaeru')
            with self.assertRaisesRegex(Fail, 'not known whether'):
                unit.flash('boot_a', self.uboot, sha)
            self.assertEqual(unit.which(), 'kaeru')
            unit.check_same(sure=True)
            with self.assertRaisesRegex(Fail, 'changed since'):
                unit.flash('boot_a', self.uboot, 'x')
            self.echo(mode='uboot')
            with self.assertRaisesRegex(Fail, 'not in the fastboot'):
                unit.flash('boot_a', self.uboot, sha)
            self.echo(mode='kaeru')
            with self.assertRaisesRegex(Fail, 'not in the fastboot'):
                unit.flash('system_b', self.uboot, sha)
        self.assertEqual(self.echo()['writes'], [])


class AnotherEcho(Base):
    """A second Echo with the first one's folder."""

    def swap(self, **changes):
        self.assertEqual(self.run_tool('--boot-a', self.dump)[0], '')
        self.echo(serial='G0TESTSERIAL0002', cid='cd' * 16, writes=[], typed=[], mode='off', hands=['kaeru'], **changes)

    def test_never_restored(self):
        self.swap()
        for args in ((), ('--boot-a', self.dump)):
            self.assertIn('not the Echo that', self.run_tool('--restore', *args, install=False)[0])
        self.assertEqual(self.echo()['writes'], [])

    def test_never_flashed(self):
        self.swap()
        il.save_state(self.work, {'uboot': il.hash_file(self.uboot)})
        self.assertIn('not the Echo that', self.run_tool()[0])
        self.assertEqual(self.echo()['writes'], [])

    def test_its_running_techo5_is_left_alone(self):
        self.swap()
        self.echo(mode='techo5')
        self.assertIn('not the one', self.run_tool()[0])
        typed = '\n'.join(self.echo()['typed'])
        for c in ('psk', 'wifi-set', 'reboot'):
            self.assertNotIn(c, typed)

    def test_not_known_is_asked_even_with_force(self):
        il.import_backup(self.work, self.dump)
        for args, install in (((), True), (('--restore',), False)):
            why, _ = self.run_tool(*args, install=install)
            self.assertIn('Is it this Echo\'s own copy?', why)
        self.assertEqual(self.echo()['writes'], [])
        with mock.patch.object(il, 'interactive', return_value=True), \
                mock.patch.object(techo5lib, 'interactive', return_value=True), \
                mock.patch('builtins.input', return_value='SAME'):
            self.assertEqual(self.run_tool()[0], '')

    def test_no_serial_number(self):
        self.echo(serial='????????????')
        self.assertEqual(self.run_tool('--boot-a', self.dump)[0], '')
        self.echo(mode='off', hands=['kaeru'], writes=[])
        self.assertIn('cannot tell', self.run_tool('--restore', install=False)[0])
        self.assertEqual(self.echo()['writes'], [])

    def test_only_a_hash_is_kept(self):
        self.run_tool('--boot-a', self.dump)
        with open(os.path.join(self.work, 'this-echo.json')) as f:
            text = f.read()
        self.assertEqual(sorted(json.loads(text)), ['chip', 'fastboot', 'salt'])
        for plain in (SERIAL, 'ab' * 16, hashlib.sha256(SERIAL.encode()).hexdigest()):
            self.assertNotIn(plain, text)

    def test_a_damaged_mark_stops(self):
        self.run_tool('--boot-a', self.dump, '--backup-only')
        with open(os.path.join(self.work, 'this-echo.json'), 'w') as f:
            f.write('{')
        self.assertIn('damaged', self.run_tool()[0])
        self.assertEqual(self.echo()['writes'], [])


class SettingsStay(Base):
    """After a finished install, nothing erases its settings without its own question."""

    def setUp(self):
        super().setUp()
        self.assertEqual(self.run_tool('--boot-a', self.dump)[0], '')
        self.echo(writes=[])

    def test_off_when_it_is_run_again(self):
        self.echo(mode='off', hands=[])
        self.assertIn('ERASES its settings', self.run_tool()[0])
        self.assertEqual(self.echo()['writes'], [])

    def test_slow_to_start(self):
        with mock.patch.object(il.LidarConsole, 'run', side_effect=[None, None, 'techo5-lidar v1']):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(il.running(il.LidarConsole()))

    def test_another_version(self):
        self.system = self.file('newer.ext4', ext4() + b'newer')
        self.assertIn('ERASES its settings', self.run_tool()[0])
        self.assertEqual(self.echo()['writes'], [])

    def test_another_version_when_told_to(self):
        self.system = self.file('newer.ext4', ext4() + b'newer')
        self.echo(mode='off', hands=['kaeru', 'uboot'])
        with mock.patch.object(il, 'interactive', return_value=True), \
                mock.patch.object(techo5lib, 'interactive', return_value=True), \
                mock.patch('builtins.input', return_value='ERASE') as asked:
            self.assertEqual(self.run_tool()[0], '')
        self.assertEqual(asked.call_count, 1)
        self.assertEqual(self.echo()['writes'], [['uboot', 'system_b']])

    def test_a_techo5_the_folder_knows_nothing_of(self):
        self.work = os.path.join(self.dir, 'new-folder')
        self.echo(mode='off', hands=['kaeru', 'uboot'])
        self.assertIn('ERASES its settings', self.run_tool('--boot-a', self.dump)[0])
        self.assertEqual(self.echo()['writes'], [['kaeru', 'boot_a']])


class Restore(Base):
    def test_back(self):
        self.run_tool('--boot-a', self.dump)
        self.echo(mode='off', hands=['kaeru'], writes=[])
        why, said = self.run_tool('--restore', install=False)
        self.assertEqual(why, '')
        self.assertIn('Going back worked on the one Echo', said)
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
        self.refused(boot(b'Linux version 4.4.22', dtb=b'amzn,donut'), 'not Fire OS')
        bad = bytearray(STOCK)
        bad[2048 + 512 + 60] ^= 0xFF
        self.refused(bytes(bad), 'damaged')
        self.refused(boot(b'Linux version 4.4.22', ramdisk=b'\0' * 40), 'ramdisk is damaged')
        self.refused(boot(b'Linux version 4.4.22', ramdisk=gzip.compress(b'x' * 400)[:-9]), 'ramdisk is cut short')
        self.refused(boot(b'Linux version 4.4.22', dtb=fdt(b'amzn,lidar-pvt')[:-8]), 'device tree is cut short')
        self.refused(boot(b'Linux version 4.4.22', dtb=b'\0' * 8 + fdt(b'amzn,lidar-pvt')), 'device tree is damaged')

    def test_another_echos_copy(self):
        self.run_tool('--boot-a', self.dump, '--backup-only')
        other = self.file('o', boot(b'Linux version 4.4.23'))
        self.assertIn('another copy', self.run_tool('--boot-a', other, '--backup-only')[0])


class FakeDev:
    """The unlock kit's reader, on an Echo in BROM mode. A read is the DA's multi-block command: four words out,
    the status word back, then the block itself."""

    def __init__(self, boot_a=STOCK, record=SLOT_A, dies=None, lies=None):
        self.boot_a, self.record, self.dies, self.lies = boot_a, record, dies, lies
        self.reads, self.wrote, self.seen, self.first = 0, [], set(), None
        self.words, self.asked, self.closed = [], (0, 0), False

    def emmc_switch(self, part):
        assert part == 0

    def kick_watchdog(self):
        pass

    def emmc_write(self, *args):
        self.wrote.append(args)

    def close(self):
        self.closed = True

    def write(self, word, size):
        assert size == 4
        self.words.append(word)

    def read(self, size):
        if size == 4:  # the answer to the four words: whether the DA will do it
            magic, command, sector, count = self.words
            self.words = []
            assert (magic, command) == (0xf00dd00d, 0x1004), (magic, command)
            self.asked = (sector, count)
            self.reads += count
            if self.dies and self.reads > self.dies:
                raise RuntimeError('read fail')
            return b'\xd0\xd0\xd0\xd0'
        self.words = []
        return b''.join(self.sector(n) for n in range(self.asked[0], self.asked[0] + self.asked[1]))

    def sector(self, n):
        for name, disk in (('boot_a', self.boot_a), ('misc', (bytes(il.SLOT_AT) + self.record).ljust(1024 * 512, b'\0'))):
            first, count = il.LAYOUT[name]
            if first <= n < first + count:
                at = (n - first) * 512
                if n in self.seen and n == self.lies:
                    return bytes(512)
                if n == self.first and n not in self.seen:
                    self.seen.add(n)
                    return bytes(512)
                self.seen.add(n)
                return disk[at:at + 512]
        raise AssertionError('read outside boot_a and misc: %d' % n)


def gpt(parts, guid=b'\1'):
    entries = b''
    for name, (first, count) in parts.items():
        entries += guid * 16 + guid * 16 + struct.pack('<QQQ', first, first + count - 1, 0) \
            + name.encode('utf-16le').ljust(72, b'\0')
    return types.SimpleNamespace(read_gpt=lambda dev: (guid * 512, entries.ljust(16384, b'\0')))


class Reattach(unittest.TestCase):
    """brom_reattach itself: the USB library, the kit's loader and its device stubbed out."""

    def stub(self, answers):
        """The three modules brom_reattach imports, and what the code did with them."""
        made, loaded, asked = [], [], []

        class Device:
            def __init__(self):
                self.timeout, self.selected, self.closed = None, [], False
                made.append(self)

            def find(self):
                return self

            def emmc_switch(self, part):
                self.selected.append(part)

            def close(self):
                self.closed = True

        def find(**kw):
            asked.append(kw)
            return answers.pop(0) if answers else None

        usb = types.SimpleNamespace(core=types.SimpleNamespace(find=find))
        modules = {'usb': usb, 'usb.core': usb.core,
                   'load_payload': types.SimpleNamespace(load_payload=loaded.append),
                   'device': types.SimpleNamespace(Device=Device)}
        return mock.patch.dict(sys.modules, modules), made, loaded, asked

    def test_the_reader_is_taken_again_when_the_echo_comes_back(self):
        """It watches for the BROM device to come back, loads the reader, and hands back one that only reads."""
        patched, made, loaded, queries = self.stub([None, None, 'echo'])
        with patched, mock.patch('time.sleep'):
            dev = il.brom_reattach()
        self.assertEqual(queries[0], {'idVendor': 0x0e8d, 'idProduct': 0x0003})
        self.assertEqual(made, [dev])
        self.assertEqual(loaded, [dev])
        self.assertEqual(dev.timeout, 5)
        self.assertEqual(dev.selected, [0])
        with self.assertRaisesRegex(RuntimeError, 'only reads'):
            dev.emmc_write(0, b'x')

    def test_the_reader_gives_up_and_asks_for_one_reboot(self):
        """A window with no BROM device: one reboot asked for, one more window waited for, then the run stops."""
        patched, made, loaded, queries = self.stub([])
        unit = mock.Mock()
        unit.count.return_value, unit.is_lidar.return_value, unit.call.return_value = 1, True, (0, '')
        with patched, mock.patch('time.sleep'), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(OSError, 'did not come back'):
                il.brom_reattach(unit, seconds=0.01)
        self.assertEqual(made, [])
        self.assertEqual(unit.call.call_args_list, [mock.call('reboot', timeout=30)])
        self.assertGreater(len(queries), 0)

    def test_no_unit_means_no_reboot_is_asked_for(self):
        """Without a fastboot there is nothing to ask, and that is still not a crash: the run stops cleanly."""
        patched, made, loaded, queries = self.stub([])
        with patched, mock.patch('time.sleep'), self.assertRaisesRegex(OSError, 'did not come back'):
            il.brom_reattach(None, seconds=0.01)
        self.assertEqual(made, [])


class Brom(Base):
    def read(self, dev, table=il.LAYOUT, guid=b'\1', **given):
        with contextlib.redirect_stdout(io.StringIO()):
            il.brom_backup(dev, gpt(table, guid), self.work, **given)

    def never(self):
        """A reader that does not come back."""
        raise OSError('no BROM device')

    def test_reads_and_keeps(self):
        dev = FakeDev()
        self.read(dev)
        path = il.load_backup(self.work)
        self.assertEqual(il.hash_file(path), hashlib.sha256(STOCK).hexdigest())
        self.assertTrue(os.path.exists(os.path.join(self.work, 'backup', 'misc.img')))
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
        """The reader stops answering: it is loaded again and the copy is finished, in this same run."""
        again, said = [], io.StringIO()

        def reattach():
            again.append(1)
            return FakeDev()

        with contextlib.redirect_stdout(said):
            il.brom_backup(FakeDev(dies=9000), gpt(il.LAYOUT), self.work, reattach=reattach)
        self.assertEqual(len(again), 1)
        self.assertEqual(il.hash_file(il.load_backup(self.work)), hashlib.sha256(STOCK).hexdigest())
        self.assertIn('went on', said.getvalue())
        # How far it had come is said against the whole partition, not against the chunk it was reading.
        self.assertIn('of %d ' % il.LAYOUT['boot_a'][1], said.getvalue())
        self.assertNotIn(' of 64 ', said.getvalue())

    def test_never_completed_from_another_echo(self):
        with self.assertRaises(Fail):
            self.read(FakeDev(dies=9000), reattach=self.never)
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

    def test_a_first_read_of_zeros(self):
        """In a part no checksum covers: here a line at the very end of the partition's used part."""
        at = il.LAYOUT['boot_a'][0] + 200
        data = bytearray(STOCK)
        data[200 * 512:200 * 512 + 9] = b'signature'
        data[260 * 512:260 * 512 + 3] = b'end'
        dev = FakeDev(boot_a=bytes(data))
        dev.first = at
        with self.assertRaisesRegex(Fail, 'two reads'):
            self.read(dev)

    def test_a_folder_with_a_copy_that_was_given(self):
        il.import_backup(self.work, self.dump)
        with self.assertRaisesRegex(Fail, 'given with --boot-a'):
            self.read(FakeDev())

    def test_a_copy_given_after_a_read_was_started(self):
        with self.assertRaises(Fail):
            self.read(FakeDev(dies=9000), reattach=self.never)
        with self.assertRaisesRegex(Fail, 'started over USB'):
            il.import_backup(self.work, self.dump)

    def test_read_after_an_install(self):
        with self.assertRaisesRegex(Fail, 'holds U-Boot'):
            self.read(FakeDev(boot_a=UBOOT.ljust(il.BOOT_SIZE, b'\0')))
        self.assertIsNone(il.load_backup(self.work))

    def test_another_board(self):
        with self.assertRaisesRegex(Fail, 'not where'):
            self.read(FakeDev(), table=dict(il.LAYOUT, boot_a=(84993, 32768)))

    def test_a_reader_that_will_not_load_again_uses_a_try(self):
        """An error while loading the reader again is a try like any other: it cannot start the count over."""
        tries, said = [], io.StringIO()

        def reattach():
            tries.append(1)
            if len(tries) < 3:
                raise OSError('no BROM device')
            return FakeDev()

        with contextlib.redirect_stdout(said):
            il.brom_backup(FakeDev(dies=9000), gpt(il.LAYOUT), self.work, reattach=reattach)
        self.assertEqual(len(tries), 3)
        self.assertEqual(said.getvalue().count('did not load into the Echo again'), 2)
        self.assertEqual(il.hash_file(il.load_backup(self.work)), hashlib.sha256(STOCK).hexdigest())

    def test_a_run_that_keeps_dropping_stops(self):
        """One budget for the whole read: a run that drops again and again ends instead of going on for hours."""
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            with self.assertRaisesRegex(Fail, 'Nothing was written to the Echo') as stop:
                il.brom_backup(FakeDev(dies=9000), gpt(il.LAYOUT), self.work, reattach=self.never)
        self.assertIn('stopped answering on USB %d times' % il.MAX_REATTACH, str(stop.exception))
        self.assertEqual(said.getvalue().count('did not load into the Echo again'), il.MAX_REATTACH)

    def test_another_echo_cannot_be_read_into_the_same_copy(self):
        """The partition table is read again after a re-attach: two Echos cannot end up in one copy of boot_a."""
        tables = [gpt(il.LAYOUT, b'\1'), gpt(il.LAYOUT, b'\2')]
        kit = types.SimpleNamespace(read_gpt=lambda dev: tables.pop(0).read_gpt(dev))
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(Fail, 'another one answered'):
                il.brom_backup(FakeDev(dies=9000), kit, self.work, reattach=lambda: FakeDev())

    def test_the_echo_is_only_asked_to_reboot_when_it_is_alone_and_known(self):
        """`fastboot reboot` goes to whatever is plugged in: only this Echo, on its own, is asked."""
        class Fake:
            def __init__(self, devices=1, lidar=True, answers=(0, ''), missing=False, unsure=False):
                self.devices, self.lidar, self.answers, self.missing = devices, lidar, answers, missing
                self.unsure, self.sent = unsure, []

            def count(self):
                if self.unsure:
                    raise Fail('more than one fastboot device is on USB')
                return self.devices

            def is_lidar(self):
                return self.lidar

            def call(self, *args, **kwargs):
                if self.missing:
                    raise FileNotFoundError('fastboot')
                self.sent.append(args)
                return self.answers

        alone = Fake()
        self.assertTrue(il.brom_reboot(alone))
        self.assertEqual(alone.sent, [('reboot',)])
        for other in (Fake(devices=2), Fake(devices=0), Fake(lidar=False)):
            self.assertFalse(il.brom_reboot(other))
            self.assertEqual(other.sent, [])
        # A fastboot that does not answer, one that is not there, and none at all are no reason to stop the run.
        self.assertFalse(il.brom_reboot(Fake(answers=(1, 'no answer in 30 s'))))
        self.assertFalse(il.brom_reboot(Fake(missing=True)))
        self.assertFalse(il.brom_reboot(Fake(unsure=True)))  # it cannot be told apart, so it is not asked
        self.assertFalse(il.brom_reboot(None))

    def kit(self):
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
        return kit

    def test_through_the_kit(self):
        why, said = self.run_tool('--unlock-kit', self.kit())
        self.assertEqual(why, '')
        self.assertIn('healthy', said)

    def test_backup_only_ties_the_folder_to_the_echo(self):
        kit = self.kit()
        self.assertEqual(self.run_tool('--unlock-kit', kit, '--backup-only', install=False)[0], '')
        self.assertEqual(self.echo()['writes'], [])
        # Another Echo, with the same partition table: neither checked again, nor installed on, nor restored.
        self.echo(serial='G0TESTSERIAL0002')
        for args, install in ((('--unlock-kit', kit, '--backup-only'), False), ((), True), (('--restore',), False)):
            self.assertIn('not the Echo that', self.run_tool(*args, install=install)[0])
        self.assertEqual(self.echo()['writes'], [])
        self.echo(serial=SERIAL)
        self.assertEqual(self.run_tool()[0], '')  # with no question: the folder knows this one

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
    def test_a_mac_with_other_devices_types_nothing(self):
        with mock.patch.object(il, 'IS_MACOS', True), \
                mock.patch.object(il, 'list_consoles', return_value=[('A', ''), ('B', '')]), \
                mock.patch.object(il, 'console_exchange') as typed:
            with self.assertRaisesRegex(Fail, 'more than one USB serial'):
                il.LidarConsole().find()
        typed.assert_not_called()

    def test_modemmanager_with_the_guides_rule(self):
        with open(os.path.join(HERE, '..', 'docs', 'install-lidar.md'), encoding='utf-8') as f:
            rule = next(line for line in f if 'ID_MM_DEVICE_IGNORE' in line)
        for text, problems, asked in ((rule, ['ModemManager is running'], 0), ('# ' + rule, ['ModemManager is running'], 1),
                                      ('', ['ModemManager is running'], 1), (rule, ['dialout', 'ModemManager'], 1)):
            with mock.patch.object(il.os.path, 'isdir', side_effect=lambda p: p == '/etc/udev/rules.d'), \
                    mock.patch.object(il.os, 'listdir', return_value=['72-lidar.rules']), \
                    mock.patch('builtins.open', mock.mock_open(read_data=text)), \
                    mock.patch.object(il, 'serial_access_problems', return_value=problems), \
                    mock.patch.object(il, 'check_serial_access') as ask:
                il.check_console_access()
            self.assertEqual(ask.call_count, asked, (text, problems))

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
