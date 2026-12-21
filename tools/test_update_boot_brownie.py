"""Tests for update-boot.py's Echo Dot 4th gen (brownie) path (tools/update_boot_brownie.py), against a fake
unit: nothing here touches a device. Run: python3 -m unittest tools/test_update_boot_brownie.py"""
import gzip
import hashlib
import importlib.util
import io
import json
import os
import re
import shlex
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
import update_boot_brownie as ubb  # noqa: E402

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
    return bytes(head) + ph + bytes(dynoff - 52 - 64) + dyn + bytes(stroff - dynoff - len(dyn)) + strs


def fake_fit(label, techo5=True):
    body = (b'techo5-brownie ' if techo5 else b'stock ') + label.encode()
    return FIT + (8 + len(body)).to_bytes(4, 'big') + body


def make_rootfs_tar(path, release='techo5-brownie v1.0.99 (test)', extra_bytes=0):
    with tarfile.open(path, 'w:gz') as t:
        entries = {
            'etc/techo5-release': (release + '\n').encode(),
            'sbin/init': b'#!/bin/sh\n',
            'usr/local/bin/echod': b'ELF',
            'etc/techo5/boot.sh': b'#!/bin/sh\n',
            'etc/inittab': b'::sysinit:/etc/techo5/boot.sh\n',
        }
        if extra_bytes:
            entries['usr/share/pad.bin'] = b'\x00' * extra_bytes
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))


def inplace_ramdisk(capable=True):
    init = b'slotctl inplace-apply\n' if capable else b'slotctl next\n'
    slotctl = b'inplace-apply) cmd_inplace_apply;;\n' if capable else b'install) cmd_install;;\n'
    return newc({'init': init, 'usr/local/sbin/slotctl': slotctl})


STOCK_BOOT = FIT + (8 + len(b'brownie-8349-stock-boot')).to_bytes(4, 'big') + b'brownie-8349-stock-boot'
STOCK_BOOT_8888 = FIT + (8 + len(b'brownie-8888-stock-boot')).to_bytes(4, 'big') + b'brownie-8888-stock-boot'
TECHO5B_UBOOT = FIT + (8 + len(b'brownie-techo5b-loader')).to_bytes(4, 'big') + b'brownie-techo5b-loader'


def unique_names(cmd):
    # the per-attempt suffixes (pid + random) of the staged tarball and the old-image temp file
    return re.sub(r'\.\d+\.[0-9a-f]{12}', '', cmd)


class FakeTool:
    STOCK_BOOT_SHA256 = sha(STOCK_BOOT)
    BOOT_VOLUME = 60 * 1024

    @staticmethod
    def fit_image(data):
        return data[:int.from_bytes(data[4:8], 'big')] if data[:4] == FIT else data


class FakeUnit:
    def __init__(self, room=64 * 1024, data_bytes=None, serial='G0B', boot_b_num=8, store_kb=50000, stage_kb=50000):
        self.serial, self.num, self.room = serial, boot_b_num, room
        self.old = fake_fit('old')
        self.data_bytes = room if data_bytes is None else data_bytes
        self.volume = self.old + b'\xff' * (room - len(self.old))
        self.files, self.store_kb, self.stage_kb = {}, store_kb, stage_kb
        self.sent = []
        self.now, self.now_boot, self.uptime, self.slot_state = 1000, 5000, 100, 'good'
        self.boot_slot = 'b'
        self.bootslot_rc = 0
        self.bootslot_out = None
        self.locked = False
        self.running = False
        self.hang = False
        self.writes = []
        self.corrupt_first = False
        self.ubiupdatevol = True
        self.fail_update = False
        self.uboot = TECHO5B_UBOOT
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
        self.trial_rc = 0
        self.trial_out = 'slot b is on trial (3 tries); slot a is its fallback'
        self.trial_calls = []
        self.uptime = 900.0
        self.healthy_lines = 1
        self.corrupt_bootslot = False

    def remote(self, cmd):
        if ' inplace ' in cmd and not re.search(r'inplace \S*\.(gz|tgz)$', cmd):
            return 1, 'is not a .tar.gz'
        cmd = unique_names(cmd.replace(ubb.ubi.LOCKED, '', 1))
        self.sent.append(cmd)
        if cmd.startswith(': t5sweep'):
            return 0, ''
        if "grep -c '[b]oot_b-write.sh'" in cmd:
            return 0, ('1' if self.running else '0') + ('\nheld' if self.locked else '')
        if cmd.endswith('mkdir ' + ubb.LOCK):
            if self.locked:
                return 1, 'mkdir: exists'
            self.locked = True
            return 0, ''
        if cmd == 'rmdir ' + ubb.LOCK:
            self.locked = False
            return 0, ''
        if cmd == 'date +%s':
            return 0, str(self.now)
        if cmd.startswith('echo $(date +%s)'):
            return 0, '%d %d\nstore: x\nbooted: a\nslot a: %s — x' % (self.now_boot, self.uptime, self.slot_state)
        if cmd == ubb.SERIAL:
            return 0, self.serial
        if cmd == ubb.VOLUMES:
            return 0, 'ubi0_2 userdata 999\nubi0_%d boot_b %d\nubi0_9 system_a 5\nubi0_4 uboot_b %d' % (
                self.num, self.data_bytes, len(self.uboot))
        if 'reserved_ebs' in cmd and 'usable_eb_size' in cmd:
            return 0, str(self.room)
        if 'techo5-bootslot status' in cmd:
            if self.bootslot_out is not None or self.bootslot_rc != 0:
                return self.bootslot_rc, self.bootslot_out or ''
            return 0, 'booted: %s\nslot a: priority 14, good\nslot b: priority 15, good' % self.boot_slot
        if 'command -v ' in cmd and 'ubiupdatevol' in cmd:
            return (0, 'ok') if self.ubiupdatevol else (1, '')
        m = re.match(r'head -c (\d+) (\S+) \| sha256sum', cmd)
        if m and m.group(2) == '/dev/ubi0_4':
            return 0, sha(self.uboot[:int(m.group(1))]) + '  -'
        if m:
            assert m.group(2) == '/dev/ubi0_%d' % self.num
            return 0, sha(self.volume[:int(m.group(1))]) + '  -'
        if cmd == ubb.STAGE_PROBE:
            pending = 1 if (self.inplace_pending or ubb.INPLACE_MARK in self.files) else 0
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
                'prev_bytes=%d' % len(self.files.get(ubb.PREV, b'')),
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
            if self.inplace_pending or ubb.INPLACE_MARK in self.files:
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
            return 0, str(self.store_kb if ubb.STORE in cmd else self.stage_kb)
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
        if cmd == ubb.HEALTH_PROBE:
            return 0, '%.2f\n%d' % (self.uptime, self.healthy_lines)
        if cmd.endswith(ubb.STAGE_BOOTSLOT + ' trial'):
            assert ubb.STAGE_BOOTSLOT in self.files
            self.trial_calls.append(len(self.writes))
            return self.trial_rc, self.trial_out
        if unique_names(cmd).startswith(ubb.STAGE_SLOTCTL + ' -s '):
            assert ubb.STAGE_SLOTCTL in self.files
            assert ubb.INCOMING_TAR in self.files
            if self.fail_stage_inplace:
                return 1, 'slotctl: simulated inplace failure'
            data = self.files.pop(ubb.INCOMING_TAR)
            self.files[ubb.INPLACE_TAR] = data
            digest = '0' * 64 if self.bad_stage_marker else sha(data)
            self.files[ubb.INPLACE_MARK] = ('slot=%s\nsha256=%s\nsize=%d\n' % (
                self.booted_rootfs_slot, digest, len(data))).encode()
            return 0, 'slotctl: slot %s is replaced in place at the next boot (%d bytes staged)' % (
                self.booted_rootfs_slot, len(data))
        if cmd.startswith('cat ' + ubb.INPLACE_MARK):
            mark = self.files.get(ubb.INPLACE_MARK, b'').decode()
            tar_ok = 'tar=ok' if ubb.INPLACE_TAR in self.files else 'tar=missing'
            return 0, (mark + '\n' + tar_ok).strip()
        if 'nohup setsid sh' in cmd:
            self.files.pop(ubb.RESULT, None)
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
        if cmd.startswith('cat ' + ubb.RESULT):
            return 0, self.files.get(ubb.RESULT, b'').decode()
        raise AssertionError('unexpected command: %r' % cmd)

    def run_script(self):
        if self.hang:
            return
        script = self.files[ubb.STAGE + '/boot_b-write.sh'].decode()
        assert 'rmdir ' + ubb.LOCK in script
        assert 'ubiupdatevol /dev/ubi0_%d ' % self.num in script
        assert '\nsync\n' in script
        self.locked = False
        m = re.search(r'got=\$\(head -c (\d+)', script)
        n = int(m.group(1))
        want = re.search(r'\[ "\$got" = (\w+) \]', script).group(1)
        self.write(self.files[ubb.NEXT])
        if self.fail_update:
            self.volume = b'\x00' * self.room
        if self.corrupt_first:
            self.volume = b'\x00' + self.volume[1:]
        got = sha(self.volume[:n])
        if got == want:
            self.files[ubb.RESULT] = ('ok ' + got).encode()
            return
        self.write(self.files[ubb.PREV])
        pn = int(re.search(r'back=\$\(head -c (\d+)', script).group(1))
        pwant = re.search(r'\[ "\$back" = (\w+) \]', script).group(1)
        ok = sha(self.volume[:pn]) == pwant
        self.files[ubb.RESULT] = (b'restored: ' if ok else b'BROKEN: ') + got.encode()

    def write(self, image):
        self.writes.append(image)
        self.volume = image + b'\xff' * (self.room - len(image))

    def run(self, argv, **kw):
        cmd = unique_names(argv[-1].replace(ubb.ubi.LOCKED, '', 1))
        self.sent.append(cmd)
        if 'stdout' in kw and hasattr(kw['stdout'], 'write') and cmd.startswith('head -c'):
            kw['stdout'].write(self.volume[:int(cmd.split()[2])])
        elif cmd.startswith('cat > '):
            data = kw['input'] if 'input' in kw else kw['stdin'].read()
            target = cmd[6:].split()[0]
            if target == ubb.PREV + '.tmp' and self.corrupt_prev and data:
                data = bytes([data[0] ^ 1]) + data[1:]
            if target == ubb.INCOMING_TAR and self.corrupt_stage_tar and data:
                data = bytes([data[0] ^ 1]) + data[1:]
            if target == ubb.STAGE_BOOTSLOT and self.corrupt_bootslot and data:
                data = bytes([data[0] ^ 1]) + data[1:]
            self.files[target] = data
        else:
            raise AssertionError('unexpected ssh: %r' % cmd)
        return SimpleNamespace(returncode=0, stdout=b'', stderr=b'')


