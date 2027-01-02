"""Tests for cannoli-boot-default.py, with no Echo Dot 5 and no Amazon image: the patch on a made-up
uboot_a laid out like root-a, the probe's answer, and the write against a fake unit.
Run: python3 -m unittest tools/test_cannoli_boot_default.py"""
import hashlib
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
spec = importlib.util.spec_from_file_location('cannoli_boot_default', os.path.join(HERE, 'cannoli-boot-default.py'))
cbd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cbd)
import techo5lib  # noqa: E402


def fake_root():
    """IMAGE_SIZE bytes with every patched word's stock value in place and a matching hash-1."""
    data = bytearray(os.urandom(cbd.IMAGE_SIZE))
    for offset, old, _ in cbd.PROBE_PATCH + cbd.ONLY_PATCH:
        at = cbd.PAYLOAD_AT + offset
        data[at:at + 4] = bytes.fromhex(old)
    payload = data[cbd.PAYLOAD_AT:cbd.PAYLOAD_AT + cbd.PAYLOAD_LEN]
    data[cbd.HASH_AT:cbd.HASH_AT + 32] = hashlib.sha256(payload).digest()
    return bytes(data)


def made():
    root = fake_root()
    return {'fireos': root, 'techo5': cbd.make(root, cbd.TECHO5_PATCH, pinned=False),
            'probe': cbd.make(root, cbd.PROBE_PATCH, pinned=False),
            'techo5-only': cbd.make(root, cbd.ONLY_PATCH, pinned=False),
            'probe-only': cbd.make(root, cbd.PROBE_ONLY_PATCH, pinned=False)}


class Patch(unittest.TestCase):
    def test_only_the_two_branches_and_the_hash_change(self):
        imgs = made()
        root, new = imgs['fireos'], imgs['techo5']
        changed = {i for i in range(len(root)) if root[i] != new[i]}
        allowed = {cbd.PAYLOAD_AT + o + k for o, _, _ in cbd.TECHO5_PATCH for k in range(4)}
        allowed |= set(range(cbd.HASH_AT, cbd.HASH_AT + 32))
        self.assertTrue(changed <= allowed)
        payload = new[cbd.PAYLOAD_AT:cbd.PAYLOAD_AT + cbd.PAYLOAD_LEN]
        self.assertEqual(new[cbd.HASH_AT:cbd.HASH_AT + 32], hashlib.sha256(payload).digest())

    def test_branch_encodings(self):
        # b.ne +0x14 from 0xd5634 lands on set_boot_b; b.eq +0x30 from 0xd5644 on done.
        for (src, _, new), (dst, cond) in zip(cbd.TECHO5_PATCH, ((0xD5648, 1), (0xD5674, 0))):
            word = int.from_bytes(bytes.fromhex(new), 'little')
            self.assertEqual(word & 0xFF00001F, 0x54000000 | cond)
            self.assertEqual(src + (((word >> 5) & 0x7FFFF) << 2), dst)
        word = int.from_bytes(bytes.fromhex(cbd.PROBE_PATCH[-1][2]), 'little')
        self.assertEqual(word >> 26, 0x05)
        self.assertEqual(0x3F2E4 + ((word & 0x3FFFFFF) << 2), 0xD56C0)

    def test_techo5_only_changes_its_words_and_the_hash(self):
        imgs = made()
        root, new = imgs['fireos'], imgs['techo5-only']
        changed = {i for i in range(len(root)) if root[i] != new[i]}
        allowed = {cbd.PAYLOAD_AT + o + k for o, _, _ in cbd.ONLY_PATCH for k in range(4)}
        allowed |= set(range(cbd.HASH_AT, cbd.HASH_AT + 32))
        self.assertTrue(changed <= allowed)
        payload = new[cbd.PAYLOAD_AT:cbd.PAYLOAD_AT + cbd.PAYLOAD_LEN]
        self.assertEqual(new[cbd.HASH_AT:cbd.HASH_AT + 32], hashlib.sha256(payload).digest())

    def test_techo5_only_branches_all_reach_set_boot_b(self):
        # Every changed branch lands on set_boot_b (0xd5648); the second read's branch is a NOP, which falls
        # through to it. CBZ/CBNZ: imm19 at bits 5-23; B.cond: the same field.
        for src, _, new in cbd.ONLY_PATCH:
            if new == cbd.NOP:
                self.assertEqual(src + 4, 0xD5648)
                continue
            word = int.from_bytes(bytes.fromhex(new), 'little')
            self.assertIn(word >> 24 & 0x7F, (0x34, 0x35, 0x54))  # cbz, cbnz, b.cond
            imm = (word >> 5) & 0x7FFFF
            self.assertEqual(src + (imm << 2), 0xD5648)
        self.assertEqual(cbd.PROBE_ONLY_PATCH[:len(cbd.ONLY_PATCH)], cbd.ONLY_PATCH)

    def test_a_different_payload_is_refused(self):
        root = bytearray(fake_root())
        at = cbd.PAYLOAD_AT + cbd.TECHO5_PATCH[0][0]
        root[at:at + 4] = b'\0\0\0\0'
        payload = root[cbd.PAYLOAD_AT:cbd.PAYLOAD_AT + cbd.PAYLOAD_LEN]
        root[cbd.HASH_AT:cbd.HASH_AT + 32] = hashlib.sha256(payload).digest()
        with self.assertRaises(techo5lib.Fail):
            cbd.make(bytes(root), cbd.TECHO5_PATCH, pinned=False)

    def test_a_stale_hash_is_refused(self):
        root = bytearray(fake_root())
        root[cbd.HASH_AT] ^= 1
        with self.assertRaises(techo5lib.Fail):
            cbd.make(bytes(root), cbd.TECHO5_PATCH, pinned=False)

    def test_the_pins_refuse_anything_but_root_a(self):
        with self.assertRaises(techo5lib.Fail):
            cbd.make(fake_root(), cbd.TECHO5_PATCH)


