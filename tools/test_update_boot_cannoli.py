"""Tests for update-boot.py's Echo Dot 5th gen (cannoli) path (tools/update_boot_cannoli.py), against a fake
unit: nothing here touches a device. Run: python3 -m unittest tools/test_update_boot_cannoli.py"""
import gzip
import hashlib
import importlib.util
import io
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import techo5lib  # noqa: E402
import update_boot_cannoli as ubc  # noqa: E402
from test_cannoli_module import CRCS, make_fit, make_kernel, make_ko, stock_ko  # noqa: E402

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


def unique_names(cmd):
    # the per-attempt suffixes (pid + random) of the staged tarball and the old-image temp file
    return re.sub(r'\.\d+\.[0-9a-f]{12}', '', cmd)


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


def make_rootfs_tar(path, release='techo5-cannoli v1.0.99 (test)', extra_bytes=0, wpa=None):
    with tarfile.open(path, 'w:gz') as t:
        entries = [
            ('etc/techo5-release', (release + '\n').encode()),
            ('sbin/init', b'#!/bin/sh\n'),
            ('usr/local/bin/echod', b'ELF'),
            ('etc/techo5/boot.sh', b'#!/bin/sh\n'),
            ('etc/inittab', b'::sysinit:/etc/techo5/boot.sh\n'),
        ]
        if extra_bytes:
            entries.append(('usr/share/pad.bin', b'\x00' * extra_bytes))
        if isinstance(wpa, (bytes, bytearray)):
            entries.append(('sbin/wpa_supplicant', bytes(wpa)))
        elif wpa is not None:
            entries.extend(wpa)
        for name, data in entries:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))