class Update(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.unit_dir = os.path.join(self.d, 'backups', 'G0B')
        os.makedirs(self.unit_dir)
        self.bw_unit = os.path.join(self.d, 'brownie-work', 'unit')
        self.bw_out = os.path.join(self.d, 'brownie-work', 'out')
        os.makedirs(self.bw_unit)
        os.makedirs(self.bw_out)
        with open(os.path.join(self.bw_unit, 'boot.img'), 'wb') as f:
            f.write(STOCK_BOOT)
        with open(os.path.join(self.bw_out, 'techo5b.img'), 'wb') as f:
            f.write(TECHO5B_UBOOT)
        self.unit = FakeUnit()
        self.new = fake_fit('new')
        self.built = []
        self.index_old = self.index_new = {'init': 'a', 'x': 'b', 'bin/busybox': 'bb', 'bin/busybox.static': 'bbs'}
        self.args = SimpleNamespace(
            backups=os.path.join(self.d, 'backups'), serial='G0B', address='198.51.100.8',
            inputs=os.path.join(self.d, 'inputs'), boot=None, dry_run=False, keep=False)

    def fake_build(self, cmd, **kw):
        self.built.append(cmd)
        if self.new is not None:
            with open(cmd[cmd.index('-o') + 1], 'wb') as f:
                f.write(self.new)
        return SimpleNamespace(returncode=0 if self.new is not None else 1, stdout=b'boom', stderr=b'')

    def go(self):
        def run(argv, **kw):
            return self.fake_build(argv, **kw) if argv[1].endswith('build-brownie-image.py') else self.unit.run(argv, **kw)
        with mock.patch.object(ubb, 'load_image_tool', lambda: FakeTool), \
                mock.patch.object(ubb, 'is_techo5_fit', lambda tool, fit: b'techo5-brownie' in fit), \
                mock.patch.object(ubb, 'ramdisk_index', lambda tool, fit: self.index_old if b'old' in fit else self.index_new), \
                mock.patch.object(ubb.subprocess, 'run', run), \
                mock.patch.object(ubb.time, 'sleep', lambda s: None):
            ubb.update(self.args, ['ssh', 'root@x'], self.unit.remote, self.d)

    def refused(self, text):
        with self.assertRaises(techo5lib.Fail) as e:
            self.go()
        self.assertIn(text, str(e.exception))
        self.assertEqual(self.unit.writes, [], 'nothing may be written')

    def test_writes_and_reads_back(self):
        self.go()
        self.assertEqual(self.unit.writes, [self.new])
        self.assertEqual(self.unit.volume[:len(self.new)], self.new)
        self.assertEqual(self.unit.files[ubb.PREV], self.unit.old, 'the old image is kept in the store')
        self.assertEqual(open(os.path.join(self.unit_dir, 'boot_b-prev.img'), 'rb').read(), self.unit.old)
        self.assertTrue(any(f.startswith('boot_b-before-') for f in os.listdir(self.unit_dir)))

    def test_the_build_gets_brownie_arguments_only(self):
        self.go()
        cmd = self.built[0]
        self.assertEqual(cmd[cmd.index('--unit') + 1], self.unit_dir)
        self.assertEqual(cmd[cmd.index('--boot') + 1], os.path.join(self.bw_unit, 'boot.img'))
        self.assertEqual(cmd[cmd.index('--inputs') + 1], self.args.inputs)
        for absent in ('--uboot', '--wpa-supplicant', '--hwfixup', '--hwfixup-args', '--full-ramdisk'):
            self.assertNotIn(absent, cmd)

    def test_volume_found_by_name_not_number(self):
        self.unit = FakeUnit(boot_b_num=11)
        self.go()
        self.assertEqual(self.unit.volume[:len(self.new)], self.new)

    def test_static_volume_capacity_allows_larger_new_image(self):
        # On a static UBI volume data_bytes is the old image's length while reserved_ebs * usable_eb_size
        # is the volume's full capacity; a larger new boot_b must still be accepted when it fits capacity.
        self.unit = FakeUnit(room=64 * 1024, data_bytes=len(fake_fit('old')))
        self.new = fake_fit('new-image-slightly-larger-than-old')
        self.assertGreater(len(self.new), self.unit.data_bytes)
        self.go()
        self.assertEqual(self.unit.writes, [self.new])

    def test_booted_from_slot_a_is_refused(self):
        self.unit.boot_slot = 'a'
        self.refused('booted slot a')

    def test_missing_or_unparseable_techo5_bootslot_is_refused(self):
        self.unit.bootslot_rc = 1
        self.unit.bootslot_out = ''
        self.refused('techo5-bootslot status')

        self.unit = FakeUnit()
        self.unit.bootslot_out = 'slot a: priority 14, good\nslot b: priority 15, good'
        self.refused('techo5-bootslot status')

        self.unit = FakeUnit()
        self.unit.boot_slot = 'tie'
        self.refused('booted: tie')

    def test_another_units_serial_is_refused(self):
        self.unit.serial = 'OTHER'
        self.refused('not G0B')

    def test_not_a_techo5_image_in_boot_b_is_refused(self):
        self.unit.old = fake_fit('stock', techo5=False)
        self.unit.volume = self.unit.old + b'\xff' * (self.unit.room - len(self.unit.old))
        self.refused('does not hold a TECHO5 image')

    def test_too_big_for_the_volume(self):
        self.unit = FakeUnit(room=len(fake_fit('old')) + 3)
        self.new = fake_fit('n' * 60)
        self.refused('boot_b holds')

    def test_too_big_for_uboots_read_length(self):
        with mock.patch.object(FakeTool, 'BOOT_VOLUME', 20):
            self.refused('U-Boot reads only')

    def test_explicit_boot_flag_used_and_checked(self):
        os.remove(os.path.join(self.bw_unit, 'boot.img'))
        alt = os.path.join(self.d, 'alt-boot.img')
        with open(alt, 'wb') as f:
            f.write(STOCK_BOOT)
        self.args.boot = alt
        self.go()
        self.assertEqual(self.built[0][self.built[0].index('--boot') + 1], alt)
        with open(alt, 'wb') as f:
            f.write(STOCK_BOOT_8888)
        self.unit = FakeUnit()
        self.refused("8349's boot.img")
        os.remove(alt)
        self.unit = FakeUnit()
        self.refused('no stock boot image')

    def test_non_8349_boot_a_falls_through_to_brownie_work(self):
        # A unit that came from Fire OS 8888 has 8888's boot_a.img in its backup; brownie-work holds 8349.
        with open(os.path.join(self.unit_dir, 'boot_a.img'), 'wb') as f:
            f.write(STOCK_BOOT_8888)
        self.go()
        self.assertEqual(self.built[0][self.built[0].index('--boot') + 1], os.path.join(self.bw_unit, 'boot.img'))
        # If no 8349 copy exists anywhere, refuse cleanly.
        os.remove(os.path.join(self.bw_unit, 'boot.img'))
        self.unit = FakeUnit()
        self.refused("8349's boot.img")

    def test_manifest_tampering_and_duplicate_copies_are_refused(self):
        m0 = os.path.join(self.unit_dir, 'm0')
        os.makedirs(m0)
        with open(os.path.join(m0, 'u_5.bin'), 'wb') as f:
            f.write(STOCK_BOOT)
        with open(os.path.join(m0, 'u_6.bin'), 'wb') as f:
            f.write(TECHO5B_UBOOT)
        rows = [
            'file\tname\tbytes\tsha256',
            'u_5\tboot_a\t%d\t%s' % (len(STOCK_BOOT), sha(STOCK_BOOT)),
            'u_6\tuboot_b\t%d\t%s' % (len(TECHO5B_UBOOT), sha(TECHO5B_UBOOT)),
        ]
        open(os.path.join(m0, 'ubi-sha256.txt'), 'w').write('\n'.join(rows) + '\n')
        self.go()
        self.assertEqual(os.path.basename(self.built[0][self.built[0].index('--boot') + 1]), 'u_5.bin')
        # Tampered manifest file is refused.
        self.unit = FakeUnit()
        open(os.path.join(m0, 'u_5.bin'), 'ab').write(b'x')
        self.refused('does not match the manifest')
        # Duplicate entries are refused.
        self.unit = FakeUnit()
        open(os.path.join(m0, 'u_5.bin'), 'wb').write(STOCK_BOOT)
        rows.append('u_5-20260101-000000\tboot_a\t%d\t%s' % (len(STOCK_BOOT), sha(STOCK_BOOT)))
        open(os.path.join(m0, 'ubi-sha256.txt'), 'w').write('\n'.join(rows) + '\n')
        self.refused('2 copies of boot_a')

    def test_manifest_without_row_falls_through_to_next_candidate(self):
        # A manifest present for other volumes (missing boot_a and uboot_b rows) falls through cleanly.
        m0 = os.path.join(self.unit_dir, 'm0')
        os.makedirs(m0)
        with open(os.path.join(m0, 'u_9.bin'), 'wb') as f:
            f.write(b'sys')
        rows = ['file\tname\tbytes\tsha256', 'u_9\tsystem_a\t3\t' + sha(b'sys')]
        open(os.path.join(m0, 'ubi-sha256.txt'), 'w').write('\n'.join(rows) + '\n')
        self.go()
        self.assertEqual(self.built[0][self.built[0].index('--boot') + 1], os.path.join(self.bw_unit, 'boot.img'))
        self.assertEqual(self.unit.writes, [self.new])

    def test_a_different_live_uboot_is_refused(self):
        self.unit.uboot = FIT + (8 + len(b'wrong-loader')).to_bytes(4, 'big') + b'wrong-loader'
        self.refused('uboot_b volume')

    def test_works_without_local_uboot_copy_when_boot_is_given(self):
        os.remove(os.path.join(self.bw_out, 'techo5b.img'))
        self.go()
        self.assertEqual(self.unit.writes, [self.new])

    def test_a_failed_build_writes_nothing(self):
        self.new = None
        self.refused('building the image failed')

    def test_no_ubiupdatevol_writes_nothing(self):
        self.unit.ubiupdatevol = False
        self.refused('no ubiupdatevol')

    def test_no_room_in_the_store_for_the_old_image(self):
        self.unit.store_kb = 1
        self.refused('no room for a copy')

    def test_an_update_that_fails_midway_restores_the_old_image(self):
        self.unit.fail_update = True
        with self.assertRaises(techo5lib.Fail) as e:
            self.go()
        self.assertIn('restored', str(e.exception))
        self.assertEqual(self.unit.volume[:len(self.unit.old)], self.unit.old)

    def test_a_readback_that_differs_puts_the_old_image_back(self):
        self.unit.corrupt_first = True
        with self.assertRaises(techo5lib.Fail) as e:
            self.go()
        self.assertIn('restored', str(e.exception))
        self.assertEqual(self.unit.writes, [self.new, self.unit.old])
        self.assertEqual(self.unit.volume[:len(self.unit.old)], self.unit.old)

    def test_a_stale_result_is_not_read_as_done(self):
        self.unit.files[ubb.RESULT] = ('ok ' + sha(self.new)).encode()
        self.unit.fail_update = True
        with self.assertRaises(techo5lib.Fail):
            self.go()

    def test_a_ramdisk_that_lost_or_changed_files_is_refused(self):
        crit = {'bin/busybox': 'bb', 'bin/busybox.static': 'bbs'}
        self.index_new = dict(crit, init='changed-ok', x='different')
        self.refused('changed: x')
        self.index_new = dict(crit, init='a')
        self.refused('missing: x')

    def test_accepted_changes_go_in_only_with_their_digest(self):
        crit = {'bin/busybox': 'bb', 'bin/busybox.static': 'bbs'}
        self.index_new = dict(crit, init='a', x='different')
        self.args.accept_ramdisk_changes = 'not-it'
        self.refused('--accept-ramdisk-changes')
        self.args.accept_ramdisk_changes = ubb.changes_digest(ubb.ramdisk_problems(self.index_old, self.index_new))
        self.go()
        self.assertEqual(len(self.unit.writes), 1)

    def test_critical_binaries_and_drivers_are_never_accepted(self):
        for new in ({'init': 'a', 'x': 'b', 'bin/busybox': 'other', 'bin/busybox.static': 'bbs'},
                    {'init': 'a', 'x': 'b', 'bin/busybox': 'bb'},
                    dict(self.index_old, **{'lib/modules/evil.ko': 'e'})):
            self.index_new = new
            lines = ubb.ramdisk_problems(self.index_old, new)
            self.args.accept_ramdisk_changes = ubb.changes_digest(lines)
            self.refused('rescue environment needs')
            self.args.dry_run = True
            self.refused('rescue environment needs')
            self.args.dry_run = False

    def test_a_ramdisk_with_only_init_and_slotctl_changed_goes_in(self):
        self.index_old = dict(self.index_old, **{'usr/local/sbin/slotctl': 'old-slotctl'})
        self.index_new = dict(self.index_old, init='new-init', **{'usr/local/sbin/slotctl': 'new-slotctl'})
        self.go()
        self.assertEqual(len(self.unit.writes), 1)

    def test_added_files_are_reported_and_need_the_digest(self):
        self.index_new = dict(self.index_old, extra='e')
        self.assertEqual(ubb.ramdisk_problems(self.index_old, self.index_new), ['added: extra e'])
        self.refused('--accept-ramdisk-changes')

    def test_symlinked_critical_deps_are_guarded(self):
        rd = newc_mode({'bin/busybox': (0o100755, fake_elf(['libz.so.1'])),
                        'lib/libz.so.1': (0o120777, b'libz.so.1.3'),
                        'lib/libz.so.1.3': (0o100755, fake_elf([]))})
        got = ubb.critical_deps(rd)
        self.assertIn('lib/libz.so.1', got)
        self.assertIn('lib/libz.so.1.3', got)
        missing = ['missing: lib/libz.so.1.3 ' + 'a' * 64]
        self.assertEqual(ubb.split_problems(missing, extra=got), (missing, []))

    def test_dry_run_sends_nothing_that_writes(self):
        self.args.dry_run = True
        self.index_new = dict(self.index_old, init='new')
        self.go()
        mutating = ('cat >', 'mkdir', 'rm ', 'nohup', 'ubiupdatevol /dev', 'mv ', 'sync', 'chmod', ' trial')
        for c in [c for c in self.unit.sent if 'grep -c' not in c]:
            self.assertFalse(any(m in c for m in mutating), c)
        self.assertEqual(self.unit.writes, [])
        self.assertEqual(self.unit.trial_calls, [])
        self.assertEqual(self.unit.files, {})
        self.assertFalse(os.path.exists(os.path.join(self.unit_dir, 'boot_b-prev.img')))
        self.assertEqual(os.listdir(self.unit_dir), [])

    def test_dry_run_still_refuses_what_a_real_run_would(self):
        self.args.dry_run = True
        self.index_new = {'init': 'a', 'x': 'b'}
        self.refused('missing: bin/busybox')

    def test_dry_run_removes_its_temp_folder_unless_kept(self):
        self.args.dry_run = True
        made = []
        real = tempfile.mkdtemp
        with mock.patch.object(ubb.tempfile, 'mkdtemp', lambda **k: made.append(real(**k)) or made[-1]):
            self.go()
            self.assertFalse(os.path.exists(made[0]))
            self.args.keep = True
            self.go()
            self.assertTrue(os.path.exists(made[1]))
        shutil.rmtree(made[1])

    def test_the_unit_is_locked_and_the_script_releases_it(self):
        self.go()
        self.assertFalse(self.unit.locked)
        self.assertTrue(any(c.endswith('mkdir ' + ubb.LOCK) for c in self.unit.sent))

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
        with mock.patch.object(ubb.time, 'time', side_effect=iter([0, 0, 1000, 1000, 1000, 1000])):
            with self.assertRaises(techo5lib.Fail) as e:
                self.go()
        self.assertIn('STILL BE RUNNING', str(e.exception))
        self.assertTrue(self.unit.locked)

    def test_a_failed_send_of_the_old_image_removes_its_temp_file(self):
        real = self.unit.run
        def run(argv, **kw):
            if ('cat > ' + ubb.PREV) in argv[-1]:
                return SimpleNamespace(returncode=1, stdout=b'', stderr=b'')
            return real(argv, **kw)
        self.unit.run = run
        self.refused('sending the old image')
        self.assertIn('rm -f %s.tmp' % ubb.PREV, self.unit.sent)

    def test_old_image_hash_mismatch_removes_tmp_without_touching_prev(self):
        self.unit.files[ubb.PREV] = b'earlier-prev'
        self.unit.corrupt_prev = True
        self.refused('old image in the store does not match')
        self.assertIn('rm -f %s.tmp' % ubb.PREV, self.unit.sent)
        self.assertNotIn(ubb.PREV + '.tmp', self.unit.files)
        self.assertEqual(self.unit.files[ubb.PREV], b'earlier-prev')
        self.assertFalse(any(c.startswith('mv -f ') for c in self.unit.sent))

    def test_failed_send_of_next_or_script_removes_partial_file(self):
        for target, err in ((ubb.NEXT, 'sending the new image failed'),
                            (ubb.SCRIPT, 'could not send the write script')):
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
        with mock.patch.object(ubb.subprocess, 'run', self.unit.run):
            ubb.forget_previous(self.args, self.unit.remote)

    def test_forget_previous_after_a_healthy_boot_of_the_new_image(self):
        self.go()
        self.unit.files[ubb.PREV] = b'old'
        self.unit.volume = self.new + b'\xff' * (self.unit.room - len(self.new))
        self.forget()
        self.assertIn('rm -f %s' % ubb.PREV, self.unit.sent)

    def test_forget_previous_is_not_a_dry_run_and_needs_a_write_time(self):
        self.go()
        self.args.dry_run = True
        with self.assertRaises(techo5lib.Fail):
            self.forget()
        self.args.dry_run = False
        rec = os.path.join(self.unit_dir, 'boot_b-written.json')
        r = json.load(open(rec))
        r['unit_time'] = 0
        json.dump(r, open(rec, 'w'))
        with self.assertRaises(techo5lib.Fail) as e:
            self.forget()
        self.assertIn('write time', str(e.exception))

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
            self.assertNotIn('rm -f %s' % ubb.PREV, self.unit.sent)

    def test_forget_previous_refuses_when_unit_did_not_boot_from_boot_b(self):
        self.go()
        cases = (
            (lambda u: setattr(u, 'boot_slot', 'a'), 'booted slot a'),
            (lambda u: (setattr(u, 'bootslot_rc', 1), setattr(u, 'bootslot_out', '')), 'techo5-bootslot status'),
            (lambda u: setattr(u, 'bootslot_out', 'slot a: priority 14, good\nslot b: priority 15, good'),
             'techo5-bootslot status'),
            (lambda u: setattr(u, 'boot_slot', 'tie'), 'booted: tie'),
        )
        for mutate, text in cases:
            self.unit = FakeUnit()
            self.unit.files[ubb.PREV] = b'old'
            self.unit.volume = self.new + b'\xff' * (self.unit.room - len(self.new))
            self.unit.now_boot = 5000
            mutate(self.unit)
            with self.assertRaises(techo5lib.Fail) as e:
                self.forget()
            self.assertIn(text, str(e.exception))
            self.assertIn('the previous image stays', str(e.exception))
            self.assertNotIn('rm -f %s' % ubb.PREV, self.unit.sent)
            self.assertIn(ubb.PREV, self.unit.files)

    def _stage_tar(self, release='techo5-brownie v1.0.99 (test)', extra_bytes=0, name='rootfs.tar.gz'):
        path = os.path.join(self.d, name)
        make_rootfs_tar(path, release=release, extra_bytes=extra_bytes)
        return path

    def go_stage(self, old_capable=False, new_capable=True):
        def rd_of(tool, fit):
            return inplace_ramdisk(old_capable if b'old' in fit else new_capable)
        buf = io.StringIO()
        with mock.patch.object(ubb, 'ramdisk_of', rd_of), redirect_stdout(buf):
            self.go()
        return buf.getvalue()

    def test_stage_with_boot_b_update_succeeds(self):
        tar = self._stage_tar()
        self.args.stage = tar
        out = self.go_stage(old_capable=False, new_capable=True)
        self.assertEqual(self.unit.writes, [self.new])
        self.assertEqual(self.unit.files[ubb.INPLACE_TAR], open(tar, 'rb').read())
        mark = self.unit.files[ubb.INPLACE_MARK].decode()
        self.assertIn('slot=a', mark)
        self.assertIn('sha256=' + sha(open(tar, 'rb').read()), mark)
        self.assertNotIn(ubb.INCOMING_TAR, self.unit.files)
        self.assertNotIn(ubb.STAGE_SLOTCTL, self.unit.files)
        self.assertIn('Restart the Dot; it unpacks the new release at the next boot, then updates come from Home Assistant.', out)

    def test_stage_only_succeeds_when_boot_b_supports_inplace_and_refuses_otherwise(self):
        tar = self._stage_tar()
        self.args.stage = tar
        self.args.stage_only = True
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage(old_capable=False)
        self.assertIn('in-place-capable ramdisk', str(e.exception))
        self.assertEqual(self.unit.writes, [])
        self.assertEqual(self.unit.files, {})

        # Capable boot_b stages without rewriting boot_b or needing local boot.img.
        os.remove(os.path.join(self.bw_unit, 'boot.img'))
        self.unit = FakeUnit()
        out = self.go_stage(old_capable=True)
        self.assertEqual(self.unit.writes, [])
        self.assertEqual(self.unit.files[ubb.INPLACE_TAR], open(tar, 'rb').read())
        self.assertIn(ubb.INPLACE_MARK, self.unit.files)
        self.assertNotIn(ubb.STAGE_SLOTCTL, self.unit.files)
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
            mutating = ('cat >', 'mkdir', 'rm ', 'nohup', 'ubiupdatevol /dev', 'mv ', 'sync', 'chmod', 'inplace ')
            for c in [c for c in self.unit.sent if 'grep -c' not in c]:
                self.assertFalse(any(m in c for m in mutating), c)
            self.assertEqual(self.unit.writes, [])
            self.assertEqual(self.unit.files, {})
            self.assertEqual(os.listdir(self.unit_dir), [])

    def test_stage_refuses_wrong_board_and_non_gzip(self):
        self.args.stage = self._stage_tar(release='techo5-cannoli v1.0.99 (test)', name='cannoli.tar.gz')
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        self.assertIn('not an Echo Dot 4th gen', str(e.exception))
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
            ubb.gzip_unpacked_size(wrapped)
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
        self.args.stage = self._stage_tar()
        self.unit.store_kb = 4000
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        self.assertIn('bytes free', str(e.exception))
        self.assertEqual(self.unit.writes, [])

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
        self.assertNotIn(ubb.INCOMING_TAR, self.unit.files)
        self.assertNotIn(ubb.INPLACE_TAR, self.unit.files)
        self.assertNotIn(ubb.INPLACE_MARK, self.unit.files)
        self.assertNotIn(ubb.STAGE_SLOTCTL, self.unit.files)

    def test_stage_slotctl_inplace_failure_and_bad_marker_clean_up(self):
        self.args.stage = self._stage_tar()
        self.unit.fail_stage_inplace = True
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        self.assertIn('slotctl inplace failed', str(e.exception))
        for p in (ubb.INCOMING_TAR, ubb.STAGE_SLOTCTL):
            self.assertNotIn(p, self.unit.files)

        self.unit = FakeUnit()
        self.unit.bad_stage_marker = True
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        self.assertIn('marker', str(e.exception))
        for p in (ubb.INCOMING_TAR, ubb.STAGE_SLOTCTL):
            self.assertNotIn(p, self.unit.files)
        # slotctl owns its staged inplace files: this tool never removes them.
        self.assertTrue(any(p in self.unit.files for p in (ubb.INPLACE_TAR, ubb.INPLACE_MARK)))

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
        with mock.patch.object(ubb, 'ramdisk_of', lambda tool, fit: inplace_ramdisk(True)), redirect_stdout(buf):
            with self.assertRaises(KeyboardInterrupt):
                self.go()
        self.assertNotIn(hint, buf.getvalue())
        self.assertNotIn(ubb.INCOMING_TAR, self.unit.files)
        self.assertNotIn(ubb.STAGE_SLOTCTL, self.unit.files)

        # Ctrl-C during `slotctl inplace` after the unit staged it keeps staged files and prints the hint.
        self.unit = FakeUnit()
        real_remote = self.unit.remote
        def interrupt_during_inplace(cmd):
            if unique_names(cmd).startswith(ubb.STAGE_SLOTCTL + ' -s '):
                real_remote(cmd)
                raise KeyboardInterrupt()
            return real_remote(cmd)
        self.unit.remote = interrupt_during_inplace
        buf = io.StringIO()
        with mock.patch.object(ubb, 'ramdisk_of', lambda tool, fit: inplace_ramdisk(True)), redirect_stdout(buf):
            with self.assertRaises(KeyboardInterrupt):
                self.go()
        self.assertIn(hint, buf.getvalue())
        self.assertIn(ubb.INPLACE_TAR, self.unit.files)
        self.assertIn(ubb.INPLACE_MARK, self.unit.files)

        # SSH drop (rc 255) during `slotctl inplace` keeps staged files and prints the hint.
        self.unit = FakeUnit()
        real_remote = self.unit.remote
        def ssh_drop_inplace(cmd):
            if unique_names(cmd).startswith(ubb.STAGE_SLOTCTL + ' -s '):
                real_remote(cmd)
                return 255, 'ssh: connection closed'
            return real_remote(cmd)
        self.unit.remote = ssh_drop_inplace
        buf = io.StringIO()
        with mock.patch.object(ubb, 'ramdisk_of', lambda tool, fit: inplace_ramdisk(True)), redirect_stdout(buf):
            with self.assertRaises(techo5lib.Fail):
                self.go()
        self.assertIn(hint, buf.getvalue())
        self.assertIn(ubb.INPLACE_TAR, self.unit.files)
        self.assertIn(ubb.INPLACE_MARK, self.unit.files)

        # SSH drop during marker verification keeps staged files and prints the hint.
        self.unit = FakeUnit()
        real_remote = self.unit.remote
        def ssh_drop_verify(cmd):
            if cmd.startswith('cat ' + ubb.INPLACE_MARK):
                return 255, 'ssh: connection reset'
            return real_remote(cmd)
        self.unit.remote = ssh_drop_verify
        buf = io.StringIO()
        with mock.patch.object(ubb, 'ramdisk_of', lambda tool, fit: inplace_ramdisk(True)), redirect_stdout(buf):
            with self.assertRaises(techo5lib.Fail):
                self.go()
        self.assertIn(hint, buf.getvalue())
        self.assertIn(ubb.INPLACE_TAR, self.unit.files)
        self.assertIn(ubb.INPLACE_MARK, self.unit.files)

    def test_current_busybox_static_is_passed_to_build(self):
        rd = newc_mode({'bin/busybox.static': (0o100755, b'BROWNIE-BUSYBOX-STATIC')})
        with mock.patch.object(ubb, 'ramdisk_of', lambda tool, fit: rd):
            self.go()
        cmd = self.built[0]
        bb_path = cmd[cmd.index('--busybox-static') + 1]
        self.assertEqual(open(bb_path, 'rb').read(), b'BROWNIE-BUSYBOX-STATIC')
        self.assertNotIn('--keep-cpio', cmd)

    def test_stage_short_store_with_spare_slot_offers_and_runs_drop_spare_slot(self):
        tar = self._stage_tar()
        self.args.stage = tar
        self.unit.store_kb = 4000
        self.unit.booted_rootfs_slot = 'b'
        self.unit.active_rootfs_slot = 'b'
        self.unit.spare_bytes = 107 << 20
        self.unit.spare_state = 'good'
        with self.assertRaises(techo5lib.Fail) as e:
            self.go_stage()
        self.assertIn('spare slot a', str(e.exception))
        self.assertIn('--drop-spare-slot', str(e.exception))
        self.assertEqual(self.unit.dropped_slots, [])
        self.assertEqual(self.unit.writes, [])

        self.args.drop_spare_slot = True
        self.go_stage()
        self.assertEqual(self.unit.dropped_slots, ['a'])
        self.assertEqual(self.unit.writes, [self.new])
        self.assertIn(ubb.INPLACE_MARK, self.unit.files)

    def test_bootslot_trial_runs_before_the_write_with_sha256_chmod_and_cleanup(self):
        # Slot b goes on trial before boot_b is written: a boot_b left unreadable mid-write while b is
        # good and first would loop with no fallback.
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.go()
        out = buf.getvalue()
        self.assertEqual(self.unit.trial_calls, [0])
        self.assertEqual(self.unit.writes, [self.new])
        self.assertNotIn(ubb.STAGE_BOOTSLOT, self.unit.files)
        self.assertIn('slot b is on trial', out)
        self.assertIn('Done: boot_b holds the new image', out)

        push_idx = self.unit.sent.index('cat > ' + ubb.STAGE_BOOTSLOT)
        sha_idx = self.unit.sent.index('sha256sum < ' + ubb.STAGE_BOOTSLOT)
        chmod_idx = self.unit.sent.index('chmod 700 ' + ubb.STAGE_BOOTSLOT)
        trial_idx = next(i for i, c in enumerate(self.unit.sent) if c.endswith(ubb.STAGE_BOOTSLOT + ' trial'))
        rm_idx = self.unit.sent.index('rm -f ' + ubb.STAGE_BOOTSLOT)
        write_idx = min(i for i, c in enumerate(self.unit.sent) if 'ubiupdatevol /dev' in c or 'nohup' in c)
        self.assertLess(push_idx, sha_idx)
        self.assertLess(sha_idx, chmod_idx)
        self.assertLess(chmod_idx, trial_idx)
        self.assertLess(trial_idx, rm_idx)
        self.assertLess(trial_idx, write_idx)

        # With --stage, trial runs before the boot_b write and before slotctl inplace.
        self.unit = FakeUnit()
        self.args.stage = self._stage_tar()
        self.go_stage(old_capable=False, new_capable=True)
        self.assertEqual(self.unit.trial_calls, [0])
        trial_idx = next(i for i, c in enumerate(self.unit.sent) if c.endswith(ubb.STAGE_BOOTSLOT + ' trial'))
        inplace_idx = next(i for i, c in enumerate(self.unit.sent) if c.startswith(ubb.STAGE_SLOTCTL + ' -s '))
        self.assertLess(trial_idx, inplace_idx)
        self.assertNotIn(ubb.STAGE_BOOTSLOT, self.unit.files)

        # A failed readback (previous image put back) leaves b on trial: harmless, its next healthy
        # boot marks it good.
        self.unit = FakeUnit()
        self.args.stage = None
        self.unit.corrupt_first = True
        with self.assertRaises(techo5lib.Fail):
            self.go()
        self.assertEqual(self.unit.trial_calls, [0])

    def test_bootslot_trial_not_run_on_dry_run_or_stage_only(self):
        self.args.dry_run = True
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.go()
        out = buf.getvalue()
        self.assertIn('boot slot fallback:', out)
        self.assertIn(ubb.STAGE_BOOTSLOT, out)
        self.assertIn('trial', out)
        self.assertEqual(self.unit.trial_calls, [])
        self.assertFalse(any(ubb.STAGE_BOOTSLOT in c for c in self.unit.sent))

        # --stage-only does not rewrite boot_b and must not touch misc (real or dry run).
        self.args.stage = self._stage_tar()
        self.args.stage_only = True
        for dry in (False, True):
            self.unit = FakeUnit()
            self.args.dry_run = dry
            out = self.go_stage(old_capable=True)
            self.assertEqual(self.unit.writes, [])
            self.assertEqual(self.unit.trial_calls, [])
            self.assertFalse(any(ubb.STAGE_BOOTSLOT in c for c in self.unit.sent))
            self.assertNotIn('boot slot fallback:', out)

    def test_trial_waits_for_the_running_boots_mark_good_window(self):
        # Inside the window (no "healthy" yet, young boot) the old boot's mark-good could undo the trial:
        # refused before anything is pushed or written.
        self.unit.uptime, self.unit.healthy_lines = 100.0, 0
        with self.assertRaises(techo5lib.Fail) as cm:
            with redirect_stdout(io.StringIO()):
                self.go()
        self.assertIn('nothing was written', str(cm.exception))
        self.assertEqual(self.unit.writes, [])
        self.assertEqual(self.unit.trial_calls, [])
        self.assertFalse(any(c == 'cat > ' + ubb.STAGE_BOOTSLOT for c in self.unit.sent))
        # "healthy" already said: goes on even on a young boot.
        self.unit = FakeUnit()
        self.unit.uptime, self.unit.healthy_lines = 100.0, 1
        with redirect_stdout(io.StringIO()):
            self.go()
        self.assertEqual(self.unit.trial_calls, [0])
        # No "healthy" line (daemon never got there, or the log rolled) but past the window: goes on.
        self.unit = FakeUnit()
        self.unit.uptime, self.unit.healthy_lines = 300.0, 0
        with redirect_stdout(io.StringIO()):
            self.go()
        self.assertEqual(self.unit.trial_calls, [0])

    def test_bootslot_trial_failure_or_refusal_stops_before_any_write(self):
        # Refusal (e.g. slot a not runnable): nothing is written, the run fails with the reason.
        self.unit.trial_rc = 1
        self.unit.trial_out = 'techo5-bootslot: warning: slot a is not runnable as a fallback (priority 0, 0 tries left, not marked good); misc is unchanged'
        with self.assertRaises(techo5lib.Fail) as cm:
            with redirect_stdout(io.StringIO()):
                self.go()
        msg = str(cm.exception)
        self.assertEqual(self.unit.writes, [])
        self.assertEqual(self.unit.trial_calls, [0])
        self.assertNotIn(ubb.STAGE_BOOTSLOT, self.unit.files)
        self.assertIn('slot a is not runnable', msg)
        self.assertIn('nothing was written', msg)

        # Corrupted push (sha256 mismatch): trial is not run, the copy is removed, nothing is written.
        self.unit = FakeUnit()
        self.unit.corrupt_bootslot = True
        with self.assertRaises(techo5lib.Fail) as cm:
            with redirect_stdout(io.StringIO()):
                self.go()
        self.assertEqual(self.unit.writes, [])
        self.assertEqual(self.unit.trial_calls, [])
        self.assertNotIn(ubb.STAGE_BOOTSLOT, self.unit.files)
        self.assertIn('sha256 mismatch', str(cm.exception))

        # With --stage, a trial refusal stages nothing either.
        self.unit = FakeUnit()
        self.unit.trial_rc = 1
        self.unit.trial_out = 'techo5-bootslot: warning: slot a is not runnable as a fallback'
        self.args.stage = self._stage_tar()
        with self.assertRaises(techo5lib.Fail):
            with redirect_stdout(io.StringIO()):
                self.go()
        self.assertEqual(self.unit.writes, [])
        self.assertNotIn(ubb.INPLACE_MARK, self.unit.files)
        self.assertNotIn(ubb.INPLACE_TAR, self.unit.files)


BOOTSLOT = os.path.join(HERE, 'linux', 'rootfs-brownie', 'usr', 'local', 'sbin', 'techo5-bootslot')


class BootslotTrial(unittest.TestCase):
    MAGIC_AT = 0x360
    A_AT = 0x365
    B_AT = 0x366
    MISC_SIZE = 1024

    def setUp(self):
        if os.name != 'posix' or not all(shutil.which(t) for t in ('sh', 'flock', 'od', 'dd', 'cmp', 'stat')):
            self.skipTest('POSIX shell tools required')
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.sys_ubi = os.path.join(self.d.name, 'sys', 'ubi')
        self.dev_dir = os.path.join(self.d.name, 'dev')
        self.work_dir = os.path.join(self.d.name, 'work')
        self.bin_dir = os.path.join(self.d.name, 'bin')
        for p in (os.path.join(self.sys_ubi, 'ubi0_0'), self.dev_dir, self.work_dir, self.bin_dir):
            os.makedirs(p)
        with open(os.path.join(self.sys_ubi, 'ubi0_0', 'name'), 'w') as f:
            f.write('misc\n')
        with open(os.path.join(self.sys_ubi, 'ubi0_0', 'data_bytes'), 'w') as f:
            f.write('%d\n' % self.MISC_SIZE)
        self.misc_path = os.path.join(self.dev_dir, 'ubi0_0')
        self.update_log = os.path.join(self.d.name, 'ubiupdatevol.log')
        ubiupdatevol = os.path.join(self.bin_dir, 'ubiupdatevol')
        with open(ubiupdatevol, 'w') as f:
            f.write('#!/bin/sh\n'
                    'echo "$1 $2" >> %s\n'
                    'cp "$2" "$1"\n' % shlex.quote(self.update_log))
        os.chmod(ubiupdatevol, 0o755)
        fake_sync = os.path.join(self.bin_dir, 'sync')
        with open(fake_sync, 'w') as f:
            f.write('#!/bin/sh\nexit 0\n')
        os.chmod(fake_sync, 0o755)

    def reset_state(self):
        for p in (os.path.join(self.work_dir, 'booted'), self.update_log):
            if os.path.exists(p):
                os.remove(p)

    def set_misc(self, a_byte, b_byte):
        buf = bytearray(self.MISC_SIZE)
        buf[self.MAGIC_AT:self.MAGIC_AT + 4] = b'\x00ABB'
        buf[self.A_AT] = a_byte
        buf[self.B_AT] = b_byte
        with open(self.misc_path, 'wb') as f:
            f.write(buf)
        return bytes(buf)

    def read_misc(self):
        with open(self.misc_path, 'rb') as f:
            return f.read()

    def write_count(self):
        if not os.path.exists(self.update_log):
            return 0
        with open(self.update_log) as f:
            return len(f.read().splitlines())

    def run_bootslot(self, *args):
        env = dict(
            os.environ,
            PATH=self.bin_dir + ':' + os.environ['PATH'],
            SYS_UBI=self.sys_ubi,
            DEV_DIR=self.dev_dir,
            WORK=self.work_dir,
        )
        return subprocess.run(['sh', BOOTSLOT, *args], env=env, capture_output=True, text=True)

    def test_trial_puts_good_slot_b_on_trial_and_skips_redundant_write(self):
        # Slot a: priority 14, good (0x8e); slot b: priority 15, 3 tries, good (0xbf).
        before = self.set_misc(0x8e, 0xbf)
        r = self.run_bootslot('trial')
        self.assertEqual(r.returncode, 0, r.stderr)
        after = self.read_misc()
        self.assertEqual(after[self.A_AT], 0x8e)
        self.assertEqual(after[self.B_AT] & 15, 15)
        self.assertEqual((after[self.B_AT] >> 4) & 7, 3)
        self.assertEqual(after[self.B_AT] & 128, 0)
        self.assertEqual(after[self.B_AT], 0x3f)
        self.assertEqual(after[:self.A_AT], before[:self.A_AT])
        self.assertEqual(after[self.B_AT + 1:], before[self.B_AT + 1:])
        self.assertEqual(self.write_count(), 1)

        # Running trial again when misc already matches must not rewrite misc.
        r2 = self.run_bootslot('trial')
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(self.write_count(), 1)

        # Slot a runnable via tries alone (priority 14, 3 tries, not good: 0x3e) is also accepted.
        self.reset_state()
        self.set_misc(0x3e, 0x8f)
        r3 = self.run_bootslot('trial')
        self.assertEqual(r3.returncode, 0, r3.stderr)
        after3 = self.read_misc()
        self.assertEqual(after3[self.A_AT], 0x3e)
        self.assertEqual(after3[self.B_AT], 0x3f)
        self.assertEqual(self.write_count(), 1)

    def test_trial_refuses_when_slot_a_is_not_runnable_and_leaves_misc_unchanged(self):
        # Priority 0 (any flags) or priority > 0 with neither good bit nor tries left.
        for a_byte in (0x00, 0x80, 0x30, 0x0e):
            self.reset_state()
            before = self.set_misc(a_byte, 0xbf)
            r = self.run_bootslot('trial')
            self.assertNotEqual(r.returncode, 0, 'expected refusal for slot a=0x%02x' % a_byte)
            self.assertIn('not runnable', r.stderr)
            self.assertEqual(self.read_misc(), before)
            self.assertEqual(self.write_count(), 0)

    def test_trial_refuses_when_booted_slot_is_a_or_tie(self):
        # Booted slot a (a priority 15 > b priority 14).
        before = self.set_misc(0xbf, 0x8e)
        r = self.run_bootslot('trial')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('not b', r.stderr)
        self.assertEqual(self.read_misc(), before)
        self.assertEqual(self.write_count(), 0)

        # Tie (equal priorities, no cached booted slot).
        self.reset_state()
        before = self.set_misc(0x8f, 0x8f)
        r = self.run_bootslot('trial')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('tie', r.stderr)
        self.assertEqual(self.read_misc(), before)
        self.assertEqual(self.write_count(), 0)

        # Cached booted=a in WORK/booted even if misc currently has b higher priority.
        self.reset_state()
        with open(os.path.join(self.work_dir, 'booted'), 'w') as f:
            f.write('a\n')
        before = self.set_misc(0x8e, 0xbf)
        r = self.run_bootslot('trial')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('not b', r.stderr)
        self.assertEqual(self.read_misc(), before)
        self.assertEqual(self.write_count(), 0)

    def test_trial_clamps_slot_a_priority_when_equal_to_15(self):
        with open(os.path.join(self.work_dir, 'booted'), 'w') as f:
            f.write('b\n')
        self.set_misc(0x8f, 0x8e)
        r = self.run_bootslot('trial')
        self.assertEqual(r.returncode, 0, r.stderr)
        after = self.read_misc()
        self.assertEqual(after[self.A_AT], 0x8e)
        self.assertEqual(after[self.B_AT], 0x3f)
        self.assertEqual(self.write_count(), 1)


class Dispatch(unittest.TestCase):
    def _load_dispatcher(self):
        spec = importlib.util.spec_from_file_location('update_boot_cli', os.path.join(HERE, 'update-boot.py'))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_update_boot_hands_brownie_over_and_checks_flags(self):
        mod = self._load_dispatcher()
        called = []

        def fake_ssh(args, **kwargs):
            return subprocess.CompletedProcess(
                args, 0, stdout=b'type=ABROWNIEPLACEHOLDER\nslot=\nrelease=4.9.191\ntecho5=techo5-brownie v1.0\n')

        with tempfile.TemporaryDirectory() as tmp:
            old = sys.argv
            try:
                sys.argv = ['update-boot.py', '--serial', 'G0B', '--address', '198.51.100.8',
                            '--backups', tmp, '--work', os.path.join(tmp, 'work'), '--ssh', sys.executable, '--dry-run']
                with mock.patch.object(mod.subprocess, 'run', side_effect=fake_ssh), \
                        mock.patch.object(ubb, 'update', lambda a, ssh, remote, root: called.append(a.serial)):
                    mod.main()
                self.assertEqual(called, ['G0B'])

                # Cannoli-only, eMMC-only and conflicting stage flags are refused for brownie.
                for extra_flag in (['--hwfixup', 'h.ko'], ['--no-hwfixup'], ['--kernel', 'z'], ['--forget-previous', '--dry-run'],
                                   ['--forget-previous', '--stage', 'r.tar.gz'],
                                   ['--forget-previous', '--drop-spare-slot'],
                                   ['--drop-spare-slot'],
                                   ['--stage', 'r.tar.gz', '--drop-spare-slot', '--dry-run'],
                                   ['--stage-only', '--stage', 'r.tar.gz', '--drop-spare-slot', '--dry-run'],
                                   ['--stage-only'],
                                   ['--stage-only', '--stage', 'r.tar.gz', '--boot', 'b.img']):
                    sys.argv = ['update-boot.py', '--serial', 'G0B', '--address', '198.51.100.8',
                                '--backups', tmp, '--work', os.path.join(tmp, 'work'), '--ssh', sys.executable] + extra_flag
                    with mock.patch.object(mod.subprocess, 'run', side_effect=fake_ssh):
                        with self.assertRaises(techo5lib.Fail):
                            mod.main()

                # --stage-only with --stage (and optional --drop-spare-slot) dispatches to stage_only.
                staged = []
                sys.argv = ['update-boot.py', '--serial', 'G0B', '--address', '198.51.100.8',
                            '--backups', tmp, '--work', os.path.join(tmp, 'work'), '--ssh', sys.executable,
                            '--stage-only', '--stage', 'r.tar.gz', '--dry-run']
                with mock.patch.object(mod.subprocess, 'run', side_effect=fake_ssh), \
                        mock.patch.object(ubb, 'stage_only', lambda a, ssh, remote, root: staged.append((a.stage, a.drop_spare_slot))):
                    mod.main()
                sys.argv = ['update-boot.py', '--serial', 'G0B', '--address', '198.51.100.8',
                            '--backups', tmp, '--work', os.path.join(tmp, 'work'), '--ssh', sys.executable,
                            '--stage-only', '--stage', 'r.tar.gz', '--drop-spare-slot']
                with mock.patch.object(mod.subprocess, 'run', side_effect=fake_ssh), \
                        mock.patch.object(ubb, 'stage_only', lambda a, ssh, remote, root: staged.append((a.stage, a.drop_spare_slot))):
                    mod.main()
                self.assertEqual(staged, [('r.tar.gz', False), ('r.tar.gz', True)])
            finally:
                sys.argv = old

    def test_ganache_is_never_given_brownies_boot_b(self):
        # The Echo Dot 4th gen with clock runs brownie's root filesystem, so /etc/techo5-release says
        # techo5-brownie; known by its type id, or by its device tree when the id is not one we know, it
        # may stage a root filesystem but never has the Echo Dot 4th gen's boot_b built for it.
        mod = self._load_dispatcher()
        for reply in (b'type=A2H4LV5GIZ1JFT\nslot=\nrelease=4.9.77+\ntecho5=techo5-brownie v1.0\ncompatible=\n',
                      b'type=AUNKNOWNID\nslot=\nrelease=4.9.77+\ntecho5=techo5-brownie v1.0\n'
                      b'compatible=amzn,ganache-mt8512-nand-dvt amzn,ganache-mt8512-nand-pvt mediatek,mt8512 \n'):
            def fake_ssh(args, **kwargs):
                return subprocess.CompletedProcess(args, 0, stdout=reply)

            updated, staged = [], []
            with tempfile.TemporaryDirectory() as tmp:
                old = sys.argv
                try:
                    base = ['update-boot.py', '--serial', 'G0G', '--address', '198.51.100.8',
                            '--backups', tmp, '--work', os.path.join(tmp, 'work'), '--ssh', sys.executable]
                    for extra in (['--dry-run'], []):
                        sys.argv = base + extra
                        with mock.patch.object(mod.subprocess, 'run', side_effect=fake_ssh), \
                                mock.patch.object(ubb, 'update', lambda a, ssh, remote, root: updated.append(a.serial)):
                            with self.assertRaises(techo5lib.Fail) as cm:
                                mod.main()
                        self.assertIn('install-ganache.py', str(cm.exception))
                    sys.argv = base + ['--stage-only', '--stage', 'r.tar.gz', '--dry-run']
                    with mock.patch.object(mod.subprocess, 'run', side_effect=fake_ssh), \
                            mock.patch.object(ubb, 'stage_only', lambda a, ssh, remote, root: staged.append(a.stage)):
                        mod.main()
                finally:
                    sys.argv = old
            self.assertEqual(updated, [])
            self.assertEqual(staged, ['r.tar.gz'])

        # An Echo Dot 4th gen still gets its boot_b, whatever its device tree says or a shell without one prints.
        for reply in (b'type=A2U21SRK4QGSE1\nslot=\nrelease=4.9.77+\ntecho5=techo5-brownie v1.0\n'
                      b'compatible=amzn,brownie-mt8512-nand-pvt mediatek,mt8512 \n',
                      b'type=A2U21SRK4QGSE1\nslot=\nrelease=4.9.77+\ntecho5=techo5-brownie v1.0\n'
                      b'sh: /proc/device-tree/compatible: No such file or directory\ncompatible=\n'):
            def fake_ssh(args, **kwargs):
                return subprocess.CompletedProcess(args, 0, stdout=reply)

            updated = []
            with tempfile.TemporaryDirectory() as tmp:
                old = sys.argv
                try:
                    sys.argv = ['update-boot.py', '--serial', 'G0B', '--address', '198.51.100.8', '--backups', tmp,
                                '--work', os.path.join(tmp, 'work'), '--ssh', sys.executable, '--dry-run']
                    with mock.patch.object(mod.subprocess, 'run', side_effect=fake_ssh), \
                            mock.patch.object(ubb, 'update', lambda a, ssh, remote, root: updated.append(a.serial)):
                        mod.main()
                finally:
                    sys.argv = old
            self.assertEqual(updated, ['G0B'])

    def test_known_emmc_board_is_never_routed_to_brownie(self):
        mod = self._load_dispatcher()

        def fake_ssh(args, **kwargs):
            return subprocess.CompletedProcess(
                args, 0, stdout=b'type=A3S5BH2HU6VAYF\nslot=\nrelease=3.18.19\ntecho5=techo5-brownie spoof\n')

        with tempfile.TemporaryDirectory() as tmp:
            old = sys.argv
            try:
                sys.argv = ['update-boot.py', '--serial', 'G090LF0000000001', '--address', '198.51.100.8',
                            '--backups', tmp, '--work', os.path.join(tmp, 'work'), '--ssh', sys.executable]
                with mock.patch.object(mod.subprocess, 'run', side_effect=fake_ssh):
                    with self.assertRaises(techo5lib.Fail) as ctx:
                        mod.main()
                self.assertIn('no TWRP backup', str(ctx.exception))
            finally:
                sys.argv = old


if __name__ == '__main__':
    unittest.main()