class Clock(unittest.TestCase):
    """The Echo Dot 5th gen with clock: its hook goes in whole, in a root-a of its own."""

    def root(self):
        b = cbd.CHEESECAKE
        data = bytearray(os.urandom(cbd.IMAGE_SIZE))
        payload = data[cbd.PAYLOAD_AT:cbd.PAYLOAD_AT + b.payload_len]
        data[b.hash_at:b.hash_at + 32] = hashlib.sha256(payload).digest()
        return bytes(data)

    def test_only_the_hook_and_the_hash_change(self):
        b, root = cbd.CHEESECAKE, self.root()
        new = cbd.make(root, b.patches['techo5'], pinned=False, board=b)
        at, hook = cbd.PAYLOAD_AT + 0xD5890, bytes.fromhex(cbd.CHEESECAKE_HOOK)
        self.assertEqual(len(hook), 454)
        self.assertIn(b'cheesecake-keys-??-??-?', hook)
        self.assertEqual(new[at:at + len(hook)], hook)
        payload = new[cbd.PAYLOAD_AT:cbd.PAYLOAD_AT + b.payload_len]
        self.assertEqual(new[b.hash_at:b.hash_at + 32], hashlib.sha256(payload).digest())
        same = bytearray(new)
        same[at:at + len(hook)] = root[at:at + len(hook)]
        same[b.hash_at:b.hash_at + 32] = root[b.hash_at:b.hash_at + 32]
        self.assertEqual(bytes(same), root)

    def test_the_pin_refuses_anything_but_its_root_a(self):
        with self.assertRaises(techo5lib.Fail):
            cbd.make(self.root(), cbd.CHEESECAKE.patches['techo5'], board=cbd.CHEESECAKE)

    def test_it_has_no_techo5_only_and_no_probe(self):
        self.assertEqual(set(cbd.CHEESECAKE.patches), {'techo5'})
        self.assertEqual(set(cbd.CHEESECAKE.pins), {'techo5'})