def inplace_ramdisk(capable=True):
    init = b'slotctl inplace-apply\n' if capable else b'slotctl next\n'
    slotctl = b'inplace-apply) cmd_inplace_apply;;\n' if capable else b'install) cmd_install;;\n'
    return newc({'init': init, 'usr/local/sbin/slotctl': slotctl})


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
        self.boot_a = b'boot-a'
        self.store_ok = True
        self.inplace_pending = False
        self.slot_volumes = False
        self.dev_store = '20'
        self.dev_a = '20'
        self.dev_b = '20'
        self.mnt_a = False
        self.mnt_b = False
        self.booted_rootfs_slot = 'a'
        self.active_rootfs_slot = None
        self.running_bytes = 87 << 20
        self.spare_bytes = 0
        self.shared_files = 0
        self.spare_state = 'none'
        self.spare_free_kb = None
        self.dropped_slots = []
        self.fail_drop_spare = None
        self.corrupt_prev = False
        self.corrupt_stage_tar = False
        self.fail_stage_inplace = False
        self.bad_stage_marker = False

    def remote(self, cmd):
        if ' inplace ' in cmd and not re.search(r'inplace \S*\.(gz|tgz)$', cmd):
            return 1, 'is not a .tar.gz'
        cmd = unique_names(cmd.replace(ubc.ubi.LOCKED, '', 1))
        self.sent.append(cmd)
        if cmd.startswith(': t5sweep'):
            return 0, ''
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
            return 0, 'ubi0_2 userdata 999\nubi0_%d boot_b %d\nubi0_5 boot_a %d\nubi0_9 system_a 5\nubi0_4 uboot_b %d' % (
                self.num, self.room, len(self.boot_a), len(self.uboot))
        if cmd.startswith(('ubiblock 2>&1', '/usr/local/bin/ubiblock 2>&1')):
            return 0, '1' if self.ubiblock else '0'
        m = re.match(r'head -c (\d+) (\S+) \| sha256sum', cmd)
        if m and m.group(2) == '/dev/ubi0_4':
            return 0, sha(self.uboot[:int(m.group(1))]) + '  -'
        if m and m.group(2) == '/dev/ubi0_5':
            return 0, sha(self.boot_a[:int(m.group(1))]) + '  -'
        if m:
            assert m.group(2) == '/dev/ubi0_%d' % self.num
            return 0, sha(self.volume[:int(m.group(1))]) + '  -'
        if cmd == ubc.STAGE_PROBE:
            pending = 1 if (self.inplace_pending or ubc.INPLACE_MARK in self.files) else 0
            active = self.booted_rootfs_slot if self.active_rootfs_slot is None else self.active_rootfs_slot
            spare = 'b' if self.booted_rootfs_slot == 'a' else ('a' if self.booted_rootfs_slot == 'b' else '')
            return 0, '\n'.join([
                'store=%s' % ('ok' if self.store_ok else 'missing'),
                'pending=%d' % pending,
                'slot_volumes=%d' % (1 if self.slot_volumes else 0),
                'booted=%s' % self.booted_rootfs_slot,
                'active=%s' % active,
                'state=%s' % self.slot_state,
                'spare=%s' % spare,
                'spare_state=%s' % self.spare_state,
                'dev_store=%s' % self.dev_store,
                'dev_a=%s' % self.dev_a,
                'dev_b=%s' % self.dev_b,
                'mnt_a=%d' % (1 if self.mnt_a else 0),
                'mnt_b=%d' % (1 if self.mnt_b else 0),
                'free_kb=%d' % self.store_kb,
                'prev_bytes=%d' % len(self.files.get(ubc.PREV, b'')),
                'running_bytes=%d' % self.running_bytes,
                'spare_bytes=%d' % self.spare_bytes,
                'shared_files=%s' % self.shared_files,
            ])
        if 'echo "dropped $t"' in cmd:
            tm = re.search(r'; t=([ab]);', cmd)
            assert tm, cmd
            target = tm.group(1)
            if self.fail_drop_spare:
                return 1, self.fail_drop_spare
            active = self.booted_rootfs_slot if self.active_rootfs_slot is None else self.active_rootfs_slot
            dev_t = self.dev_a if target == 'a' else self.dev_b
            mnt_t = self.mnt_a if target == 'a' else self.mnt_b
            if not self.store_ok:
                return 1, 'refused: missing .techo5-store'
            if self.inplace_pending or ubc.INPLACE_MARK in self.files:
                return 1, 'refused: inplace.pending exists'
            if self.slot_volumes:
                return 1, 'refused: slot-volumes exists'
            if self.booted_rootfs_slot not in ('a', 'b') or active != self.booted_rootfs_slot:
                return 1, 'refused: active=%s booted=%s' % (active, self.booted_rootfs_slot)
            if target in (self.booted_rootfs_slot, active):
                return 1, 'refused: target=%s booted=%s active=%s' % (target, self.booted_rootfs_slot, active)
            if self.slot_state != 'good':
                return 1, 'refused: booted state=%s' % self.slot_state
            if dev_t != self.dev_store or mnt_t:
                return 1, 'refused: slot %s is separate or mounted' % target
            if self.spare_bytes <= 0:
                return 1, 'refused: slot %s is not present' % target
            freed_kb = self.spare_bytes // 1024 if self.spare_free_kb is None else self.spare_free_kb
            self.dropped_slots.append(target)
            self.store_kb += freed_kb
            self.shared_files = 0
            self.spare_bytes = 0
            self.spare_state = 'none'
            return 0, 'dropped ' + target
        if 'df -Pk' in cmd:
            return 0, str(self.store_kb if ubc.STORE in cmd else self.stage_kb)
        m = re.match(r'sha256sum < (\S+)', cmd)
        if m:
            return 0, sha(self.files[m.group(1)]) + '  -'
        if cmd.startswith('mkdir -p '):
            if 'rm -f ' in cmd:
                for p in cmd.split('rm -f ', 1)[1].split():
                    self.files.pop(p, None)
            return 0, ''
        if cmd.startswith('chmod 700 '):
            return 0, ''
        if unique_names(cmd).startswith(ubc.STAGE_SLOTCTL + ' -s '):
            assert ubc.STAGE_SLOTCTL in self.files
            assert ubc.INCOMING_TAR in self.files
            if self.fail_stage_inplace:
                return 1, 'slotctl: simulated inplace failure'
            data = self.files.pop(ubc.INCOMING_TAR)
            self.files[ubc.INPLACE_TAR] = data
            digest = '0' * 64 if self.bad_stage_marker else sha(data)
            self.files[ubc.INPLACE_MARK] = ('slot=%s\nsha256=%s\nsize=%d\n' % (
                self.booted_rootfs_slot, digest, len(data))).encode()
            return 0, 'slotctl: slot %s is replaced in place at the next boot (%d bytes staged)' % (
                self.booted_rootfs_slot, len(data))
        if cmd.startswith('cat ' + ubc.INPLACE_MARK):
            mark = self.files.get(ubc.INPLACE_MARK, b'').decode()
            tar_ok = 'tar=ok' if ubc.INPLACE_TAR in self.files else 'tar=missing'
            return 0, (mark + '\n' + tar_ok).strip()
        if 'nohup setsid sh' in cmd:
            self.files.pop(ubc.RESULT, None)
            self.run_script()
            return 0, ''
        if cmd.startswith('mv -f '):
            parts = cmd.split()
            self.files[parts[3]] = self.files.pop(parts[2])
            return 0, ''
        if cmd.startswith('rm -f'):
            for p in cmd.split()[2:]:
                self.files.pop(p, None)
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
        cmd = unique_names(argv[-1].replace(ubc.ubi.LOCKED, '', 1))
        self.sent.append(cmd)
        if 'stdout' in kw and hasattr(kw['stdout'], 'write') and cmd.startswith('head -c'):
            kw['stdout'].write(self.volume[:int(cmd.split()[2])])
        elif cmd.startswith('cat > '):
            data = kw['input'] if 'input' in kw else kw['stdin'].read()
            target = cmd[6:].split()[0]
            if target == ubc.PREV + '.tmp' and self.corrupt_prev and data:
                data = bytes([data[0] ^ 1]) + data[1:]
            if target == ubc.INCOMING_TAR and self.corrupt_stage_tar and data:
                data = bytes([data[0] ^ 1]) + data[1:]
            self.files[target] = data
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
                                    inputs=os.path.join(self.d, 'inputs'), hwfixup=None, hwfixup_args=None, dry_run=False, bundle=None, keep=False,
                                    no_hwfixup=False)
        # The unit's image carries cannoli_hwfixup.ko, and build/ has one to build the new image with.
        self.hwfixup = True
        self.built_hwfixup = os.path.join(self.d, 'build', 'cannoli-hwfixup', 'cannoli_hwfixup.ko')
        os.makedirs(os.path.dirname(self.built_hwfixup))
        open(self.built_hwfixup, 'wb').close()

    def manifest(self):
        open(os.path.join(self.m0, 'ubi-sha256.txt'), 'w').write('\n'.join(self.rows) + '\n')

    def fake_build(self, cmd, **kw):
        self.built.append(cmd)
        if self.new is not None:
            open(cmd[cmd.index('-o') + 1], 'wb').write(self.new)
        return SimpleNamespace(returncode=0 if self.new is not None else 1, stdout=b'boom', stderr=b'')

    def go(self):
        real = subprocess.run

        def run(argv, **kw):
            if argv[1].endswith('kcrc.py'):  # cannoli_module.py's, on this computer
                return real(argv, **kw)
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

    def test_the_one_with_a_clock_is_built_as_itself(self):
        self.go()
        self.assertEqual(self.built[0][self.built[0].index('--board') + 1], 'cannoli')
        self.args.board = 'cheesecake'
        self.built.clear()
        self.go()
        self.assertEqual(self.built[0][self.built[0].index('--board') + 1], 'cheesecake')

    def test_the_one_with_a_clock_needs_its_chips_named(self):
        self.args.board, self.args.hwfixup_args = 'cheesecake', ''
        self.refused('--hwfixup-args')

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
        self.unit.boot_a = b'different-live-boot-a'
        self.rows.append('u_5-20260101-000000\tboot_a\t6\t' + sha(b'boot-a'))
        self.manifest()
        with self.assertRaises(techo5lib.Fail) as e:
            self.go()
        self.assertIn('2 copies of boot_a', str(e.exception))
        self.assertIn('--bundle', str(e.exception))
        self.assertEqual(self.unit.writes, [])

    def test_multiple_copies_in_manifest_picks_copy_matching_live_volume(self):
        upgraded = b'8349-upgraded-boot-a'
        self.unit.boot_a = upgraded
        for ts in ('2026-04-08T182534', '2026-04-08T190611', '2026-04-08T191755', '2026-04-08T193729'):
            key = 'u_5.' + ts
            open(os.path.join(self.m0, key + '.bin'), 'wb').write(upgraded)
            self.rows.append('%s\tboot_a\t%d\t%s' % (key, len(upgraded), sha(upgraded)))
        self.manifest()
        self.go()
        cmd = self.built[0]
        self.assertEqual(os.path.basename(cmd[cmd.index('--boot') + 1]), 'u_5.2026-04-08T182534.bin')
        self.assertEqual(self.unit.writes, [self.new])

    def test_multiple_copies_in_manifest_tampered_match_is_refused(self):
        upgraded = b'8349-upgraded-boot-a'
        self.unit.boot_a = upgraded
        key = 'u_5.2026-04-08T182534'
        open(os.path.join(self.m0, key + '.bin'), 'wb').write(upgraded + b'x')
        self.rows.append('%s\tboot_a\t%d\t%s' % (key, len(upgraded), sha(upgraded)))
        self.manifest()
        self.refused('does not match the manifest')

    def test_multiple_copies_unmatched_can_use_bundle_fallback(self):
        upgraded = b'8349-upgraded-boot-a'
        self.unit.boot_a = b'live-something-else'
        for ts in ('2026-04-08T182534', '2026-04-08T190611'):
            key = 'u_5.' + ts
            open(os.path.join(self.m0, key + '.bin'), 'wb').write(upgraded)
            self.rows.append('%s\tboot_a\t%d\t%s' % (key, len(upgraded), sha(upgraded)))
        self.manifest()
        with self.assertRaises(techo5lib.Fail) as e:
            self.go()
        self.assertIn('3 copies of boot_a', str(e.exception))
        self.assertIn('--bundle', str(e.exception))
        self.assertEqual(self.unit.writes, [])

        bundle = os.path.join(self.d, 'firebreak-bundle')
        os.makedirs(bundle)
        open(os.path.join(bundle, 'boot_a.img'), 'wb').write(b'live-something-else')
        open(os.path.join(bundle, 'uboot_b.img'), 'wb').write(self.unit.uboot)
        self.args.bundle = bundle
        self.go()
        cmd = self.built[0]
        self.assertEqual(cmd[cmd.index('--boot') + 1], os.path.join(bundle, 'boot_a.img'))
        self.assertEqual(self.unit.writes, [self.new])

    def test_bundle_boot_a_that_is_not_the_units_is_refused(self):
        # A legacy 8349 bundle on a unit whose slot A runs 8888 (or the other way round): another kernel.
        self.unit.boot_a = b'live-8888-boot-a'
        self.rows.append('u_5-20260101-000000\tboot_a\t6\t' + sha(b'boot-a'))
        self.manifest()
        bundle = os.path.join(self.d, 'firebreak-bundle')
        os.makedirs(bundle)
        open(os.path.join(bundle, 'boot_a.img'), 'wb').write(b'bundle-8349-boot-a')
        open(os.path.join(bundle, 'uboot_b.img'), 'wb').write(self.unit.uboot)
        self.args.bundle = bundle
        self.refused("boot_a volume is not the boot image in")
        self.assertEqual(self.built, [])

    def test_a_single_backup_copy_is_checked_against_the_live_boot_a(self):
        # One copy of boot_a in the manifest, but slot A now holds another build's boot image.
        self.unit.boot_a = b'boot-b!'
        self.refused("boot_a volume is not the boot image in")
        self.assertEqual(self.built, [])

    def test_a_bundle_fit_is_compared_over_its_own_length(self):
        # The bundle's FIT is cut from the volume and padded to 4 KiB; the live volume runs on past it.
        live = FIT + (8 + 12).to_bytes(4, 'big') + b'stock-8888-k' + b'\xff' * 40
        self.unit.boot_a = live
        self.rows.append('u_5-20260101-000000\tboot_a\t6\t' + sha(b'boot-a'))
        self.manifest()
        bundle = os.path.join(self.d, 'firebreak-bundle')
        os.makedirs(bundle)
        open(os.path.join(bundle, 'boot_a.img'), 'wb').write(live[:20] + b'\0' * 30)
        open(os.path.join(bundle, 'uboot_b.img'), 'wb').write(self.unit.uboot)
        self.args.bundle = bundle
        self.go()
        self.assertEqual(self.unit.writes, [self.new])
        self.assertIn('head -c 20 /dev/ubi0_5 | sha256sum', self.unit.sent)

    def test_a_bundle_fit_cut_short_is_refused(self):
        # A FIT whose header claims more bytes than the file holds would otherwise match the live volume
        # over the file's own shorter length.
        live = FIT + (8 + 12).to_bytes(4, 'big') + b'stock-8888-k' + b'\xff' * 40
        self.unit.boot_a = live
        self.rows.append('u_5-20260101-000000\tboot_a\t6\t' + sha(b'boot-a'))
        self.manifest()
        bundle = os.path.join(self.d, 'firebreak-bundle')
        os.makedirs(bundle)
        open(os.path.join(bundle, 'boot_a.img'), 'wb').write(live[:12])
        open(os.path.join(bundle, 'uboot_b.img'), 'wb').write(self.unit.uboot)
        self.args.bundle = bundle
        self.refused('is cut short')
        self.assertEqual(self.built, [])

    def test_an_empty_bundle_boot_a_is_refused(self):
        self.unit.boot_a = b'live-boot-a-in-no-backup'
        self.rows.append('u_5-20260101-000000\tboot_a\t6\t' + sha(b'boot-a'))
        self.manifest()
        bundle = os.path.join(self.d, 'firebreak-bundle')
        os.makedirs(bundle)
        open(os.path.join(bundle, 'boot_a.img'), 'wb').write(b'')
        open(os.path.join(bundle, 'uboot_b.img'), 'wb').write(self.unit.uboot)
        self.args.bundle = bundle
        self.refused('is empty')
        self.assertEqual(self.built, [])

    def test_multiple_copies_of_uboot_b_picks_live_match(self):
        old_uboot = b'%d' % (55 * 1024)
        open(os.path.join(self.m0, 'u_6.bin'), 'wb').write(old_uboot)
        self.rows[2] = 'u_6\tuboot_b\t%d\t%s' % (len(old_uboot), sha(old_uboot))
        key = 'u_6.2026-04-08T182534'
        open(os.path.join(self.m0, key + '.bin'), 'wb').write(self.unit.uboot)
        self.rows.append('%s\tuboot_b\t%d\t%s' % (key, len(self.unit.uboot), sha(self.unit.uboot)))
        self.manifest()
        self.go()
        cmd = self.built[0]
        self.assertEqual(os.path.basename(cmd[cmd.index('--uboot') + 1]), key + '.bin')
        self.assertEqual(self.unit.writes, [self.new])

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
        os.remove(self.built_hwfixup)
        self.refused('cannoli_hwfixup.ko')

    def test_hwfixup_in_the_old_image_is_picked_up_from_build(self):
        self.go()
        cmd = self.built[0]
        self.assertEqual(cmd[cmd.index('--hwfixup') + 1], self.built_hwfixup)

    def module(self, name, data):
        path = os.path.join(self.d, name)
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def real_kernel(self):
        """The unit's boot_a, and its backup, with a kernel a module can be checked against."""
        self.unit.boot_a = make_fit(make_kernel())
        row = next(i for i, r in enumerate(self.rows) if r.split('\t')[1] == 'boot_a')
        key = self.rows[row].split('\t')[0]
        self.rows[row] = '%s\tboot_a\t%d\t%s' % (key, len(self.unit.boot_a), sha(self.unit.boot_a))
        self.manifest()
        self.module(os.path.join(self.m0, key + '.bin'), self.unit.boot_a)
        os.makedirs(os.path.join(self.m0, 'modules'), exist_ok=True)
        self.module(os.path.join(self.m0, 'modules', 'mac80211.ko'), stock_ko())

    def test_the_units_own_module_is_kept_over_a_build(self):
        # Any other in its place is a changed driver, which check_ramdisk_diff refuses; and it is not checked
        # again, since it runs there (the made-up boot_a here has no kernel to check it with).
        rd = newc({'sbin/wpa_supplicant': b'WPA', ubc.HWFIXUP_FILES[0]: b'ON-UNIT'})
        for built in (True, False):
            if not built:
                os.remove(self.built_hwfixup)
                self.unit = FakeUnit()
            self.built.clear()
            with mock.patch.object(ubc, 'ramdisk_of', lambda tool, fit: rd):
                self.go()
            cmd = self.built[0]
            with open(cmd[cmd.index('--hwfixup') + 1], 'rb') as f:
                self.assertEqual(f.read(), b'ON-UNIT')
            self.assertEqual(cmd[cmd.index('--hwfixup-args') + 1], 'ring=/x')

    def test_the_units_own_module_given_again_is_taken(self):
        rd = newc({'sbin/wpa_supplicant': b'WPA', ubc.HWFIXUP_FILES[0]: b'ON-UNIT'})
        self.args.hwfixup = self.module('h.ko', b'ON-UNIT')
        with mock.patch.object(ubc, 'ramdisk_of', lambda tool, fit: rd):
            self.go()
        self.assertEqual(self.built[0][self.built[0].index('--hwfixup') + 1], self.args.hwfixup)

    def test_a_given_module_that_does_not_fit_is_refused(self):
        self.real_kernel()
        good = make_ko()
        for has in (True, False):
            self.hwfixup = has
            for data, text in ((make_ko(crcs=dict(CRCS, module_layout=1)), 'module_layout'), (good[:-20], 'cut short'),
                               (b'text', 'not a kernel module')):
                self.args.hwfixup = self.module('h.ko', data)
                self.refused(text)
                self.assertEqual(self.built, [])

    def test_no_hwfixup_cannot_take_the_module_out(self):
        self.args.no_hwfixup = True
        self.refused('--no-hwfixup would take it out')

    def test_no_hwfixup_with_hwfixup_args_is_refused(self):
        self.args.no_hwfixup = True
        self.args.hwfixup_args = 'ring=none'
        self.refused('give one or the other')

    def test_a_missing_hwfixup_file_is_refused(self):
        self.args.hwfixup = os.path.join(self.d, 'nothing.ko')
        self.refused('nothing.ko (--hwfixup)')

    def test_hwfixup_args_are_taken_from_the_old_image(self):
        self.hwfixup = True
        self.real_kernel()
        self.args.hwfixup = self.module('h.ko', make_ko())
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

    def test_stage_rootfs_supplies_wpa_supplicant_when_boot_b_has_none(self):
        self.args.wpa_supplicant = None
        self.args.stage = self._stage_tar(wpa=[('sbin/wpa_supplicant', b'ALPINE-WPA'),
                                               ('./sbin/wpa_supplicant', b'PATCHED-STAGE-WPA')])
        with mock.patch.object(ubc, 'ramdisk_of', lambda tool, fit: inplace_ramdisk(True)):
            self.go()
        cmd = self.built[0]
        used = cmd[cmd.index('--wpa-supplicant') + 1]
        with open(used, 'rb') as f:
            self.assertEqual(f.read(), b'PATCHED-STAGE-WPA')

    def test_stage_rootfs_missing_wpa_supplicant_stops_when_boot_b_has_none(self):
        self.args.wpa_supplicant = None
        self.args.stage = self._stage_tar()
        with mock.patch.object(ubc, 'ramdisk_of', lambda tool, fit: inplace_ramdisk(True)):
            with self.assertRaises(techo5lib.Fail) as e:
                self.go()
        self.assertIn('has no /sbin/wpa_supplicant', str(e.exception))
        self.assertIn('Echo Dot 5th gen', str(e.exception))
        self.assertEqual(self.unit.writes, [])

    def test_boot_b_wpa_supplicant_wins_over_stage_and_local_build(self):
        self.args.wpa_supplicant = None
        built_wpa = os.path.join(self.d, 'build', 'wpa_supplicant', 'wpa_supplicant')
        os.makedirs(os.path.dirname(built_wpa), exist_ok=True)
        with open(built_wpa, 'wb') as f:
            f.write(b'LOCAL-BUILD-WPA')
        self.args.stage = self._stage_tar(wpa=b'STAGE-WPA')
        rd = newc({'sbin/wpa_supplicant': b'UNIT-BOOT-B-WPA',
                   'init': b'slotctl inplace-apply\n',
                   'usr/local/sbin/slotctl': b'inplace-apply) cmd_inplace_apply;;\n'})
        with mock.patch.object(ubc, 'ramdisk_of', lambda tool, fit: rd):
            self.go()
        cmd = self.built[0]
        used = cmd[cmd.index('--wpa-supplicant') + 1]
        with open(used, 'rb') as f:
            self.assertEqual(f.read(), b'UNIT-BOOT-B-WPA')

    def test_local_build_wpa_supplicant_still_works_when_boot_b_and_stage_lack_it(self):
        self.args.wpa_supplicant = None
        built_wpa = os.path.join(self.d, 'build', 'wpa_supplicant', 'wpa_supplicant')
        os.makedirs(os.path.dirname(built_wpa), exist_ok=True)
        with open(built_wpa, 'wb') as f:
            f.write(b'LOCAL-BUILD-WPA')
        with mock.patch.object(ubc, 'ramdisk_of', lambda tool, fit: newc({'etc/motd': b'x'})):
            self.go()
        cmd = self.built[0]
        self.assertEqual(cmd[cmd.index('--wpa-supplicant') + 1], built_wpa)

    def test_cheesecake_stage_rootfs_supplies_wpa_supplicant(self):
        self.args.board = 'cheesecake'
        self.args.wpa_supplicant = None
        self.args.stage = self._stage_tar(wpa=b'CLOCK-STAGE-WPA')
        with mock.patch.object(ubc, 'ramdisk_of', lambda tool, fit: inplace_ramdisk(True)):
            self.go()
        cmd = self.built[0]
        self.assertEqual(cmd[cmd.index('--board') + 1], 'cheesecake')
        used = cmd[cmd.index('--wpa-supplicant') + 1]
        with open(used, 'rb') as f:
            self.assertEqual(f.read(), b'CLOCK-STAGE-WPA')

        self.unit = FakeUnit()
        self.args.stage = self._stage_tar(name='clock-empty.tar.gz')
        with mock.patch.object(ubc, 'ramdisk_of', lambda tool, fit: inplace_ramdisk(True)):
            with self.assertRaises(techo5lib.Fail) as e:
                self.go()
        self.assertIn('Echo Dot 5th gen with clock', str(e.exception))

    def test_current_busybox_static_and_critical_libs_are_passed_to_build(self):
        rd = newc_mode({
            'bin/busybox.static': (0o100755, b'UNIT-BUSYBOX-STATIC'),
            'sbin/wpa_supplicant': (0o100755, fake_elf(['libdbus-1.so.3'])),
            'usr/lib/libdbus-1.so.3': (0o120777, b'libdbus-1.so.3.38.3'),
            'usr/lib/libdbus-1.so.3.38.3': (0o100755, fake_elf([], soname='libdbus-1.so.3')),
            'usr/lib/unrelated.so': (0o100755, b'not-critical'),
        })
        with mock.patch.object(ubc, 'ramdisk_of', lambda tool, fit: rd):
            self.go()
        cmd = self.built[0]
        bb_path = cmd[cmd.index('--busybox-static') + 1]
        self.assertEqual(open(bb_path, 'rb').read(), b'UNIT-BUSYBOX-STATIC')
        keep_path = cmd[cmd.index('--keep-cpio') + 1]
        kept = ubc.cpio_entries(open(keep_path, 'rb').read())
        self.assertEqual(set(kept), {'usr/lib/libdbus-1.so.3', 'usr/lib/libdbus-1.so.3.38.3'})
        self.assertEqual(kept['usr/lib/libdbus-1.so.3'][0] & 0o170000, 0o120000)
        self.assertEqual(kept['usr/lib/libdbus-1.so.3'][1], b'libdbus-1.so.3.38.3')

    def test_the_units_own_ssh_programs_are_kept_over_a_newer_dropbear_package(self):
        # Alpine's dropbear went from 2026.91 to 2026.95: built from the newer package, every unit's image was
        # refused, since the rescue's SSH may never change.
        rd = newc_mode({
            'bin/busybox.static': (0o100755, b'UNIT-BUSYBOX-STATIC'),
            'sbin/wpa_supplicant': (0o100755, fake_elf([])),
            'usr/sbin/dropbear': (0o100755, b'UNIT-DROPBEAR'),
            'usr/bin/dropbearkey': (0o100755, b'UNIT-DROPBEARKEY'),
        })
        with mock.patch.object(ubc, 'ramdisk_of', lambda tool, fit: rd):
            self.go()
        cmd = self.built[0]
        keep_cpio = cmd[cmd.index('--keep-cpio') + 1]

        spec = importlib.util.spec_from_file_location('mkimage_test', os.path.join(HERE, 'linux', 'mkimage.py'))
        mk = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mk)
        apk_tar = os.path.join(self.d, 'dropbear.apk')
        with tarfile.open(apk_tar, 'w:gz') as tf:
            for name in ('usr/sbin/dropbear', 'usr/bin/dropbearkey', 'usr/bin/dbclient'):
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(b'NEWER'), 0o755
                tf.addfile(info, io.BytesIO(b'NEWER'))
        c = mk.Cpio()
        preserved = c.add_cpio(keep_cpio)
        c.add_tar(apk_tar, skip_dotfiles=True, preserved=preserved)
        raw = c.finish()
        entries = ubc.cpio_entries(raw)
        self.assertEqual(entries['usr/sbin/dropbear'], (0o100755, b'UNIT-DROPBEAR'))
        self.assertEqual(entries['usr/bin/dropbearkey'], (0o100755, b'UNIT-DROPBEARKEY'))
        self.assertEqual(entries['usr/bin/dbclient'][1], b'NEWER')
        self.assertEqual(raw.count(b'usr/sbin/dropbear\0'), 1)

    def test_mkimage_add_cpio_and_preserved_skips_superseded_library_version(self):
        spec = importlib.util.spec_from_file_location('mkimage_test', os.path.join(HERE, 'linux', 'mkimage.py'))
        mk = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mk)

        keep_cpio = os.path.join(self.d, 'keep.cpio')
        open(keep_cpio, 'wb').write(ubc.write_cpio([
            ('usr/lib/libdbus-1.so.3', 0o120777, b'libdbus-1.so.3.38.3'),
            ('usr/lib/libdbus-1.so.3.38.3', 0o100755, b'OLD-DBUS-38-3'),
        ]))
        apk_tar = os.path.join(self.d, 'dbus-libs.apk')
        with tarfile.open(apk_tar, 'w:gz') as tf:
            sym = tarfile.TarInfo('usr/lib/libdbus-1.so.3')
            sym.type = tarfile.SYMTYPE
            sym.linkname = 'libdbus-1.so.3.38.5'
            tf.addfile(sym)
            new_lib = tarfile.TarInfo('usr/lib/libdbus-1.so.3.38.5')
            new_lib.size = len(b'NEW-DBUS-38-5')
            new_lib.mode = 0o755
            tf.addfile(new_lib, io.BytesIO(b'NEW-DBUS-38-5'))
            other = tarfile.TarInfo('usr/lib/libother.so')
            other.size = len(b'OTHER')
            other.mode = 0o755
            tf.addfile(other, io.BytesIO(b'OTHER'))

        c = mk.Cpio()
        preserved = c.add_cpio(keep_cpio)
        c.add_tar(apk_tar, skip_dotfiles=True, preserved=preserved)
        entries = ubc.cpio_entries(c.finish())
        self.assertIn('usr/lib/libdbus-1.so.3', entries)
        self.assertEqual(entries['usr/lib/libdbus-1.so.3'][1], b'libdbus-1.so.3.38.3')
        self.assertIn('usr/lib/libdbus-1.so.3.38.3', entries)
        self.assertEqual(entries['usr/lib/libdbus-1.so.3.38.3'][1], b'OLD-DBUS-38-3')
        self.assertNotIn('usr/lib/libdbus-1.so.3.38.5', entries)
        self.assertIn('usr/lib/libother.so', entries)

    def test_mkimage_add_tar_skips_apk_dotfiles_and_keeps_regular_dotfiles(self):
        spec = importlib.util.spec_from_file_location('mkimage_test', os.path.join(HERE, 'linux', 'mkimage.py'))
        mk = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mk)

        apk_tar = os.path.join(self.d, 'pkg.apk')
        with tarfile.open(apk_tar, 'w:gz') as tf:
            for name in ('.PKGINFO', './.SIGN.RSA.key.rsa.pub', '/.post-install', './', '.', './sbin/foo'):
                info = tarfile.TarInfo(name)
                if name in ('./', '.'):
                    info.type = tarfile.DIRTYPE
                    tf.addfile(info)
                else:
                    info.size, info.mode = 1, 0o644
                    tf.addfile(info, io.BytesIO(b'x'))

        c_skip = mk.Cpio()
        c_skip.add_tar(apk_tar, skip_dotfiles=True)
        self.assertEqual(list(ubc.cpio_entries(c_skip.finish())), ['sbin/foo'])

        c_keep = mk.Cpio()
        c_keep.add_tar(apk_tar, skip_dotfiles=False)
        self.assertEqual(sorted(ubc.cpio_entries(c_keep.finish())),
                         ['.PKGINFO', '.SIGN.RSA.key.rsa.pub', '.post-install', 'sbin/foo'])

    def test_package_notes_gone_from_the_ramdisk_need_no_digest(self):
        notes = ('PKGINFO', 'SIGN.RSA.key.rsa.pub', 'post-upgrade', 'trigger')
        old = dict.fromkeys(notes + ('init', 'etc/PKGINFO', 'trigger-happy'), '100644:aa')
        self.assertEqual(ubc.ramdisk_problems(old, {'init': '100644:aa'}),
                         ['missing: etc/PKGINFO 100644:aa', 'missing: trigger-happy 100644:aa'])
        self.assertEqual(ubc.ramdisk_problems({}, {'PKGINFO': '100644:aa'}), ['added: PKGINFO 100644:aa'])

    def test_replaced_library_with_same_soname_is_accepted_by_digest(self):
        base = {
            'init': (0o100755, b'old-init'),
            'sbin/wpa_supplicant': (0o100755, fake_elf(['libdbus-1.so.3', 'libc.musl-armhf.so.1'])),
            'lib/libc.musl-armhf.so.1': (0o120777, b'ld-musl-armhf.so.1'),
            'lib/ld-musl-armhf.so.1': (0o100755, fake_elf([], soname='libc.musl-armhf.so.1')),
        }
        old_rd = newc_mode(dict(base, **{
            'usr/lib/libdbus-1.so.3': (0o120777, b'libdbus-1.so.3.38.3'),
            'usr/lib/libdbus-1.so.3.38.3': (0o100755, fake_elf(['libc.musl-armhf.so.1'], soname='libdbus-1.so.3')),
        }))
        new_rd = newc_mode(dict(base, **{
            'usr/lib/libdbus-1.so.3': (0o120777, b'libdbus-1.so.3.38.5'),
            'usr/lib/libdbus-1.so.3.38.5': (0o100755, fake_elf(['libc.musl-armhf.so.1'], soname='libdbus-1.so.3')),
        }))
        self.assertEqual(ubc.replaced_libraries(old_rd, new_rd), {'usr/lib/libdbus-1.so.3.38.3'})
        old_idx, new_idx = ubc.cpio_index(old_rd), ubc.cpio_index(new_rd)
        extra = ubc.critical_deps(old_rd) | ubc.critical_deps(new_rd)
        crit, other = ubc.split_problems(ubc.ramdisk_problems(old_idx, new_idx), extra, ubc.replaced_libraries(old_rd, new_rd))
        self.assertEqual(crit, [])
        self.assertEqual({ubc.line_name(p) for p in other},
                         {'usr/lib/libdbus-1.so.3', 'usr/lib/libdbus-1.so.3.38.3', 'usr/lib/libdbus-1.so.3.38.5'})
        # Without the digest it still refuses; with the exact digest it passes.
        a = SimpleNamespace(accept_ramdisk_changes=None)
        with self.assertRaises(techo5lib.Fail) as e:
            ubc.ubi.check_ramdisk_diff(a, old_idx, new_idx, old_rd, new_rd, dry=False)
        self.assertIn('--accept-ramdisk-changes', str(e.exception))
        a.accept_ramdisk_changes = ubc.changes_digest(other)
        ubc.ubi.check_ramdisk_diff(a, old_idx, new_idx, old_rd, new_rd, dry=False)

    def test_real_library_losses_are_still_refused(self):
        base = {
            'sbin/wpa_supplicant': (0o100755, fake_elf(['libdbus-1.so.3', 'libc.musl-armhf.so.1'])),
            'lib/libc.musl-armhf.so.1': (0o120777, b'ld-musl-armhf.so.1'),
            'lib/ld-musl-armhf.so.1': (0o100755, fake_elf([], soname='libc.musl-armhf.so.1')),
        }
        old_rd = newc_mode(dict(base, **{
            'usr/lib/libdbus-1.so.3': (0o120777, b'libdbus-1.so.3.38.3'),
            'usr/lib/libdbus-1.so.3.38.3': (0o100755, fake_elf(['libc.musl-armhf.so.1'], soname='libdbus-1.so.3')),
        }))
        cases = (
            # 1. Library and symlink both deleted.
            dict(base),
            # 2. Symlink points to missing file (dangling).
            dict(base, **{'usr/lib/libdbus-1.so.3': (0o120777, b'libdbus-1.so.3.38.5')}),
            # 3. Symlink deleted even though a new versioned file exists.
            dict(base, **{'usr/lib/libdbus-1.so.3.38.5': (0o100755, fake_elf(['libc.musl-armhf.so.1'], soname='libdbus-1.so.3'))}),
            # 4. Replacement is not a valid 32-bit LE ELF.
            dict(base, **{'usr/lib/libdbus-1.so.3': (0o120777, b'libdbus-1.so.3.38.5'),
                          'usr/lib/libdbus-1.so.3.38.5': (0o100755, b'not-an-elf')}),
            # 5. Replacement has wrong DT_SONAME.
            dict(base, **{'usr/lib/libdbus-1.so.3': (0o120777, b'libdbus-1.so.3.38.5'),
                          'usr/lib/libdbus-1.so.3.38.5': (0o100755, fake_elf(['libc.musl-armhf.so.1'], soname='libother.so.9'))}),
            # 6. Replacement has no DT_SONAME when the original did.
            dict(base, **{'usr/lib/libdbus-1.so.3': (0o120777, b'libdbus-1.so.3.38.5'),
                          'usr/lib/libdbus-1.so.3.38.5': (0o100755, fake_elf(['libc.musl-armhf.so.1']))}),
            # 7. Replacement adds an unresolved DT_NEEDED dependency.
            dict(base, **{'usr/lib/libdbus-1.so.3': (0o120777, b'libdbus-1.so.3.38.5'),
                          'usr/lib/libdbus-1.so.3.38.5': (0o100755, fake_elf(['libmissing.so.1'], soname='libdbus-1.so.3'))}),
        )
        old_idx = ubc.cpio_index(old_rd)
        for idx, new_files in enumerate(cases):
            new_rd = newc_mode(new_files)
            new_idx = ubc.cpio_index(new_rd)
            extra = ubc.critical_deps(old_rd) | ubc.critical_deps(new_rd)
            crit, _ = ubc.split_problems(ubc.ramdisk_problems(old_idx, new_idx), extra, ubc.replaced_libraries(old_rd, new_rd))
            self.assertTrue(crit, 'case %d should remain critical' % idx)
        # 8. Deleting ld-musl is always critical.
        no_ld = dict(base)
        no_ld.pop('lib/ld-musl-armhf.so.1')
        no_ld.update({'usr/lib/libdbus-1.so.3': (0o120777, b'libdbus-1.so.3.38.3'),
                      'usr/lib/libdbus-1.so.3.38.3': (0o100755, fake_elf(['libc.musl-armhf.so.1'], soname='libdbus-1.so.3'))})
        new_rd = newc_mode(no_ld)
        crit, _ = ubc.split_problems(
            ubc.ramdisk_problems(old_idx, ubc.cpio_index(new_rd)),
            ubc.critical_deps(old_rd) | ubc.critical_deps(new_rd),
            ubc.replaced_libraries(old_rd, new_rd),
        )
        self.assertTrue(any(ubc.line_name(p) == 'lib/ld-musl-armhf.so.1' for p in crit))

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

    def test_an_image_without_hwfixup_is_refused_without_a_choice(self):
        # #132: a slot B built without the module has no sound card and no ring; an update that kept that
        # without a word would leave the unit so. The way to add it, or to keep the image without it, is named.
        self.hwfixup = False
        with self.assertRaises(techo5lib.Fail) as e:
            self.go()
        for text in ('has no cannoli_hwfixup.ko', 'no speaker, microphones, wake word or LED ring',
                     'tools/linux/build-cannoli-hwfixup.sh', '--hwfixup ' + self.built_hwfixup,
                     '--accept-ramdisk-changes', '--no-hwfixup', 'nothing was written'):
            self.assertIn(text, str(e.exception))
        self.assertEqual(self.unit.writes, [])
        self.assertEqual(self.built, [])

    def test_hwfixup_is_not_added_to_an_image_without_one_with_no_hwfixup(self):
        self.hwfixup = False
        self.args.no_hwfixup = True
        self.go()
        cmd = self.built[0]
        self.assertTrue(cmd[cmd.index('--hwfixup') + 1].endswith('no-hwfixup.ko'))
        self.assertNotIn('--hwfixup-args', cmd)

    def test_hwfixup_is_added_to_an_image_without_one_when_given(self):
        self.hwfixup = False
        self.real_kernel()
        self.args.hwfixup = self.module(self.built_hwfixup, make_ko())
        seen = []
        real = ubc.ubi.check_ramdisk_diff

        def check(*args, **kw):
            seen.append(kw.get('may_add'))
            return real(*args, **kw)
        with mock.patch.object(ubc.ubi, 'check_ramdisk_diff', check):
            self.go()
        cmd = self.built[0]
        self.assertEqual(cmd[cmd.index('--hwfixup') + 1], self.built_hwfixup)
        self.assertEqual(seen, [ubc.HWFIXUP_FILES])
        self.assertEqual(self.unit.writes, [self.new])

    def test_the_added_module_needs_the_digest_and_nothing_else_is_let_through(self):
        # Under lib/modules/ every change is refused whatever was accepted; the module going into an image
        # without one is let through to the digest, only as an addition and only for its own two files.
        old_idx = {'init': 'a', 'lib/modules/techo5/wlan.ko': 'm'}
        new_idx = dict(old_idx, **{'lib/modules/techo5/cannoli_hwfixup.ko': 'h',
                                   'lib/modules/techo5/cannoli_hwfixup.args': 'r'})
        problems = ubc.ramdisk_problems(old_idx, new_idx)
        crit, other = ubc.split_problems(problems)
        self.assertEqual((len(crit), other), (2, []))
        crit, other = ubc.split_problems(problems, may_add=ubc.HWFIXUP_FILES)
        self.assertEqual((crit, len(other)), ([], 2))
        a = SimpleNamespace(accept_ramdisk_changes=None)
        with self.assertRaises(techo5lib.Fail) as e:
            ubc.ubi.check_ramdisk_diff(a, old_idx, new_idx, b'', b'', dry=False, may_add=ubc.HWFIXUP_FILES)
        self.assertIn('--accept-ramdisk-changes', str(e.exception))
        a.accept_ramdisk_changes = ubc.ubi.changes_digest(other)
        with mock.patch('sys.stdout', io.StringIO()):
            ubc.ubi.check_ramdisk_diff(a, old_idx, new_idx, b'', b'', dry=False, may_add=ubc.HWFIXUP_FILES)
        # A module that changes, or another file under lib/modules/, is still refused.
        changed = dict(new_idx, **{'lib/modules/techo5/wlan.ko': 'm2'})
        crit, _ = ubc.split_problems(ubc.ramdisk_problems(old_idx, changed), may_add=ubc.HWFIXUP_FILES)
        self.assertEqual(crit, ['changed: lib/modules/techo5/wlan.ko m m2'])
        had = dict(new_idx, **{'lib/modules/techo5/cannoli_hwfixup.ko': 'h0'})
        crit, _ = ubc.split_problems(ubc.ramdisk_problems(had, new_idx), may_add=ubc.HWFIXUP_FILES)
        self.assertEqual(crit, ['changed: lib/modules/techo5/cannoli_hwfixup.ko h0 h'])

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
            if ('cat > ' + ubc.PREV) in argv[-1]:
                return SimpleNamespace(returncode=1, stdout=b'', stderr=b'')
            return real(argv, **kw)
        self.unit.run = run
        self.refused('sending the old image')
        self.assertIn('rm -f %s.tmp' % ubc.PREV, self.unit.sent)

    def test_old_image_hash_mismatch_removes_tmp_without_touching_prev(self):
        self.unit.files[ubc.PREV] = b'earlier-prev'
        self.unit.corrupt_prev = True
        self.refused('old image in the store does not match')
        self.assertIn('rm -f %s.tmp' % ubc.PREV, self.unit.sent)
        self.assertNotIn(ubc.PREV + '.tmp', self.unit.files)
        self.assertEqual(self.unit.files[ubc.PREV], b'earlier-prev')
        self.assertFalse(any(c.startswith('mv -f ') for c in self.unit.sent))

    def test_failed_send_of_next_or_script_removes_partial_file(self):
        for target, err in ((ubc.NEXT, 'sending the new image failed'),
                            (ubc.SCRIPT, 'could not send the write script')):
            self.unit = FakeUnit()
            real = self.unit.run
            def run(argv, _real=real, _target=target, **kw):
                if argv[-1] == 'cat > ' + _target:
                    self.unit.files[_target] = b'partial'
                    return SimpleNamespace(returncode=1, stdout=b'', stderr=b'')
                return _real(argv, **kw)
            self.unit.run = run
            self.refused(err)
            self.assertIn('rm -f %s' % target, self.unit.sent)
            self.assertNotIn(target, self.unit.files)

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

    def _stage_tar(self, release='techo5-cannoli v1.0.99 (test)', extra_bytes=0, name='rootfs.tar.gz', wpa=None):
        path = os.path.join(self.d, name)
        make_rootfs_tar(path, release=release, extra_bytes=extra_bytes, wpa=wpa)
        return path

    def go_stage(self, old_capable=False, new_capable=True):
        def rd_of(tool, fit):
            return inplace_ramdisk(old_capable if b'old' in fit else new_capable)
        buf = io.StringIO()
        with mock.patch.object(ubc, 'ramdisk_of', rd_of), redirect_stdout(buf):
            self.go()
        return buf.getvalue()

    def test_stage_with_boot_b_update_succeeds(self):
        tar = self._stage_tar()
        self.args.stage = tar
        out = self.go_stage(old_capable=False, new_capable=True)
        self.assertEqual(self.unit.writes, [self.new])
        self.assertEqual(self.unit.files[ubc.INPLACE_TAR], open(tar, 'rb').read())
        mark = self.unit.files[ubc.INPLACE_MARK].decode()
        self.assertIn('slot=a', mark)
        self.assertIn('sha256=' + sha(open(tar, 'rb').read()), mark)
        self.assertNotIn(ubc.INCOMING_TAR, self.unit.files)
        self.assertNotIn(ubc.STAGE_SLOTCTL, self.unit.files)
        self.assertIn('Restart the Dot; it unpacks the new release at the next boot, then updates come from Home Assistant.', out)

    def test_stage_only_succeeds_when_boot_b_supports_inplace_and_refuses_otherwise(self):
        tar = self._stage_tar()
        self.args.stage = tar
        self.args.stage_only = True
        # Old boot_b without inplace-apply is refused without touching anything.
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage(old_capable=False)
        self.assertIn('in-place-capable ramdisk', str(e.exception))
        self.assertEqual(self.unit.writes, [])
        self.assertEqual(self.unit.files, {})
        # Capable boot_b stages without rewriting boot_b or needing local m0 backups.
        shutil.rmtree(self.m0)
        self.unit = FakeUnit()
        out = self.go_stage(old_capable=True)
        self.assertEqual(self.unit.writes, [])
        self.assertEqual(self.unit.files[ubc.INPLACE_TAR], open(tar, 'rb').read())
        self.assertIn(ubc.INPLACE_MARK, self.unit.files)
        self.assertNotIn(ubc.STAGE_SLOTCTL, self.unit.files)
        self.assertIn('Restart the Dot; it unpacks the new release at the next boot', out)

    def test_stage_dry_run_sends_nothing_that_writes(self):
        tar = self._stage_tar()
        self.args.stage = tar
        self.args.dry_run = True
        for stage_only in (False, True):
            self.unit = FakeUnit()
            self.args.stage_only = stage_only
            out = self.go_stage(old_capable=stage_only, new_capable=True)
            self.assertIn('stage rootfs:', out)
            mutating = ('cat >', 'mkdir', 'rm ', 'nohup', 'ubiblock update /dev', 'mv ', 'sync', 'chmod', 'inplace ')
            for c in [c for c in self.unit.sent if 'grep -c' not in c]:
                self.assertFalse(any(m in c for m in mutating), c)
            self.assertEqual(self.unit.writes, [])
            self.assertEqual(self.unit.files, {})
            self.assertEqual([f for f in os.listdir(self.unit_dir) if f != 'm0'], [])

    def test_stage_refuses_wrong_board_and_non_gzip(self):
        self.args.stage = self._stage_tar(release='techo5-brownie v1.0.99 (test)', name='brownie.tar.gz')
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        self.assertIn('not an Echo Dot 5th gen', str(e.exception))
        self.assertEqual(self.unit.writes, [])

        bad_xz = os.path.join(self.d, 'rootfs.tar.xz')
        open(bad_xz, 'wb').write(b'not gzip')
        self.args.stage = bad_xz
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        self.assertIn('gzip', str(e.exception))
        self.assertEqual(self.unit.writes, [])

        fake_gz = os.path.join(self.d, 'fake.tar.gz')
        open(fake_gz, 'wb').write(b'not really gzip data at all')
        self.args.stage = fake_gz
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        self.assertIn('gzip', str(e.exception))
        self.assertEqual(self.unit.writes, [])

    def test_stage_refuses_gzip_with_isize_smaller_than_compressed_size(self):
        # Multi-member gzip: appending a tiny member leaves ISIZE smaller than the file.
        multi = self._stage_tar(name='multi.tar.gz')
        with open(multi, 'ab') as f:
            f.write(gzip.compress(b''))
        self.args.stage = multi
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        self.assertIn('smaller than its compressed size', str(e.exception))
        self.assertIn('nothing was written', str(e.exception))
        self.assertEqual(self.unit.writes, [])

        # Wrapped >4 GiB ISIZE trailer: ISIZE smaller than compressed size is refused directly.
        wrapped = self._stage_tar(name='wrapped.tar.gz')
        data = bytearray(open(wrapped, 'rb').read())
        data[-4:] = struct.pack('<I', 16)
        open(wrapped, 'wb').write(data)
        with self.assertRaises(techo5lib.Fail) as e:
            ubc.gzip_unpacked_size(wrapped)
        self.assertIn('smaller than its compressed size', str(e.exception))
        self.assertIn('nothing was written', str(e.exception))

    def test_stage_refuses_techo5_only_layouts(self):
        self.args.stage = self._stage_tar()
        for mutate, msg in ((lambda u: setattr(u, 'slot_volumes', True), 'TECHO5 only'),
                            (lambda u: setattr(u, 'dev_b', '21'), 'not on one volume'),
                            (lambda u: setattr(u, 'mnt_b', True), 'not on one volume')):
            self.unit = FakeUnit()
            mutate(self.unit)
            with self.assertRaises(techo5lib.Fail) as e:
                self.go_stage()
            self.assertIn(msg, str(e.exception))
            self.assertEqual(self.unit.writes, [])

    def test_stage_refuses_no_room_for_tarball_or_unpacked_tree(self):
        # Not enough free space for tarball + 8 MiB margin.
        self.args.stage = self._stage_tar()
        self.unit.store_kb = 4000
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        self.assertIn('bytes free', str(e.exception))
        self.assertEqual(self.unit.writes, [])

        # Tarball fits, but unpacked tree does not fit even with the running slot emptied.
        self.unit = FakeUnit(store_kb=12000)
        self.unit.running_bytes = 2 << 20
        self.args.stage = self._stage_tar(extra_bytes=10 << 20, name='big.tar.gz')
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        self.assertIn('once unpacked', str(e.exception))
        self.assertEqual(self.unit.writes, [])

    def test_stage_copy_hash_mismatch_removes_partial_tarball(self):
        self.args.stage = self._stage_tar()
        self.unit.corrupt_stage_tar = True
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        self.assertIn('does not match sha256', str(e.exception))
        self.assertNotIn(ubc.INCOMING_TAR, self.unit.files)
        self.assertNotIn(ubc.INPLACE_TAR, self.unit.files)
        self.assertNotIn(ubc.INPLACE_MARK, self.unit.files)
        self.assertNotIn(ubc.STAGE_SLOTCTL, self.unit.files)

    def test_stage_slotctl_inplace_failure_and_bad_marker_clean_up(self):
        self.args.stage = self._stage_tar()
        self.unit.fail_stage_inplace = True
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        self.assertIn('slotctl inplace failed', str(e.exception))
        for p in (ubc.INCOMING_TAR, ubc.STAGE_SLOTCTL):
            self.assertNotIn(p, self.unit.files)

        self.unit = FakeUnit()
        self.unit.bad_stage_marker = True
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        self.assertIn('marker', str(e.exception))
        for p in (ubc.INCOMING_TAR, ubc.STAGE_SLOTCTL):
            self.assertNotIn(p, self.unit.files)
        # slotctl owns its staged inplace files: this tool never removes them.
        self.assertTrue(any(p in self.unit.files for p in (ubc.INPLACE_TAR, ubc.INPLACE_MARK)))

    def test_stage_interrupt_or_ssh_drop_after_inplace_keeps_staged_and_prints_hint(self):
        hint = 'the update may be staged on the unit: check with `slotctl status` there, and `slotctl inplace-cancel` drops it'
        tar = self._stage_tar()
        self.args.stage = tar
        self.args.stage_only = True

        # Ctrl-C before `slotctl inplace` keeps cleanup and does not print the staged hint.
        self.unit = FakeUnit()
        real_remote = self.unit.remote
        def interrupt_before(cmd):
            if cmd.startswith('chmod 700 '):
                raise KeyboardInterrupt()
            return real_remote(cmd)
        self.unit.remote = interrupt_before
        buf = io.StringIO()
        with mock.patch.object(ubc, 'ramdisk_of', lambda tool, fit: inplace_ramdisk(True)), redirect_stdout(buf):
            with self.assertRaises(KeyboardInterrupt):
                self.go()
        self.assertNotIn(hint, buf.getvalue())
        self.assertNotIn(ubc.INCOMING_TAR, self.unit.files)
        self.assertNotIn(ubc.STAGE_SLOTCTL, self.unit.files)

        # Ctrl-C during `slotctl inplace` after the unit staged it keeps staged files and prints the hint.
        self.unit = FakeUnit()
        real_remote = self.unit.remote
        def interrupt_during_inplace(cmd):
            if unique_names(cmd).startswith(ubc.STAGE_SLOTCTL + ' -s '):
                real_remote(cmd)
                raise KeyboardInterrupt()
            return real_remote(cmd)
        self.unit.remote = interrupt_during_inplace
        buf = io.StringIO()
        with mock.patch.object(ubc, 'ramdisk_of', lambda tool, fit: inplace_ramdisk(True)), redirect_stdout(buf):
            with self.assertRaises(KeyboardInterrupt):
                self.go()
        self.assertIn(hint, buf.getvalue())
        self.assertIn(ubc.INPLACE_TAR, self.unit.files)
        self.assertIn(ubc.INPLACE_MARK, self.unit.files)

        # SSH drop (rc 255) during `slotctl inplace` keeps staged files and prints the hint.
        self.unit = FakeUnit()
        real_remote = self.unit.remote
        def ssh_drop_inplace(cmd):
            if unique_names(cmd).startswith(ubc.STAGE_SLOTCTL + ' -s '):
                real_remote(cmd)
                return 255, 'ssh: connection closed'
            return real_remote(cmd)
        self.unit.remote = ssh_drop_inplace
        buf = io.StringIO()
        with mock.patch.object(ubc, 'ramdisk_of', lambda tool, fit: inplace_ramdisk(True)), redirect_stdout(buf):
            with self.assertRaises(techo5lib.Fail):
                self.go()
        self.assertIn(hint, buf.getvalue())
        self.assertIn(ubc.INPLACE_TAR, self.unit.files)
        self.assertIn(ubc.INPLACE_MARK, self.unit.files)

        # SSH drop during marker verification keeps staged files and prints the hint.
        self.unit = FakeUnit()
        real_remote = self.unit.remote
        def ssh_drop_verify(cmd):
            if cmd.startswith('cat ' + ubc.INPLACE_MARK):
                return 255, 'ssh: connection reset'
            return real_remote(cmd)
        self.unit.remote = ssh_drop_verify
        buf = io.StringIO()
        with mock.patch.object(ubc, 'ramdisk_of', lambda tool, fit: inplace_ramdisk(True)), redirect_stdout(buf):
            with self.assertRaises(techo5lib.Fail):
                self.go()
        self.assertIn(hint, buf.getvalue())
        self.assertIn(ubc.INPLACE_TAR, self.unit.files)
        self.assertIn(ubc.INPLACE_MARK, self.unit.files)

    def test_stage_short_store_with_spare_slot_offers_drop_spare_slot(self):
        self.args.stage = self._stage_tar()
        self.unit.store_kb = 4000
        self.unit.booted_rootfs_slot = 'b'
        self.unit.active_rootfs_slot = 'b'
        self.unit.spare_bytes = 107 << 20
        self.unit.spare_state = 'good'
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        msg = str(e.exception)
        self.assertIn('spare slot a', msg)
        self.assertIn('neither active nor booted', msg)
        self.assertIn('--drop-spare-slot', msg)
        self.assertIn('nothing was written', msg)
        self.assertEqual(self.unit.dropped_slots, [])
        self.assertEqual(self.unit.writes, [])

    def test_stage_drop_spare_slot_removes_only_spare_and_succeeds(self):
        tar = self._stage_tar()
        for stage_only in (False, True):
            self.unit = FakeUnit(store_kb=4000)
            self.unit.booted_rootfs_slot = 'b'
            self.unit.active_rootfs_slot = 'b'
            self.unit.spare_bytes = 107 << 20
            self.unit.spare_state = 'good'
            self.args.stage = tar
            self.args.stage_only = stage_only
            self.args.drop_spare_slot = True
            self.go_stage(old_capable=stage_only, new_capable=True)
            self.assertEqual(self.unit.dropped_slots, ['a'])
            self.assertEqual(self.unit.sent.count(ubc.STAGE_PROBE), 2)
            self.assertIn(ubc.INPLACE_MARK, self.unit.files)
            self.assertIn(ubc.INPLACE_TAR, self.unit.files)
            if stage_only:
                self.assertEqual(self.unit.writes, [])
            else:
                self.assertEqual(self.unit.writes, [self.new])

    def test_stage_drop_spare_slot_still_short_after_drop_fails_cleanly(self):
        self.args.stage = self._stage_tar()
        self.args.drop_spare_slot = True
        self.unit.store_kb = 4000
        self.unit.booted_rootfs_slot = 'b'
        self.unit.active_rootfs_slot = 'b'
        self.unit.spare_bytes = 1 << 20
        self.unit.spare_free_kb = 1024
        self.unit.spare_state = 'good'
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        msg = str(e.exception)
        self.assertIn('spare slot a was removed; nothing else was written', msg)
        self.assertEqual(self.unit.dropped_slots, ['a'])
        self.assertEqual(self.unit.writes, [])
        self.assertNotIn(ubc.INPLACE_MARK, self.unit.files)

    def test_stage_drop_spare_slot_refuses_active_other_slot_and_live_recheck_failure(self):
        tar = self._stage_tar()
        # Other slot is active (pending switch): must never be dropped.
        self.args.stage = tar
        self.args.drop_spare_slot = True
        self.unit.store_kb = 4000
        self.unit.booted_rootfs_slot = 'b'
        self.unit.active_rootfs_slot = 'a'
        self.unit.spare_bytes = 107 << 20
        self.unit.spare_state = 'good'
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        self.assertIn('cannot be dropped', str(e.exception))
        self.assertEqual(self.unit.dropped_slots, [])
        self.assertEqual(self.unit.writes, [])

        # Live SSH re-check right before deletion refuses.
        self.unit = FakeUnit(store_kb=4000)
        self.unit.booted_rootfs_slot = 'b'
        self.unit.active_rootfs_slot = 'b'
        self.unit.spare_bytes = 107 << 20
        self.unit.spare_state = 'good'
        self.unit.fail_drop_spare = 'refused: active=a booted=b'
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        self.assertIn('could not remove spare slot a', str(e.exception))
        self.assertEqual(self.unit.dropped_slots, [])
        self.assertEqual(self.unit.writes, [])

    def test_stage_drop_spare_slot_keeps_spare_when_store_already_has_room(self):
        self.args.stage = self._stage_tar()
        self.args.drop_spare_slot = True
        self.unit.booted_rootfs_slot = 'b'
        self.unit.active_rootfs_slot = 'b'
        self.unit.spare_bytes = 107 << 20
        self.unit.spare_state = 'good'
        out = self.go_stage()
        self.assertIn('spare slot was kept', out)
        self.assertEqual(self.unit.dropped_slots, [])
        self.assertIn(ubc.INPLACE_MARK, self.unit.files)

    def test_stage_refuses_a_spare_slot_sharing_files_even_with_room(self):
        # A spare slot built by a delta update shares inodes with the running one: neither this check nor
        # the ramdisk can count what emptying the running slot frees, so it must go first.
        self.args.stage = self._stage_tar()
        self.unit.booted_rootfs_slot = 'b'
        self.unit.active_rootfs_slot = 'b'
        self.unit.spare_bytes = 107 << 20
        self.unit.spare_state = 'good'
        self.unit.shared_files = 1043
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        msg = str(e.exception)
        self.assertIn('spare slot a shares 1043 files with the running slot b', msg)
        self.assertIn('--drop-spare-slot', msg)
        self.assertIn('nothing was written', msg)
        self.assertEqual(self.unit.dropped_slots, [])
        self.assertEqual(self.unit.writes, [])
        self.assertNotIn(ubc.INPLACE_MARK, self.unit.files)

    def test_stage_drops_a_spare_slot_sharing_files_when_asked(self):
        self.args.stage = self._stage_tar()
        self.args.drop_spare_slot = True
        self.unit.booted_rootfs_slot = 'b'
        self.unit.active_rootfs_slot = 'b'
        self.unit.spare_bytes = 107 << 20
        self.unit.spare_state = 'bad'
        self.unit.shared_files = 1043
        out = self.go_stage()
        self.assertEqual(self.unit.dropped_slots, ['a'])
        self.assertNotIn('spare slot was kept', out)
        self.assertIn(ubc.INPLACE_MARK, self.unit.files)

    def test_stage_refuses_when_the_shared_scan_failed(self):
        self.args.stage = self._stage_tar()
        self.args.drop_spare_slot = True
        self.unit.booted_rootfs_slot = 'b'
        self.unit.active_rootfs_slot = 'b'
        self.unit.spare_bytes = 107 << 20
        self.unit.shared_files = '?'
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        self.assertIn('could not tell whether the spare slot shares files', str(e.exception))
        self.assertEqual(self.unit.dropped_slots, [])
        self.assertEqual(self.unit.writes, [])

    def test_stage_never_drops_a_sharing_spare_slot_that_is_active(self):
        self.args.stage = self._stage_tar()
        self.args.drop_spare_slot = True
        self.unit.booted_rootfs_slot = 'b'
        self.unit.active_rootfs_slot = 'a'
        self.unit.spare_bytes = 107 << 20
        self.unit.shared_files = 3
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        self.assertIn('cannot be dropped', str(e.exception))
        self.assertEqual(self.unit.dropped_slots, [])
        self.assertEqual(self.unit.writes, [])

    def test_stage_drop_spare_slot_refused_with_dry_run(self):
        self.args.stage = self._stage_tar()
        self.args.dry_run = True
        self.args.drop_spare_slot = True
        self.unit.store_kb = 4000
        self.unit.booted_rootfs_slot = 'b'
        self.unit.active_rootfs_slot = 'b'
        self.unit.spare_bytes = 107 << 20
        self.unit.spare_state = 'good'
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        self.assertIn('cannot be a dry run', str(e.exception))
        self.assertEqual(self.unit.dropped_slots, [])
        self.assertEqual(self.unit.writes, [])


