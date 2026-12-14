"""Tests for update-boot.py's Echo Dot 5th gen (cannoli) path (tools/update_boot_cannoli.py), against a fake
unit: nothing here touches a device. Run: python3 -m unittest tools/test_update_boot_cannoli.py"""
import hashlib
import importlib.util
import os
import re
import shutil
import sys
import tempfile
import unittest
import tempfile
from types import SimpleNamespace
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import techo5lib  # noqa: E402
import update_boot_cannoli as ubc  # noqa: E402

sha = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731
FIT = b'\xd0\x0d\xfe\xed'


def newc(files):
    out = b''
    for name, data in files.items():
        nm = name.encode() + b'\0'
        out += b'070701' + b''.join(b'%08x' % v for v in (1, 0o100644, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(nm), 0))
        out += nm + b'\0' * (-(110 + len(nm)) % 4) + data + b'\0' * (-len(data) % 4)
    nm = b'TRAILER!!!\0'
    return out + b'070701' + b''.join(b'%08x' % v for v in (0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(nm), 0)) + nm


class FakeTool:
    """build-cannoli-image.py stands in: an image is 'FIT' + marker + body, the ramdisk is the part after it."""
    @staticmethod
    def fit_image(data):
        return data[:int.from_bytes(data[4:8], 'big')] if data[:4] == FIT else data

    @staticmethod
    def uboot_read_length(data):
        return int(data.decode())


def fake_fit(label, techo5=True):
    body = (b'techo5-cannoli ' if techo5 else b'twrp ') + label.encode()
    return FIT + (8 + len(body)).to_bytes(4, 'big') + body


class FakeUnit:
    def __init__(self, room=64 * 1024, serial='G0X', boot_b_num=8, store_kb=50000, stage_kb=50000):
        self.serial, self.num, self.room = serial, boot_b_num, room
        self.old = fake_fit('old')
        self.volume = self.old + b'\xff' * (room - len(self.old))
        self.files, self.store_kb, self.stage_kb = {}, store_kb, stage_kb
        self.sent = []
        self.now, self.now_boot, self.uptime, self.slot_state = 1000, 5000, 100, 'good'
        self.locked = False
        self.running = False
        self.hang = False
        self.writes = []          # every image written to the volume
        self.corrupt_first = False
        self.ubiblock = True
        self.fail_update = False
        self.uboot = b'%d' % (60 * 1024)

    def remote(self, cmd):
        self.sent.append(cmd)
        if "grep -c '[b]oot_b-write.sh'" in cmd:
            return 0, ('1' if self.running else '0') + ('\nheld' if self.locked else '')
        if cmd.endswith('mkdir ' + ubc.LOCK):
            if self.locked:
                return 1, 'mkdir: exists'
            self.locked = True
            return 0, ''
        if cmd == 'rmdir ' + ubc.LOCK:
            self.locked = False
            return 0, ''
        if cmd == 'date +%s':
            return 0, str(self.now)
        if cmd.startswith('echo $(date +%s)'):
            return 0, '%d %d\nstore: x\nbooted: a\nslot a: %s — x' % (self.now_boot, self.uptime, self.slot_state)
        if cmd == ubc.SERIAL:
            return 0, self.serial
        if cmd == ubc.VOLUMES:
            return 0, 'ubi0_2 userdata 999\nubi0_%d boot_b %d\nubi0_9 system_a 5\nubi0_4 uboot_b %d' % (self.num, self.room, len(self.uboot))
        if cmd.startswith(('ubiblock 2>&1', '/usr/local/bin/ubiblock 2>&1')):
            return 0, '1' if self.ubiblock else '0'
        m = re.match(r'head -c (\d+) (\S+) \| sha256sum', cmd)
        if m and m.group(2) == '/dev/ubi0_4':
            return 0, sha(self.uboot[:int(m.group(1))]) + '  -'
        if m:
            assert m.group(2) == '/dev/ubi0_%d' % self.num
            return 0, sha(self.volume[:int(m.group(1))]) + '  -'
        if 'df -Pk' in cmd:
            return 0, str(self.store_kb if ubc.STORE in cmd else self.stage_kb)
        m = re.match(r'sha256sum < (\S+)', cmd)
        if m:
            return 0, sha(self.files[m.group(1)]) + '  -'
        if 'nohup setsid sh' in cmd:
            self.files.pop(ubc.RESULT, None)
            self.run_script()
            return 0, ''
        if cmd.startswith('rm -f'):
            return 0, ''
        if False:
            pass
            return 0, ''
        if cmd.startswith('cat ' + ubc.RESULT):
            return 0, self.files.get(ubc.RESULT, b'').decode()
        raise AssertionError('unexpected command: %r' % cmd)

    def run_script(self):
        if self.hang:
            return
        script = self.files[ubc.STAGE + '/boot_b-write.sh'].decode()
        assert 'rmdir ' + ubc.LOCK in script
        self.locked = False
        m = re.search(r'got=\$\(head -c (\d+)', script)
        n = int(m.group(1))
        want = re.search(r'\[ "\$got" = (\w+) \]', script).group(1)
        self.write(self.files[ubc.NEXT])
        if self.fail_update:
            self.volume = b'\x00' * self.room
        if self.corrupt_first:
            self.volume = b'\x00' + self.volume[1:]
        got = sha(self.volume[:n])
        if got == want:
            self.files[ubc.RESULT] = ('ok ' + got).encode()
            return
        self.write(self.files[ubc.PREV])
        pn = int(re.search(r'back=\$\(head -c (\d+)', script).group(1))
        pwant = re.search(r'\[ "\$back" = (\w+) \]', script).group(1)
        ok = sha(self.volume[:pn]) == pwant
        self.files[ubc.RESULT] = (b'restored: ' if ok else b'BROKEN: ') + got.encode()

    def write(self, image):
        self.writes.append(image)
        self.volume = image + b'\xff' * (self.room - len(image))

    def run(self, argv, **kw):
        cmd = argv[-1]
        self.sent.append(cmd)
        if 'stdout' in kw and hasattr(kw['stdout'], 'write') and cmd.startswith('head -c'):
            kw['stdout'].write(self.volume[:int(cmd.split()[2])])
        elif cmd.startswith('cat > '):
            data = kw['input'] if 'input' in kw else kw['stdin'].read()
            target = cmd[6:].split()[0]
            self.files[target[:-4] if target.endswith('.tmp') else target] = data
        else:
            raise AssertionError('unexpected ssh: %r' % cmd)
        return SimpleNamespace(returncode=0, stdout=b'', stderr=b'')