class Probe(unittest.TestCase):
    def test_the_markers_seen_on_the_first_unit(self):
        self.assertEqual(cbd.decision('cannoli-keys-1e-1e-U'), 'TECHO5 (boot_b)')
        self.assertEqual(cbd.decision('cannoli-keys-1a-1a-N'), 'Fire OS (Volume-Up held)')
        self.assertTrue(cbd.decision('cannoli-keys-??-??-?').startswith('Fire OS'))
        self.assertIsNone(cbd.decision('cannoli-bcb-1'))
        self.assertIsNone(cbd.decision('cannoli'))


class FakeUnit:
    """adb on a rooted slot-A Fire OS whose uboot_a is ubi0_0, or with techo5=True TECHO5 over SSH.
    bad_writes makes that many writes land corrupted; away makes that many answers after the write
    starts come back empty, as from a USB cable or Wi-Fi that dropped. ubiblock_update=False is a TECHO5
    whose ubiblock predates update, on_path=True one whose SSH session finds it by its name alone."""

    def __init__(self, volume, bad_writes=0, away=0, techo5=False, ubiblock_update=True, on_path=False):
        self.volume, self.staged, self.bad_writes, self.writes = volume, None, bad_writes, 0
        self.away, self.techo5, self.ubiblock_update = away, techo5, ubiblock_update
        self.stage = cbd.TECHO5_STAGE if techo5 else cbd.STAGE
        self.ubiblock = 'ubiblock' if on_path else '/usr/local/bin/ubiblock'
        self.files, self.during = {}, []
        self.stdin, self.spawn = None, {}

    def state(self):
        return 'techo5' if self.techo5 else 'device'

    def root(self):
        pass

    def reboot(self, target=None):
        pass

    def push(self, local, remote, **_):
        with open(local, 'rb') as f:
            self.files[remote] = f.read()
        if remote == self.stage:
            self.staged = self.files[remote]

    def write_volume(self):
        self.writes += 1
        self.volume = self.staged
        if self.bad_writes:
            self.bad_writes -= 1
            self.volume = b'\xff' * cbd.IMAGE_SIZE

    def sh(self, command):
        end = ' ' + cbd.END if command.endswith('echo ' + cbd.END) else ''
        if self.away and self.writes:
            self.away -= 1
            return ''
        if command == 'id -u':
            return '0'
        if command.startswith('getprop'):
            assert not self.techo5
            return '_a'
        if command.startswith('rm -f %s.rc ' % self.stage):
            # The detached write: what it sees of this side is recorded, then it runs on the unit.
            self.during.append((signal.getsignal(signal.SIGINT), self.stdin))
            writer = self.ubiblock + ' update' if self.techo5 else 'ubiupdatevol'
            assert ("sh -c '(%s /dev/ubi0_0 %s)" % (writer, self.stage)) in command \
                or ("sh -c '(%s update /dev/ubi0_0 %s)" % (cbd.TECHO5_WRITER, self.stage)) in command, command
            assert "(trap '' HUP INT TERM PIPE; S=$(command -v setsid); $S sh -c" in command, command
            assert command.rstrip().endswith('&)'), command
            self.write_volume()
            self.files[self.stage + '.rc'] = 'rc=0'
            return ''
        if command.startswith('cat %s.rc.log' % self.stage):
            self.staged = None
            self.files.pop(self.stage, None)
            self.files.pop(self.stage + '.rc', None)
            return end
        if command.startswith('cat %s.rc' % self.stage):
            return '%s\n%s' % (self.files.get(self.stage + '.rc', ''), end)
        if command.startswith('rm -f'):
            for path in command.split()[2:]:
                self.files.pop(path, None)
            if self.stage in command:
                self.staged = None
            return ''
        if command.startswith('chmod 700'):
            return ''
        if 'sys/class/ubi' in command:
            return 'ubi0_0 %d\n%s' % (cbd.IMAGE_SIZE, end)
        if command.startswith('command -v ubiupdatevol'):
            assert not self.techo5
            return '/vendor/bin/ubiupdatevol\n' + end
        if command.startswith(('ubiblock 2>&1', '/usr/local/bin/ubiblock 2>&1')):
            # By its name alone it is "not found" in an SSH session, whose PATH has no /usr/local/bin (#246).
            found = command.split()[0] == self.ubiblock
            return ('1' if self.ubiblock_update and found else '0') + '\n' + end
        if command.startswith(cbd.TECHO5_WRITER + ' 2>&1'):
            return ('1' if cbd.TECHO5_WRITER in self.files else '0') + '\n' + end
        if command.startswith('dd if=/dev/ubi0_0'):
            return '%s  -\n%s' % (cbd.sha1(self.volume), end)
        if command.startswith('sha1sum ' + self.stage):
            return '%s  %s\n%s' % (cbd.sha1(self.staged), self.stage, end)
        raise AssertionError('unexpected command ' + command)