def newc_mode(files):
    out = b''
    for name, (mode, data) in files.items():
        nm = name.encode() + b'\0'
        out += b'070701' + b''.join(b'%08x' % v for v in (1, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(nm), 0))
        out += nm + b'\0' * (-(110 + len(nm)) % 4) + data + b'\0' * (-len(data) % 4)
    nm = b'TRAILER!!!\0'
    return out + b'070701' + b''.join(b'%08x' % v for v in (0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(nm), 0)) + nm


def fake_elf(needed, soname=None):
    """A minimal 32-bit LE ELF: one PT_LOAD over the whole file, a PT_DYNAMIC with DT_NEEDED and optional DT_SONAME."""
    import struct
    strs = b'\0'
    offs = []
    for n in needed:
        offs.append(len(strs))
        strs += n.encode() + b'\0'
    soname_off = None
    if soname is not None:
        soname_off = len(strs)
        strs += soname.encode() + b'\0'
    dyn = b''.join(struct.pack('<II', 1, x) for x in offs)
    if soname_off is not None:
        dyn += struct.pack('<II', 14, soname_off)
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

    def test_update_boot_tells_the_one_with_a_clock_by_its_id(self):
        spec = importlib.util.spec_from_file_location('update_boot_cli_k', os.path.join(HERE, 'update-boot.py'))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        boards = []
        with tempfile.TemporaryDirectory() as tmp:
            for type_id in (ubc.CANNOLI_TYPE_ID, ubc.CHEESECAKE_TYPE_ID):
                def probe(args, _id=type_id, **kwargs):
                    return subprocess.CompletedProcess(
                        args, 0, stdout=('type=%s\nslot=\nrelease=5.4.0\ntecho5=techo5-cannoli v1.0\n' % _id).encode())
                argv = ['update-boot.py', '--serial', 'G0X', '--address', '198.51.100.7', '--backups', tmp,
                        '--work', os.path.join(tmp, 'work'), '--ssh', sys.executable, '--dry-run']
                with mock.patch.object(sys, 'argv', argv), mock.patch.object(mod.subprocess, 'run', side_effect=probe), \
                        mock.patch.object(ubc, 'update', lambda a, ssh, remote, root: boards.append(a.board)):
                    mod.main()
        self.assertEqual(boards, ['cannoli', 'cheesecake'])

    def test_update_boot_stage_dispatch_for_cannoli_and_emmc(self):
        spec = importlib.util.spec_from_file_location('update_boot_cli_c', os.path.join(HERE, 'update-boot.py'))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        staged = []

        def fake_cannoli(args, **kwargs):
            return subprocess.CompletedProcess(
                args, 0, stdout=('type=%s\nslot=\nrelease=5.4.0\ntecho5=techo5-cannoli v1.0\n' % ubc.CANNOLI_TYPE_ID).encode())

        def fake_biscuit(args, **kwargs):
            return subprocess.CompletedProcess(
                args, 0, stdout=b'type=A3S5BH2HU6VAYF\nslot=\nrelease=3.18.19\ntecho5=techo5-dot v1.0\n')

        with tempfile.TemporaryDirectory() as tmp:
            old = sys.argv
            try:
                sys.argv = ['update-boot.py', '--serial', 'G0X', '--address', '198.51.100.7',
                            '--backups', tmp, '--work', os.path.join(tmp, 'work'), '--ssh', sys.executable,
                            '--stage-only', '--stage', 'r.tar.gz', '--dry-run']
                with mock.patch.object(mod.subprocess, 'run', side_effect=fake_cannoli), \
                        mock.patch.object(ubc, 'stage_only', lambda a, ssh, remote, root: staged.append(a.stage)):
                    mod.main()
                self.assertEqual(staged, ['r.tar.gz'])

                sys.argv = ['update-boot.py', '--serial', 'G0X', '--address', '198.51.100.7',
                            '--backups', tmp, '--work', os.path.join(tmp, 'work'), '--ssh', sys.executable,
                            '--stage-only', '--stage', 'r.tar.gz', '--drop-spare-slot']
                with mock.patch.object(mod.subprocess, 'run', side_effect=fake_cannoli), \
                        mock.patch.object(ubc, 'stage_only', lambda a, ssh, remote, root: staged.append((a.stage, a.drop_spare_slot))):
                    mod.main()
                self.assertEqual(staged, ['r.tar.gz', ('r.tar.gz', True)])

                for extra in (['--stage-only'], ['--forget-previous', '--stage', 'r.tar.gz'],
                              ['--forget-previous', '--drop-spare-slot'],
                              ['--drop-spare-slot'],
                              ['--stage', 'r.tar.gz', '--drop-spare-slot', '--dry-run'],
                              ['--stage-only', '--stage', 'r.tar.gz', '--drop-spare-slot', '--dry-run'],
                              ['--stage-only', '--stage', 'r.tar.gz', '--hwfixup', 'h.ko'],
                              ['--stage-only', '--stage', 'r.tar.gz', '--no-hwfixup']):
                    sys.argv = ['update-boot.py', '--serial', 'G0X', '--address', '198.51.100.7',
                                '--backups', tmp, '--work', os.path.join(tmp, 'work'), '--ssh', sys.executable] + extra
                    with mock.patch.object(mod.subprocess, 'run', side_effect=fake_cannoli):
                        with self.assertRaises(techo5lib.Fail):
                            mod.main()

                # eMMC boards refuse --stage and --drop-spare-slot.
                for emmc_extra in (['--stage', 'r.tar.gz'], ['--drop-spare-slot']):
                    sys.argv = ['update-boot.py', '--serial', 'G090LF0000000001', '--address', '198.51.100.7',
                                '--backups', tmp, '--work', os.path.join(tmp, 'work'), '--ssh', sys.executable] + emmc_extra
                    with mock.patch.object(mod.subprocess, 'run', side_effect=fake_biscuit):
                        with self.assertRaises(techo5lib.Fail) as ctx:
                            mod.main()
                    self.assertIn('in-place updates', str(ctx.exception))
            finally:
                sys.argv = old