class Update(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.unit_dir = os.path.join(self.d, 'backups', 'G0X')
        m0 = os.path.join(self.unit_dir, 'm0')
        os.makedirs(m0)
        rows = ['file\tname\tbytes\tsha256']
        for key, name, data in (('u_5', 'boot_a', b'boot-a'), ('u_6', 'uboot_b', b'%d' % (60 * 1024))):
            open(os.path.join(m0, key + '.bin'), 'wb').write(data)
            rows.append('%s\t%s\t%d\t%s' % (key, name, len(data), sha(data)))
        self.rows = rows
        self.m0 = m0
        self.manifest()
        self.unit = FakeUnit()
        self.new = fake_fit('new')
        self.built = []
        self.wpa = os.path.join(self.d, 'wpa')
        open(self.wpa, 'w').close()
        self.index_old = self.index_new = {'init': 'a', 'x': 'b', 'sbin/wpa_supplicant': 'w', 'lib/modules/wlan.ko': 'm'}
        self.args = SimpleNamespace(wpa_supplicant=self.wpa, backups=os.path.join(self.d, 'backups'), serial='G0X', address='198.51.100.7',
                                    inputs=os.path.join(self.d, 'inputs'), hwfixup=None, hwfixup_args=None, dry_run=False, bundle=None, keep=False)
        self.hwfixup = False

    def manifest(self):
        open(os.path.join(self.m0, 'ubi-sha256.txt'), 'w').write('\n'.join(self.rows) + '\n')

    def fake_build(self, cmd, **kw):
        self.built.append(cmd)
        if self.new is not None:
            open(cmd[cmd.index('-o') + 1], 'wb').write(self.new)
        return SimpleNamespace(returncode=0 if self.new is not None else 1, stdout=b'boom', stderr=b'')

    def go(self):
        def run(argv, **kw):
            return self.fake_build(argv, **kw) if argv[1].endswith('build-cannoli-image.py') else self.unit.run(argv, **kw)
        with mock.patch.object(ubc, 'load_image_tool', lambda: FakeTool), \
                mock.patch.object(ubc, 'is_techo5_fit', lambda tool, fit: b'techo5-cannoli' in fit), \
                mock.patch.object(ubc, 'ramdisk_index', lambda tool, fit: self.index_old if b'old' in fit else self.index_new), \
                mock.patch.object(ubc, 'current_hwfixup', lambda tool, fit: (self.hwfixup, 'ring=/x')), \
                mock.patch.object(ubc.subprocess, 'run', run), \
                mock.patch.object(ubc.time, 'sleep', lambda s: None):
            ubc.update(self.args, ['ssh', 'root@x'], self.unit.remote, self.d)

    def refused(self, text):
        with self.assertRaises(techo5lib.Fail) as e:
            self.go()
        self.assertIn(text, str(e.exception))
        self.assertEqual(self.unit.writes, [], 'nothing may be written')

    def test_writes_and_reads_back(self):
        self.go()
        self.assertEqual(self.unit.writes, [self.new])
        self.assertEqual(self.unit.volume[:len(self.new)], self.new)
        self.assertEqual(self.unit.files[ubc.PREV], self.unit.old, 'the old image is kept in the store')
        self.assertEqual(open(os.path.join(self.unit_dir, 'boot_b-prev.img'), 'rb').read(), self.unit.old)
        self.assertTrue(any(f.startswith('boot_b-before-') for f in os.listdir(self.unit_dir)))

    def test_the_build_gets_the_installers_arguments(self):
        self.go()
        cmd = self.built[0]
        self.assertEqual(cmd[cmd.index('--unit') + 1], self.unit_dir)
        self.assertEqual(os.path.basename(cmd[cmd.index('--boot') + 1]), 'u_5.bin')
        self.assertEqual(os.path.basename(cmd[cmd.index('--uboot') + 1]), 'u_6.bin')

    def test_volume_found_by_name_not_number(self):
        self.unit = FakeUnit(boot_b_num=11)
        self.go()
        self.assertEqual(self.unit.volume[:len(self.new)], self.new)

    def test_another_units_serial_is_refused(self):
        self.unit.serial = 'OTHER'
        self.refused('not G0X')

    def test_not_a_techo5_image_in_boot_b_is_refused(self):
        self.unit.old = fake_fit('twrp', techo5=False)
        self.unit.volume = self.unit.old + b'\xff' * (self.unit.room - len(self.unit.old))
        self.refused('does not hold a TECHO5 image')

    def test_too_big_for_the_volume(self):
        self.unit = FakeUnit(room=len(fake_fit('old')) + 3)
        self.new = fake_fit('n' * 60)
        self.refused('boot_b holds')

    def test_too_big_for_uboots_read_length(self):
        open(os.path.join(self.m0, 'u_6.bin'), 'wb').write(b'%d' % 20)
        self.unit.uboot = b'20'
        self.rows[2] = 'u_6\tuboot_b\t2\t' + sha(b'20')
        self.manifest()
        self.refused('U-Boot reads only')

    def test_a_backup_that_changed_is_refused(self):
        open(os.path.join(self.m0, 'u_5.bin'), 'ab').write(b'x')
        self.refused('does not match the manifest')

    def test_two_copies_of_a_volume_in_the_manifest_are_refused(self):
        self.rows.append('u_5-20260101-000000\tboot_a\t6\t' + sha(b'boot-a'))
        self.manifest()
        self.refused('2 copies of boot_a')

    def test_a_failed_build_writes_nothing(self):
        self.new = None
        self.refused('building the image failed')

    def test_no_ubiblock_update_writes_nothing(self):
        self.unit.ubiblock = False
        self.refused('no `update`')

    def test_no_room_in_the_store_for_the_old_image(self):
        self.unit.store_kb = 1
        self.refused('no room for a copy')

    def test_hwfixup_in_the_old_image_needs_one_for_the_new(self):
        self.hwfixup = True
        self.refused('cannoli_hwfixup.ko')

    def test_hwfixup_args_are_taken_from_the_old_image(self):
        self.hwfixup = True
        self.args.hwfixup = os.path.join(self.d, 'h.ko')
        self.go()
        cmd = self.built[0]
        self.assertEqual(cmd[cmd.index('--hwfixup-args') + 1], 'ring=/x')

    def test_an_update_that_fails_midway_restores_the_old_image(self):
        self.unit.fail_update = True
        with self.assertRaises(techo5lib.Fail) as e:
            self.go()
        self.assertIn('restored', str(e.exception))
        self.assertEqual(self.unit.volume[:len(self.unit.old)], self.unit.old)

    def test_a_stale_result_is_not_read_as_done(self):
        self.unit.files[ubc.RESULT] = ('ok ' + sha(self.new)).encode()
        self.unit.fail_update = True
        with self.assertRaises(techo5lib.Fail):
            self.go()

    def test_wpa_supplicant_is_passed_and_required(self):
        self.go()
        cmd = self.built[0]
        self.assertEqual(cmd[cmd.index('--wpa-supplicant') + 1], self.wpa)

    def test_a_missing_wpa_supplicant_refuses(self):
        os.remove(self.wpa)
        self.refused('wpa_supplicant')

    def test_without_a_build_the_units_own_wpa_supplicant_goes_in(self):
        self.args.wpa_supplicant = None
        with mock.patch.object(ubc, 'ramdisk_of', lambda tool, fit: newc({'sbin/wpa_supplicant': b'WPA-ON-UNIT'})):
            self.go()
        cmd = self.built[0]
        used = cmd[cmd.index('--wpa-supplicant') + 1]
        with open(used, 'rb') as f:
            self.assertEqual(f.read(), b'WPA-ON-UNIT')

    def test_without_a_build_or_one_on_the_unit_it_refuses(self):
        self.args.wpa_supplicant = None
        with mock.patch.object(ubc, 'ramdisk_of', lambda tool, fit: newc({'etc/motd': b'x'})):
            self.refused('wpa_supplicant')

    def test_a_ramdisk_that_lost_or_changed_files_is_refused(self):
        crit = {'sbin/wpa_supplicant': 'w', 'lib/modules/wlan.ko': 'm'}
        self.index_new = dict(crit, init='changed-ok', x='different')
        self.refused('changed: x')
        self.index_new = dict(crit, init='a')
        self.refused('missing: x')

    def test_accepted_changes_go_in_only_with_their_digest(self):
        crit = {'sbin/wpa_supplicant': 'w', 'lib/modules/wlan.ko': 'm'}
        self.index_new = dict(crit, init='a', x='different')
        self.args.accept_ramdisk_changes = 'not-it'
        self.refused('--accept-ramdisk-changes')
        self.args.accept_ramdisk_changes = ubc.changes_digest(ubc.ramdisk_problems(self.index_old, self.index_new))
        self.go()
        self.assertEqual(len(self.unit.writes), 1)

    def test_rescue_wifi_ssh_and_drivers_are_never_accepted(self):
        for new in ({'init': 'a', 'x': 'b', 'sbin/wpa_supplicant': 'alpine', 'lib/modules/wlan.ko': 'm'},
                    {'init': 'a', 'x': 'b', 'sbin/wpa_supplicant': 'w'}):
            self.index_new = new
            lines = ubc.ramdisk_problems(self.index_old, new)
            self.args.accept_ramdisk_changes = ubc.changes_digest(lines)
            self.refused('rescue environment needs')
            self.args.dry_run = True
            self.refused('rescue environment needs')
            self.args.dry_run = False

    def test_a_ramdisk_with_only_init_changed_goes_in(self):
        self.index_new = {'init': 'new', 'x': 'b', 'sbin/wpa_supplicant': 'w', 'lib/modules/wlan.ko': 'm'}
        self.go()
        self.assertEqual(len(self.unit.writes), 1)

    def test_a_different_live_uboot_is_refused(self):
        self.unit.uboot = b'%d' % (61 * 1024)
        self.refused('uboot_b volume')

    def test_dry_run_sends_nothing_that_writes(self):
        self.args.dry_run = True
        self.index_new = {'init': 'new', 'x': 'b', 'sbin/wpa_supplicant': 'w', 'lib/modules/wlan.ko': 'm'}
        self.go()
        mutating = ('cat >', 'mkdir', 'rm ', 'nohup', 'ubiblock update /dev', 'mv ', 'sync')
        for c in [c for c in self.unit.sent if 'grep -c' not in c]:
            self.assertFalse(any(m in c for m in mutating), c)
        self.assertEqual(self.unit.writes, [])
        self.assertEqual(self.unit.files, {})
        self.assertFalse(os.path.exists(os.path.join(self.unit_dir, 'boot_b-prev.img')))
        self.assertEqual([f for f in os.listdir(self.unit_dir) if f != 'm0'], [])

    def test_dry_run_still_refuses_what_a_real_run_would(self):
        self.args.dry_run = True
        self.index_new = {'init': 'a', 'x': 'b'}
        self.refused('missing: sbin/wpa_supplicant')

    def test_added_files_are_reported_and_need_the_digest(self):
        self.index_new = dict(self.index_old, extra='e')
        self.assertEqual(ubc.ramdisk_problems(self.index_old, self.index_new), ['added: extra e'])
        self.refused('--accept-ramdisk-changes')
        self.index_new = dict(self.index_old, **{'lib/modules/evil.ko': 'e'})
        self.refused('rescue environment needs')

    def test_the_digest_covers_the_contents(self):
        d1 = ubc.changes_digest(ubc.ramdisk_problems({'x': 'b'}, {'x': 'c'}))
        d2 = ubc.changes_digest(ubc.ramdisk_problems({'x': 'b'}, {'x': 'd'}))
        self.assertNotEqual(d1, d2)
        self.index_new = dict(self.index_old, x='c')
        self.args.accept_ramdisk_changes = d2
        self.refused('--accept-ramdisk-changes')
        self.assertEqual(ubc.short('changed: x ' + 'a' * 64 + ' ' + 'b' * 64), 'changed: x ' + 'a' * 12 + ' ' + 'b' * 12)

    def test_bare_directories_are_critical_and_libraries_are_guarded(self):
        for name in ('lib/modules', 'lib/firmware', 'vendor', 'etc/wpa_supplicant', 'sbin/wpa_supplicant'):
            self.assertTrue(ubc.critical(name), name)
        for name in ('lib/ld-musl-armhf.so.1', 'lib/libc.musl-armv7.so.1', 'lib/libz.so.1', 'usr/lib/libutmps.so.0.1'):
            self.assertFalse(ubc.critical(name), name)
            self.assertTrue(ubc.library(name), name)
        self.assertTrue(ubc.library('usr/lib/libnl.so', extra={'usr/lib/libnl.so'}))
        self.assertFalse(ubc.critical('etc/motd'))
        self.assertFalse(ubc.library('etc/motd'))

    def test_a_library_may_change_by_digest_but_never_go_missing(self):
        lib = 'usr/lib/libdbus-1.so.3'
        changed = ['changed: %s %s %s' % (lib, 'a' * 64, 'b' * 64)]
        self.assertEqual(ubc.split_problems(changed, extra={lib}), ([], changed))
        missing = ['missing: %s %s' % (lib, 'a' * 64)]
        self.assertEqual(ubc.split_problems(missing, extra={lib}), (missing, []))

    def test_the_mode_is_part_of_the_index(self):
        a = newc_mode({'f': (0o100755, b'x')})
        b = newc_mode({'f': (0o120777, b'x')})
        self.assertNotEqual(ubc.cpio_index(a)['f'], ubc.cpio_index(b)['f'])

    def test_elf_needed_found_from_the_cpio(self):
        elf = fake_elf(['libz.so.1'])
        self.assertEqual(ubc.elf_needed(elf), ['libz.so.1'])
        rd = newc({'bin/busybox': elf, 'lib/libz.so.1': fake_elf([]), 'lib/other.so': b'x'})
        self.assertEqual(ubc.critical_deps(rd), {'lib/libz.so.1'})

    def test_symlinked_libraries_and_their_needs_are_critical(self):
        rd = newc_mode({'bin/busybox': (0o100755, fake_elf(['libssl.so.3'])),
                        'usr/lib/libssl.so.3': (0o120777, b'libssl.so.3.0'),
                        'usr/lib/libssl.so.3.0': (0o100755, fake_elf(['libcrypto.so.3'])),
                        'lib/libcrypto.so.3': (0o120777, b'/usr/lib/libcrypto.so.3.0'),
                        'usr/lib/libcrypto.so.3.0': (0o100755, fake_elf([])),
                        'sbin/wpa_supplicant': (0o120777, b'wpa_real'), 'sbin/wpa_real': (0o100755, fake_elf(['libloop.so'])),
                        'lib/libloop.so': (0o120777, b'libloop.so'),
                        'usr/lib/other.so': (0o100755, b'x')})
        got = ubc.critical_deps(rd)
        for n in ('usr/lib/libssl.so.3', 'usr/lib/libssl.so.3.0', 'lib/libcrypto.so.3', 'usr/lib/libcrypto.so.3.0', 'sbin/wpa_real'):
            self.assertIn(n, got)
        self.assertNotIn('usr/lib/other.so', got)

    def test_forget_previous_is_not_a_dry_run_and_needs_a_write_time(self):
        self.go()
        self.args.dry_run = True
        with self.assertRaises(techo5lib.Fail):
            self.forget()
        self.args.dry_run = False
        rec = os.path.join(self.unit_dir, 'boot_b-written.json')
        import json
        r = json.load(open(rec))
        r['unit_time'] = 0
        json.dump(r, open(rec, 'w'))
        with self.assertRaises(techo5lib.Fail) as e:
            self.forget()
        self.assertIn('write time', str(e.exception))

    def test_hwfixup_is_not_added_to_an_image_without_one(self):
        self.args.hwfixup = None
        os.makedirs(os.path.join(self.d, 'build', 'cannoli-hwfixup'))
        open(os.path.join(self.d, 'build', 'cannoli-hwfixup', 'cannoli_hwfixup.ko'), 'w').close()
        self.go()
        cmd = self.built[0]
        self.assertTrue(cmd[cmd.index('--hwfixup') + 1].endswith('no-hwfixup.ko'))
        self.assertNotIn('--hwfixup-args', cmd)

    def test_the_unit_is_locked_and_the_script_releases_it(self):
        self.go()
        self.assertFalse(self.unit.locked)
        self.assertTrue(any(c.endswith('mkdir ' + ubc.LOCK) for c in self.unit.sent))

    def test_a_held_lock_or_a_running_script_refuses(self):
        self.unit.locked = True
        self.refused('lock')
        self.unit.locked, self.unit.running = False, True
        self.refused('another boot_b write')

    def test_a_failure_before_the_write_releases_the_lock(self):
        self.unit.stage_kb = 1
        self.refused('no room')
        self.assertFalse(self.unit.locked)

    def test_a_timeout_says_the_write_may_still_run_and_keeps_the_lock(self):
        self.unit.hang = True
        self.unit.locked = False
        with mock.patch.object(ubc.time, 'time', side_effect=iter([0, 0, 1000, 1000, 1000, 1000])):
            with self.assertRaises(techo5lib.Fail) as e:
                self.go()
        self.assertIn('STILL BE RUNNING', str(e.exception))
        self.assertTrue(self.unit.locked)

    def test_dry_run_removes_its_temp_folder_unless_kept(self):
        self.args.dry_run = True
        made = []
        real = tempfile.mkdtemp
        with mock.patch.object(ubc.tempfile, 'mkdtemp', lambda **k: made.append(real(**k)) or made[-1]):
            self.go()
            self.assertFalse(os.path.exists(made[0]))
            self.args.keep = True
            self.go()
            self.assertTrue(os.path.exists(made[1]))
        shutil.rmtree(made[1])

    def test_update_boot_skips_makedirs_on_dry_run(self):
        src = open(os.path.join(HERE, 'update-boot.py')).read()
        self.assertIn('if not a.dry_run:\n        os.makedirs(a.work', src)

    def test_a_failed_send_of_the_old_image_removes_its_temp_file(self):
        real = self.unit.run
        def run(argv, **kw):
            if argv[-1].startswith('cat > ' + ubc.PREV):
                return SimpleNamespace(returncode=1, stdout=b'', stderr=b'')
            return real(argv, **kw)
        self.unit.run = run
        self.refused('sending the old image')
        self.assertIn('rm -f %s.tmp' % ubc.PREV, self.unit.sent)

    def forget(self):
        with mock.patch.object(ubc.subprocess, 'run', self.unit.run):
            ubc.forget_previous(self.args, self.unit.remote)

    def test_forget_previous_after_a_healthy_boot_of_the_new_image(self):
        self.go()
        self.unit.files[ubc.PREV] = b'old'
        self.unit.volume = self.new + b'\xff' * (self.unit.room - len(self.new))
        self.forget()
        self.assertIn('rm -f %s' % ubc.PREV, self.unit.sent)

    def test_forget_previous_refuses_without_a_reboot_or_a_good_slot_or_the_same_image(self):
        self.go()
        for change, text in ((lambda u: setattr(u, 'now_boot', 1000), 'not rebooted'),
                             (lambda u: setattr(u, 'slot_state', 'trial 2'), 'not good'),
                             (lambda u: setattr(u, 'volume', b'\x00' * u.room), 'does not hold')):
            self.unit = FakeUnit()
            self.unit.volume = self.new + b'\xff' * (self.unit.room - len(self.new))
            self.unit.now_boot = 5000
            change(self.unit)
            with self.assertRaises(techo5lib.Fail) as e:
                self.forget()
            self.assertIn(text, str(e.exception))
            self.assertNotIn('rm -f %s' % ubc.PREV, self.unit.sent)

    def test_a_readback_that_differs_puts_the_old_image_back(self):
        self.unit.corrupt_first = True
        with self.assertRaises(techo5lib.Fail) as e:
            self.go()
        self.assertIn('restored', str(e.exception))
        self.assertEqual(self.unit.writes, [self.new, self.unit.old])
        self.assertEqual(self.unit.volume[:len(self.unit.old)], self.unit.old)


def newc_mode(files):
    out = b''
    for name, (mode, data) in files.items():
        nm = name.encode() + b'\0'
        out += b'070701' + b''.join(b'%08x' % v for v in (1, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(nm), 0))
        out += nm + b'\0' * (-(110 + len(nm)) % 4) + data + b'\0' * (-len(data) % 4)
    nm = b'TRAILER!!!\0'
    return out + b'070701' + b''.join(b'%08x' % v for v in (0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(nm), 0)) + nm


def fake_elf(needed):
    """A minimal 32-bit LE ELF: one PT_LOAD over the whole file, a PT_DYNAMIC with DT_NEEDED entries."""
    import struct
    strs = b'\0' + b''.join(n.encode() + b'\0' for n in needed)
    offs, o = [], 1
    for n in needed:
        offs.append(o)
        o += len(n) + 1
    dyn = b''.join(struct.pack('<II', 1, x) for x in offs)
    phoff, dynoff = 52, 52 + 64
    stroff = dynoff + len(dyn) + 16
    dyn += struct.pack('<II', 5, stroff) + struct.pack('<II', 0, 0)
    head = bytearray(52)
    head[:4], head[4], head[5] = b'\x7fELF', 1, 1
    struct.pack_into('<I', head, 28, phoff)
    struct.pack_into('<HH', head, 42, 32, 2)
    total = stroff + len(strs)
    ph = struct.pack('<8I', 1, 0, 0, 0, total, total, 5, 0) + struct.pack('<8I', 2, dynoff, dynoff, 0, len(dyn), len(dyn), 6, 0)
    # struct order in the file: type, offset, vaddr, paddr, filesz, memsz, flags, align
    return bytes(head) + ph + bytes(dynoff - 52 - 64) + dyn + bytes(stroff - dynoff - len(dyn)) + strs


class Parts(unittest.TestCase):
    def test_volumes_by_name(self):
        v = ubc.parse_volumes('ubi0_8 boot_b 100\nnoise\nubi0_9 system_a 5')
        self.assertEqual(ubc.volume_named(v, 'boot_b'), (8, 100))
        with self.assertRaises(techo5lib.Fail):
            ubc.volume_named(v, 'boot_c')
        with self.assertRaises(techo5lib.Fail):
            ubc.volume_named(v + [(1, 'boot_b', 1)], 'boot_b')

    def test_cpio_files(self):
        data = newc({'a': b'1', 'lib/modules/techo5/cannoli_hwfixup.args': b'ring=/x\n', 'z': b'zz'})
        got = ubc.cpio_files(data, ('lib/modules/techo5/cannoli_hwfixup.args', 'z'))
        self.assertEqual(got, {'lib/modules/techo5/cannoli_hwfixup.args': b'ring=/x\n', 'z': b'zz'})

    def test_update_boot_hands_cannoli_over(self):
        src = open(os.path.join(HERE, 'update-boot.py')).read()
        self.assertIn('CANNOLI_TYPE_ID', src)
        self.assertLess(src.index('update_boot_cannoli.update'), src.index('BOARD_TYPE_IDS.get'))


if __name__ == '__main__':
    unittest.main()