class Write(unittest.TestCase):
    def setUp(self):
        self.sleep = cbd.time.sleep
        cbd.time.sleep = lambda s: None

    def tearDown(self):
        cbd.time.sleep = self.sleep

    def run_write(self, unit, imgs, target, ssh=None, ubiblock=None):
        cbd.Adb = lambda serial, exe: unit
        cbd.Ssh = lambda host, key, exe: unit
        a = SimpleNamespace(serial='G0000TEST0000001', adb='adb', force=True, reboot=False, ssh=ssh, ssh_key=None,
                            ssh_exe='ssh', ubiblock=ubiblock)
        cbd.write(a, imgs if isinstance(imgs, list) else [imgs], target)

    def test_root_a_to_techo5_and_back(self):
        imgs = made()
        unit = FakeUnit(imgs['fireos'])
        self.run_write(unit, imgs, 'techo5')
        self.assertEqual(unit.volume, imgs['techo5'])
        self.assertIsNone(unit.staged)
        self.run_write(unit, imgs, 'fireos')
        self.assertEqual(unit.volume, imgs['fireos'])

    def test_a_unit_still_starting_is_waited_for(self):
        # Right after power-on Fire OS is not on adb yet: the write waits for it rather than stopping.
        imgs = made()
        unit = FakeUnit(imgs['fireos'])
        states = iter(['', 'offline', 'device'])
        unit.state = lambda: next(states, 'device')
        consoles = cbd.list_consoles
        cbd.list_consoles = lambda ids: []
        try:
            self.run_write(unit, imgs, 'techo5')
        finally:
            cbd.list_consoles = consoles
        self.assertEqual(unit.volume, imgs['techo5'])

    def test_a_unit_on_techo5_is_sent_to_ssh_at_once(self):
        imgs = made()
        unit = FakeUnit(imgs['fireos'])
        unit.state = lambda: ''
        consoles = cbd.list_consoles
        cbd.list_consoles = lambda ids: [('COM9', 'G0000TEST0000001')]
        try:
            with self.assertRaises(techo5lib.Fail):
                self.run_write(unit, imgs, 'techo5')
        finally:
            cbd.list_consoles = consoles
        self.assertEqual(unit.volume, imgs['fireos'])

    def test_the_reboot_knows_the_unit_by_its_console(self):
        # macOS has the port's number after the serial; another Dot's console is not this one's.
        was = cbd.list_consoles, cbd.wait_for
        seen = []
        cbd.wait_for = lambda what, seconds, test, every=5, hint=None: seen.append((test(), hint()))
        a = SimpleNamespace(ssh=None, serial='G0000TEST0000001', adb='adb')
        unit = SimpleNamespace(reboot=lambda: None, state=lambda: '')
        try:
            for serial, up in (('G0000TEST0000001', True), ('G0000TEST00000011', True), ('g0000test0000001', True),
                               ('G0000TEST0000002', False), ('', False)):
                cbd.list_consoles = lambda ids, s=serial: [('COM9', s)]
                cbd.reboot(a, unit, 'techo5')
                self.assertEqual(seen[-1][0], up, serial)
                self.assertIn('written and checked', seen[-1][1])
        finally:
            cbd.list_consoles, cbd.wait_for = was

    def test_the_set_the_unit_holds_is_the_one_written(self):
        # A computer that has unlocked both models knows both root-a images: the unit's own decides.
        cannoli, clock = made(), {k: v for k, v in made().items() if k in ('fireos', 'techo5')}
        for mine in (cannoli, clock):
            unit = FakeUnit(mine['fireos'])
            self.run_write(unit, [cannoli, clock], 'techo5')
            self.assertEqual(unit.volume, mine['techo5'])

    def test_techo5_only_is_refused_on_the_one_with_a_clock(self):
        clock = {k: v for k, v in made().items() if k in ('fireos', 'techo5')}
        unit = FakeUnit(clock['fireos'])
        with self.assertRaises(techo5lib.Fail) as e:
            self.run_write(unit, [made(), clock], 'techo5-only')
        self.assertIn('with clock', str(e.exception))
        self.assertEqual(unit.writes, 0)

    def test_already_there_writes_nothing(self):
        imgs = made()
        unit = FakeUnit(imgs['techo5'])
        self.run_write(unit, imgs, 'techo5')
        self.assertEqual(unit.writes, 0)

    def test_an_unknown_uboot_a_is_left_alone(self):
        imgs = made()
        unit = FakeUnit(b'\0' * cbd.IMAGE_SIZE)
        with self.assertRaises(techo5lib.Fail):
            self.run_write(unit, imgs, 'techo5')
        self.assertEqual(unit.writes, 0)

    def test_a_bad_readback_puts_the_previous_one_back(self):
        imgs = made()
        unit = FakeUnit(imgs['fireos'], bad_writes=1)
        with self.assertRaises(techo5lib.Fail) as e:
            self.run_write(unit, imgs, 'techo5')
        self.assertTrue(re.search('previous one is back', str(e.exception)))
        self.assertEqual(unit.volume, imgs['fireos'])
        self.assertEqual(unit.writes, 2)

    def test_the_write_and_its_restore_run_uninterrupted(self):
        imgs = made()
        unit = FakeUnit(imgs['fireos'], bad_writes=1)
        before = signal.getsignal(signal.SIGINT)
        with self.assertRaises(techo5lib.Fail):
            self.run_write(unit, imgs, 'techo5')
        self.assertEqual(unit.during, [(signal.SIG_IGN, subprocess.DEVNULL)] * 2)
        self.assertEqual(signal.getsignal(signal.SIGINT), before)
        self.assertIsNone(unit.stdin)

    def test_a_dropped_connection_waits_for_the_write(self):
        imgs = made()
        unit = FakeUnit(imgs['fireos'], away=5)
        self.run_write(unit, imgs, 'techo5')
        self.assertEqual(unit.volume, imgs['techo5'])
        self.assertEqual(unit.writes, 1)

    def test_from_techo5_over_ssh(self):
        imgs = made()
        unit = FakeUnit(imgs['techo5'], techo5=True)
        self.run_write(unit, imgs, 'fireos', ssh='root@192.0.2.1')
        self.assertEqual(unit.volume, imgs['fireos'])
        self.assertEqual(unit.files, {})

    def test_techo5s_own_ubiblock_is_found_on_or_off_the_path(self):
        imgs = made()
        for on_path in (False, True):
            unit = FakeUnit(imgs['techo5'], techo5=True, on_path=on_path)
            self.run_write(unit, imgs, 'fireos', ssh='root@192.0.2.1', ubiblock='/nonexistent/ubiblock')
            self.assertEqual(unit.volume, imgs['fireos'])

    def test_an_older_techo5_gets_the_ubiblock_built_here(self):
        imgs = made()
        unit = FakeUnit(imgs['techo5'], techo5=True, ubiblock_update=False)
        with self.assertRaises(techo5lib.Fail) as e:
            self.run_write(unit, imgs, 'fireos', ssh='root@192.0.2.1', ubiblock='/nonexistent/ubiblock')
        self.assertIn('go build', str(e.exception))
        self.assertEqual(unit.writes, 0)
        self.run_write(unit, imgs, 'fireos', ssh='root@192.0.2.1', ubiblock=__file__)
        self.assertEqual(unit.volume, imgs['fireos'])
        self.assertNotIn(cbd.TECHO5_WRITER, unit.files)

    def test_a_detached_command_has_no_single_quote(self):
        with self.assertRaises(ValueError):
            cbd.detached(FakeUnit(b''), "echo 'x'", '/tmp/rc')