class DropSpareSlotGuard(unittest.TestCase):
    """Run remove_spare_slot's actual shell guard against temp directories and fake /proc/mounts."""

    def setUp(self):
        if os.name != 'posix' or not all(shutil.which(t) for t in ('sh', 'awk', 'find', 'stat', 'rm', 'rmdir')):
            self.skipTest('POSIX shell tools required')
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.root = os.path.realpath(self.d.name)
        self.bin_dir = os.path.join(self.root, 'bin')
        os.makedirs(self.bin_dir)
        fake_sync = os.path.join(self.bin_dir, 'sync')
        with open(fake_sync, 'w') as f:
            f.write('#!/bin/sh\nexit 0\n')
        os.chmod(fake_sync, 0o755)

    @staticmethod
    def _esc(path):
        return path.replace('\\', '\\134').replace(' ', '\\040')

    def _make_store(self, store_rel='store'):
        store = os.path.join(self.root, store_rel)
        slots = os.path.join(store, 'slots')
        for p in (os.path.join(slots, 'a'), os.path.join(slots, 'b', 'data'), os.path.join(slots, 'b', 'etc')):
            os.makedirs(p)
        for path, text in (
            (os.path.join(store, '.techo5-store'), '1\n'),
            (os.path.join(store, 'active'), 'a\n'),
            (os.path.join(slots, 'a.state'), 'good\n'),
            (os.path.join(slots, 'a', 'keep'), 'booted\n'),
            (os.path.join(slots, 'b.state'), 'good\n'),
            (os.path.join(slots, 'b', 'file.txt'), 'spare\n'),
            (os.path.join(slots, 'b', 'data', 'keep'), 'nested\n'),
            (os.path.join(slots, 'b', 'etc', 'hosts'), '127.0.0.1 localhost\n'),
        ):
            with open(path, 'w') as f:
                f.write(text)
        slot_file = os.path.join(self.root, 'booted-slot-' + store_rel.replace(os.sep, '_').replace(' ', '_'))
        with open(slot_file, 'w') as f:
            f.write('a\n')
        return store, os.path.join(store, 'inplace.pending'), slot_file

    def _write_mounts(self, name, lines):
        path = os.path.join(self.root, name)
        with open(path, 'w') as f:
            f.write('\n'.join(lines) + ('\n' if lines else ''))
        return path

    def _run_drop(self, store, mark, slot_file, mounts_file, spare='b'):
        env = dict(os.environ, PATH=self.bin_dir + ':' + os.environ['PATH'])

        def run_remote(cmd):
            r = subprocess.run(['sh', '-c', cmd], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            return r.returncode, r.stdout.decode('utf-8', 'replace').strip()

        buf = io.StringIO()
        with mock.patch.multiple(
            ubc.ubi,
            STORE=store,
            INPLACE_MARK=mark,
            BOOTED_SLOT_FILE=slot_file,
            PROC_MOUNTS=mounts_file,
        ), redirect_stdout(buf):
            ubc.remove_spare_slot(run_remote, spare)
        return buf.getvalue()

    def test_nested_mount_refused(self):
        store, mark, slot_file = self._make_store()
        for idx, target in enumerate((
            os.path.join(store, 'slots', 'b', 'data'),
            os.path.join(store, 'slots', 'b', 'data', 'deeper', 'leaf'),
            os.path.join(store, 'slots', 'b'),
        )):
            mounts = self._write_mounts('mounts-nested-%d' % idx, [
                '/dev/root / ubifs rw 0 0',
                'ubi0:store %s ubifs rw 0 0' % self._esc(store),
                'tmpfs %s tmpfs rw,relatime 0 0' % self._esc(target),
            ])
            with self.assertRaises(techo5lib.Fail) as e:
                self._run_drop(store, mark, slot_file, mounts)
            self.assertIn('mount point under', str(e.exception))
            self.assertIn('nothing else was written', str(e.exception))
            self.assertTrue(os.path.isfile(os.path.join(store, 'slots', 'b', 'data', 'keep')))
            self.assertTrue(os.path.isfile(os.path.join(store, 'slots', 'b', 'file.txt')))
            self.assertTrue(os.path.isfile(os.path.join(store, 'slots', 'b.state')))

    def test_bind_mount_refused(self):
        store, mark, slot_file = self._make_store()
        # Same-filesystem bind mounts (directory, file and slot root) share st_dev with the store
        # and are caught by the mount-table check.
        for idx, target in enumerate((
            os.path.join(store, 'slots', 'b', 'data'),
            os.path.join(store, 'slots', 'b', 'etc', 'hosts'),
            os.path.join(store, 'slots', 'b'),
        )):
            mounts = self._write_mounts('mounts-bind-%d' % idx, [
                '/dev/root / ubifs rw 0 0',
                '/dev/ubi0_2 %s ubifs rw,relatime 0 0' % self._esc(store),
                '/dev/ubi0_2 %s ubifs rw,relatime 0 0' % self._esc(target),
            ])
            with self.assertRaises(techo5lib.Fail) as e:
                self._run_drop(store, mark, slot_file, mounts)
            self.assertIn('mount point under', str(e.exception))
            self.assertTrue(os.path.isfile(os.path.join(store, 'slots', 'b', 'data', 'keep')))
            self.assertTrue(os.path.isfile(os.path.join(store, 'slots', 'b', 'etc', 'hosts')))
            self.assertTrue(os.path.isfile(os.path.join(store, 'slots', 'b.state')))

    def test_escaped_path_refused(self):
        # Put a real space in the store path so only decoding \040 matches the mount entry.
        store, mark, slot_file = self._make_store(store_rel='my store')
        esc_store = self._esc(store)
        for idx, esc_target in enumerate((
            esc_store + '/slots/b/my\\040data',
            esc_store + '/slots/b',
            esc_store + '/slots/b/sub\\011dir\\134leaf',
        )):
            mounts = self._write_mounts('mounts-esc-%d' % idx, [
                '/dev/root / ubifs rw 0 0',
                'ubi0:store %s ubifs rw 0 0' % esc_store,
                'tmpfs %s tmpfs rw 0 0' % esc_target,
            ])
            with self.assertRaises(techo5lib.Fail) as e:
                self._run_drop(store, mark, slot_file, mounts)
            self.assertIn('mount point under', str(e.exception))
            self.assertTrue(os.path.isfile(os.path.join(store, 'slots', 'b', 'file.txt')))
            self.assertTrue(os.path.isfile(os.path.join(store, 'slots', 'b.state')))

        # Single-pass octal decoding: \134040 decodes to literal "\040" (not a space), so a mount at
        # my\040store/slots/b does not match "my store/slots/b" and the clean spare slot is removed.
        esc_root = self._esc(self.root)
        mounts = self._write_mounts('mounts-esc-literal', [
            '/dev/root / ubifs rw 0 0',
            'ubi0:store %s ubifs rw 0 0' % esc_store,
            'tmpfs %s/my\\134040store/slots/b tmpfs rw 0 0' % esc_root,
        ])
        self._run_drop(store, mark, slot_file, mounts)
        self.assertFalse(os.path.exists(os.path.join(store, 'slots', 'b')))
        self.assertFalse(os.path.exists(os.path.join(store, 'slots', 'b.state')))
        self.assertTrue(os.path.isfile(os.path.join(store, 'slots', 'a', 'keep')))

    def test_unreadable_mount_table_refused(self):
        store, mark, slot_file = self._make_store()
        missing = os.path.join(self.root, 'no-such-mounts')
        as_dir = os.path.join(self.root, 'mounts-dir')
        os.makedirs(as_dir)
        empty = self._write_mounts('mounts-empty', [])
        malformed = self._write_mounts('mounts-bad', ['corrupt'])
        cases = [missing, as_dir, empty, malformed]
        no_perm = None
        if os.geteuid() != 0:
            no_perm = self._write_mounts('mounts-noperm', ['/dev/root / ubifs rw 0 0'])
            os.chmod(no_perm, 0o000)
            cases.append(no_perm)
        try:
            for mounts in cases:
                with self.assertRaises(techo5lib.Fail) as e:
                    self._run_drop(store, mark, slot_file, mounts)
                self.assertIn('cannot read', str(e.exception))
                self.assertTrue(os.path.isfile(os.path.join(store, 'slots', 'b', 'file.txt')))
                self.assertTrue(os.path.isfile(os.path.join(store, 'slots', 'b.state')))
        finally:
            if no_perm is not None:
                os.chmod(no_perm, 0o600)

    def test_a_slot_the_unit_is_building_is_not_removed(self):
        store, mark, slot_file = self._make_store()
        open(os.path.join(store, 'slots', 'b.building'), 'w').write('v1.0.112\n')
        mounts = self._write_mounts('mounts-building', ['/dev/root / ubifs rw 0 0'])
        with self.assertRaises(techo5lib.Fail) as e:
            self._run_drop(store, mark, slot_file, mounts)
        self.assertIn('building an update in slot b', str(e.exception))
        self.assertTrue(os.path.isfile(os.path.join(store, 'slots', 'b', 'file.txt')))
        self.assertTrue(os.path.isfile(os.path.join(store, 'slots', 'b.state')))

    def test_clean_slot_deleted(self):
        store, mark, slot_file = self._make_store()
        os.makedirs(os.path.join(store, 'slots', 'b', 'empty', 'deep'))
        with open(os.path.join(store, 'slots', 'b', 'data', 'with space.txt'), 'w') as f:
            f.write('spaced\n')
        outside = os.path.join(self.root, 'outside')
        os.makedirs(outside)
        outside_keep = os.path.join(outside, 'keep')
        with open(outside_keep, 'w') as f:
            f.write('stay\n')
        os.symlink(outside, os.path.join(store, 'slots', 'b', 'escape_dir'))
        os.symlink('/nonexistent/target', os.path.join(store, 'slots', 'b', 'dangling'))

        esc_store = self._esc(store)
        mounts = self._write_mounts('mounts-clean', [
            '/dev/root / ubifs rw 0 0',
            'ubi0:store %s ubifs rw 0 0' % esc_store,
            'tmpfs %s/slots/b2 tmpfs rw 0 0' % esc_store,
            'tmpfs %s/slots/b\\040other tmpfs rw 0 0' % esc_store,
            'tmpfs %s/slots/a/sub tmpfs rw 0 0' % esc_store,
        ])
        out = self._run_drop(store, mark, slot_file, mounts)
        self.assertIn('removed spare slot b', out)
        self.assertFalse(os.path.exists(os.path.join(store, 'slots', 'b')))
        self.assertFalse(os.path.exists(os.path.join(store, 'slots', 'b.state')))
        self.assertTrue(os.path.isfile(os.path.join(store, 'slots', 'a', 'keep')))
        self.assertTrue(os.path.isfile(os.path.join(store, 'slots', 'a.state')))
        self.assertTrue(os.path.isfile(outside_keep))

        cmd = ubc.ubi._remove_spare_slot_cmd('b')
        self.assertIn('-xdev', cmd)
        self.assertNotIn('rm -rf', cmd)


class SharedFilesProbe(unittest.TestCase):
    """The probe's count of files the spare slot shares with the running one, run in a real shell."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.store = os.path.join(self.d, 'store')
        for s in ('a', 'b'):
            os.makedirs(os.path.join(self.store, 'slots', s, 'sbin'))
        open(os.path.join(self.store, 'slots', 'a', 'sbin', 'init'), 'w').write('x')
        os.link(os.path.join(self.store, 'slots', 'a', 'sbin', 'init'), os.path.join(self.store, 'slots', 'b', 'sbin', 'init'))
        self.slot = os.path.join(self.d, 'slot')
        open(self.slot, 'w').write('a\n')
        self.bin = os.path.join(self.d, 'bin')
        os.makedirs(self.bin)

    def probe(self):
        cmd = ubc.ubi.STAGE_PROBE.replace('/run/techo5/slot', self.slot).replace(ubc.ubi.STORE, self.store)
        env = dict(os.environ, PATH=self.bin + ':' + os.environ['PATH'])
        out = subprocess.run(['sh', '-c', cmd], env=env, capture_output=True, text=True).stdout
        return dict(l.split('=', 1) for l in out.splitlines() if '=' in l)['shared_files']

    def fake(self, tool, case, action):
        real = shutil.which(tool)
        path = os.path.join(self.bin, tool)
        with open(path, 'w') as f:
            f.write('#!/bin/sh\ncase "$*" in %s) %s;; esac\nexec %s "$@"\n' % (case, action, real))
        os.chmod(path, 0o755)

    def test_one_shared_file_is_counted(self):
        self.assertEqual(self.probe(), '1')

    def test_a_failed_scan_is_not_nothing_shared(self):
        self.fake('stat', '*%i*', 'exit 1')
        self.assertEqual(self.probe(), '?')
        os.remove(os.path.join(self.bin, 'stat'))
        self.fake('find', '*-xdev*', 'exit 1')
        self.assertEqual(self.probe(), '?')
        os.remove(os.path.join(self.bin, 'find'))
        self.fake('stat', '*%i*', 'echo garbage; exit 0')
        self.assertEqual(self.probe(), '?')


if __name__ == '__main__':
    unittest.main()