class FakeKey:
    def __init__(self, tree):
        self.tree = tree

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeWinreg:
    """Just enough of winreg over a dict: keys are dicts, values anything else. Names ignore case."""
    HKEY_LOCAL_MACHINE = None

    def __init__(self, tree):
        self.root = FakeKey(tree)

    def OpenKey(self, key, path):
        at = (key or self.root).tree
        for name in path.split('\\'):
            at = next((v for k, v in at.items() if k.upper() == name.upper() and isinstance(v, dict)), None)
            if at is None:
                raise OSError(path)
        return FakeKey(at)

    def EnumKey(self, key, i):
        names = [k for k, v in key.tree.items() if isinstance(v, dict)]
        if i >= len(names):
            raise OSError('no more')
        return names[i]

    def EnumValue(self, key, i):
        values = [(k, v, 1) for k, v in key.tree.items() if not isinstance(v, dict)]
        if i >= len(values):
            raise OSError('no more')
        return values[i]

    def QueryValueEx(self, key, name):
        if name not in key.tree:
            raise OSError(name)
        return key.tree[name], 1


class WindowsConsoles(unittest.TestCase):
    def test_the_port_of_a_composite_device_has_its_serial(self):
        # As Windows files it: the serial on the device, the port on its interface (techo5-dot#135).
        def port(name):
            return {'Device Parameters': {'PortName': name}}
        usb = {
            'VID_1D6B&PID_0104': {
                'G0000TEST0000001': {'ParentIdPrefix': '6&2bd2bfc5&0', 'Device Parameters': {}},
                'G0000TEST0000002': {'ParentIdPrefix': '6&aaaaaaaa&0'},
                '5&1234&0&3': {'ParentIdPrefix': '6&bbbbbbbb&0'},
            },
            'VID_1D6B&PID_0104&MI_00': {
                '6&2BD2BFC5&0&0000': port('COM25'), '6&aaaaaaaa&0&0000': port('COM26'),
                '6&bbbbbbbb&0&0000': port('COM27'), '6&cccccccc&0&0000': port('COM28')},
            'VID_1234&PID_0104': {'OTHER': port('COM3')},
        }
        ports = {'\\Device\\USBSER%d' % i: p for i, p in enumerate(('COM25', 'COM27', 'COM28', 'COM3'))}
        reg = FakeWinreg({'HARDWARE': {'DEVICEMAP': {'SERIALCOMM': ports}},
                          'SYSTEM': {'CurrentControlSet': {'Enum': {'USB': usb}}}})
        was = techo5lib.IS_WINDOWS, sys.modules.get('winreg')
        techo5lib.IS_WINDOWS, sys.modules['winreg'] = True, reg
        try:
            found = techo5lib.list_consoles(techo5lib.CONSOLE_TECHO5)
        finally:
            techo5lib.IS_WINDOWS = was[0]
            if was[1] is None:
                del sys.modules['winreg']
            else:
                sys.modules['winreg'] = was[1]
        self.assertEqual(found, [('COM25', 'G0000TEST0000001'), ('COM27', ''), ('COM28', '')])


class MacosConsoles(unittest.TestCase):
    def _run_with_ioreg(self, stdout, returncode=0, exc=None, glob_paths=()):
        import glob
        was_win, was_mac = techo5lib.IS_WINDOWS, techo5lib.IS_MACOS
        was_run, was_glob = techo5lib.subprocess.run, glob.glob

        def fake_run(cmd, **kw):
            if exc is not None:
                raise exc
            return SimpleNamespace(returncode=returncode, stdout=stdout)

        techo5lib.IS_WINDOWS, techo5lib.IS_MACOS = False, True
        techo5lib.subprocess.run = fake_run
        glob.glob = lambda pat: list(glob_paths)
        try:
            return techo5lib.list_consoles(techo5lib.CONSOLE_TECHO5)
        finally:
            techo5lib.IS_WINDOWS, techo5lib.IS_MACOS = was_win, was_mac
            techo5lib.subprocess.run = was_run
            glob.glob = was_glob

    def test_reads_real_serial_and_filters_vid_pid(self):
        import plistlib
        tree = [
            {
                'IOObjectClass': 'IOUSBHostDevice',
                'idVendor': 0x1d6b,
                'idProduct': 0x0104,
                'USB Serial Number': 'G0000TEST0000001',
                'IORegistryEntryChildren': [{
                    'IOObjectClass': 'IOUSBHostInterface',
                    'idVendor': 0x1d6b,
                    'idProduct': 0x0104,
                    'IORegistryEntryChildren': [{
                        'IOObjectClass': 'AppleUSBACMData',
                        'idVendor': 0x1d6b,
                        'idProduct': 0x0104,
                        'IORegistryEntryChildren': [{
                            'IOObjectClass': 'IOSerialBSDClient',
                            'IOCalloutDevice': '/dev/cu.usbmodem2101',
                        }],
                    }],
                }],
            },
            {
                'IOObjectClass': 'IOUSBHostDevice',
                'idVendor': 0x05ac,
                'idProduct': 0x800b,
                'USB Serial Number': 'HUB999',
                'IORegistryEntryChildren': [
                    {
                        'IOObjectClass': 'IOUSBHostDevice',
                        'idVendor': 0x1d6b,
                        'idProduct': 0x0104,
                        'kUSBSerialNumberString': 'G0000TEST0000002',
                        'IORegistryEntryChildren': [{
                            'IOObjectClass': 'IOSerialBSDClient',
                            'IOCalloutDevice': '/dev/cu.usbmodem2201',
                        }],
                    },
                    {
                        'IOObjectClass': 'IOUSBHostDevice',
                        'idVendor': 0x1d6b,
                        'idProduct': 0x0104,
                        'IORegistryEntryChildren': [{
                            'IOObjectClass': 'IOSerialBSDClient',
                            'IOCalloutDevice': '/dev/cu.usbmodem2301',
                        }],
                    },
                    {
                        'IOObjectClass': 'IOUSBHostDevice',
                        'idVendor': 0x10c4,
                        'idProduct': 0xea60,
                        'USB Serial Number': 'OTHER',
                        'IORegistryEntryChildren': [{
                            'IOObjectClass': 'IOSerialBSDClient',
                            'IOCalloutDevice': '/dev/cu.usbmodem9999',
                        }],
                    },
                ],
            },
        ]
        found = self._run_with_ioreg(plistlib.dumps(tree), glob_paths=['/dev/cu.usbmodem9999'])
        self.assertEqual(found, [
            ('/dev/cu.usbmodem2101', 'G0000TEST0000001'),
            ('/dev/cu.usbmodem2201', 'G0000TEST0000002'),
            ('/dev/cu.usbmodem2301', ''),
        ])
        self.assertTrue(techo5lib.is_serial(found[0][1], 'G0000TEST0000001'))
        self.assertTrue(techo5lib.is_serial(found[1][1], 'G0000TEST0000002'))

    def test_empty_ioreg_output_returns_empty_without_glob_fallback(self):
        found = self._run_with_ioreg(b'', returncode=0, glob_paths=['/dev/cu.usbmodem2101'])
        self.assertEqual(found, [])

    def test_ioreg_error_falls_back_to_glob(self):
        self.assertEqual(
            self._run_with_ioreg(b'', exc=FileNotFoundError('ioreg'), glob_paths=['/dev/cu.usbmodem2101']),
            [('/dev/cu.usbmodem2101', '2101')],
        )
        self.assertEqual(
            self._run_with_ioreg(b'', returncode=1, glob_paths=['/dev/cu.usbmodem2101']),
            [('/dev/cu.usbmodem2101', '2101')],
        )


class FindRootA(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.old_cache = os.environ.get('XDG_CACHE_HOME')
        os.environ['XDG_CACHE_HOME'] = os.path.join(self.d, 'cache')
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        if self.old_cache is None:
            os.environ.pop('XDG_CACHE_HOME', None)
        else:
            os.environ['XDG_CACHE_HOME'] = self.old_cache

    def args(self, **kw):
        d = dict(serial='G0000TEST0000001', uboot_a=None, bundle=None, backups=os.path.join(self.d, 'backups'))
        d.update(kw)
        return SimpleNamespace(**d)

    def known(self, board, root):
        old = board.root_a
        board.root_a = cbd.sha256(root)
        self.addCleanup(lambda: setattr(board, 'root_a', old))

    def test_both_models_in_the_cache_give_one_each_and_a_stale_one_is_passed_over(self):
        paths = {}
        for board in cbd.BOARDS:
            made_dir = os.path.join(cbd.firebreak_cache(), board.name + '-made')
            os.makedirs(made_dir)
            paths[board.name] = os.path.join(made_dir, 'uboot_a.img')
            root = fake_root()
            with open(paths[board.name], 'wb') as f:
                f.write(root)
            self.known(board, root)
        unit = os.path.join(self.d, 'unit')
        self.assertEqual(cbd.find_root_as(self.args(), unit), [paths['cannoli'], paths['cheesecake']])
        with open(paths['cannoli'], 'ab') as f:
            f.write(b'x')
        self.assertEqual(cbd.find_root_as(self.args(), unit), [paths['cheesecake']])

    def test_finds_firebreak_cache_without_bundle(self):
        made_dir = os.path.join(cbd.firebreak_cache(), 'cannoli-made')
        os.makedirs(made_dir)
        cached = os.path.join(made_dir, 'uboot_a.img')
        with open(cached, 'wb') as f:
            f.write(b'x')
        self.assertEqual(cbd.find_root_as(self.args(), os.path.join(self.d, 'unit')), [cached])

    def test_finds_matching_m0_backup_when_cache_is_gone(self):
        root = fake_root()
        self.known(cbd.CANNOLI, root)
        m0 = os.path.join(self.d, 'backups', 'G0000TEST0000001', 'm0')
        os.makedirs(m0)
        with open(os.path.join(m0, 'u_0.bin'), 'wb') as f:
            f.write(root)
        self.assertEqual(cbd.find_root_as(self.args(), os.path.join(self.d, 'unit')), [os.path.join(m0, 'u_0.bin')])

    def test_explicit_uboot_a_and_legacy_bundle_both_work(self):
        explicit = os.path.join(self.d, 'my-uboot_a.img')
        with open(explicit, 'wb') as f:
            f.write(b'y')
        self.assertEqual(cbd.find_root_as(self.args(uboot_a=explicit), os.path.join(self.d, 'unit')), [explicit])

        bundle = os.path.join(self.d, 'bundle')
        os.makedirs(bundle)
        with open(os.path.join(bundle, 'bundle.json'), 'w') as f:
            json.dump({'product': 'cannoli', 'serial': 'G0000TEST0000001', 'build': 'NS6575/8349',
                       'images': {'uboot_a': {'sha256': cbd.ROOT_A_SHA256}}}, f)
        self.assertEqual(cbd.find_root_as(self.args(bundle=bundle), os.path.join(self.d, 'unit')),
                         [os.path.join(bundle, 'uboot_a.img')])

    def test_bundle_for_8888_takes_the_same_root_a(self):
        # 8888 ships 8349's stock U-Boot, so firebreak's root-a and its pin are the same; any other build stops.
        bundle = os.path.join(self.d, 'bundle')
        os.makedirs(bundle)

        def write(build, root_a=cbd.ROOT_A_SHA256):
            with open(os.path.join(bundle, 'bundle.json'), 'w') as f:
                json.dump({'product': 'cannoli', 'serial': 'G0000TEST0000001', 'build': build,
                           'images': {'uboot_a': {'sha256': root_a}}}, f)
        write('NS65751/8888')
        cbd.check_bundle(bundle, 'G0000TEST0000001')
        write('NS65752/9200')
        with self.assertRaises(techo5lib.Fail):
            cbd.check_bundle(bundle, 'G0000TEST0000001')
        write('NS65751/8888', root_a='0' * 64)
        with self.assertRaises(techo5lib.Fail):
            cbd.check_bundle(bundle, 'G0000TEST0000001')
        self.assertEqual(sorted(cbd.FIRE_OS_BUILDS), [8349, 8888])


if __name__ == '__main__':
    unittest.main()
