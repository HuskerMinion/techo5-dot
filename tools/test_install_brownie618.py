#!/usr/bin/env python3
"""Offline tests for install-brownie618.py: no unit, no network, no ssh.

    cd tools && python3 -m unittest test_install_brownie618

The installer runs against FakeUnit, a small simulated Echo Dot 4th gen (UBI volumes held in memory, the store as a
file map, a 4.9 and a 6.18 boot, the commands the installer sends and no others), so a new command cannot slip in
untested. Power cuts are injected at every write. Inputs are made up here and pinned by their own hashes. Every
address is nohost.invalid.
"""
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import os
import re
import shlex
import signal
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('install_brownie618', os.path.join(HERE, 'install-brownie618.py'))
inst = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inst)
sys.modules.setdefault('install_brownie618', inst)
Fail = sys.modules['techo5lib'].Fail
Freeze = inst.Freeze

HOST = 'nohost.invalid'
LOCK_CMD = 'sh -c '
LOCK_PRE = ('(umask 077; : >>%s) && exec 7< %s || exit 3; t=0; while ! flock -x -n 7; do t=$((t+1)); [ $t -le %d ] || exit 3; sleep 1; done; export T5_LOCK_FD=7; '
            'printf T5LOCK; ' % (inst.sq(inst.LOCK), inst.sq(inst.LOCK), inst.LOCK_WAIT))
S = inst.STORE
SIZES = {'uboot_a': 8192, 'uboot_b': 8192, 'tee1': 4096, 'tee2': 4096, 'idme_nand': 4096, 'persist': 4096,
         'misc': inst.MISC_BYTES, 'boot_a': 8192, 'boot_b': 16384, 'system_a': 4096, 'system_b': 32768,
         'cache': 4096, 'userdata': 8192}
GOOD_DMESG = 'ubi0: attached mtd7\nmtd: ecc_strength 12\n'
SELF_LINE = 'ubi0 error: 0x1234: cannot open device 0, volume 2, error -30'
ECC_LINE = '[    1.5] t5-ubiattach: mtd7 ecc_strength 12 bitflip_threshold 9'
GOOD618_DMESG = ECC_LINE + '\n' + SELF_LINE + '\nt5safety: ready\n'
GOOD_CHIP = 'NAND_IDS 335c2\nPROBE_END\n'
MICRON_CHIP = 'NAND_IDS 342c\nPROBE_END\n'
BROWNIE_TREE = 'TYPE \namzn,brownie-mt8512-nand-pvt\nmediatek,mt8512\nMODEL_END\n'
GANACHE_TREE = 'TYPE A2H4LV5GIZ1JFT\namzn,ganache-mt8512-nand-pvt\nmediatek,mt8512\nMODEL_END\n'
GOOD_CLOCK = 'CLOCK lp50xx lp5036-frame frame held\n'
ID_A = 'aaaaaaaa-0000-0000-0000-00000000000'
KEY = '/dev/ubi0_%d'


def rb(path):
    with open(path, 'rb') as f:
        return f.read()


def rt(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def fit(n, tag):
    """A FIT-looking image of exactly n bytes: the magic, its own total size (big endian) and a tag."""
    return (inst.FIT_MAGIC + struct.pack('>I', n) + tag.encode()).ljust(n, b'\1')


def sqfs(n, tag):
    """A SquashFS-looking image of exactly n bytes (magic, bytes_used at 40)."""
    h = bytearray(b'hsqs' + b'\0' * 44)
    h[40:48] = struct.pack('<Q', n)
    return (bytes(h) + tag.encode()).ljust(n, b'\2')


def make_settings_tar(files=('data/techo5-linux/authorized_keys', 'store/techo5/active')):
    import tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tf:
        for name in files:
            ti = tarfile.TarInfo(name)
            ti.size = 3
            tf.addfile(ti, io.BytesIO(b'abc'))
    return buf.getvalue()


def misc_record(a=0xBE, b=0xBF):
    r = bytearray(b'\0' * inst.MISC_BYTES)
    r[inst.MISC_MAGIC_OFFSET:inst.MISC_MAGIC_OFFSET + 4] = inst.MISC_MAGIC
    r[inst.MISC_SLOT_A_OFFSET] = a
    r[inst.MISC_SLOT_B_OFFSET] = b
    return bytes(r)


# as the build tools make them: filled up to 4 KiB with zeros behind the FIT
UBOOT49 = fit(2000, 'U49').ljust(4096, b'\0')
BOOT49 = fit(5000, 'K49').ljust(8192, b'\0')
PAYLOAD = sqfs(3000, 'payload').ljust(4096, b'\0')
UBOOT618 = fit(4000, 'U618').ljust(4096, b'\0')
BOOT618 = fit(9000, 'K618')
IMAGE618 = sqfs(12000, 'rootfs618')


def boot_fdt(ramdisk, kernel=b'amazon kernel', default=b'brownie-mt8512-nand-recovery', bad_hash=False):
    """A small real FDT with the nodes of a 4.9 boot image that the slot A check reads."""
    names, body = bytearray(), bytearray()

    def prop(k, v):
        at = len(names)
        names.extend(k + b'\0')
        body.extend(struct.pack('>3I', 3, len(v), at) + v + b'\0' * (-len(v) % 4))

    def node(n, *inside):
        body.extend(struct.pack('>I', 1) + n + b'\0' + b'\0' * (-(len(n) + 1) % 4))
        for f in inside:
            f()
        body.extend(struct.pack('>I', 2))

    def image(n, data, h):
        return lambda: node(n, lambda: prop(b'data', data), lambda: node(b'hash-1', lambda: prop(b'algo', b'sha256\0'), lambda: prop(b'value', h)))
    rh = b'\0' * 32 if bad_hash else hashlib.sha256(ramdisk).digest()
    node(b'', lambda: node(b'images', image(b'kernel-1', kernel, hashlib.sha256(kernel).digest()), image(b'ramdisk-1', ramdisk, rh)),
         lambda: node(b'configurations', lambda: prop(b'default', default + b'\0')))
    body.extend(struct.pack('>I', 9))
    st, ss = 56, 56 + len(body)
    n = ss + len(names)
    h = struct.pack('>10I', 0xd00dfeed, n, st, ss, 40, 17, 16, 0, len(names), len(body)) + b'\0' * 16
    return (h + bytes(body) + bytes(names)).ljust(inst.align(n), b'\0')


T5_BOOT_B = boot_fdt(b'K49 ramdisk, updated')
T5_BOOT_A = boot_fdt(b'K49 ramdisk, as installed')
UBIFS = b'\x31\x18\x10\x06'


class PowerCut(BaseException):
    """The unit lost power during this command."""


class Dead(Exception):
    pass


class FakeUnit:
    """A Dot 4. exec() understands exactly the commands the installer sends."""

    def __init__(self, chip=GOOD_CHIP, returned=False):
        self.vols = {n: bytearray(b'\xff' * sz) for n, sz in SIZES.items()}
        self.vols['misc'][:] = misc_record()
        for n in ('uboot_a', 'boot_a', 'tee1', 'tee2', 'idme_nand', 'persist', 'system_a'):
            self.vols[n][:8] = n.encode()[:8].ljust(8, b'_')
        self.set_vol('uboot_b', UBOOT618 if returned else UBOOT49)
        self.set_vol('boot_b', BOOT49)
        self.set_vol('system_b', PAYLOAD)
        self.fs = {S + '/active': b'a\n', S + '/tries': b'0 healthy\n', S + '/slots/a.state': b'good\n',
                   S + '/slots/a/sbin/init': b'init', S + '/slots/a/etc/techo5/boot.sh': b'#!/bin/sh\n',
                   S + '/slots/a/etc/techo5-release': b'4.9\n', S + '/audio-algorithms/AFE.cfg': b'afe',
                   '/etc/techo5-release': b'techo5-brownie v1.2.3 (17b122e)\n'}
        if returned:
            self.fs[S + '/chose-4.9'] = b'yes\n'
            self.fs[inst.WAYBACK + '/boot_b.img'] = BOOT49
            self.fs[inst.WAYBACK + '/uboot_b.img'] = UBOOT49
            self.fs[inst.WAYBACK + '/system_b-payload.sqfs'] = PAYLOAD
            self.fs[inst.WAYBACK + '/store-meta.json'] = b'{}'
            self.fs[inst.WAYBACK + '/tree.list'] = b'x  y\n'
            names = ('boot_b.img', 'uboot_b.img', 'system_b-payload.sqfs', 'store-meta.json', 'tree.list')
            self.fs[inst.WAYBACK + '/SHA256SUMS'] = ''.join('%s  %s\n' % (sha(self.fs[inst.WAYBACK + '/' + n]), n)
                                                            for n in names).encode()
        self.chip = chip
        self.running = '49'
        self.boots = 1
        self.reboot_lag = 0
        self.rebooted = False
        self.polls = 0
        self.bootmode = 'BOOTMODE_OK'
        self.reserve = {'/dev/mtd1': 'ffffffff', '/dev/mtd3': 'ffffffff', '/dev/mtd5': 'ffffffff'}
        self.afe = 'AFE_OK'
        self.store_bound = True
        self.dmesg = GOOD_DMESG
        self.dmesg618 = GOOD618_DMESG
        self.bad_peb = '0'
        self.avail_kb = 110000
        self.s49_kb = 40000
        self.config_ok = True
        self.chips = 'CHIPS tas5805m tlv320adc5140\n'
        self.model_text = BROWNIE_TREE
        self.clock_parts = GOOD_CLOCK
        self.hold = False
        self.echod_lingers = 0      # how many looks still find echod after it was told to stop
        self.echod_asked = 0
        self.lost_if = None          # cmd -> True when this SSH connection is lost
        self.dropped = 0
        self.mounted = False
        self.lock_busy = False
        self.writes = []            # ('vol', name) / ('store', path) / ('rm', paths) in order
        self.cmds = []
        self.nwrites = 0
        self.cut = None             # (index, 'before' | 'after' | 'torn')
        self.fail_vol = {}
        self.fail_store = set()     # a path substring: that put returns status 1 and is not applied
        self.lose_reply = None      # a path substring: applied, but the reply is lost (255)
        self.t5 = {'fatal': '0', 'write_verify_fail': '0', 'write_verify_ok': '5'}
        self.abi = '1'
        self.kernel618 = None       # what 6.18 calls itself, when not the installer's fallback
        self.overlay_fault = None
        self.known = None
        self.tarball = None
        self.misc_writes = 0
        self.bench = None
        self.hooks = []
        self.commit_in = 0
        self.gate_log = []
        self.torn = set()
        self.stuck_boot_id = False
        self.slot = 'a'             # the 4.9 slot this boot runs
        self.slot_b_mount = False
        self.bad_a = False          # slot a never gets healthy on trial: the unit falls back to b
        self.damage_copy = False
        self.torn_at = 'empty'      # where a cut lands inside MOVE_B_TO_A: empty, copy or state
        self.two = False
        self.t5only = False         # slot b is on system_a while the marker says so
        self.on_system_a = {}       # what system_a's file system holds: hidden unless it is mounted over slots/b
        self.under_b = {}           # what userdata's slots/b holds while system_a is mounted over it
        self.b_used_kb = 60000

    def second_slot(self, active='b', a_state=b'good\n', b_state=b'good\n'):
        """As updates from Home Assistant leave a unit: two trees, one of them running."""
        for k, v in (('sbin/init', b'init2'), ('etc/techo5/boot.sh', b'#!/bin/sh\n2\n'), ('etc/techo5-release', b'4.9b\n')):
            self.fs[S + '/slots/b/' + k] = v
        for x, st in (('a', a_state), ('b', b_state)):
            self.fs.pop(S + '/slots/%s.state' % x, None)
            if st is not None:
                self.fs[S + '/slots/%s.state' % x] = st
        self.fs[S + '/active'] = active.encode() + b'\n'
        self.slot, self.two = active, True
        return self

    def techo5_only(self, active='b', boot_a=T5_BOOT_A, under=None):
        """As techo5-only and two updates from Home Assistant leave a unit."""
        self.second_slot(active)
        self.fs[S + '/slot-volumes'] = b''
        self.fs[S + '/slots/b.flash'] = b'123\n'
        self.set_vol('boot_b', T5_BOOT_B)
        self.set_vol('boot_a', boot_a)
        self.set_vol('uboot_a', UBOOT49)
        self.set_vol('system_a', UBIFS + b'the other release')
        self.t5only = self.slot_b_mount = True
        self.on_system_a = self.tree('b')
        self.under_b = dict(under or {})
        return self

    def remount(self):
        """init-brownie at a start: system_a over slots/b only while the marker is there."""
        want = S + '/slot-volumes' in self.fs and self.running == '49'
        if self.slot_b_mount:
            self.on_system_a = self.tree('b')
        else:
            self.under_b = self.tree('b')
        self.drop(S + '/slots/b')
        for k, v in (self.on_system_a if want else self.under_b).items():
            self.fs[S + '/slots/b/' + k] = v
        self.slot_b_mount = want

    def tree(self, x):
        base = S + '/slots/%s/' % x
        return {k[len(base):]: v for k, v in self.fs.items() if k.startswith(base)}

    def set_vol(self, n, data):
        self.vols[n][:] = data.ljust(SIZES[n], b'\xff')

    # SshUnit surface
    def pin_to(self, dest):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if not os.path.exists(dest):
            with open(dest, 'w') as kf:
                kf.write('kept\n')
        self.known = dest

    def close(self):
        pass

    # --- power
    def boot_decision(self):
        """What boots after a power-up or a reboot, from the flash (design 5.3's "what boots" column)."""
        u = fit_len(self.vols['uboot_b'])
        k = fit_len(self.vols['boot_b'])
        if self.torn & {'uboot_b', 'boot_b'}:
            return 'dead'
        if u is None or k is None or bytes(self.vols['uboot_b'][8:11]) not in (b'U49', b'U61') or \
                not (bytes(self.vols['boot_b'][8:11]) in (b'K49', b'K61') or b'K49' in self.vols['boot_b'] or b'K618' in self.vols['boot_b']):
            return 'dead'
        if b'K49' in self.vols['boot_b']:
            return '49'
        meta = self.fs.get(S + '/slots/b.meta')
        if meta is None or self.fs.get(S + '/slots/b.state') != b'good\n':
            return '618'      # 6.18 rescue: nothing mounts, checks fail
        return '618'

    def power_cycle(self):
        self.boots += 1
        self.running = self.boot_decision()
        self.hold = False
        self.mounted = False
        if self.t5only:
            self.remount()
        if self.running == '49':
            self.fs[S + '/tries'] = b'0 healthy\n'
            act = self.fs[S + '/active'].decode().strip()
            if self.fs.get(S + '/slots/%s.state' % act, b'').startswith(b'trial'):
                self.fs[S + '/slots/%s.state' % act] = b'bad\n' if self.bad_a else b'good\n'
            if self.fs.get(S + '/slots/%s.state' % act) != b'good\n':
                act = 'a' if act == 'b' else 'b'
                assert self.fs.get(S + '/slots/%s.state' % act) == b'good\n', 'no slot to boot: the unit is in rescue'
                self.fs[S + '/active'] = act.encode() + b'\n'
            assert not self.two or 'sbin/init' in self.tree(act), 'the active slot has no tree: the unit is in rescue'
            self.slot = act
        if self.running == '618' and self.fs.get(S + '/slots/b.state') == b'good\n':
            self.fs[S + '/tries'] = b'1\n'          # the init's bare count until boot.sh commits the boot
            self.commit_in = 3

    @property
    def boot_id(self):
        return '%s%d' % (ID_A, self.boots)

    # --- the store as a file map
    def has(self, p):
        return p in self.fs or any(k.startswith(p + '/') for k in self.fs)

    def drop(self, p):
        for k in [k for k in self.fs if k == p or k.startswith(p + '/')]:
            del self.fs[k]

    def step(self, write, do):
        """One write inside a script of several, with its own place to lose power."""
        self.writes.append(write)
        cut = self.tick(write[0])
        if cut == 'before':
            raise PowerCut()
        do()
        if cut:
            raise PowerCut()

    def restate(self, path, state):
        self.fs[path] = re.sub(rb'(?m)^state=.*$', b'state=' + state.encode(), self.fs[path])
        if path == inst.GATE:
            self.gate_log.append(state)

    def tick(self, what, vol=None):
        """A mutating command is about to run: count it and maybe lose power before, after or in the middle of it."""
        self.nwrites += 1
        if self.cut and self.cut[0] == self.nwrites:
            return self.cut[1]
        return None

    def exec(self, cmd, data=None, shield=False, timeout=None):
        self.cmds.append(cmd)
        if self.running == 'dead':
            return 255, b''
        if self.rebooted and cmd == 'cat /proc/sys/kernel/random/boot_id':
            self.polls += 1
            if self.polls > self.reboot_lag:
                self.rebooted = False
                self.power_cycle()
                if self.running == 'dead':
                    return 255, b''
        if self.rebooted:
            return 255, b''
        if self.lost_if is not None and self.lost_if(cmd):
            self.dropped += 1
            return 255, b''             # the connection was lost and the command never ran
        r = self.dispatch(cmd, data, shield)
        for h in self.hooks:
            h(self, cmd)
        if isinstance(r, str):
            r = r.encode()
        if isinstance(r, bytes):
            return 0, r
        return r

    def mountinfo(self):
        if self.running == '49':
            return ('1 0 0:1 /techo5-store/techo5/slots/' + self.slot + ' / rw - ubifs ubi0:userdata rw\n'
                    '2 1 0:2 / /data rw - ubifs ubi0:userdata rw\n')
        rows = ['10 1 0:5 / / rw,relatime - overlay overlay rw,lowerdir=/.t5/lower,upperdir=/.t5/upper/u,workdir=/.t5/upper/w',
                '11 10 0:6 / /.t5/upper rw - tmpfs tmpfs rw',
                '12 10 0:7 / /.t5/lower ro - squashfs /dev/ubiblock0_10 ro',
                '13 10 0:8 / /data rw - ubifs ubi0:userdata rw']
        if self.overlay_fault == 'plain':
            rows = ['10 1 0:5 / / rw - ubifs ubi0:system_b rw', '13 10 0:8 / /data rw - ubifs ubi0:userdata rw']
        elif self.overlay_fault == 'upper-disk':
            rows[1] = '11 10 0:6 / /.t5/upper rw - ubifs ubi0:userdata rw'
        elif self.overlay_fault == 'lower-rw':
            rows[2] = '12 10 0:7 / /.t5/lower rw - squashfs /dev/ubiblock0_10 rw'
        elif self.overlay_fault == 'overlay-ro':
            rows[0] = rows[0].replace(' rw,relatime', ' ro,relatime')
        return '\n'.join(rows) + '\n'

    def overlay_info(self):
        b = self.fs.get(S + '/slots/b.meta', b'').decode()
        d = dict(ln.split('=', 1) for ln in b.splitlines() if '=' in ln)
        info = {'slot': 'b', 'lower': '/dev/ubiblock0_10', 'image_sha256': d.get('image_sha256', ''),
                'image_size': d.get('image_size', ''), 'upper': 'tmpfs'}
        if self.overlay_fault == 'info-sha':
            info['image_sha256'] = '0' * 64
        return ''.join('%s=%s\n' % kv for kv in info.items())

    def dev_name(self, dev):
        for i, n in enumerate(SIZES):
            if dev == KEY % i:
                return n
        raise AssertionError('unknown device ' + dev)

    def health_text(self, skip=0, tolerate=False):
        # what the installer's shell does: count error lines, and on 6.18 forgive exactly one lock self-test line
        text = self.dmesg618 if self.running == '618' else self.dmesg
        if tolerate:
            text = '\n'.join(ln for ln in text.splitlines() if inst.DAMAGED_LINE not in ln)
        n = len(re.findall(inst.DMESG_ERRORS, text, re.I | re.M))
        if skip and re.search(inst.SELFTEST_LINE, text, re.I | re.M):
            n -= 1
        out = ['BAD %s' % self.bad_peb, 'RO 0']
        out += ['VOL %s %d 0' % (n_, 1 if n_ in self.torn else 0) for n_ in SIZES]      # a cut write leaves the update marker set
        out += ['MTD mtd%d 0 0' % i for i in range(8)]
        out += ['DMESG %d' % n, 'END']
        return '\n'.join(out) + '\n'

    def vol_write(self, name, n, data):
        if name == 'misc':
            self.misc_writes += 1
        self.writes.append(('vol', name))
        body = data[:n]
        cut = self.tick('vol')
        if cut == 'before':
            raise PowerCut()
        if cut == 'torn':
            body = body[:len(body) // 2]
            self.vols[name][:] = body.ljust(SIZES[name], b'\xff')
            self.torn.add(name)
            raise PowerCut()
        if self.fail_vol.get(name) == 'rc':
            return 1, b''
        if self.fail_vol.get(name) == 'corrupt' and len(body) > 100:
            body = body[:50] + b'XX' + body[52:]
            self.fail_vol[name] = None
        self.vols[name][:] = body.ljust(SIZES[name], b'\xff')
        self.torn.discard(name)
        if cut == 'after':
            raise PowerCut()
        if self.fail_vol.get(name) == 'lost':
            return 255, b''
        return ''

    def locked(self, cmd, data):
        assert 'flock -x -w' not in cmd and 'flock -w' not in cmd, 'the unit flock has no -w'
        parts = shlex.split(cmd)
        assert parts[:2] == ['sh', '-c'] and len(parts) == 3, cmd
        pre = LOCK_PRE
        script = parts[2]
        assert script.startswith(pre), cmd
        script = script[len(pre):]
        if self.lock_busy:
            return 3, b''
        r = self.locked_script(script, data)
        if isinstance(r, tuple):
            return r[0], b'T5LOCK' + r[1]
        return 0, b'T5LOCK' + (r.encode() if isinstance(r, str) else r)

    def locked_script(self, script, data):
        m = re.match(r'\[ ! -e (\S+) \] \|\| exit 66; ', script)
        if m:
            if self.has(m.group(1)):
                return 66, b''
            script = script[m.end():]
        else:
            m = re.match(r'case "\$\(sed -n \'s/\^id=//p\' (\S+)\) \$\(sed -n \'s/\^state=//p\' \S+\)" in (.+?)\) ;; \*\) exit 66;; esac; ', script)
            assert m, script
            g = self.fs.get(m.group(1), b'').decode()
            kvs = dict(ln.split('=', 1) for ln in g.splitlines() if '=' in ln)
            have = '%s %s' % (kvs.get('id', ''), kvs.get('state', ''))
            if have not in re.findall(r'"([^"]+)"', m.group(2)):
                return 66, b''
            script = script[m.end():]
        m = re.match(r'\[ ! -e (\S+) \] \|\| exit 67; ', script)
        assert m, script
        if self.has(m.group(1)):
            return 67, b''
        script = script[m.end():]
        m = re.fullmatch(r'mkdir -p (\S+) && cat > (\S+)\.new && mv -f \S+\.new (\S+) && sync', script)
        if m:
            path = m.group(3)
            self.writes.append(('store', path))
            cut = self.tick('store')
            if cut == 'before':
                raise PowerCut()
            if any(f in path for f in self.fail_store):
                return 1, b''
            self.fs[path] = data
            if path == inst.GATE:
                self.gate_log.append(kv_of(data.decode()).get('state'))
            if cut in ('after', 'torn'):
                raise PowerCut()
            if self.lose_reply and self.lose_reply in path:
                self.lose_reply = None
                return 255, b''
            return 0, b''
        if script == inst.RELEASE_SETTLED:
            act = self.fs.get(S + '/active', b'').decode().strip()
            if act != self.slot or self.fs.get(S + '/slots/%s.state' % act) != b'good\n':
                return 68, b''
            if self.slot_b_mount and S + '/slot-volumes' not in self.fs and inst.B_MOUNTED in script:
                return 68, b''
            self.writes.append(('rm', (inst.MOVE_DIR, inst.GATE)))
            cut = self.tick('rm')
            if cut == 'before':
                raise PowerCut()
            self.drop(inst.MOVE_DIR)
            if cut != 'torn':
                self.drop(inst.GATE)
            if cut:
                raise PowerCut()
            return 0, b''
        if script == inst.RESTART:
            self.rebooted = True
            self.polls = 0
            return 255, b''
        intent = kv_of(self.fs.get(inst.INTENT, b'').decode())
        if script == inst.AUTHORIZE_GO:
            if intent.get('id') != kv_of(self.fs[inst.GATE].decode()).get('id') or intent.get('state') not in ('prepared', 'go'):
                return 68, b''
            for path in (inst.INTENT, inst.GATE):
                self.step(('store', path), lambda: self.restate(path, 'go'))
            if self.lose_reply and self.lose_reply in 'authorize':
                self.lose_reply = None
                return 255, b''
            return 0, b''
        w = {inst.release_script(p, ab): (p, ab) for p in (inst.WAYBACK, inst.WAYBACK_NEXT) for ab in (False, True)}.get(script)
        if w:
            w, ab = w
            if ab:
                self.step(('store', inst.INTENT), lambda: self.restate(inst.INTENT, 'prepared'))
            elif intent.get('state') == 'go':
                return 68, b''
            if b'state=backup' not in self.fs[inst.GATE]:
                self.step(('store', inst.GATE), lambda: self.restate(inst.GATE, 'backup'))
            for p in (w, inst.MOVE_DIR, inst.GATE):
                self.step(('rm', (p,)), lambda: self.drop(p))
            return 0, b''
        m = re.fullmatch(r'rm -rf (\S+) && sync && rm -f (\S+) && sync', script)
        if m:
            for p in m.groups():
                self.step(('rm', (p,)), lambda: self.drop(p))
            return 0, b''
        one = {inst.MOVE_B_TO_A: 'move', inst.MOVE_VOL_B_TO_A: 'move', inst.DROP_B: 'drop-b', inst.RETIRE: 'retire',
               inst.TWO_SLOTS: 'two-slots'}.get(script)
        if one:
            run = 'b' if one == 'move' else 'a'
            st = self.fs.get
            if self.slot != run or st(S + '/active') != run.encode() + b'\n' or st(S + '/slots/%s.state' % run) != b'good\n':
                return 68, b''              # the scripts' own check; test_the_real_shell_scripts runs the real one
            if one == 'drop-b' and self.slot_b_mount:
                return 69, b''              # never rm -rf on system_a
            if one == 'move':
                assert self.slot_b_mount == (script == inst.MOVE_VOL_B_TO_A), 'hard links across two file systems'
            if one in ('retire', 'two-slots'):
                return self.marker_script(one)
            self.writes.append(('slot', one))
            cut = self.tick('slot')
            if cut == 'before':
                raise PowerCut()
            if one == 'drop-b':
                self.fs.pop(S + '/slots/b.state', None)
                if cut != 'torn':
                    self.drop(S + '/slots/b')
            else:
                at = self.torn_at if cut == 'torn' else None
                self.fs.pop(S + '/slots/a.state', None)
                for k in sorted(self.tree('a'))[:1 if at == 'empty' else None]:
                    del self.fs[S + '/slots/a/' + k]
                if at == 'empty':
                    raise PowerCut()
                for k, v in sorted(self.tree('b').items())[:1 if at == 'copy' else None]:
                    self.fs[S + '/slots/a/' + k] = b'?' if self.damage_copy else v
                if at == 'copy':
                    raise PowerCut()
                if self.damage_copy:
                    return 10, b''
                self.fs[S + '/slots/a.state'] = b'trial 2\n'
                if at != 'state':
                    self.fs[S + '/active'] = b'a\n'
            if cut:
                raise PowerCut()
            return 0, b''
        m = re.fullmatch(r'rm -rf (.+) && sync', script)
        if m and ' mv ' not in script:
            paths = shlex.split(m.group(1))
            self.writes.append(('rm', tuple(paths)))
            cut = self.tick('rm')
            if cut == 'before':
                raise PowerCut()
            if any(f in p for p in paths for f in self.fail_store):
                return 1, b''
            for p in paths:
                self.drop(p)
            if cut in ('after', 'torn'):
                raise PowerCut()
            return 0, b''
        m = re.fullmatch(r'rm -rf (\S+) && mv -f (\S+) (\S+) && sync', script)
        if m:
            self.writes.append(('swap', m.group(1)))
            cut = self.tick('swap')
            if cut == 'before':
                raise PowerCut()
            self.drop(m.group(1))
            if cut in ('after', 'torn'):
                raise PowerCut()
            for k in [k for k in self.fs if k.startswith(m.group(2) + '/')]:
                self.fs[m.group(3) + k[len(m.group(2)):]] = self.fs.pop(k)
            return 0, b''
        m = re.fullmatch(r'ubiupdatevol -s (\d+) (\S+) - && sync', script)
        if m:
            name = self.dev_name(m.group(2))
            gate = kv_of(self.fs.get(inst.GATE, b'').decode())
            assert gate.get('state') in ('go', 'aborting'), 'a volume write outside gate state go: %s' % name
            return self.vol_write(name, int(m.group(1)), data)
        raise AssertionError('the installer sent a locked write the fake does not know: %r' % script[:160])

    def marker_script(self, one):
        """RETIRE and TWO_SLOTS, each change with its own place to lose power; the real shell runs in test_the_real_marker_scripts."""
        k, sl, mark = inst.KEPT_49, S + '/slots/', S + '/slot-volumes'

        def cp(names, src, dst):
            for n in names:
                if src + n in self.fs:
                    self.fs[dst + n] = self.fs[src + n]
        if one == 'retire':
            if mark in self.fs:
                self.step(('slot', one), lambda: self.drop(k))

                def keep():
                    cp(('b.state', 'b.flash'), sl, k + '/')
                    self.fs[k + '/slot-volumes'] = b''
                self.step(('keep', k), keep)
                self.step(('rm', (mark,)), lambda: self.drop(mark))
            if not self.has(k):
                return 9, b''
            self.step(('rm', (sl + 'b.state',)), lambda: self.drop(sl + 'b.state'))
            self.step(('rm', (sl + 'b.flash',)), lambda: self.drop(sl + 'b.flash'))
            return 0, b''
        if mark not in self.fs:
            if not self.has(k + '/slot-volumes'):
                return 9, b''
            for n in ('b.state', 'b.flash'):
                self.step(('store', sl + n), lambda: cp((n,), k + '/', sl))
            self.step(('store', mark), lambda: self.fs.__setitem__(mark, b''))
        self.step(('rm', (k,)), lambda: self.drop(k))
        return 0, b''

    def dispatch(self, cmd, data, shield):
        if cmd.startswith(LOCK_CMD):
            return self.locked(cmd, data)
        if cmd == 'uname -r':
            return '4.9.337' if self.running == '49' else self.kernel618 or inst.EXPECT_KERNEL
        if cmd == 'cat /proc/sys/kernel/random/boot_id':
            return self.boot_id if not (self.stuck_boot_id and self.boots > 1) else ID_A + '1'
        if cmd == inst.CHIP_PROBE:
            return self.chip
        if 'idme print serial' in cmd:
            return 'X000TESTSERIAL00'
        if cmd.startswith('for d in /sys/class/ubi/ubi0_*; do [ -d'):
            return ''.join('%s|/dev/ubi0_%d|%d\n' % (n, i, sz) for i, (n, sz) in enumerate(SIZES.items()))
        if cmd.startswith('echo BAD'):
            return self.health_text(1 if '[ 1 = 1 ]' in cmd else 0, 'grep -vF' in cmd)
        if cmd.startswith('[ -d %s ] && grep' % S):
            return 'STORE_OK' if self.store_bound else 'NO_STORE'
        if cmd.startswith('bm=$(idme print bootmode'):
            return self.bootmode
        if cmd.startswith('[ -r /dev/mtd'):
            v = self.reserve[cmd.split()[2]]
            return 'RESERVE_UNREADABLE' if v is None else 'RESERVE ' + v
        if cmd.startswith('for f in ') and 'AFE_OK' in cmd:
            return self.afe if self.has(S + '/audio-algorithms/AFE.cfg') else 'AFE_MISSING'
        if cmd == 'cat /run/techo5/slot':
            return self.slot if self.running == '49' else 'b'
        if cmd == inst.SPARE_PROBE:
            return '%s\n%s\n' % ('TREE' if self.tree('b') else 'EMPTY', 'MOUNT' if self.slot_b_mount else 'PLAIN')
        if cmd == inst.CHIPS_PROBE:
            return self.chips
        if cmd == inst.MODEL_PROBE:
            return self.model_text
        if cmd == inst.CLOCK_PROBE:
            return self.clock_parts
        if cmd.startswith('S=%s; ok=1;' % S):
            return 'CONFIG_1' if self.config_ok else 'CONFIG_0'
        if cmd.startswith('[ -x %s/slots/a/sbin/init' % S):
            return 'TREE_OK' if self.has(S + '/slots/a/sbin/init') and self.has(S + '/slots/a/etc/techo5/boot.sh') else 'TREE_BAD'
        m = re.fullmatch(r"if \[ -e (\S+) \]; then printf 'PRESENT\\n'; cat (\S+) \|\| exit 7; else printf 'ABSENT\\n'; fi", cmd)
        if m:
            p = m.group(1)
            if p not in self.fs:
                return 'ABSENT\n' if not self.has(p) else 'PRESENT\n'
            return b'PRESENT\n' + self.fs[p]
        m = re.fullmatch(r'\[ -e (\S+) \] && echo YES \|\| echo NO', cmd)
        if m:
            return 'YES' if self.has(m.group(1)) else 'NO'
        m = re.fullmatch(r"if \[ -d (\S+) \]; then ls -A \S+; echo LS_END; else echo NOT_DIR; fi", cmd)
        if m:
            p = m.group(1) + '/'
            names = sorted({k[len(p):].split('/')[0] for k in self.fs if k.startswith(p)})
            return ('\n'.join(names) + '\nLS_END\n') if names else 'NOT_DIR'
        m = re.fullmatch(r"sha256sum (\S+) \| cut -d' ' -f1", cmd)
        if m:
            return sha(self.fs[m.group(1)]) if m.group(1) in self.fs else (1, b'')
        m = re.fullmatch(r'cat /sys/class/ubi/(ubi0_\d+)/upd_marker', cmd)
        if m:
            return '1' if self.dev_name('/dev/' + m.group(1)) in self.torn else '0'
        m = re.fullmatch(r'wc -c < (\S+)', cmd)
        if m:
            return str(len(self.fs[m.group(1)])) if m.group(1) in self.fs else (1, b'')
        if cmd.startswith('du -sk '):
            return str(self.s49_kb)
        if cmd.startswith('df -k %s/slots/b ' % S):
            return 'ubi0:system_a 100000 %d 30000 70%% /store/techo5/slots/b' % self.b_used_kb
        if cmd.startswith('df -k /data'):
            return 'ubi0:userdata 180000 1000 %d 2%% /data' % self.avail_kb
        if cmd.startswith('cd %s/slots/a && find' % S):
            base = S + '/slots/a/'
            return ''.join('%s  %s\n' % (sha(v), k[len(base):]) for k, v in sorted(self.fs.items()) if k.startswith(base)) + 'TL_END\n'
        m = re.search(r'(?:head -c \d+|tail -c \+\d+) (/dev/ubi0_\d+)', cmd)
        if m and self.dev_name(m.group(1)) in self.torn:
            # UBI refuses to read a volume whose update marker is set, and says so in the kernel log
            line = 'ubi0 error: vol_cdev_read: damaged volume, update marker is set\n'
            self.dmesg += line
            self.dmesg618 += line
            return 1, b''
        m = re.fullmatch(r'head -c (\d+) (\S+)', cmd)
        if m:
            return bytes(self.vols[self.dev_name(m.group(2))][:int(m.group(1))])
        m = re.fullmatch(r'tail -c \+(\d+) (\S+) \| head -c (\d+)', cmd)
        if m:
            at = int(m.group(1)) - 1
            return bytes(self.vols[self.dev_name(m.group(2))][at:at + int(m.group(3))])
        m = re.fullmatch(r"tail -c \+(\d+) (\S+) \| tr -d '\\377' \| wc -c", cmd)
        if m:
            tail = bytes(self.vols[self.dev_name(m.group(2))][int(m.group(1)) - 1:])
            return str(len(tail.replace(b'\xff', b'')))
        if 'mkfifo' in cmd:
            m = re.search(r'head -c (\d+) (\S+) \|', cmd)
            n, dev = int(m.group(1)), m.group(2)
            if self.dev_name(dev) in self.torn:
                line = 'ubi0 error: vol_cdev_read: damaged volume, update marker is set\n'
                self.dmesg += line
                self.dmesg618 += line
                return 1, b''
            return '%s\nCOUNT %d\n' % (sha(bytes(self.vols[self.dev_name(dev)][:n])), n)
        if cmd.startswith('if grep -q \' %s \'' % inst.SYSB_MNT):
            self.mounted = False
            return 'GREP=1'
        if cmd.startswith('set -C; : > '):
            self.hold = True
            return 'HELD'
        if cmd.startswith('killall echod'):
            return 'KILLED'
        if cmd.startswith('pidof echod; echo PID'):
            self.echod_asked += 1
            if self.echod_asked <= self.echod_lingers:
                return '123\nPID=0'
            return 'PID=1'
        if cmd.startswith('tar -czf - '):
            assert self.hold and self.echod_asked > self.echod_lingers, 'settings read while echod still runs'
            return self.tarball if self.tarball is not None else make_settings_tar()
        if cmd.startswith('rm -f %s; [ -e' % inst.HOLD):
            self.hold = False
            return 'FREE'
        if cmd == 'cat /proc/self/mountinfo':
            return self.mountinfo()
        if cmd == 'cat /run/techo5/overlay.info':
            return self.overlay_info()
        if cmd == 'cat /run/techo5/kernel-abi':
            return 'T5_KERNEL_ABI=%s' % self.abi
        m = re.fullmatch(r'cat (%s/\S+)' % re.escape(S), cmd)
        if m and m.group(1) == S + '/tries' and self.running in ('49', '618') and self.fs.get(S + '/tries') == b'1\n':
            self.commit_in -= 1
            if self.commit_in <= 0:
                self.fs[S + '/tries'] = b'0 healthy\n'
        if m:
            return self.fs[m.group(1)].strip() if m.group(1) in self.fs else (1, b'')
        if self.running == '618':
            return self.dispatch618(cmd)
        raise AssertionError('the installer sent a command the fake does not know: %r' % cmd[:140])

    def dispatch618(self, cmd):
        t5 = self.t5
        table = {'cat /sys/class/ubi/ubi0/ro_mode': '0', 'cat /sys/class/ubi/ubi0/bad_peb_count': self.bad_peb,
                 'pidof echod': '123', 'dmesg': self.dmesg618}
        if cmd in table:
            return table[cmd]
        if cmd.startswith('[ -d /sys/kernel/t5safety ]'):
            return ''.join('%s=%s\n' % kv for kv in t5.items()) + 'T5END'
        if cmd.startswith('for d in /sys/class/mtd/mtd'):
            return '\n'.join('mtd%d 0 0' % i for i in range(8))
        raise AssertionError('unknown 6.18 command: %r' % cmd[:100])


def kv_of(text):
    return dict(ln.split('=', 1) for ln in text.splitlines() if '=' in ln)


def fit_len(vol):
    return inst.fit_length(bytes(vol[:8]))


class Base(unittest.TestCase):
    def setUp(self):
        saved_err = sys.stderr
        sys.stderr = io.StringIO()          # the installer prints its rescue text on a failure
        self.addCleanup(lambda: setattr(sys, 'stderr', saved_err))
        self.tmp = tempfile.mkdtemp(prefix='t5-b618-')
        self.addCleanup(lambda: __import__('shutil').rmtree(self.tmp, ignore_errors=True))
        self.paths = {}
        for k, b in (('uboot', UBOOT618), ('fit', BOOT618), ('rootfs', IMAGE618)):
            p = os.path.join(self.tmp, k + '.bin')
            with open(p, 'wb') as f:
                f.write(b)
            self.paths[k] = p
        self.pins = {'uboot': sha(UBOOT618), 'fit': sha(BOOT618), 'rootfs': sha(IMAGE618)}
        saved = (inst.PINS_FILE, inst.GATE_RELEASE_MIN, dict(inst.STOCK_A), inst.STANDARD_UBOOT_B_SHA256, inst.UBOOT_618_SHA256)
        inst.PINS_FILE = os.path.join(self.tmp, 'no-pins.txt')
        inst.GATE_RELEASE_MIN = (1, 0, 0)
        inst.STOCK_A.clear()
        inst.STOCK_A['test'] = {n: (sha(n.encode()[:8].ljust(8, b'_')), 8) for n in ('uboot_a', 'boot_a', 'system_a')}
        inst.STANDARD_UBOOT_B_SHA256 = sha(UBOOT49)
        inst.UBOOT_618_SHA256 = sha(UBOOT618)

        def restore():
            inst.PINS_FILE, inst.GATE_RELEASE_MIN = saved[0], saved[1]
            inst.STOCK_A.clear()
            inst.STOCK_A.update(saved[2])
            inst.STANDARD_UBOOT_B_SHA256, inst.UBOOT_618_SHA256 = saved[3:]
        self.addCleanup(restore)
        self.backups = os.path.join(self.tmp, 'backups')

    def args(self, **kw):
        argv = ['--host', HOST, '--kernel-fit', self.paths['fit'], '--uboot', self.paths['uboot'],
                '--rootfs', self.paths['rootfs'], '--expect-fit-sha256', self.pins['fit'],
                '--expect-uboot-sha256', self.pins['uboot'], '--expect-rootfs-sha256', self.pins['rootfs'],
                '--rootfs-release', '6.18.56', '--t49-bytes', '44000000', '--s49-new-bound', '50000000', '--backups', self.backups, '--work', self.tmp, '--yes',
                '--wait-seconds', '30', '--healthy-seconds', '30']
        for k, v in kw.items():
            if v is True:
                argv.append('--' + k.replace('_', '-'))
            elif v is not None and v is not False:
                argv += ['--' + k.replace('_', '-'), str(v)]
        return inst.parse_args(argv)

    def make(self, unit, cls=None, **kw):
        t = [0]

        def clock():
            t[0] += 1
            return t[0]
        return (cls or inst.Install)(self.args(**kw), unit, sleep=lambda n: None, clock=clock, wallclock=lambda: 1000000)

    def run_inst(self, unit, **kw):
        i = self.make(unit, **kw)
        return i, i.go()

    def refused(self, unit, text=None, exc=Fail, **kw):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(exc) as cm:
                self.run_inst(unit, **kw)
        if text:
            self.assertIn(text, str(cm.exception))
        return str(cm.exception), err.getvalue()

    def quiet(self, unit, **kw):
        with contextlib.redirect_stdout(io.StringIO()):
            return self.run_inst(unit, **kw)

    def vol_writes(self, u):
        return [n for k, n in u.writes if k == 'vol']

    def assert_no_unit_writes(self, u):
        self.assertEqual([w for w in u.writes if w[0] == 'vol'], [])
        self.assertEqual(u.misc_writes, 0)

    def a_untouched(self, u, before):
        for n in inst.PROTECTED + ('misc',):
            self.assertEqual(bytes(u.vols[n]), before[n], n)

    @staticmethod
    def snap(u):
        return {n: bytes(u.vols[n]) for n in u.vols}

    def gate_gone(self, u):
        self.assertFalse(u.has(inst.GATE))
        self.assertFalse(u.has(inst.MOVE_DIR))

    def done_state(self, u):
        self.assertEqual(u.running, '618')
        self.assertEqual(bytes(u.vols['boot_b'][:len(BOOT618)]), BOOT618)
        self.assertEqual(bytes(u.vols['uboot_b'][:len(UBOOT618)]), UBOOT618)
        self.assertEqual(bytes(u.vols['system_b'][:len(IMAGE618)]), IMAGE618)
        self.assertEqual(u.fs[S + '/active'], b'b\n')
        self.assertEqual(u.fs[S + '/slot-volumes-618'], b'system_b\n')
        self.assertEqual(u.fs[S + '/slots/b.state'], b'good\n')
        self.gate_gone(u)


def unit_id():
    return 'dot4-' + sha(b'X000TESTSERIAL00')[:12]


# --- the model with clock (ganache): its own made-up loaders, and a 6.18 FIT that is a real tree with both boards' names
GUBOOT49 = fit(2100, 'U49g').ljust(4096, b'\0')
GUBOOT618 = fit(4100, 'U61g').ljust(4096, b'\0')


def conf_fit(boards):
    """A small real FDT with a kernel and one recovery configuration per board, as mkfit.py names them."""
    names, body = bytearray(), bytearray()

    def prop(k, v):
        at = len(names)
        names.extend(k + b'\0')
        body.extend(struct.pack('>3I', 3, len(v), at) + v + b'\0' * (-len(v) % 4))

    def node(n, *inside):
        body.extend(struct.pack('>I', 1) + n + b'\0' + b'\0' * (-(len(n) + 1) % 4))
        for f in inside:
            f()
        body.extend(struct.pack('>I', 2))

    def conf(board):
        return lambda: node(board.encode() + b'-mt8512-nand-recovery', lambda: prop(b'fdt', b'fdt-1\0'))
    node(b'', lambda: node(b'images', lambda: node(b'kernel-1', lambda: prop(b'data', b'K618 kernel'))),
         lambda: node(b'configurations', *[conf(b) for b in boards]))
    body.extend(struct.pack('>I', 9))
    st, ss = 56, 56 + len(body)
    n = ss + len(names)
    h = struct.pack('>10I', 0xd00dfeed, n, st, ss, 40, 17, 16, 0, len(names), len(body)) + b'\0' * 16
    return h + bytes(body) + bytes(names)


GFIT = conf_fit(('brownie', 'ganache'))


class GanacheUnit(FakeUnit):
    """An Echo Dot 4th gen with clock: the other loaders, the clock's readout and restart hold, the Micron flash."""

    def techo5_only(self, *a, **kw):
        super().techo5_only(*a, **kw)
        self.set_vol('uboot_a', GUBOOT49)
        return self

    def __init__(self, chip=MICRON_CHIP, returned=False):
        super().__init__(chip=chip, returned=returned)
        self.model_text = GANACHE_TREE
        self.set_vol('uboot_b', GUBOOT618 if returned else GUBOOT49)
        self.fs['/etc/techo5-release'] = b'techo5-brownie v1.0.114 (17b122e)\n'


class GanacheBase(Base):
    def setUp(self):
        super().setUp()
        saved = (dict(inst.GANACHE_STOCK_A), inst.GANACHE_STANDARD_UBOOT_B_SHA256, inst.GANACHE_UBOOT_618_SHA256)
        inst.GANACHE_STOCK_A.clear()
        inst.GANACHE_STOCK_A['test'] = dict(inst.STOCK_A['test'])
        inst.GANACHE_STANDARD_UBOOT_B_SHA256 = sha(GUBOOT49)
        inst.GANACHE_UBOOT_618_SHA256 = sha(GUBOOT618)

        def restore():
            inst.GANACHE_STOCK_A.clear()
            inst.GANACHE_STOCK_A.update(saved[0])
            inst.GANACHE_STANDARD_UBOOT_B_SHA256, inst.GANACHE_UBOOT_618_SHA256 = saved[1:]
        self.addCleanup(restore)
        for k, b in (('uboot', GUBOOT618), ('fit', GFIT)):
            self.put_input(k, b)

    def put_input(self, k, b):
        with open(self.paths[k], 'wb') as f:
            f.write(b)
        self.pins[k] = sha(b)

    def done_state(self, u):
        self.assertEqual(u.running, '618')
        self.assertEqual(bytes(u.vols['boot_b'][:len(GFIT)]), GFIT)
        self.assertEqual(bytes(u.vols['uboot_b'][:len(GUBOOT618)]), GUBOOT618)
        self.assertEqual(bytes(u.vols['system_b'][:len(IMAGE618)]), IMAGE618)
        self.assertEqual(u.fs[S + '/active'], b'b\n')
        self.gate_gone(u)


class GanacheMove(GanacheBase):
    def test_standard_move(self):
        u = GanacheUnit()
        before = self.snap(u)
        self.quiet(u)
        self.done_state(u)
        self.a_untouched(u, before)
        self.assertEqual(self.vol_writes(u), ['uboot_b', 'system_b', 'boot_b'])

    def test_dry_run_writes_nothing(self):
        u = GanacheUnit()
        self.quiet(u, dry_run=True)
        self.assertEqual(u.writes, [])

    def test_store_on_slot_b_moves_to_a_first(self):
        u = GanacheUnit().second_slot(active='b')
        self.quiet(u)
        self.done_state(u)
        self.assertIn(('slot', 'move'), u.writes)

    def test_a_loader_of_the_other_model_is_refused(self):
        # the --uboot file (when given) is the unit's own model's, so it is uboot_b that is refused
        for cls, loader, own in ((GanacheUnit, UBOOT49, GUBOOT618), (GanacheUnit, UBOOT618, GUBOOT618),
                                 (FakeUnit, GUBOOT49, UBOOT618), (FakeUnit, GUBOOT618, UBOOT618)):
            self.put_input('uboot', own)
            for given, text in ((True, 'uboot_b is not the standard 4.9 loader'), (False, 'uboot_b holds neither')):
                u = cls()
                u.set_vol('uboot_b', loader)
                i = self.make(u)
                if not given:
                    i.a.uboot = i.a.expect_uboot_sha256 = None          # args() always gives the file
                with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(Fail) as cm:
                    i.go()
                self.assertIn(text, str(cm.exception))
                self.assertEqual(self.vol_writes(u), [])
                self.gate_gone(u)

    def test_a_loader_file_of_the_other_model_is_refused(self):
        self.put_input('uboot', UBOOT618)
        u = GanacheUnit()
        self.refused(u, 'loader')
        self.assertEqual(u.writes, [])
        self.put_input('uboot', GUBOOT618)
        u = FakeUnit()
        self.refused(u, 'loader')
        self.assertEqual(u.writes, [])

    def test_stock_a_is_per_model(self):
        inst.GANACHE_STOCK_A['test'] = dict(inst.STOCK_A['test'], boot_a=('0' * 64, 8))
        u = GanacheUnit()
        self.refused(u, 'slot A is not the stock Fire OS')
        self.assertEqual(self.vol_writes(u), [])
        inst.GANACHE_STOCK_A['test'] = dict(inst.STOCK_A['test'])
        inst.STOCK_A['test'] = dict(inst.STOCK_A['test'], boot_a=('0' * 64, 8))
        self.quiet(GanacheUnit(), dry_run=True)
        self.put_input('uboot', UBOOT618)
        self.put_input('fit', BOOT618)
        self.refused(FakeUnit(), 'slot A is not the stock Fire OS')

    def test_a_kernel_without_the_clock_model_is_refused_before_anything_is_written(self):
        for bad in (BOOT618, conf_fit(('brownie',))):
            self.put_input('fit', bad)
            u = GanacheUnit()
            self.refused(u, 'ganache-mt8512-nand-recovery')
            self.assertEqual(u.writes, [])

    def test_release_floor_is_1_0_114(self):
        u = GanacheUnit()
        u.fs['/etc/techo5-release'] = b'techo5-brownie v1.0.113 (17b122e)\n'
        self.refused(u, '1.0.114')
        self.assertEqual(self.vol_writes(u), [])
        self.gate_gone(u)
        self.quiet(GanacheUnit(), dry_run=True)

    def test_clock_parts_and_restart_hold(self):
        for parts, word in (('CLOCK none lp5036-frame frame held\n', 'light ring'),
                            ('CLOCK is31fl32xx lp5036-frame frame held\n', 'light ring'),
                            ('CLOCK lp50xx none noframe held\n', 'clock readout'),
                            ('CLOCK lp50xx lp5036-frame noframe held\n', 'clock readout'),
                            ('CLOCK lp50xx lp5036-frame frame nohold\n', 't5_dsphold'), ('', 'light ring')):
            u = GanacheUnit()
            u.clock_parts = parts
            self.refused(u, word)
            self.assertEqual(self.vol_writes(u), [], parts)
            self.gate_gone(u)

    def test_no_restart_into_the_move_without_the_hold(self):
        u = GanacheUnit()

        def lose(unit, cmd):
            if 'ubiupdatevol' in cmd:
                unit.clock_parts = 'CLOCK lp50xx lp5036-frame frame nohold\n'
        u.hooks.append(lose)
        self.refused(u, 't5_dsphold')
        self.assertEqual(u.boots, 1)

    def test_a_model_that_cannot_be_read_is_refused(self):
        for text in ('', 'MODEL_END\n', 'TYPE \nMODEL_END\n', 'TYPE AUNKNOWNID\nmediatek,mt8512\nMODEL_END\n'):
            u = FakeUnit()
            u.model_text = text
            self.refused(u, 'which Dot 4')
            self.assertEqual(u.writes, [])

    def test_the_clock_model_on_techo5_only(self):
        for loader in (GUBOOT49, GUBOOT618):
            u = GanacheUnit().techo5_only('b')
            u.set_vol('uboot_a', loader)
            self.quiet(u, dry_run=True)
        self.quiet(u, one_slot=True)
        self.quiet(u)
        self.done_state(u)

    def test_slot_a_of_a_techo5_only_unit_holds_its_own_models_loader(self):
        for cls, loader, own in ((GanacheUnit, UBOOT49, GUBOOT618), (GanacheUnit, UBOOT618, GUBOOT618),
                                 (FakeUnit, GUBOOT49, UBOOT618), (FakeUnit, GUBOOT618, UBOOT618)):
            self.put_input('uboot', own)
            u = cls().techo5_only('b')
            u.set_vol('uboot_a', loader)
            self.refused(u, 'TECHO5\'s own loader', dry_run=True)

    def test_the_rescue_texts_of_the_clock_model(self):
        i = self.make(GanacheUnit())
        texts = (inst.RESCUE, inst.RETURN_RESCUE, inst.USB_FAILURE, inst.FREEZE_RESCUE)
        self.assertEqual([i.guide_text(t) for t in texts], list(texts))       # the plain model's are left as they are
        i.model = 'ganache'
        for text in texts:
            out = i.guide_text(text)
            self.assertIn(inst.GANACHE_DOC_LINK, out)
            self.assertNotIn(inst.DOC_LINK, out)
            noted = text in (inst.RESCUE, inst.RETURN_RESCUE)
            self.assertEqual(out.count(inst.GANACHE_USB_NOTE), int(noted))
            self.assertEqual(out.replace(inst.GANACHE_USB_NOTE, ''), text.replace(inst.DOC_LINK, inst.GANACHE_DOC_LINK))
            if noted:
                self.assertIn(inst.GANACHE_USB_NOTE + '  Full steps: ', out)

    def test_the_clock_models_floor_is_never_below_everyones(self):
        for gate, want in (((1, 0, 0), (1, 0, 114)), ((1, 0, 200), (1, 0, 200)), (None, None)):
            inst.GATE_RELEASE_MIN = gate          # Base puts it back
            self.assertEqual(inst.models()['ganache'].release_min, want)

    def test_model_rule_is_the_daemons(self):
        self.assertEqual(inst.model_of(GANACHE_TREE), 'ganache')
        self.assertEqual(inst.model_of(BROWNIE_TREE), 'brownie')
        self.assertEqual(inst.model_of('TYPE A2H4LV5GIZ1JFT\nMODEL_END\n'), 'ganache')
        self.assertEqual(inst.model_of('TYPE \namzn,ganache-mt8512-nand-mp\nMODEL_END\n'), 'ganache')
        self.assertIsNone(inst.model_of('TYPE \namzn,ganache-mt8512-nand-mp\n'))
        # 6.18's ganache tree also says amazon,brownie; its own names win, in any order
        self.assertEqual(inst.model_of('TYPE \namazon,brownie\namazon,ganache\nMODEL_END\n'), 'ganache')
        self.assertEqual(inst.model_of('TYPE A2U21SRK4QGSE1\namazon,ganache\nMODEL_END\n'), 'ganache')
        for brownie in ('TYPE A2U21SRK4QGSE1\n', 'TYPE \namazon,brownie\n', 'TYPE \namzn,brownie-mt8512-nand-mp\n'):
            self.assertEqual(inst.model_of(brownie + 'mediatek,mt8512\nMODEL_END\n'), 'brownie', brownie)
        for neither in ('TYPE \nmediatek,mt8512\n', 'TYPE AUNKNOWNID\n', 'TYPE \namazon,brownie2\n', 'TYPE \namzn,ganache\n'):
            self.assertIsNone(inst.model_of(neither + 'MODEL_END\n'), neither)

    def test_a_pins_file_loader_line_is_not_for_the_other_model(self):
        pins = os.path.join(self.tmp, 'pins.txt')
        with open(pins, 'w') as f:
            f.write('%s  uboot\n' % sha(UBOOT618))
        u = GanacheUnit(returned=True)
        i = self.make(u, pins=pins)
        i.a.expect_uboot_sha256 = None          # args() pins the given file; here only the pins file does
        i.model = 'ganache'
        i.vols = i.discover()
        self.assertTrue(i.uboot_pinned_ok())
        u.set_vol('uboot_b', UBOOT618)
        self.assertFalse(i.uboot_pinned_ok())
        i.model = 'brownie'
        self.assertTrue(i.uboot_pinned_ok())

    def test_the_backup_copy_of_the_loader_must_be_this_models(self):
        for copy_, ok in ((GUBOOT49, True), (UBOOT49, False)):
            u = GanacheUnit()
            u.torn.add('uboot_b')
            i = self.make(u)
            i.model, i.unit_id, i.uboot = 'ganache', unit_id(), b''
            d = os.path.join(self.backups, unit_id(), 'original')
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, 'uboot_b.img'), 'wb') as f:
                f.write(copy_)
            made = inst.make_uboot_618
            self.addCleanup(lambda m=made: setattr(inst, 'make_uboot_618', m))
            inst.make_uboot_618 = lambda raw, model='brownie': GUBOOT618 if (model, raw[:4096]) == ('ganache', GUBOOT49) else None
            with contextlib.redirect_stdout(io.StringIO()):
                if ok:
                    i.unit_loader()
                    self.assertEqual(i.uboot, GUBOOT618)
                else:
                    self.assertRaises(Fail, i.unit_loader)
            inst.make_uboot_618 = made

    def test_both_flash_chips_pass_on_both_models(self):
        for unit in (FakeUnit(chip=MICRON_CHIP), GanacheUnit(chip=GOOD_CHIP), GanacheUnit()):
            self.put_input('uboot', GUBOOT618 if unit.model_text == GANACHE_TREE else UBOOT618)
            self.put_input('fit', GFIT)
            self.quiet(unit, dry_run=True)
        self.put_input('uboot', GUBOOT618)
        u = GanacheUnit(chip='NAND_IDS 1c2c8\nPROBE_END\n')
        self.refused(u, 'different flash chip')
        self.assertEqual(self.vol_writes(u), [])

    def test_space_report_records_the_chip_that_was_read(self):
        u = GanacheUnit()
        self.quiet(u)
        self.assertIn('chip 342c', rt(os.path.join(self.backups, unit_id(), 'original', 'space-report.txt')))

    def test_rescue_text_names_the_clock_models_guide(self):
        u = GanacheUnit()
        u.fail_vol['boot_b'] = 'rc'
        _, err = self.refused(u, exc=Freeze)
        self.assertIn('docs/install-ganache.md', err)
        self.assertNotIn('install-brownie.md', err)


class GanacheConstants(unittest.TestCase):
    def load(self, *parts):
        spec_ = importlib.util.spec_from_file_location(parts[-1].replace('-', '_')[:-3], os.path.join(HERE, *parts))
        m = importlib.util.module_from_spec(spec_)
        spec_.loader.exec_module(m)
        return m

    def test_they_are_the_installers_and_the_image_builders(self):
        ig, build = self.load('install-ganache.py'), self.load('linux', 'build-ganache-image.py')
        self.assertEqual(inst.GANACHE_STANDARD_UBOOT_B_SHA256, ig.LOADERS['techo5b'][1])
        stock = inst.GANACHE_STOCK_A['8349']
        self.assertEqual(stock['uboot_a'][0], ig.STOCK['uboot.img'])
        self.assertEqual(stock['boot_a'][0], build.STOCK_BOOT_SHA256)
        self.assertEqual(stock['boot_a'][0], ig.STOCK['boot.img'])
        self.assertEqual(stock['system_a'][0], ig.STOCK['system.img'])
        self.assertEqual(list(inst.GANACHE_STOCK_A), ['6448', '8349'])
        self.assertEqual(inst.GANACHE_RELEASE_MIN, (1, 0, 114))

    @unittest.skipUnless(os.environ.get('TECHO5_GANACHE_UBOOT618'), 'set TECHO5_GANACHE_UBOOT618 to the clock model\'s 6.18 loader')
    def test_the_real_loader_fits_the_offsets(self):
        new = rb(os.environ['TECHO5_GANACHE_UBOOT618'])
        self.assertEqual(sha(new), inst.GANACHE_UBOOT_618_SHA256)
        at, was, now = inst.UBOOT_618_PATCH
        was, now = bytes.fromhex(was), bytes.fromhex(now)
        start, size = inst.GANACHE_UBOOT_PAYLOAD
        h = inst.GANACHE_UBOOT_HASH_AT
        self.assertEqual(new[at:at + len(now)], now)
        self.assertEqual(new[h:h + 32], hashlib.sha256(new[start:start + size]).digest())
        old = bytearray(new)
        old[at:at + len(was)] = was
        old[h:h + 32] = hashlib.sha256(bytes(old[start:start + size])).digest()
        self.assertEqual(sha(bytes(old)), inst.GANACHE_STANDARD_UBOOT_B_SHA256)
        self.assertEqual(inst.make_uboot_618(bytes(old), 'ganache'), new)


class GanacheLoader(unittest.TestCase):
    """The real make_uboot_618 for the clock model, on a made-up loader the size of the real one: the offsets are written out
    here, and no byte of it is Amazon's."""

    def test_the_6_18_loader_is_made_from_the_4_9_one(self):
        old = bytearray(fit(970752, 'made up'))
        was, now = bytes.fromhex('fd7bbfa9800700d0'), bytes.fromhex('20008052c0035fd6')
        old[0x14A2C:0x14A2C + 8] = was
        new = bytearray(old)
        new[0x14A2C:0x14A2C + 8] = now
        new[0xEC34C:0xEC34C + 32] = hashlib.sha256(bytes(new[0xCC:0xCC + 967160])).digest()
        old, new = bytes(old), bytes(new)
        saved = inst.GANACHE_STANDARD_UBOOT_B_SHA256, inst.GANACHE_UBOOT_618_SHA256
        self.addCleanup(lambda: (setattr(inst, 'GANACHE_STANDARD_UBOOT_B_SHA256', saved[0]),
                                 setattr(inst, 'GANACHE_UBOOT_618_SHA256', saved[1])))
        inst.GANACHE_STANDARD_UBOOT_B_SHA256, inst.GANACHE_UBOOT_618_SHA256 = sha(old), sha(new)
        for raw in (old, new):
            self.assertEqual(inst.make_uboot_618(raw.ljust(0xF8000, b'\xff'), 'ganache'), new)
            self.assertIsNone(inst.make_uboot_618(raw, 'brownie'))
        self.assertIsNone(inst.make_uboot_618(UBOOT49, 'ganache'))


class GanacheProbes(unittest.TestCase):
    """The two probes in a real shell, against a made-up /sys and /proc."""

    def run_probe(self, probe, files, links):
        with tempfile.TemporaryDirectory() as d:
            for path, data in files.items():
                p = d + path
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, 'wb') as f:
                    f.write(data)
            for path, target in links.items():
                os.makedirs(os.path.dirname(d + path), exist_ok=True)
                os.symlink(target, d + path)
            for root in ('/sys/', '/proc/'):
                probe = probe.replace(root, d + root)
            return subprocess.run(['sh', '-c', probe], stdout=subprocess.PIPE, check=True).stdout.decode()

    def test_the_model_probe(self):
        tree = {'/proc/device-tree/compatible': b'amzn,ganache-mt8512-nand-pvt\0mediatek,mt8512\0'}
        self.assertEqual(inst.model_of(self.run_probe(inst.MODEL_PROBE, tree, {})), 'ganache')
        typed = {'/proc/idme/device_type_id': b'A2H4LV5GIZ1JFT\0', '/proc/device-tree/compatible': b'mediatek,mt8512\0'}
        self.assertEqual(inst.model_of(self.run_probe(inst.MODEL_PROBE, typed, {})), 'ganache')
        plain = {'/proc/device-tree/compatible': b'amzn,brownie-mt8512-nand-pvt\0'}
        self.assertEqual(inst.model_of(self.run_probe(inst.MODEL_PROBE, plain, {})), 'brownie')

    def test_the_clock_probe(self):
        base = '/sys/bus/i2c/devices'
        files = {base + '/0-0030/frame': b'', base + '/0-0030/name': b'lp5036-frame\n', '/proc/modules': b't5_dsphold 16384 0 - Live\n'}
        links = {base + '/0-0031/driver': '../../drivers/lp50xx'}
        self.assertEqual(self.run_probe(inst.CLOCK_PROBE, files, links), GOOD_CLOCK)
        self.assertEqual(self.run_probe(inst.CLOCK_PROBE, {'/proc/modules': b'x_t5_dsphold 1\n'}, {}), 'CLOCK none none noframe nohold\n')


class HappyPath(Base):
    def test_standard_move(self):
        u = FakeUnit()
        before = self.snap(u)
        self.quiet(u)
        self.done_state(u)
        self.a_untouched(u, before)
        self.assertEqual(u.misc_writes, 0)
        self.assertFalse(u.hold)

    def test_volume_write_order_and_set(self):
        u = FakeUnit()
        self.quiet(u)
        self.assertEqual(self.vol_writes(u), ['uboot_b', 'system_b', 'boot_b'])
        self.assertTrue(set(self.vol_writes(u)) <= set(inst.MOVE_VOLS))
        self.assertFalse(set(self.vol_writes(u)) & inst.FORBIDDEN_VOLS)

    def test_gate_first_then_states_in_order(self):
        u = FakeUnit()
        self.quiet(u)
        self.assertEqual(u.writes[0], ('store', inst.GATE))
        self.assertEqual(u.gate_log, ['opened', 'preflight', 'backup', 'prepared', 'go', 'done'])
        first_vol = u.writes.index(('vol', 'uboot_b'))
        self.assertTrue(all(w == ('store', inst.GATE) or w[1].startswith(inst.WAYBACK) or w[1] in (inst.INTENT, inst.STEPS)
                            for w in u.writes[:first_vol] if w[0] == 'store'), 'only gate, way-back and intent before go')

    def test_records_order_row4(self):
        u = FakeUnit()
        self.quiet(u)
        st = [p for k, p in u.writes if k == 'store']
        order = [S + '/slots/b.meta', S + '/slot-volumes-618', S + '/slots/b.state', S + '/tries', S + '/active']
        idx = [st.index(p) for p in order]
        self.assertEqual(idx, sorted(idx))
        v = [w for w in u.writes]
        self.assertLess(v.index(('store', order[3])), v.index(('vol', 'boot_b')))
        self.assertLess(v.index(('vol', 'boot_b')), v.index(('store', order[4])))
        self.assertLess(v.index(('vol', 'system_b')), v.index(('store', order[0])))

    def test_meta_format_is_what_slotctl_reads(self):
        u = FakeUnit()
        self.quiet(u)
        m = kv_of(u.fs[S + '/slots/b.meta'].decode())
        self.assertEqual(set(m), {'release', 'key', 'min_kernel_abi', 'image_sha256', 'image_size', 'installed_at'})
        self.assertEqual(m['key'], 'arm64-brownie618')
        self.assertEqual(m['image_sha256'], sha(IMAGE618))
        self.assertEqual(m['image_size'], str(len(IMAGE618)))
        self.assertEqual(u.fs[S + '/tries'], b'0 healthy\n')       # init commits it; the installer wrote 0 b618
        self.assertEqual(u.fs[S + '/slots/b.state'], b'good\n')

    def test_system_b_holds_the_image_not_a_tree(self):
        u = FakeUnit()
        self.quiet(u)
        self.assertEqual(bytes(u.vols['system_b'][len(IMAGE618):]), b'\xff' * (SIZES['system_b'] - len(IMAGE618)))
        self.assertFalse(any('tar -xzf' in c or 'ubiupdatevol -t' in c or 'mount -t ubifs' in c for c in u.cmds))

    def test_way_back_set_on_unit_and_tree_list(self):
        u = FakeUnit()
        self.quiet(u)
        for f in inst.WAYBACK_FILES + ('SHA256SUMS',):
            self.assertIn('%s/%s' % (inst.WAYBACK, f), u.fs, f)
        self.assertEqual(u.fs[inst.WAYBACK + '/boot_b.img'], BOOT49)
        self.assertEqual(u.fs[inst.WAYBACK + '/uboot_b.img'], UBOOT49)
        self.assertEqual(u.fs[inst.WAYBACK + '/system_b-payload.sqfs'], PAYLOAD)
        tl = u.fs[inst.WAYBACK + '/tree.list'].decode()
        self.assertIn('  sbin/init', tl)
        self.assertIn(sha(b'init'), tl)
        sums = u.fs[inst.WAYBACK + '/SHA256SUMS'].decode()
        self.assertIn(sha(u.fs[inst.WAYBACK + '/tree.list']) + '  tree.list', sums)

    def test_backup_split_and_immutable(self):
        u = FakeUnit()
        old = {n: bytes(u.vols[n]) for n in inst.WRITE_VOLS}
        self.quiet(u)
        self.assertEqual(os.listdir(self.backups), [unit_id()])
        root = os.path.join(self.backups, unit_id())
        self.assertEqual(sorted(os.listdir(root)), ['known_hosts', 'original'])
        b = os.path.join(root, 'original')
        for n in inst.WRITE_VOLS:
            self.assertEqual(rb(os.path.join(b, n + '.img')), old[n])
        for f in inst.WAYBACK_FILES + ('SHA256SUMS',):
            self.assertTrue(os.path.exists(os.path.join(b, 'recovery-b', f)), f)
        self.assertEqual(rb(os.path.join(b, 'recovery-b', 'boot_b.img')), BOOT49)
        self.assertEqual(rb(os.path.join(b, 'recovery-b', 'system_b-payload.sqfs')), PAYLOAD)
        rec = json.loads(rt(os.path.join(b, 'move-record.json')))
        self.assertEqual(rec['s49'], 40000 * 1024)
        self.assertEqual(rec['kind'], 'standard')
        self.assertIn('userdata', rt(os.path.join(b, 'space-report.txt')))
        sums = rt(os.path.join(b, 'SHA256SUMS'))
        self.assertIn('recovery-b/tree.list', sums)
        for dp, _, fs in os.walk(b):
            for f in fs:
                self.assertEqual(os.stat(os.path.join(dp, f)).st_mode & 0o777, 0o400, f)
        self.assertNotIn('X000TESTSERIAL00', ' '.join(os.listdir(root)))
        self.assertRegex(os.listdir(self.backups)[0], r'^dot4-[0-9a-f]{12}$')

    def test_backup_before_first_volume_write(self):
        u = FakeUnit()
        seen = []

        def spy(unit, cmd):
            if 'ubiupdatevol' in cmd and not seen:
                seen.append(sorted(os.listdir(os.path.join(self.backups, unit_id(), 'original'))))
        u.hooks.append(spy)
        self.quiet(u)
        self.assertIn('SHA256SUMS', seen[0])
        self.assertIn('recovery-b', seen[0])

    def test_every_write_is_read_back_and_shielded(self):
        u = FakeUnit()
        self.quiet(u)
        n = len(u.cmds)
        reads = [c for c in u.cmds if 'mkfifo' in c]
        self.assertGreaterEqual(len(reads), 2 * 3)    # full reads of the three volumes at least
        writes = [c for c in u.cmds if c.startswith(LOCK_CMD)]
        self.assertTrue(writes and n > len(writes))

    def test_dry_run_writes_nothing(self):
        u = FakeUnit()
        self.quiet(u, dry_run=True)
        self.assertEqual(u.writes, [])
        self.assertFalse(os.path.exists(self.backups))
        self.assertEqual(u.running, '49')

    def test_dry_run_still_refuses(self):
        u = FakeUnit(chip='NAND_IDS 1c2c8\nPROBE_END\n')
        self.refused(u, 'different flash chip', dry_run=True)

    def test_space_report_line_has_no_identity(self):
        u = FakeUnit()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.run_inst(u)
        line = [ln for ln in out.getvalue().splitlines() if 'space report' in ln][0]
        self.assertRegex(line, r'userdata \d+ KiB, available \d+ KiB, used49 \d+ KiB \(du\), chip 335c2')
        self.assertNotIn('X000', out.getvalue())

    def test_interrupt_ignored_during_writes(self):
        u = FakeUnit()
        seen = []

        def spy(unit, cmd):
            if cmd.startswith(LOCK_CMD) and 'ubiupdatevol' in cmd:
                seen.append(signal.getsignal(signal.SIGINT))
        u.hooks.append(spy)
        self.quiet(u)
        self.assertTrue(seen and all(x == signal.SIG_IGN for x in seen))


class ChipGate(Base):
    def v(self, body):
        return inst.chip_verdict(body + 'PROBE_END\n')

    def test_supported_and_others(self):
        self.assertTrue(self.v('NAND_IDS 335c2\n')[0])
        for bad in ('NAND_IDS 1c2c8\n', 'NAND_IDS \n', 'NAND_IDS 335c2 335c2\n', 'NAND_IDS 0x335c2\n', 'NAND_IDS 335C2\n',
                    'NAND_IDS 335c2\nNAND_IDS 335c2\n', 'NAND_IDS 335c2\nNAND_IDS 1c2c8\n', ''):
            self.assertFalse(self.v(bad)[0], bad)
        self.assertFalse(inst.chip_verdict('NAND_IDS 335c2\n')[0])
        self.assertFalse(inst.chip_verdict('MX35LF4G24AD detected\nnand id: c2 35 03\nPROBE_END\n')[0])

    def test_installer_refuses_other_chip_before_any_write(self):
        for chip in ('NAND_IDS 1c2c8\nPROBE_END\n', 'PROBE_END\n'):
            u = FakeUnit(chip=chip)
            self.refused(u)
            self.assertEqual(self.vol_writes(u), [])
            self.gate_gone(u)


class Pins(Base):
    def test_unpinned_or_wrong_pin_refused_without_contact(self):
        u = FakeUnit()
        self.refused(u, 'is not the pinned file', expect_fit_sha256='0' * 64)
        self.assertEqual(u.cmds, [])

    def test_tarball_is_not_a_root_filesystem(self):
        with open(self.paths['rootfs'], 'wb') as f:
            f.write(b'\x1f\x8b' + b'0' * 5000)
        self.pins['rootfs'] = sha(rb(self.paths['rootfs']))
        self.refused(FakeUnit(), 'not a SquashFS image', expect_rootfs_sha256=self.pins['rootfs'])

    def test_image_checks(self):
        for bad, text in ((b'', 'empty'), (b'hsqs' + b'\0' * 100, 'superblock'), (sqfs(3000, 'x') + b'etc/techo5-payload', None)):
            if text:
                with self.assertRaises(Fail):
                    inst.check_rootfs_image(bad, 1 << 20)
        with self.assertRaises(Fail):
            inst.check_rootfs_image(sqfs(5000, 'a'), 4000)
        with self.assertRaises(Fail):
            inst.check_rootfs_image(sqfs(5000, 'etc/techo5-payload'), 1 << 20)

    def test_image_too_big_for_system_b(self):
        big = sqfs(SIZES['system_b'] + 100, 'big')
        with open(self.paths['rootfs'], 'wb') as f:
            f.write(big)
        self.refused(FakeUnit(), 'system_b holds at most', expect_rootfs_sha256=sha(big))

    def test_one_file_without_the_other_is_refused(self):
        for name in ('kernel_fit', 'rootfs'):
            u = FakeUnit()
            i = self.make(u)
            setattr(i.a, name, None)
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(Fail) as cm:
                i.go()
            self.assertIn('together', str(cm.exception))
            self.assertEqual(u.cmds, [])

    def test_release_name_checked(self):
        self.refused(FakeUnit(), 'release name', rootfs_release='bad name!')


class Images(Base):
    def test_the_length_of_an_image_takes_the_fill_in(self):
        ff = b'\xff' * 3000
        for n, image, want in ((4096, fit(4096, 'x'), 4096), (5000, fit(5000, 'x'), 5000), (5000, fit(5000, 'x') + b'\0' * 3192, 8192),
                               (4090, fit(4090, 'x') + b'\0' * 6, 4096)):
            u = FakeUnit()
            u.vols['boot_b'] = bytearray((image + ff * 20)[:SIZES['boot_b']].ljust(SIZES['boot_b'], b'\xff'))
            i = self.make(u)
            v = i.discover()['boot_b']
            self.assertEqual(i.image_length(v), want, n)
            self.assertTrue(i.ff_tail(v, want))
        u.vols['boot_b'][:4] = b'none'
        self.assertIsNone(i.image_length(v))

    def test_data_behind_the_fill_is_refused(self):
        u = FakeUnit()
        u.vols['uboot_b'][4100] = 0
        self.refused(u, 'not a loader image')

    def loader(self):
        """Made-up loaders related as the real ones are."""
        n, (at, old, new), (start, size) = 6000, (0x80, '0011223344556677', '8899aabbccddeeff'), (0x40, 5000)
        b = bytearray(fit(n, 'U49').ljust(8192, b'\0'))
        b[at:at + 8] = bytes.fromhex(old)
        b[5500:5532] = hashlib.sha256(bytes(b[start:start + size])).digest()
        c = bytearray(b)
        c[at:at + 8] = bytes.fromhex(new)
        c[5500:5532] = hashlib.sha256(bytes(c[start:start + size])).digest()
        for k, v in (('UBOOT_618_PATCH', (at, old, new)), ('UBOOT_PAYLOAD', (start, size)), ('UBOOT_HASH_AT', 5500),
                     ('STANDARD_UBOOT_B_SHA256', sha(bytes(b))), ('UBOOT_618_SHA256', sha(bytes(c)))):
            self.addCleanup(setattr, inst, k, getattr(inst, k))
            setattr(inst, k, v)
        return bytes(b), bytes(c)

    def test_the_new_loader_is_made_from_the_old_one(self):
        old, new = self.loader()
        for raw in (old, old + b'\xff' * 9000, new, new + b'\xff' * 9000):
            self.assertEqual(inst.make_uboot_618(raw), new)
        for raw in (b'', b'\xff' * 9000, old[:4000], old[:200] + b'x' + old[201:]):
            self.assertIsNone(inst.make_uboot_618(raw))
        inst.UBOOT_618_SHA256 = '0' * 64
        with self.assertRaises(Fail):
            inst.make_uboot_618(old)


class PreflightRefusals(Base):
    def check(self, mutate, text, **kw):
        u = FakeUnit(**kw.pop('unit_kw', {}))
        mutate(u)
        self.refused(u, text, **kw)
        self.assertEqual(self.vol_writes(u), [], text)
        self.assertEqual(u.misc_writes, 0)
        self.gate_gone(u)
        self.assertFalse(os.path.exists(os.path.join(self.backups, unit_id())) and os.listdir(self.backups) and
                         os.path.exists(os.path.join(self.backups, unit_id(), 'original')))
        return u

    def test_not_4_9(self):
        u = FakeUnit()
        u.running = '618'
        self.refused(u, 'runs 6.18')
        self.assertEqual(u.writes, [])

    def test_store_missing(self):
        u = FakeUnit()
        u.store_bound = False
        self.refused(u, 'not there')
        self.assertEqual(u.writes, [])

    def test_unknown_misc_variants(self):
        for a, b in ((0xBE, 0x00), (0xBE, 0xBE), (0xBF, 0xBF), (0x8F, 0xBF), (0xBE, 0x8E), (0xBE, 0xFF)):
            self.check(lambda u: u.vols['misc'].__setitem__(slice(0, inst.MISC_BYTES), misc_record(a, b)), 'misc')

    def test_misc_bad_magic_or_both_ok(self):
        u = FakeUnit()
        m = bytearray(misc_record())
        m[0x360] = 1
        u.vols['misc'][:] = m
        self.refused(u, 'misc')
        for b in inst.MISC_B_STANDARD:
            u = FakeUnit()
            u.vols['misc'][:] = misc_record(0xBE, b)
            self.quiet(u)
            self.done_state(u)

    def test_old_marker_never_cleared(self):
        u = self.check(lambda u: u.fs.__setitem__(S + '/slot-volumes', b'system_b\n'), 'is not in use there')
        self.assertIn(S + '/slot-volumes', u.fs)

    def test_inplace_pending(self):
        self.check(lambda u: u.fs.__setitem__(inst.INPLACE_PENDING, b'x'), 'inplace')

    def test_record_states(self):
        self.check(lambda u: u.fs.__setitem__(S + '/active', b'b\n'), 'waits for a restart')
        self.check(lambda u: u.fs.__setitem__(S + '/slots/a.state', b'bad\n'), 'active a')
        self.check(lambda u: u.fs.__setitem__(S + '/tries', b'1 healthy\n'), 'tries')

    def test_return_phase(self):
        u = FakeUnit()
        u.fs[inst.PHASE] = b'armed\n'
        self.refused(u, 'return phase')
        self.assertEqual(u.writes, [])

    def test_foreign_gate_kept(self):
        u = FakeUnit()
        u.fs[inst.GATE] = b'id=zz\nowner=echod\ndirection=return\nstate=active\n'
        self.refused(u, 'not this installer')
        self.assertIn(inst.GATE, u.fs)
        self.assertEqual(u.writes, [])

    def test_update_lock_held(self):
        u = FakeUnit()
        u.lock_busy = True
        self.refused(u, 'another writer holds the update lock')
        self.assertEqual(u.writes, [])
        self.assertFalse(u.has(inst.GATE))

    def test_stock_a_checks(self):
        u = self.check(lambda u: u.vols['boot_a'].__setitem__(slice(0, 8), b'hacked__'), 'not the stock')
        u = self.check(lambda u: u.vols['system_a'].__setitem__(100, 0), 'not the stock')
        inst.STOCK_A.clear()
        self.check(lambda u: None, 'build this installer knows')

    def test_gate_release_required(self):
        inst.GATE_RELEASE_MIN = None
        self.check(lambda u: None, 'honors the update lock')
        inst.GATE_RELEASE_MIN = (1, 0, 0)
        self.check(lambda u: u.fs.__setitem__('/etc/techo5-release', b'techo5-brownie v0.9.9 (17b122e)\n'), 'older')
        self.check(lambda u: u.fs.__setitem__('/etc/techo5-release', b'garbage\n'), 'older')

    def test_release_line_is_the_real_one(self):
        # build-dot-rootfs.py's line, as a unit shows it
        src = open(os.path.join(HERE, 'linux', 'build-dot-rootfs.py'), encoding='utf-8').read()
        self.assertIn("'--release', '%s %s (%s)' % (", src)
        inst.GATE_RELEASE_MIN = (1, 0, 109)
        self.check(lambda u: u.fs.__setitem__('/etc/techo5-release', b'techo5-brownie v1.0.108 (17b122e)\n'), 'older')
        self.check(lambda u: u.fs.__setitem__('/etc/techo5-release', b'techo5-cannoli v1.0.109 (17b122e)\n'), 'older')
        # a new enough one passes this check and stops at the next
        def new(u):
            u.fs['/etc/techo5-release'] = b'techo5-brownie v1.0.109 (17b122e)\n'
            u.chips = 'CHIPS\n'
        self.check(new, 'audio chips')

    def test_other_audio_chips_stay_on_49(self):
        for chips in ('CHIPS max98396 tlv320adc5140', 'CHIPS tas5805m', 'CHIPS tas5805m es7210', 'CHIPS', ''):
            self.check(lambda u: setattr(u, 'chips', chips), 'audio chips')

    def test_layout_checks(self):
        self.check(lambda u: u.set_vol('boot_b', b'junk' * 100), 'boot_b')
        self.check(lambda u: u.vols['boot_b'].__setitem__(9000, 7), 'boot_b')
        self.check(lambda u: u.set_vol('uboot_b', fit(2000, 'U61')), 'standard 4.9 loader')
        self.check(lambda u: u.set_vol('system_b', b'x' * 100), 'payload')
        self.check(lambda u: u.vols['system_b'].__setitem__(20000, 7), 'payload')

    def test_config_missing(self):
        self.check(lambda u: setattr(u, 'config_ok', False), 'modules, firmware')

    def test_afe_bootmode_reserve_volumes(self):
        self.check(lambda u: u.fs.pop(S + '/audio-algorithms/AFE.cfg'), 'AFE.cfg')
        self.check(lambda u: setattr(u, 'bootmode', 'BOOTMODE_IS_3'), 'bootmode')
        self.check(lambda u: u.reserve.__setitem__('/dev/mtd3', '00414242'), 'boot-control magic')
        self.check(lambda u: u.reserve.__setitem__('/dev/mtd1', None), 'reserve')

    def test_not_booted_slot_a(self):
        u = FakeUnit()
        u.fs.pop(S + '/slots/a/sbin/init')
        self.quiet(u)             # the tree is only judged in returned-49
        self.done_state(u)

    def test_space_checks(self):
        self.check(lambda u: setattr(u, 'avail_kb', 5000), 'not enough free space')

    def test_unhealthy_storage_freezes_with_gate_kept(self):
        u = FakeUnit()
        u.dmesg = GOOD_DMESG + SELF_LINE + '\n'
        self.refused(u, 'storage not healthy', exc=Freeze)
        self.assertEqual(self.vol_writes(u), [])
        self.assertTrue(u.has(inst.GATE))      # a freeze keeps the gate

    def test_worn_blocks_are_a_plain_no(self):
        for dry in (True, False):
            with self.subTest(dry=dry):
                u = FakeUnit()
                u.bad_peb = '58'
                out = io.StringIO()
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(out):
                    with self.assertRaises(Fail) as e:
                        self.run_inst(u, dry_run=dry)
                self.assertNotIsInstance(e.exception, Freeze)
                self.assertIn('worn bad blocks (58)', str(e.exception))
                self.assertNotIn('FREEZE', str(e.exception) + out.getvalue())
                self.assertEqual(self.vol_writes(u), [])
                self.assertFalse(u.has(inst.GATE))
        u = FakeUnit()          # a count that cannot be read still freezes
        u.bad_peb = ''
        self.refused(u, 'storage not healthy', exc=Freeze)
        u = FakeUnit()          # worn blocks and storage errors as well still freeze
        u.bad_peb, u.dmesg = '58', GOOD_DMESG + (SELF_LINE + '\n') * 2
        self.refused(u, 'storage not healthy', exc=Freeze)

    def test_hold_removed_even_when_tar_is_empty(self):
        u = FakeUnit()
        u.tarball = b''
        self.refused(u, 'empty')
        self.assertFalse(u.hold)
        self.gate_gone(u)
        self.assertEqual(os.listdir(os.path.join(self.backups, unit_id())), ['known_hosts'])

    def test_echod_that_stops_late_is_waited_for(self):
        u = FakeUnit()
        u.echod_lingers = inst.ECHOD_STOP_SECONDS
        self.quiet(u)
        self.done_state(u)
        self.assertEqual(u.echod_asked, inst.ECHOD_STOP_SECONDS + 1)
        self.assertFalse(u.hold)

    def test_echod_that_never_stops_is_refused(self):
        u = FakeUnit()
        u.echod_lingers = 10 ** 6
        self.refused(u, 'echod did not stop')
        self.assertEqual(u.echod_asked, inst.ECHOD_STOP_SECONDS + 1)
        self.assertFalse(u.hold)
        self.assertFalse([c for c in u.cmds if 'tar -czf' in c])
        self.assert_no_unit_writes(u)
        self.gate_gone(u)

    def test_failed_backup_leaves_no_partial_set_and_releases_gate(self):
        u = FakeUnit()
        u.tarball = make_settings_tar(files=('x/y',))
        self.refused(u, 'settings/store archive')
        self.gate_gone(u)
        self.assertNotIn('original', os.listdir(os.path.join(self.backups, unit_id())))
        self.assertEqual([w for w in u.writes if w[0] == 'vol'], [])
        self.assertFalse(u.has(inst.WAYBACK))


class StalePlumbing(Base):
    def test_every_member_of_l_refused_in_standard(self):
        for m in inst.L_MEMBERS:
            if m == 'migrating-618':
                continue
            u = FakeUnit()
            u.fs['%s/%s' % (S, m)] = b'x'
            u.fs['%s/%s/f' % (S, m)] = b'x'
            self.refused(u, 'stale 6.18 records')
            self.assertEqual(self.vol_writes(u), [], m)
            self.assertTrue(u.has('%s/%s' % (S, m)), 'refused, not removed: ' + m)

    def test_reset_removes_after_backup_verifies(self):
        u = FakeUnit()
        for m in ('slots/a.img', 'update-618/txn', 'b.progress', 'return-49-mode', 'way-back-4.9/x'):
            u.fs['%s/%s' % (S, m)] = b'x'
        self.quiet(u, reset_stale_618=True)
        self.done_state(u)
        for m in ('slots/a.img', 'update-618', 'b.progress', 'return-49-mode'):
            self.assertFalse(u.has('%s/%s' % (S, m)), m)
        rm = [i for i, w in enumerate(u.writes) if w[0] == 'rm']
        self.assertTrue(rm)
        self.assertTrue(os.path.exists(os.path.join(self.backups, unit_id(), 'original', 'SHA256SUMS')))

    def test_leftover_of_an_earlier_move_refused(self):
        u = FakeUnit()
        u.fs[inst.MOVE_DIR + '/steps'] = b'1 done\n'
        self.refused(u, 'stale')

    def test_new_marker_alone_is_stale_in_standard(self):
        u = FakeUnit()
        u.fs[inst.MARKER_618] = b'system_b\n'
        self.refused(u, 'slot-volumes-618')


def make_original(base, uid):
    d = os.path.join(base, uid, 'original')
    os.makedirs(d)
    with open(os.path.join(d, 'SHA256SUMS'), 'w') as f:
        f.write('# the first install\n')
    return d


class ReturnedState(Base):
    def setUp(self):
        super().setUp()
        self.orig = make_original(self.backups, unit_id())

    def test_returned_49_move(self):
        u = FakeUnit(returned=True)
        before = self.snap(u)
        old_w = dict((k, v) for k, v in u.fs.items() if k.startswith(inst.WAYBACK))
        self.quiet(u, choose_618=True)
        self.done_state(u)
        self.assertNotIn('uboot_b', self.vol_writes(u))          # the loader is already the pinned one
        self.assertEqual(self.vol_writes(u), ['system_b', 'boot_b'])
        self.assertFalse(u.has(S + '/chose-4.9'))
        self.assertFalse(u.has(inst.WAYBACK_NEXT))
        self.assertEqual(u.fs[inst.WAYBACK + '/boot_b.img'], BOOT49)
        self.a_untouched(u, before)
        self.assertTrue(u.misc_writes == 0)
        self.assertIn('set-2', os.listdir(os.path.join(self.backups, unit_id())))
        self.assertEqual(rt(os.path.join(self.orig, 'SHA256SUMS')), '# the first install\n')

    def test_old_w_kept_beside_the_new_one_until_the_end(self):
        u = FakeUnit(returned=True)
        seen = []

        def spy(unit, cmd):
            if 'ubiupdatevol' in cmd and 'boot_b' in cmd or cmd.startswith(LOCK_CMD) and 'ubiupdatevol' in cmd:
                seen.append((unit.has(inst.WAYBACK), unit.has(inst.WAYBACK_NEXT)))
        u.hooks.append(spy)
        self.quiet(u, choose_618=True)
        self.assertTrue(seen and all(s == (True, True) for s in seen))

    def test_needs_choose_618_and_the_flag_is_for_returned_units_only(self):
        self.refused(FakeUnit(returned=True), '--choose-618')
        self.refused(FakeUnit(), 'went back', choose_618=True)

    def test_yes_does_not_answer_the_typed_choice(self):
        i = self.make(FakeUnit(returned=True))          # --yes without --choose-618
        i.kind = 'returned-49'
        with self.assertRaises(Fail) as cm:
            i.confirm()
        self.assertIn('CHOOSE-6.18', str(cm.exception))

    def test_refusals(self):
        def chk(mutate, text):
            u = FakeUnit(returned=True)
            mutate(u)
            self.refused(u, text, choose_618=True)
            self.assertEqual(self.vol_writes(u), [], text)
        chk(lambda u: u.set_vol('uboot_b', UBOOT49), 'pinned 6.18 loader')
        chk(lambda u: u.fs.pop(inst.WAYBACK + '/SHA256SUMS'), 'way-back-4.9')
        chk(lambda u: u.fs.__setitem__(inst.WAYBACK + '/boot_b.img', b'tampered'), 'checksum')
        chk(lambda u: u.set_vol('system_b', sqfs(2000, 'other')), 'payload')
        chk(lambda u: u.fs.pop(S + '/slots/a/sbin/init'), 'valid 4.9 tree')
        chk(lambda u: u.fs.__setitem__(S + '/slot-volumes-618', b'system_b\n'), 'stale')
        chk(lambda u: u.fs.__setitem__(S + '/update-618/txn', b'x'), 'stale')
        chk(lambda u: u.fs.__setitem__(S + '/slots/a.img', b'x'), 'stale')
        chk(lambda u: u.fs.__setitem__(S + '/slot-volumes', b'x'), 'is not in use there')

    def test_original_backup_must_exist(self):
        import shutil
        shutil.rmtree(self.orig)
        self.refused(FakeUnit(returned=True), 'original backup', choose_618=True)

    def test_w_is_not_stale_in_returned_but_is_in_standard(self):
        u = FakeUnit(returned=True)
        self.quiet(u, choose_618=True)
        self.done_state(u)
        u = FakeUnit()
        u.fs[inst.WAYBACK + '/x'] = b'x'
        self.refused(u, 'way-back-4.9')

    def test_finish_choice_resumes_after_step_7(self):
        u = FakeUnit(returned=True)
        i = self.make(u, choose_618=True)
        i.step9 = lambda: (_ for _ in ()).throw(PowerCut())
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(PowerCut):
                i.go()
        self.assertTrue(u.has(S + '/chose-4.9'))
        self.assertEqual(u.running, '618')
        self.quiet(u, choose_618=True, finish_choice=True)
        self.done_state(u)
        self.assertFalse(u.has(S + '/chose-4.9'))


class OneSlot(Base):
    """A unit whose updates from Home Assistant left a second slot in use (5.0)."""

    def steps(self, u):
        return [n for k, n in u.writes if k == 'slot']

    def test_running_slot_b_moves_to_a_and_on_to_6_18(self):
        u = FakeUnit().second_slot()
        run = u.tree('b')
        before = self.snap(u)
        i, _ = self.quiet(u)
        self.assertEqual(self.steps(u), ['move', 'drop-b'])
        self.assertEqual(u.tree('a'), run)          # the version that ran, not the older one slot a held
        self.assertEqual(u.tree('b'), {})
        self.done_state(u)
        self.a_untouched(u, before)
        kinds = [k for k, n in u.writes]
        self.assertLess(max(n for n, k in enumerate(kinds) if k == 'slot'), kinds.index('vol'))
        self.assertIn(b'init2'.hex(), json.dumps({k: v.hex() for k, v in u.tree('a').items()}))

    def test_slot_a_running_drops_b_without_a_restart(self):
        for st in (b'good\n', b'bad\n', b'installing\n', b'trial 2\n', None):
            u = FakeUnit().second_slot('a', b_state=st)
            run = u.tree('a')
            self.quiet(u, one_slot=True)
            self.assertEqual(self.steps(u), ['drop-b'], st)
            self.assertEqual((u.boots, u.tree('a'), u.tree('b')), (1, run, {}))
            self.assertNotIn(S + '/slots/b.state', u.fs)
            self.gate_gone(u)

    def test_one_slot_only_leaves_the_volumes_alone(self):
        u = FakeUnit().second_slot()
        before = self.snap(u)
        self.quiet(u, one_slot=True)
        self.assertEqual({n: bytes(v) for n, v in u.vols.items()}, before)
        self.assertEqual((u.running, u.slot, u.boots, u.fs[S + '/active'], u.fs[S + '/slots/a.state']), ('49', 'a', 2, b'a\n', b'good\n'))
        self.gate_gone(u)
        self.assertFalse(u.has(inst.WAYBACK))
        n = len(u.writes)
        self.quiet(u, one_slot=True)                # again: nothing left to do but the gate
        self.assertEqual({w[0] for w in u.writes[n:]}, {'store', 'rm'})
        self.quiet(u)
        self.done_state(u)

    def test_a_unit_that_went_back_too(self):
        u = FakeUnit(returned=True).second_slot()
        make_original(self.backups, unit_id())
        self.quiet(u, one_slot=True)
        self.assertEqual((u.slot, u.tree('b')), ('a', {}))
        self.assertTrue(u.has(S + '/chose-4.9'))

    def test_dry_run_says_so_and_writes_nothing(self):
        u = FakeUnit().second_slot()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.run_inst(u, dry_run=True)
        self.assertIn('--one-slot', out.getvalue())
        self.assertEqual(u.writes, [])

    def test_refused_units_keep_both_slots(self):
        def chk(text, exc=Fail, **attrs):
            u = FakeUnit().second_slot()
            for k, v in attrs.items():
                setattr(u, k, v)
            fs = {k: v for k, v in u.fs.items()}
            self.refused(u, text, exc=exc)
            self.assertEqual(self.steps(u), [], text)
            self.assertEqual({k: v for k, v in u.fs.items() if k != inst.GATE}, fs)
        chk('audio chips', chips='CHIPS\n')
        chk('different flash chip', chip='NAND_IDS 1234\nPROBE_END\n')
        chk('volume of its own', slot_b_mount=True)
        chk('waits for a restart', slot='a')
        chk('storage not healthy', exc=Freeze, dmesg=GOOD_DMESG + SELF_LINE + '\n')
        chk('worn bad blocks', bad_peb='1')
        u = FakeUnit().second_slot()
        u.fs['/etc/techo5-release'] = b'techo5-brownie v0.9.9 (17b122e)\n'
        self.refused(u, 'older')
        for a, b in ((b'good\n', b'trial 1\n'), (b'good\n', b'bad\n')):
            u = FakeUnit().second_slot('b', a, b)
            self.refused(u, 'active a')
            self.assertEqual(self.steps(u), [])

    def test_a_copy_that_differs_is_never_started(self):
        u = FakeUnit().second_slot()
        u.damage_copy = True
        self.refused(u, 'not the same')
        self.assertEqual((u.fs[S + '/active'], u.fs[S + '/slots/b.state'], u.boots), (b'b\n', b'good\n', 1))
        self.assertNotIn(S + '/slots/a.state', u.fs)
        self.gate_gone(u)
        u.damage_copy = False
        self.quiet(u)
        self.done_state(u)

    def test_a_bad_start_goes_back_to_b(self):
        u = FakeUnit().second_slot()
        u.bad_a = True
        run = u.tree('b')
        self.refused(u, 'did not settle')
        self.assertEqual((u.slot, u.fs[S + '/active'], u.tree('b')), ('b', b'b\n', run))
        self.assertNotIn('drop-b', self.steps(u))
        self.assertEqual(self.vol_writes(u), [])

    def test_a_cut_at_every_write_boots_and_a_rerun_finishes(self):
        clean = FakeUnit().second_slot()
        self.quiet(clean, one_slot=True)
        for n in range(1, clean.nwrites + 1):
            for how, at in (('before', None), ('torn', 'empty'), ('torn', 'copy'), ('torn', 'state'), ('after', None)):
                u = FakeUnit().second_slot()
                run = u.tree('b')
                u.cut, u.torn_at = (n, how), at
                with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(PowerCut):
                    self.run_inst(u, one_slot=True)
                u.cut = None
                u.power_cycle()                     # asserts that a slot boots
                self.assertEqual(u.tree(u.slot), run, (n, how))
                self.quiet(u, one_slot=True)
                self.assertEqual((u.slot, u.tree('a'), u.tree('b')), ('a', run, {}), (n, how))
                self.gate_gone(u)

    def test_a_second_run_cannot_remove_what_the_first_one_started(self):
        # run A is held just before its slot write while run B resumes the same gate and finishes
        for script in (inst.MOVE_B_TO_A,):
            u = FakeUnit().second_slot()
            want = u.tree('b')
            one = self.make(u, one_slot=True)
            real, done = one.locked, []

            def held(s, *a, **k):
                if s == script and not done:
                    done.append(1)
                    two = self.make(u, one_slot=True)
                    two.release_inner = lambda *a: None     # B still holds the gate when A's write gets the lock
                    two.go()
                return real(s, *a, **k)
            one.locked = held
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(Fail):
                one.go()
            self.assertTrue(done)
            self.assertEqual((u.slot, u.tree('a'), u.fs[S + '/active'], u.fs[S + '/slots/a.state']), ('a', want, b'a\n', b'good\n'))
            self.quiet(u)
            self.done_state(u)

    def race(self, u, when, start_second):
        """Run A, with a whole run B (its exit included) started just before (or after) A's MOVE_B_TO_A."""
        a, seen = self.make(u, one_slot=True), []
        real = a.locked

        def locked(s, *x, **k):
            if s != inst.MOVE_B_TO_A or seen:
                return real(s, *x, **k)
            seen.append(1)
            if when == 'before':
                start_second()
                return real(s, *x, **k)
            rc = real(s, *x, **k)
            start_second()
            return rc
        a.locked = locked
        err = None
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            try:
                a.go()
            except Fail as e:
                err = e
        self.assertTrue(seen)
        return err

    def test_a_contender_after_the_trial_is_set_keeps_the_gate(self):
        u = FakeUnit().second_slot()
        run = u.tree('b')

        def second():
            self.assertEqual(u.fs[S + '/slots/a.state'], b'trial 2\n')
            self.refused(u, 'waits for a restart', one_slot=True)
            self.assertTrue(u.has(inst.GATE))
        err = self.race(u, 'after', second)
        self.assertIsNotNone(err)                       # the older run lost the gate: it may not remove slot b
        self.assertTrue(u.has(inst.GATE))
        self.assertEqual(u.tree('b'), run)
        if u.slot == 'b':
            u.power_cycle()
        self.quiet(u, one_slot=True)
        self.assertEqual((u.slot, u.tree('a'), u.tree('b')), ('a', run, {}))
        self.gate_gone(u)

    def test_the_older_of_two_runs_cannot_write_or_drop_the_gate(self):
        u = FakeUnit().second_slot()
        run = u.tree('b')
        b = self.make(u, one_slot=True)

        def second():                                   # B has taken the gate and passed its checks, and waits
            b.load_inputs()
            b.connect_checks()
            b.load_gate_ours()
            b.take_gate()
        err = self.race(u, 'before', second)
        self.assertIn('gate on the unit is not in the state', str(err))
        self.assertEqual((self.steps(u), u.slot, u.boots), ([], 'b', 1))
        self.assertEqual(kv_of(u.fs[inst.GATE].decode())['id'], b.mid)      # A left B's gate alone
        with contextlib.redirect_stdout(io.StringIO()):
            b.preflight(spare_ok=True)
            b.one_slot()
            b.release_inner()
        self.assertEqual((u.slot, u.tree('a'), u.tree('b')), ('a', run, {}))
        self.gate_gone(u)

    def test_release_gate_waits_for_the_trial(self):
        u = FakeUnit().second_slot()
        u.cut = (2, 'after')                            # the gate, then the whole move to a; the power goes before the restart
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(PowerCut):
            self.run_inst(u, one_slot=True)
        u.cut = None
        self.assertEqual(u.fs[S + '/slots/a.state'], b'trial 2\n')
        self.refused(u, 'the gate stays', release_gate=True)
        self.assertTrue(u.has(inst.GATE))
        u.power_cycle()
        self.quiet(u, release_gate=True)
        self.gate_gone(u)

    def test_a_takeover_that_waits_out_the_lock_leaves_the_gate(self):
        for kw in ({'one_slot': True}, {}):
            u = FakeUnit().second_slot()
            run = u.tree('b')

            def second():
                # B asks for the lock while A's move holds it and gives up; A's move then ends, before B's clean-up
                b = self.make(u, **kw)
                real = b.locked

                def locked(s, *x, **k):
                    if 'taking over' in x[0]:
                        b.locked = real
                        inst.fail('another writer holds the update lock on the unit; nothing was written')
                    return real(s, *x, **k)
                b.locked = locked
                with self.assertRaises(Fail) as cm:
                    b.go()
                self.assertIn('holds the update lock', str(cm.exception))
                self.assertTrue(u.has(inst.GATE))
            self.assertIsNone(self.race(u, 'after', second))        # A keeps its gate and finishes
            self.assertEqual((u.slot, u.tree('a'), u.tree('b')), ('a', run, {}))
            self.gate_gone(u)

    def test_one_slot_leaves_a_later_stage_alone(self):
        for state in ('backup', 'prepared', 'go'):
            u = FakeUnit().second_slot('a', b_state=None)
            u.fs[inst.GATE] = b'id=x\nowner=installer\ndirection=move\nstate=%s\n' % state.encode()
            u.fs[inst.WAYBACK + '/boot_b.img'] = b'w'
            fs = dict(u.fs)
            self.refused(u, 'already under way', one_slot=True)
            self.assertEqual((u.fs, u.writes), (fs, []), state)

    def test_release_gate_checks_under_the_lock(self):
        # a run is about to set the trial; --release-gate has read everything it reads and waits for the lock; the trial gets it first
        u = FakeUnit().second_slot()
        run = u.tree('b')
        rel = self.make(u, release_gate=True)
        real, held = rel.locked, []

        def second():
            def locked(s, *x, **k):
                held.append(s)
                raise KeyboardInterrupt                 # parked: resumed below, after the move
            rel.locked = locked
            with self.assertRaises(KeyboardInterrupt):
                rel.go()
        parked = []

        def after():
            self.assertEqual(held, [inst.RELEASE_SETTLED])      # one write, nothing removed before it
            parked.append(real(held[0], 'removing the gate', states=('opened',)))
        a = self.make(u, one_slot=True)
        areal = a.locked

        def alocked(s, *x, **k):
            if s != inst.MOVE_B_TO_A:
                return areal(s, *x, **k)
            second()
            rc = areal(s, *x, **k)
            after()
            return rc
        a.locked = alocked
        with contextlib.redirect_stdout(io.StringIO()):
            a.go()
        self.assertEqual(parked, [68])
        self.assertEqual((u.slot, u.tree('a'), u.tree('b')), ('a', run, {}))    # the gate stayed, so the move finished
        self.gate_gone(u)

    def test_an_update_waiting_for_a_restart_does_not_leave_our_gate(self):
        u = FakeUnit().second_slot()
        u.slot = 'a'                                    # an ordinary update, not ours: a fresh run is refused and cleans up
        self.refused(u, 'waits for a restart')
        self.gate_gone(u)

    def test_a_stale_drop_b_cannot_remove_a_running_b(self):
        u = FakeUnit().second_slot('a')
        one = self.make(u, one_slot=True)
        real = one.locked

        def held(s, *a, **k):
            if s == inst.DROP_B:
                u.fs[S + '/active'], u.slot = b'b\n', 'b'
            return real(s, *a, **k)
        one.locked = held
        want = u.tree('b')
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(Fail) as cm:
            one.go()
        self.assertIn('nothing was written', str(cm.exception))
        self.assertEqual(u.tree('b'), want)

    def test_missing_figures_stop_before_slot_b_goes(self):
        for dry in (True, False):
            for f in ('t49_bytes', 's49_new_bound'):
                u = FakeUnit().second_slot()
                i = self.make(u, dry_run=dry)
                setattr(i.a, f, None)
                with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(Fail) as cm:
                    i.go()
                self.assertIn('--t49-bytes', str(cm.exception))
                self.assertEqual((self.steps(u), u.slot), ([], 'b'))
        u = FakeUnit().second_slot()
        i = self.make(u, one_slot=True)
        i.a.t49_bytes = i.a.s49_new_bound = None        # --one-slot does not need them
        with contextlib.redirect_stdout(io.StringIO()):
            i.go()
        self.assertEqual(u.slot, 'a')
        i = self.make(u, one_slot=True)                 # and again, with slot a alone
        i.a.t49_bytes = i.a.s49_new_bound = None
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            i.go()
        self.assertIn('already', out.getvalue())
        self.gate_gone(u)

    def test_a_slow_start_says_b_is_kept(self):
        u = FakeUnit().second_slot()
        u.reboot_lag = 10 ** 6
        msg, _ = self.refused(u, 'Slot b was kept')
        self.assertIn('run this again', msg)
        self.assertNotIn('drop-b', self.steps(u))
        u.reboot_lag = 0                # longer than the ordinary wait, inside this one
        u = FakeUnit().second_slot()
        u.reboot_lag = 200
        self.quiet(u, one_slot=True)
        self.assertEqual(u.slot, 'a')

    def test_no_room_keeps_both_versions(self):
        u = FakeUnit().second_slot()
        u.avail_kb = 8000
        a = u.tree('a')
        self.refused(u, 'nothing was removed')
        self.assertEqual((self.steps(u), u.tree('a'), u.fs[S + '/slots/a.state']), ([], a, b'good\n'))

    def test_the_real_shell_scripts(self):
        import subprocess
        store = os.path.join(self.tmp, 'store')
        slots = os.path.join(store, 'slots')
        for x, tag in (('a', 'old'), ('b', 'new')):
            for d in ('usr/bin', 'etc/techo5', 'proc', 'bin', 'sbin', 'tmp'):
                os.makedirs(os.path.join(slots, x, d))
            for f in ('usr/bin/echod', 'etc/conf', 'bin/busybox.static', '.ash_history'):
                with open(os.path.join(slots, x, f), 'w') as fh:
                    fh.write(tag + f)
            os.link(os.path.join(slots, x, 'usr/bin/echod'), os.path.join(slots, x, 'usr/bin/btbridge'))
            os.symlink('busybox.static', os.path.join(slots, x, 'bin/sh'))
            for f, mode in (('sbin/init', 0o755), ('etc/techo5/boot.sh', 0o644)):
                with open(os.path.join(slots, x, f), 'w') as fh:
                    fh.write(tag)
                os.chmod(os.path.join(slots, x, f), mode)
            os.symlink('/nowhere', os.path.join(slots, x, 'dangling'))
            os.chmod(os.path.join(slots, x, 'tmp'), 0o1777)
            os.chmod(os.path.join(slots, x), 0o755)
            with open(os.path.join(slots, x + '.state'), 'w') as fh:
                fh.write('good\n')
        shells = [['sh']]
        bb = os.environ.get('TECHO5_BUSYBOX')
        if bb and os.access(bb, os.X_OK) and subprocess.run([bb, 'true'], stderr=subprocess.DEVNULL).returncode == 0:
            shells.append([bb, 'sh'])
            applets = os.path.join(self.tmp, 'applets')         # busybox's own cp, stat and find, not this computer's
            os.mkdir(applets)
            for n in subprocess.run([bb, '--list'], stdout=subprocess.PIPE).stdout.decode().split():
                os.symlink(bb, os.path.join(applets, n))

        slotfile = os.path.join(self.tmp, 'slot')

        def live(slot, active, a=None, b='good'):
            for p, v in ((slotfile, slot), (os.path.join(store, 'active'), active), (os.path.join(slots, 'a.state'), a),
                         (os.path.join(slots, 'b.state'), b)):
                if v is None:
                    if os.path.exists(p):
                        os.remove(p)
                    continue
                with open(p, 'w') as fh:
                    fh.write(v + '\n')

        def sh(script, rc=0):
            r = subprocess.run(shell + ['-c', script.replace(S, store).replace('/run/techo5/slot', slotfile)], stdout=subprocess.PIPE,
                               env=dict(os.environ, PATH=applets) if shell[0] == bb else None)
            self.assertEqual(r.returncode, rc, script)
            return r.stdout.decode().split()
        for shell in shells:
            self.assertEqual(sh(inst.SPARE_PROBE), ['TREE', 'PLAIN'])
            for st in (('a', 'a', 'good'), ('b', 'a', 'good'), ('a', 'b', 'good'), ('b', 'b', 'good', 'bad')):
                live(*st)
                sh(inst.MOVE_B_TO_A, 68)
                self.assertEqual(rt(os.path.join(slots, 'a.state')), 'good\n')
            # a copy that stops, and one that differs: never on trial, and the next run starts over
            for a, b, rc in (('cp -a "$e"', 'false "$e"', 9), ('cp -al "$e"', 'false "$e"', 9),
                             (inst.COMPARE_SLOTS, 'printf xxx > a/etc/conf; ' + inst.COMPARE_SLOTS, 10)):
                live('b', 'b', 'good')
                self.assertIn(a, inst.MOVE_B_TO_A)
                sh(inst.MOVE_B_TO_A.replace(a, b), rc)
                self.assertFalse(os.path.exists(os.path.join(slots, 'a.state')))
                self.assertEqual(rt(os.path.join(store, 'active')), 'b\n')
            # two runs at once under the real lock: one moves, the other finds the unit changed and writes nothing
            live('b', 'b', 'good')
            locked = (LOCK_PRE + inst.MOVE_B_TO_A).replace(S, store).replace('/run/techo5/slot', slotfile)
            env = dict(os.environ, PATH=applets) if shell[0] == bb else None
            two = [subprocess.Popen(shell + ['-c', locked], stdout=subprocess.PIPE, env=env) for _ in range(2)]
            for t in two:
                t.communicate()
            self.assertEqual(sorted(t.returncode for t in two), [0, 68])
            self.assertEqual((rt(os.path.join(slots, 'a.state')), rt(os.path.join(store, 'active'))), ('trial 2\n', 'a\n'))
            st = [os.stat(os.path.join(slots, x, 'usr/bin/echod')) for x in 'ab']
            self.assertEqual(st[0].st_ino, st[1].st_ino)            # linked, not copied
            self.assertNotEqual(os.stat(os.path.join(slots, 'a/etc/conf')).st_ino, os.stat(os.path.join(slots, 'b/etc/conf')).st_ino)
            self.assertEqual(os.readlink(os.path.join(slots, 'a/dangling')), '/nowhere')
            self.assertEqual(rt(os.path.join(slots, 'a/.ash_history')), 'new.ash_history')
        gate, moves = (p.replace(S, store) for p in (inst.GATE, inst.MOVE_DIR))
        os.mkdir(moves)
        with open(gate, 'w') as fh:
            fh.write('id=x\n')
        for st in (('b', 'a', 'trial 2'), ('a', 'a', 'trial 1'), ('a', 'b', 'good'), ('b', 'b', None, None), ('', '', 'good')):
            live(*st)
            sh(inst.RELEASE_SETTLED, 68)
            self.assertTrue(os.path.exists(gate) and os.path.exists(moves))
        live('b', 'b', 'bad')
        sh(inst.RELEASE_SETTLED)
        self.assertFalse(os.path.exists(gate) or os.path.exists(moves))
        for st in (('b', 'b', 'good'), ('b', 'a', 'good'), ('a', 'a', 'trial 1'), ('a', 'b', 'good')):
            live(*st)
            sh(inst.DROP_B, 68)
            self.assertTrue(os.path.exists(os.path.join(slots, 'b/etc/conf')))
        live('a', 'a', 'good')
        sh(inst.DROP_B)
        self.assertEqual(os.listdir(os.path.join(slots, 'b')), [])
        self.assertEqual(rt(os.path.join(slots, 'a/usr/bin/echod')), 'newusr/bin/echod')
        self.assertEqual(sh(inst.SPARE_PROBE), ['EMPTY', 'PLAIN'])


class Techo5Only(Base):
    """A unit techo5-only converted (U13): TECHO5 in both boot slots, slot b on system_a, no Fire OS."""

    def steps(self, u):
        return [n for k, n in u.writes if k == 'slot']

    def after_a_cut(self, u, **kw):
        """Run it again. Before the restart it was waiting for, it may ask for that restart, and must then finish."""
        try:
            self.quiet(u, **kw)
        except Fail as e:
            self.assertIn('estart the Dot', str(e))
            u.power_cycle()
            self.quiet(u, **kw)

    def same_volumes(self, u, before):
        self.assertEqual({n: bytes(v) for n, v in u.vols.items()}, before)

    def test_both_root_slots_move_to_6_18(self):
        for active, steps, boots in (('b', ['move', 'retire', 'drop-b'], 3), ('a', ['retire', 'drop-b'], 2)):
            u = FakeUnit().techo5_only(active)
            run, other, before = u.tree(active), u.tree('b'), self.snap(u)
            self.quiet(u, one_slot=True)
            self.assertEqual((self.steps(u), u.boots, u.slot, u.slot_b_mount), (steps, boots, 'a', False))
            self.assertEqual((u.tree('a'), u.tree('b'), u.on_system_a), (run, {}, other))
            self.assertNotIn(S + '/slot-volumes', u.fs)
            self.assertNotIn(S + '/slots/b.state', u.fs)
            self.assertEqual({k for k in u.fs if k.startswith(inst.KEPT_49)},
                             {inst.KEPT_49 + '/' + n for n in ('slot-volumes', 'b.state', 'b.flash')})
            self.gate_gone(u)
            self.same_volumes(u, before)
            self.quiet(u)
            self.done_state(u)
            self.a_untouched(u, before)
            self.assertEqual(u.on_system_a, other)

    def test_in_one_run(self):
        for active in 'ab':
            u = FakeUnit().techo5_only(active)
            before = self.snap(u)
            self.quiet(u)
            self.done_state(u)
            self.a_untouched(u, before)

    def test_files_left_under_the_mount_go(self):
        u = FakeUnit().techo5_only('a', under={'etc/old': b'x'})
        self.quiet(u, one_slot=True)
        self.assertEqual((u.tree('b'), u.slot_b_mount), ({}, False))
        self.assertTrue(u.on_system_a)

    def test_the_boot_images_may_differ_in_the_ramdisk_only(self):
        self.quiet(FakeUnit().techo5_only(boot_a=T5_BOOT_B), dry_run=True)
        self.quiet(FakeUnit().techo5_only(boot_a=T5_BOOT_A), dry_run=True)
        for bad in (boot_fdt(b'K49', kernel=b'other kernel'), boot_fdt(b'K49', default=b'brownie-mt8512-nand'), boot_fdt(b'K49', bad_hash=True),
                    T5_BOOT_A[:200], T5_BOOT_A + b'junk', T5_BOOT_A[:60] + b'\xee' * 8 + T5_BOOT_A[68:], b'boot_a__', b''):
            u = FakeUnit().techo5_only(boot_a=bad)
            fs = dict(u.fs)
            self.refused(u, 'slot A')
            self.assertEqual((self.steps(u), u.fs), ([], fs), bad[:20])

    def test_each_other_rule_alone(self):
        def chk(text, change, exc=Fail):
            for kw in ({}, {'dry_run': True}):
                u = FakeUnit().techo5_only()
                change(u)
                fs = dict(u.fs)
                self.refused(u, text, exc=exc, **kw)
                self.assertEqual((self.steps(u), self.vol_writes(u), {k: v for k, v in u.fs.items() if k != inst.GATE}), ([], [], fs), text)
        chk('slot A', lambda u: u.vols['uboot_a'].__setitem__(100, 7))
        chk('slot A', lambda u: u.vols['uboot_a'].__setitem__(-1, 0))
        chk('slot A', lambda u: u.set_vol('system_a', b'hsqs'))
        chk('is not in use there', lambda u: setattr(u, 'slot_b_mount', False))
        chk('techo5-bootslot select b', lambda u: u.vols['misc'].__setitem__(slice(0, None), misc_record(0xBF, 0xBE)))
        chk('waits for a restart', lambda u: u.fs.__setitem__(S + '/active', b'a\n'))
        chk('give it five minutes', lambda u: u.fs.__setitem__(S + '/tries', b'1\n'))
        chk('inplace', lambda u: u.fs.__setitem__(inst.INPLACE_PENDING, b'x'))
        chk('worn bad blocks', lambda u: setattr(u, 'bad_peb', '1'))
        chk('audio chips', lambda u: setattr(u, 'chips', 'CHIPS\n'))

    def test_dry_run_says_so_and_writes_nothing(self):
        for active, text in (('b', 'two restarts'), ('a', 'one restart')):
            u, out = FakeUnit().techo5_only(active), io.StringIO()
            with contextlib.redirect_stdout(out):
                self.run_inst(u, dry_run=True)
            self.assertIn(text, out.getvalue())
            self.assertEqual(u.writes, [])

    def test_room_is_what_slot_b_takes_on_flash(self):
        # 60000 KiB used on system_a and 8 MiB to spare; slot a's old tree (40000 KiB by du) counts for half
        u = FakeUnit().techo5_only()
        u.avail_kb = 60000 + 8192 - 20000 - 1
        fs = dict(u.fs)
        self.refused(u, 'nothing was removed', one_slot=True)
        self.assertEqual((self.steps(u), u.fs), ([], fs))
        u.avail_kb += 1
        self.quiet(u, one_slot=True)

    def test_a_bad_start_goes_back_to_b(self):
        u = FakeUnit().techo5_only()
        run, u.bad_a = u.tree('b'), True
        self.refused(u, 'did not settle')
        self.assertEqual((u.slot, u.slot_b_mount, u.tree('b'), self.steps(u)), ('b', True, run, ['move']))
        self.assertIn(S + '/slot-volumes', u.fs)
        self.gate_gone(u)

    def test_a_cut_at_every_write_boots_and_a_rerun_finishes(self):
        for active in 'ab':
            clean = FakeUnit().techo5_only(active)
            self.quiet(clean, one_slot=True)
            for n in range(1, clean.nwrites + 1):
                for how, at in (('before', None), ('torn', 'empty'), ('torn', 'copy'), ('torn', 'state'), ('after', None)):
                    u = FakeUnit().techo5_only(active)
                    run, other, before = u.tree(active), u.tree('b'), self.snap(u)
                    u.cut, u.torn_at = (n, how), at
                    with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(PowerCut):
                        self.run_inst(u, one_slot=True)
                    # the power stays on: only the installer's computer was lost, so the old mount is still there
                    warm = copy.deepcopy(u)
                    u.power_cycle()
                    for v in (u, warm):
                        v.cut = None
                        self.assertEqual(v.tree(v.slot), run, (n, how))
                        self.after_a_cut(v, one_slot=True)
                        self.assertEqual((v.slot, v.slot_b_mount, v.tree('a'), v.tree('b'), v.on_system_a), ('a', False, run, {}, other), (n, how))
                        self.assertEqual(v.fs[inst.KEPT_49 + '/b.state'], b'good\n', (n, how))
                        self.assertNotIn(S + '/slot-volumes', v.fs)
                        self.gate_gone(v)
                        self.same_volumes(v, before)

    def test_both_slots_come_back(self):
        for active in 'ab':
            u = FakeUnit().techo5_only(active)
            run, other, before = u.tree(active), u.tree('b'), self.snap(u)
            self.quiet(u, one_slot=True)
            self.quiet(u, restore_two_slots=True)
            self.assertEqual((u.slot, u.slot_b_mount, u.tree('a'), u.tree('b')), ('a', True, run, other))
            self.assertEqual((u.fs[S + '/slots/b.state'], u.fs[S + '/slots/b.flash'], u.fs[S + '/slot-volumes']), (b'good\n', b'123\n', b''))
            self.assertFalse(u.has(inst.KEPT_49))
            self.gate_gone(u)
            self.same_volumes(u, before)
            self.quiet(u)                       # and it can still move
            self.done_state(u)

    def test_a_second_slot_that_never_held_a_release(self):
        u = FakeUnit().techo5_only('a')             # techo5-only just ran: system_a is formatted and empty, b has no records
        u.drop(S + '/slots/b')
        u.drop(S + '/slots/b.state')
        u.drop(S + '/slots/b.flash')
        self.quiet(u, one_slot=True)
        self.quiet(u, restore_two_slots=True)
        self.assertEqual((u.slot_b_mount, u.tree('b'), u.fs[S + '/slot-volumes']), (True, {}, b''))
        self.assertNotIn(S + '/slots/b.state', u.fs)
        self.gate_gone(u)
        self.quiet(u)
        self.done_state(u)

    def test_the_gate_stays_until_the_retired_slot_is_unmounted(self):
        u = FakeUnit().techo5_only('a')
        i = self.make(u, one_slot=True)
        i.restart_49 = lambda gate: (_ for _ in ()).throw(PowerCut())       # the computer is lost right after RETIRE
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(PowerCut):
            i.go()
        self.assertTrue(u.slot_b_mount and S + '/slot-volumes' not in u.fs)
        self.refused(u, 'Restart it', release_gate=True)
        self.assertTrue(u.has(inst.GATE))
        u.power_cycle()
        self.quiet(u, release_gate=True)
        self.gate_gone(u)

    def test_a_restart_that_fails_after_retire_keeps_the_gate(self):
        def no_restart(gate):
            raise Fail('the unit did not take the restart')
        for active in 'ab':
            for kw in ({'one_slot': True}, {}):
                u = FakeUnit().techo5_only(active)
                i = self.make(u, **kw)
                i.restart_49 = no_restart
                with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(Fail):
                    i.go()
                self.assertTrue(u.slot_b_mount and S + '/slot-volumes' not in u.fs)
                self.assertTrue(u.has(inst.GATE), (active, kw))
                u.power_cycle()
                self.quiet(u, one_slot=True)
                self.gate_gone(u)

    def test_a_unit_that_went_back_and_then_became_techo5_only(self):
        make_original(self.backups, unit_id())
        u = FakeUnit(returned=True).techo5_only('a')
        u.set_vol('uboot_a', UBOOT618)              # techo5-only copied the loader the way back keeps
        for f, v in ((inst.WAYBACK + '/boot_b.img', T5_BOOT_B),):
            u.fs[f] = v
        u.fs[inst.WAYBACK + '/SHA256SUMS'] = ''.join('%s  %s\n' % (sha(u.fs[inst.WAYBACK + '/' + n]), n) for n in inst.WAYBACK_FILES).encode()
        before = self.snap(u)
        self.quiet(u, choose_618=True)
        self.done_state(u)
        self.a_untouched(u, before)

    def test_a_misc_that_reads_short_is_refused(self):
        u = FakeUnit().techo5_only()
        del u.vols['misc'][100:]
        self.refused(u, 'misc')

    def test_a_cut_while_they_come_back(self):
        def one():
            u = FakeUnit().techo5_only('a')
            self.quiet(u, one_slot=True)
            u.nwrites = 0
            return u
        clean = one()
        self.quiet(clean, restore_two_slots=True)
        for n in range(1, clean.nwrites + 1):
            for how in ('before', 'after'):
                u = one()
                other, before = dict(u.on_system_a), self.snap(u)
                u.cut = (n, how)
                with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(PowerCut):
                    self.run_inst(u, restore_two_slots=True)
                warm = copy.deepcopy(u)
                u.power_cycle()
                for v in (u, warm):
                    v.cut = None
                    self.assertEqual(v.slot, 'a')
                    ahead = copy.deepcopy(v)            # the owner may also go on to 6.18 instead
                    self.quiet(v, restore_two_slots=True)
                    self.assertEqual((v.slot_b_mount, v.tree('b'), v.fs[S + '/slots/b.state']), (True, other, b'good\n'), (n, how))
                    self.assertFalse(v.has(inst.KEPT_49))
                    self.gate_gone(v)
                    self.same_volumes(v, before)
                    self.after_a_cut(ahead, one_slot=True)
                    self.assertEqual((ahead.slot_b_mount, ahead.on_system_a), (False, other), (n, how))
                    self.assertEqual(ahead.fs[inst.KEPT_49 + '/b.state'], b'good\n', (n, how))

    def test_when_they_cannot_come_back(self):
        def chk(text, change, exc=Fail):
            u = FakeUnit().techo5_only('a')
            self.quiet(u, one_slot=True)
            change(u)
            fs = dict(u.fs)
            self.refused(u, text, exc=exc, restore_two_slots=True)
            self.assertEqual({k: v for k, v in u.fs.items() if k != inst.GATE}, {k: v for k, v in fs.items() if k != inst.GATE}, text)
            self.assertEqual(self.vol_writes(u), [])
        chk('nothing to put back', lambda u: u.drop(inst.KEPT_49))
        chk('system_a', lambda u: u.set_vol('system_a', b'hsqs'))
        chk('slot b is in use', lambda u: u.fs.__setitem__(S + '/slots/b/etc/x', b'1'))
        chk('active a', lambda u: u.fs.__setitem__(S + '/slots/a.state', b'bad\n'))
        chk('tries', lambda u: u.fs.__setitem__(S + '/tries', b'2\n'))
        chk('inplace', lambda u: u.fs.__setitem__(inst.INPLACE_PENDING, b'x'))
        chk('return', lambda u: u.fs.__setitem__(inst.PHASE, b'armed\n'))
        chk('records of 6.18', lambda u: u.fs.__setitem__(inst.MARKER_618, b'system_b\n'))
        chk('runs 6.18', lambda u: setattr(u, 'running', '618'))
        chk('already under way', lambda u: u.fs.__setitem__(inst.GATE, b'id=q\nowner=installer\ndirection=move\nstate=go\n'))
        self.refused(FakeUnit(), 'nothing to put back', restore_two_slots=True)
        u = FakeUnit().techo5_only('a')
        self.quiet(u, one_slot=True)
        n = len(u.writes)
        self.quiet(u, restore_two_slots=True, dry_run=True)
        self.assertEqual(len(u.writes), n)

    def test_after_fire_os_is_back_in_slot_a(self):
        u = FakeUnit()
        u.fs[inst.KEPT_49 + '/slot-volumes'] = b''
        self.quiet(u)
        self.done_state(u)

    def test_the_real_marker_scripts(self):
        import subprocess
        store = os.path.join(self.tmp, 'store')
        slots, keep, mark = (os.path.join(store, n) for n in ('slots', 'techo5-only-49', 'slot-volumes'))
        gate = os.path.join(store, 'migrating-618')
        slotfile, mounts = os.path.join(self.tmp, 'slot'), os.path.join(self.tmp, 'mounts')
        shells = [(['sh'], None)]
        bb = os.environ.get('TECHO5_BUSYBOX')
        if bb and os.access(bb, os.X_OK) and subprocess.run([bb, 'true'], stderr=subprocess.DEVNULL).returncode == 0:
            applets = os.path.join(self.tmp, 'applets')
            os.mkdir(applets)
            for n in subprocess.run([bb, '--list'], stdout=subprocess.PIPE).stdout.decode().split():
                os.symlink(bb, os.path.join(applets, n))
            shells.append(([bb, 'sh'], dict(os.environ, PATH=applets)))
        # as root, as on the unit: busybox's tar leaves setuid and sticky out for anyone else
        unshare = __import__('shutil').which('unshare')
        as_root = [unshare, '-r'] if unshare and subprocess.run([unshare, '-r', 'true'], stderr=subprocess.DEVNULL).returncode == 0 else []
        special = bool(as_root) or os.geteuid() == 0
        # slot b on another file system, as on the unit
        far = tempfile.mkdtemp(prefix='t5-b618-', dir='/dev/shm') if os.path.isdir('/dev/shm') else None
        if far:
            self.addCleanup(lambda: __import__('shutil').rmtree(far, ignore_errors=True))

        def put(p, t):
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, 'w') as fh:
                fh.write(t)

        def fill(b):
            for f in ('usr/bin/echod', 'etc/conf', 'bin/busybox.static', '.ash_history', 'sbin/init', 'etc/techo5/boot.sh'):
                put(os.path.join(b, f), 'new' + f)
            os.chmod(os.path.join(b, 'sbin/init'), 0o4755 if special else 0o755)
            os.link(os.path.join(b, 'usr/bin/echod'), os.path.join(b, 'usr/bin/btbridge'))
            os.symlink('/nowhere', os.path.join(b, 'dangling'))
            os.mkdir(os.path.join(b, 'tmp'))
            os.chmod(os.path.join(b, 'tmp'), 0o1777 if special else 0o755)
            for d, _, _ in os.walk(b):
                if not d.endswith('tmp'):
                    os.chmod(d, 0o755)
        for shell, env in shells:
            def sh(script, rc=0):
                t = script.replace(S, store).replace('/run/techo5/slot', slotfile).replace('/proc/mounts', mounts)
                self.assertEqual(subprocess.run(as_root + shell + ['-c', 'umask 022; ' + t], stdout=subprocess.PIPE, env=env).returncode, rc, script)

            def state():
                return {os.path.relpath(os.path.join(d, f), store): rt(os.path.join(d, f)) for d, _, fs in os.walk(store) for f in fs
                        if os.path.relpath(d, store) in ('.', 'slots', 'techo5-only-49', 'techo5-only-49.new')}
            __import__('shutil').rmtree(store, ignore_errors=True)
            b = far or os.path.join(slots, 'b')
            if far:
                __import__('shutil').rmtree(far)
                os.makedirs(slots)
                os.mkdir(far)
                os.symlink(far, os.path.join(slots, 'b'))
            fill(b)
            put(os.path.join(slots, 'a/etc/old'), 'old')
            for f, t in ((mark, ''), (os.path.join(slots, 'a.state'), 'good\n'), (os.path.join(slots, 'b.state'), 'good\n'),
                         (os.path.join(slots, 'b.flash'), '9\n'), (os.path.join(store, 'active'), 'b\n'), (slotfile, 'b\n'), (mounts, 'x %s/b ubifs\n' % slots)):
                put(f, t)
            sh(inst.RETIRE, 68)
            sh(inst.TWO_SLOTS, 68)
            # `find .` starts in the mounted root on the unit; here it is behind a link
            sh(inst.MOVE_VOL_B_TO_A)
            self.assertFalse(os.path.exists(os.path.join(slots, 'a/etc/old')))
            st = [os.stat(os.path.join(slots, 'a/usr/bin', n)) for n in ('echod', 'btbridge')]
            self.assertEqual(st[0].st_ino, st[1].st_ino)            # stored once, as in slot b
            self.assertNotEqual((st[0].st_dev, st[0].st_ino), (os.stat(os.path.join(b, 'usr/bin/echod')).st_dev, os.stat(os.path.join(b, 'usr/bin/echod')).st_ino))
            self.assertEqual((rt(os.path.join(slots, 'a.state')), rt(os.path.join(store, 'active'))), ('trial 2\n', 'a\n'))
            self.assertEqual(os.stat(os.path.join(slots, 'a/sbin/init')).st_mode & 0o7777, 0o4755 if special else 0o755)
            put(os.path.join(slots, 'a.state'), 'good\n')
            put(slotfile, 'a\n')
            sh(inst.DROP_B, 69)                                     # mounted: never emptied
            self.assertTrue(os.path.exists(os.path.join(b, 'etc/conf')))
            two = state()
            put(os.path.join(keep, 'b.state'), 'stale\n')           # from an earlier time
            put(gate, 'id=x\n')
            sh(inst.RETIRE)
            sh(inst.RELEASE_SETTLED, 68)                            # retired but still mounted: only a restart settles it
            self.assertTrue(os.path.exists(gate))
            os.remove(gate)
            one = state()
            self.assertEqual({k: v for k, v in one.items() if 'techo5-only' in k},
                             {'techo5-only-49/slot-volumes': '', 'techo5-only-49/b.state': 'good\n', 'techo5-only-49/b.flash': '9\n'})
            self.assertFalse(any(os.path.exists(p) for p in (mark, os.path.join(slots, 'b.state'), os.path.join(slots, 'b.flash'))))
            sh(inst.RETIRE)
            self.assertEqual(state(), one)
            sh(inst.TWO_SLOTS)
            self.assertEqual(state(), two)
            sh(inst.TWO_SLOTS)
            self.assertEqual(state(), two)
            os.remove(mark)
            sh(inst.TWO_SLOTS, 9)                                   # nothing kept, no marker: not guessed
            sh(inst.RETIRE, 9)
            self.assertTrue(os.path.exists(os.path.join(slots, 'b.state')))


class LocksAndGate(Base):
    def test_every_mutation_is_under_the_lock_with_a_guard(self):
        u = FakeUnit()
        self.quiet(u)
        for c in u.cmds:
            if re.search(r'ubiupdatevol|rm -rf|mv -f|cat > ', c):
                self.assertTrue(c.startswith(LOCK_CMD) and 'flock -x -n 7' in c and 'flock -x -w' not in c, c[:80])
                self.assertIn('exit 66', c)
                self.assertIn('exit 67', c)
        self.assertTrue(any('ubiupdatevol' in c for c in u.cmds))

    def test_the_lock_is_the_shared_update_lock(self):
        self.assertEqual(inst.LOCK, S + '/.update.lock')
        self.assertEqual(inst.GATE, S + '/migrating-618')

    def test_busy_lock_in_the_middle_stops_with_no_write(self):
        u = FakeUnit()

        def spy(unit, cmd):
            if unit.vols['uboot_b'][8:11] == b'U61':
                unit.lock_busy = True
        u.hooks.append(spy)
        self.refused(u, 'another writer holds the update lock')
        self.assertEqual(self.vol_writes(u), ['uboot_b'])
        self.assertTrue(u.has(inst.GATE))       # in "go": kept

    def test_gate_changed_under_us_blocks_the_write(self):
        u = FakeUnit()

        def spy(unit, cmd):
            if unit.vols['uboot_b'][8:11] == b'U61' and inst.GATE in unit.fs:
                unit.fs[inst.GATE] = unit.fs[inst.GATE].replace(b'state=go', b'state=prepared')
        u.hooks.append(spy)
        self.refused(u, 'gate on the unit is not in the state')
        self.assertEqual(self.vol_writes(u), ['uboot_b'])

    def test_foreign_gate_id_blocks_the_write(self):
        u = FakeUnit()

        def spy(unit, cmd):
            if unit.vols['uboot_b'][8:11] == b'U61' and inst.GATE in unit.fs:
                unit.fs[inst.GATE] = unit.fs[inst.GATE].replace(b'id=', b'id=zz')
        u.hooks.append(spy)
        self.refused(u, 'gate on the unit is not in the state')
        self.assertEqual(self.vol_writes(u), ['uboot_b'])

    def test_return_phase_appearing_blocks_the_write(self):
        u = FakeUnit()

        def spy(unit, cmd):
            if unit.vols['uboot_b'][8:11] == b'U61':
                unit.fs[inst.PHASE] = b'armed\n'
        u.hooks.append(spy)
        self.refused(u, 'return phase')
        self.assertEqual(self.vol_writes(u), ['uboot_b'])

    def test_no_volume_write_before_go(self):
        # the writer refuses unless the gate state is go (the fake asserts it too)
        i = self.make(FakeUnit())
        i.mid, i.gate_state = 'x', 'prepared'
        i.vols = {n: {'name': n, 'dev': KEY % k, 'data': SIZES[n]} for k, n in enumerate(SIZES)}
        i.target = i.backup_sha = {n: 'a' * 64 for n in inst.MOVE_VOLS}
        u = i.unit
        u.fs[inst.GATE] = b'id=x\nowner=installer\ndirection=move\nstate=prepared\n'
        with self.assertRaises(Fail):
            i.write_volume('uboot_b', UBOOT618, 1)
        self.assertEqual(self.vol_writes(u), [])

    def test_write_volume_refuses_misc_and_forbidden_volumes(self):
        i = self.make(FakeUnit())
        for n in ('misc', 'userdata', 'boot_a', 'system_a', 'uboot_a', 'tee1', 'tee2', 'idme_nand', 'persist', 'cache'):
            with self.assertRaises(Fail):
                i.write_volume(n, b'x', 1)
        self.assertEqual(i.unit.misc_writes, 0)

    def test_unchanged_lists(self):
        self.assertEqual(inst.WRITE_VOLS, ('system_b', 'uboot_b', 'boot_b', 'misc'))
        self.assertEqual(set(inst.PROTECTED), {'uboot_a', 'tee1', 'tee2', 'idme_nand', 'persist', 'boot_a', 'system_a'})
        self.assertTrue({'tee1', 'tee2', 'uboot_a', 'boot_a', 'system_a', 'idme_nand', 'persist', 'userdata', 'misc'} <= inst.FORBIDDEN_VOLS)

    def test_gate_states_and_the_release_rule(self):
        self.assertEqual(inst.RELEASABLE, ('opened', 'preflight', 'backup', 'prepared'))
        self.assertNotIn('go', inst.RELEASABLE)


class Journal(Base):
    def test_step_journal_marks_each_step(self):
        u = FakeUnit()
        logs = []

        def spy(unit, cmd):
            if inst.STEPS in unit.fs and (not logs or logs[-1] != unit.fs[inst.STEPS]):
                logs.append(unit.fs[inst.STEPS])
        u.hooks.append(spy)
        self.quiet(u)
        txt = b'\n'.join(logs).decode()
        for n in range(1, 9):
            self.assertRegex(txt, r'%d started' % n if n in (2, 7) else r'%d (started|done)' % n)
            self.assertIn('%d done' % n, txt)
        self.assertIn('boot_id=', txt)
        self.assertFalse(u.has(inst.MOVE_DIR))

    def test_reboot_steps_need_a_new_boot_id(self):
        u = FakeUnit()
        u.stuck_boot_id = True
        self.refused(u, 'did not come back')
        j = u.fs[inst.STEPS].decode()
        self.assertIn('2 started', j)
        self.assertNotIn('2 done', j)
        self.assertTrue(u.has(inst.GATE))
        self.assertEqual(self.vol_writes(u), ['uboot_b'])

    def test_state_y_must_show_4_9_slot_a_and_the_loader(self):
        u = FakeUnit()
        u.mountinfo = lambda: '1 0 0:1 / / rw - ubifs ubi0:system_b rw\n2 1 0:2 / /data rw - ubifs ubi0:userdata rw\n'
        self.refused(u, 'state Y not proven')
        self.assertNotIn('2 done', u.fs[inst.STEPS].decode())

    def test_a_journal_done_alone_is_not_enough_to_skip_a_write(self):
        # resume with a journal that claims step 3 done while system_b is the payload: the volume decides
        u = FakeUnit()
        i = self.make(u)
        calls = []
        orig = i.step3

        def s3():
            calls.append(1)
            orig()
        i.step3 = s3
        with contextlib.redirect_stdout(io.StringIO()):
            i.go()
        self.assertEqual(calls, [1])
        # a second go on the finished unit has no gate: a normal fresh run is refused (it runs 6.18)
        self.refused(u, 'runs 6.18')


class LostConnection(Base):
    READS = ('mkfifo', 'echo BAD', 'head -c', 'PRESENT', 'cat /proc/self/mountinfo', 'cat /run/techo5/slot', 'upd_marker', 'cat ' + S + '/tries',
             'for d in /sys/class/ubi', '&& echo YES', "| cut -d' ' -f1")

    def test_every_read_after_the_first_restart_may_lose_its_connection_once(self):
        u = FakeUnit()
        lost = set()

        def drop(cmd):
            if u.boots < 2 or not any(p in cmd for p in self.READS):
                return False
            lost.symmetric_difference_update([cmd])     # every other try of one command
            return cmd in lost
        u.lost_if = drop
        self.quiet(u)
        self.done_state(u)
        self.assertGreater(u.dropped, 50)

    def test_a_longer_drop_during_the_618_image_hash_is_looked_at_again(self):
        u = FakeUnit()

        def drop(cmd):
            return u.running == '618' and 'mkfifo' in cmd and str(len(IMAGE618)) in cmd and u.dropped <= inst.READ_RETRIES
        u.lost_if = drop
        self.quiet(u)
        self.done_state(u)
        self.assertEqual(u.dropped, inst.READ_RETRIES + 1)

    def test_a_connection_that_stays_away_still_stops_the_run(self):
        u = FakeUnit()
        u.lost_if = lambda cmd: 'echo BAD' in cmd
        self.refused(u, 'cannot read storage health')
        self.assertEqual(u.dropped, inst.READ_RETRIES + 1)
        self.assert_no_unit_writes(u)


class Boot8(Base):
    def test_overlay_faults_each_fail_step_8(self):
        for fault in ('plain', 'upper-disk', 'lower-rw', 'overlay-ro', 'info-sha'):
            u = FakeUnit()
            u.overlay_fault = fault
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(Fail):
                    self.run_inst(u)
            self.assertIn('6.18 came up but a check failed', err.getvalue(), fault)
            self.assertTrue(u.has(inst.GATE), fault)       # the gate stays: step 8 did not pass
            self.assertNotIn('8 done', u.fs[inst.STEPS].decode())

    def test_old_plain_rw_root_would_be_a_failure(self):
        u = FakeUnit()
        u.overlay_fault = 'plain'
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(Fail):
                self.run_inst(u)
        self.assertIn('FAIL root is a read-only image under a read-write overlay', out.getvalue())

    def test_faults_and_abi(self):
        for attr, val in (('abi', '0'), ('bad_peb', '1')):
            u = FakeUnit()
            setattr(u, attr, val)
            with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(Fail):
                    self.run_inst(u)
        for key, val in (('fatal', '1'), ('write_verify_fail', '2')):
            u = FakeUnit()
            u.t5[key] = val
            with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(Fail):
                    self.run_inst(u)
        u = FakeUnit()
        u.dmesg618 = GOOD618_DMESG + 'ubifs error: bad\n'
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(Fail):
                self.run_inst(u)

    def test_comes_back_on_4_9_after_the_new_boot(self):
        u = FakeUnit()
        orig = FakeUnit.boot_decision

        u.boot_decision = lambda: '49' if u.vols['boot_b'][8:11] == b'K61' else orig(u)
        self.refused(u, 'came back on Linux 4.9')
        self.assertIn('7 started', u.fs[inst.STEPS].decode())

    def test_6_18_not_answering_is_a_refusal_with_the_rescue_text(self):
        u = FakeUnit()
        u.hooks.append(lambda unit, cmd: setattr(unit, 'reboot_lag', 10 ** 6) if unit.vols['boot_b'][8:11] == b'K61' else None)
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(Fail) as cm:
                self.run_inst(u, wait_seconds=5)
        self.assertIn('did not come back', str(cm.exception))
        self.assertIn('boot_b (the kernel) WAS started', err.getvalue())
        self.assertIn('THERE IS NO PUBLIC USB RESCUE', err.getvalue())
        self.assertTrue(u.has(inst.GATE))


class WayBackSpace(Base):
    def test_design_vectors(self):
        ok, need = inst.way_back_check(int(57.6 * 1e6), 40 * 10 ** 6, int(30.9 * 1e6), 44 * 10 ** 6, 50 * 10 ** 6, growth=0)
        self.assertFalse(ok)
        self.assertAlmostEqual(need / 1e6, 63.4, delta=0.05)
        ok, need = inst.way_back_check(int(57.6 * 1e6), 40 * 10 ** 6, int(30.9 * 1e6), 44 * 10 ** 6, 50 * 10 ** 6)
        self.assertFalse(ok)
        self.assertAlmostEqual(need / 1e6, 73.4, delta=0.05)
        ok, need = inst.way_back_check(int(57.6 * 1e6), 40 * 10 ** 6, int(30.9 * 1e6), 44 * 10 ** 6, 30 * 10 ** 6)
        self.assertTrue(ok)
        self.assertAlmostEqual(need / 1e6, 54.3, delta=0.05)
        ok, need = inst.way_back_check(int(57.6 * 1e6), 40 * 10 ** 6, int(30.9 * 1e6), 44 * 10 ** 6, 30 * 10 ** 6, growth=0)
        self.assertAlmostEqual(need / 1e6, 44.3, delta=0.05)

    def test_the_tree_credit_is_half_of_du(self):
        # du on UBIFS is the logical size; the bench Dot 4's figures (2026-12-21): the full du figure passed a unit that is short
        self.assertEqual(inst.tree_credit(90000 * 1024), 90000 * 512)
        # files added to slot a never raise it to what a whole tree takes (67.5 MB for v1.0.112)
        self.assertEqual(inst.tree_credit(96784 * 1024), 48000000)
        self.assertEqual(inst.tree_credit(96784 * 1024 + 48 * inst.MIB), 48000000)
        # nor does a larger new release: a 90 MB bound with 82 MB free is short with the 69,055,086 bytes the tree really frees
        self.assertFalse(inst.way_back_check(82000000, inst.tree_credit(96784 * 1024 + 48 * inst.MIB), 34758656, 44307744, 90000000)[0])
        avail, image, t49, bound = 77064 * 1024 - 22433792, 34758656, 44307744, 70000000
        self.assertTrue(inst.way_back_check(avail, 96784 * 1024, image, t49, bound)[0])
        self.assertFalse(inst.way_back_check(avail, inst.tree_credit(96784 * 1024), image, t49, bound)[0])

    def test_the_move_uses_the_halved_credit(self):
        u = FakeUnit()
        seen = []
        real = inst.way_back_check

        def spy(avail, s49_old, *r, **k):
            seen.append(s49_old)
            return real(avail, s49_old, *r, **k)
        inst.way_back_check = spy
        try:
            self.quiet(u)
        finally:
            inst.way_back_check = real
        self.assertEqual(set(seen), {u.s49_kb * 512})

    def test_a_large_slot_a_is_capped_in_the_move(self):
        # 200 MB of du: 48 MB of credit, so a unit that half of du would pass is short
        u = FakeUnit()
        u.s49_kb, u.avail_kb = 200000, 60000
        self.refused(u, '--accept-usb-only')
        u = FakeUnit()
        u.s49_kb, u.avail_kb = 200000, 60000
        self.quiet(u, accept_usb_only=True)
        self.assertIn('\ns49_old=48000000\n', u.fs[inst.RETURN_MODE].decode())

    def test_a_size_of_zero_is_refused(self):
        for flag in ('--t49-bytes', '--s49-new-bound'):
            for v in ('0', '-1'):
                with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                    inst.parse_args(['--host', HOST, '%s=%s' % (flag, v)])

    def short_unit(self):
        u = FakeUnit()
        u.avail_kb = 50000          # enough for W, not for the 12.3 check
        return u

    def test_shortfall_needs_consent_before_anything_is_written(self):
        u = self.short_unit()
        self.refused(u, '--accept-usb-only')
        self.assertEqual(u.writes[-1:] and self.vol_writes(u), [])
        self.gate_gone(u)

    def test_consented_shortfall_drops_w_last_and_records_the_mode(self):
        u = self.short_unit()
        self.quiet(u, accept_usb_only=True)
        self.done_state(u)
        rm = u.fs[inst.RETURN_MODE].decode()
        self.assertTrue(rm.startswith('mode=usb-only\ntxn='))
        self.assertEqual(rm.count('mode='), 1)
        for k in ('userdata', 'used', 'avail', 's49_old', 'way_back', 't49', 's49_new_bound', 'image', 'fit', 'margin', 'card', 'time'):
            self.assertRegex(rm, r'\n%s=\d+\n' % k)
        self.assertIn('\ns49_old=%d\n' % (u.s49_kb * 512), rm)
        self.assertFalse(u.has(inst.WAYBACK))
        mode_at = [i for i, w in enumerate(u.writes) if w == ('store', inst.RETURN_MODE)][0]
        drop_at = [i for i, w in enumerate(u.writes) if w[0] == 'rm' and inst.WAYBACK in w[1]][-1]
        self.assertLess(mode_at, drop_at)
        self.assertGreater(mode_at, u.writes.index(('vol', 'boot_b')))
        rec = json.loads(rt(os.path.join(self.backups, unit_id(), 'original', 'move-record.json')))
        # the exact shortfall, and the same free figure (after the way-back set) in both records
        figs = {k: int(v) for k, v in re.findall(r'(?m)^(\w+)=(\d+)$', rm)}
        self.assertEqual(figs['avail'], rec['available'] - rec['w'])
        self.assertEqual(rec['s49_credit'], figs['s49_old'])
        need = figs['t49'] + max(figs['image'], figs['s49_new_bound']) - figs['s49_old'] + figs['margin']
        self.assertEqual(rec['way_back_check'], 'short by %d' % (need - figs['avail']))

    def test_enough_space_keeps_w(self):
        u = FakeUnit()
        u.avail_kb = 120000
        self.quiet(u)
        self.assertTrue(u.has(inst.WAYBACK))
        self.assertFalse(u.has(inst.RETURN_MODE))

    def test_returned_counts_two_w(self):
        u = FakeUnit(returned=True)
        make_original(self.backups, unit_id())
        u.avail_kb = 9300
        self.refused(u, 'way-back set', choose_618=True)


class Tamper(Base):
    """Unknown results freeze (5.1): a volume that is neither the backup, the target nor in flight."""

    def test_unplanned_volume_change_freezes_before_its_step(self):
        u = FakeUnit()

        done = []

        def spy(unit, cmd):
            if unit.vols['system_b'][:len(IMAGE618)] == IMAGE618 and unit.vols['boot_b'][8:11] == b'K49' and not done:
                done.append(1)
                unit.vols['boot_b'][100] ^= 0xFF
        u.hooks.append(spy)
        self.refused(u, 'neither the backup', exc=Freeze)
        self.assertEqual(self.vol_writes(u), ['uboot_b', 'system_b'])
        self.assertTrue(u.has(inst.GATE))

    def test_slot_a_change_midway_freezes(self):
        u = FakeUnit()

        def spy(unit, cmd):
            if unit.vols['uboot_b'][8:11] == b'U61' and unit.vols['uboot_a'][0] != 0:
                unit.vols['uboot_a'][5] = 0
        u.hooks.append(spy)
        self.refused(u, 'protected volume uboot_a changed', exc=Freeze)
        self.assertEqual(self.vol_writes(u), ['uboot_b'])

    def test_tee_and_persist_change_freezes(self):
        for n in ('tee1', 'tee2', 'idme_nand', 'persist'):
            u = FakeUnit()
            u.hooks.append(lambda unit, cmd, n=n: unit.vols[n].__setitem__(5, 0) if unit.vols['uboot_b'][8:11] == b'U61' else None)
            self.refused(u, 'protected volume', exc=Freeze)

    def test_misc_change_freezes(self):
        u = FakeUnit()
        u.hooks.append(lambda unit, cmd: unit.vols['misc'].__setitem__(inst.MISC_SLOT_B_OFFSET, 0x00)
                       if unit.vols['uboot_b'][8:11] == b'U61' else None)
        self.refused(u, 'misc', exc=Freeze)
        self.assertEqual(u.misc_writes, 0)

    def test_write_that_does_not_read_back_is_put_back_and_aborts_cleanly(self):
        u = FakeUnit()
        u.fail_vol['system_b'] = 'corrupt'
        self.refused(u, 'readback did not match')
        self.assertEqual(bytes(u.vols['system_b']), bytes(FakeUnit().vols['system_b']))
        self.assertEqual(u.misc_writes, 0)

    def test_write_status_failure_and_lost_reply_freeze(self):
        for mode in ('rc', 'lost'):
            u = FakeUnit()
            u.fail_vol['uboot_b'] = mode
            self.refused(u, 'outcome unknown', exc=Freeze)

    def test_lost_reply_on_a_record_is_settled_by_reading_back(self):
        u = FakeUnit()
        u.lose_reply = '/slots/b.state'
        self.quiet(u)
        self.done_state(u)

    def test_failed_record_write_is_a_clean_failure_before_boot_b(self):
        u = FakeUnit()
        u.fail_store.add('/slot-volumes-618')
        self.refused(u, 'write failed on the unit')
        self.assertEqual(self.vol_writes(u), ['uboot_b', 'system_b'])

    def test_missing_intent_or_other_id_freezes_on_resume(self):
        for fn in (lambda u: u.fs.pop(inst.INTENT), lambda u: u.fs.__setitem__(inst.INTENT, u.fs[inst.INTENT].replace(b'id=', b'id=zz'))):
            u = FakeUnit()
            u.cut = (self.n_before_go(), 'after')
            with self.assertRaises(PowerCut):
                self.quiet(u)
            u.cut = None
            u.power_cycle()
            fn(u)
            self.refused(u, exc=Freeze)

    def n_before_go(self):
        u = FakeUnit()
        self.quiet(u)
        return [i for i, w in enumerate(u.writes, 1) if w[0] == 'vol'][0] + 1


class Resume(Base):
    def cut_unit(self, k, mode='after', **kw):
        u = FakeUnit(**kw)
        u.cut = (k, mode)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(PowerCut):
                self.run_inst(u)
        u.cut = None
        u.rebooted = False
        if u.running != 'dead':
            u.power_cycle()
        return u

    def total(self, **kw):
        u = FakeUnit(**kw)
        self.quiet(u)
        return u.nwrites

    def test_every_cut_point_resumes_or_stops_safely(self):
        n = self.total()
        self.assertGreater(n, 30)
        results = {}
        for k in range(1, n + 1):
            for mode in ('before', 'after', 'torn'):
                # torn only has meaning for a volume write: for others it is the same as 'after'
                u = self.cut_unit(k, mode)
                before = self.snap(u)
                outcome = self.rerun(u)
                results[(k, mode)] = outcome
                for v in inst.PROTECTED:
                    self.assertEqual(bytes(u.vols[v]), bytes(FakeUnit().vols[v]), (k, mode, v))
                self.assertEqual(bytes(u.vols['misc']), misc_record(), (k, mode))
                self.assertEqual(u.misc_writes, 0)
                if outcome == 'ok':
                    self.done_state(u)
                else:
                    self.assertIn(outcome, ('dead', 'freeze'), (k, mode, outcome))
        dead = [k for k, v in results.items() if v == 'dead']
        for (k, mode) in dead:
            w = FakeUnit()
            self.quiet(w)
            self.assertEqual(w.writes[k - 1][0], 'vol', 'only a torn loader or boot FIT leaves the unit dead: %s' % ((k, mode),))
            self.assertIn(w.writes[k - 1][1], ('uboot_b', 'boot_b'))
            self.assertEqual(mode, 'torn')
        self.assertTrue(dead)
        self.assertGreater(sum(1 for v in results.values() if v == 'ok'), len(results) // 2)

    def rerun(self, u, kw=None):
        kw = kw or {}
        for _ in range(4):
            try:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.run_inst(u, **kw)
                return 'ok'
            except Freeze:
                return 'freeze'
            except Fail as e:
                if u.running == 'dead' or 'does not answer' in str(e):
                    return 'dead'
                if 'runs 6.18' in str(e) and u.running == '618' and not u.has(inst.GATE) and u.has(inst.MARKER_618):
                    return 'ok'          # the cut was the removal of the gate itself: the move was complete
                if 'release-gate' in str(e):
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.run_inst(u, release_gate=True)
                    continue
                raise
        raise AssertionError('no end in sight')

    def test_the_computer_stops_after_each_step_and_the_unit_stays_up(self):
        for last in range(1, 9):
            u = FakeUnit()
            i = self.make(u)
            step = i.do_step

            def do_step(n):
                if n > last:
                    raise KeyboardInterrupt
                step(n)
            i.do_step = do_step
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(KeyboardInterrupt):
                i.go()
            boots = u.boots
            self.quiet(u)
            self.done_state(u)
            if last >= 5:
                self.assertEqual(u.boots - boots, 1 if last < 7 else 0, last)      # only the start of 6.18, never step 2 again
            self.backups = os.path.join(self.tmp, 'backups%d' % last)

    def test_returned_every_cut_point(self):
        make_original(self.backups, unit_id())
        u = FakeUnit(returned=True)
        self.quiet(u, choose_618=True)
        n = u.nwrites
        for k in range(1, n + 1):
            for mode in ('before', 'after'):
                import shutil
                shutil.rmtree(self.backups, ignore_errors=True)
                make_original(self.backups, unit_id())
                u = FakeUnit(returned=True)
                u.cut = (k, mode)
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(PowerCut):
                        self.run_inst(u, choose_618=True)
                u.cut = None
                u.rebooted = False
                u.power_cycle()
                out = self.rerun(u, {'choose_618': True})
                self.assertEqual(out, 'ok', (k, mode))
                self.done_state(u)
                self.assertFalse(u.has(S + '/chose-4.9'))

    def test_cut_after_the_gate_before_the_intent_is_releasable(self):
        u = self.cut_unit(1, 'after')
        self.assertTrue(u.has(inst.GATE))
        self.assertFalse(u.has(inst.INTENT))
        self.quiet(u, release_gate=True)
        self.assertFalse(u.has(inst.GATE))
        self.quiet(u)
        self.done_state(u)

    def test_resume_in_prepared_goes_on(self):
        u = FakeUnit()
        self.quiet(u)
        prep = [i for i, w in enumerate(u.writes, 1) if w == ('store', inst.INTENT)][0]
        u = self.cut_unit(prep + 1, 'after')      # the gate just moved to prepared
        self.assertIn('state=prepared', u.fs[inst.GATE].decode())
        self.quiet(u)
        self.done_state(u)

    def test_cut_inside_backup_needs_release_then_runs(self):
        u = FakeUnit()
        self.quiet(u)
        k = [i for i, w in enumerate(u.writes, 1) if w[0] == 'store' and w[1].startswith(inst.WAYBACK)][2]
        u = self.cut_unit(k, 'before')
        self.assertIn('state=backup', u.fs[inst.GATE].decode())
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(Fail) as cm:
                self.run_inst(u)
        self.assertIn('--release-gate', str(cm.exception))
        self.quiet(u, release_gate=True)
        self.assertFalse(u.has(inst.GATE))
        self.assertFalse(u.has(inst.WAYBACK))
        self.rerun(u)
        self.done_state(u)

    def test_rerun_of_a_finished_move_does_nothing_dangerous(self):
        u = FakeUnit()
        self.quiet(u)
        w = len(u.writes)
        self.refused(u, 'runs 6.18')
        self.assertEqual(len(u.writes), w)

    def test_files_not_matching_the_intent_are_refused_on_resume(self):
        n = self.n_go()
        u = self.cut_unit(n, 'after')
        other = sqfs(12000, 'other-image')
        with open(self.paths['rootfs'], 'wb') as f:
            f.write(other)
        self.refused(u, 'not the ones this move was started with', expect_rootfs_sha256=sha(other))

    def n_go(self):
        u = FakeUnit()
        self.quiet(u)
        return [i for i, w in enumerate(u.writes, 1) if w[0] == 'vol'][0] + 1


class AbortAndRelease(Base):
    def cut_at_write(self, name, mode='after', nth=0):
        u = FakeUnit()
        self.quiet(u)
        ks = [i for i, w in enumerate(u.writes, 1) if w == ('vol', name) or w == ('store', name)]
        u = FakeUnit()
        u.cut = (ks[nth], mode)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(PowerCut):
                self.run_inst(u)
        u.cut = None
        u.rebooted = False
        u.power_cycle()
        return u

    def test_abort_after_each_volume_cut_before_boot_b(self):
        orig = FakeUnit()
        for name in ('uboot_b', 'system_b', S + '/slots/b.meta', S + '/slots/b.state', S + '/tries'):
            for mode in ('before', 'after', 'torn'):
                if mode == 'torn' and name.startswith(S):
                    continue
                u = self.cut_at_write(name, mode)
                if u.running == 'dead':
                    self.assertEqual(name, 'uboot_b')
                    continue
                self.quiet(u, abort=True)
                for n in inst.WRITE_VOLS:
                    self.assertEqual(bytes(u.vols[n]), bytes(orig.vols[n]), (name, mode, n))
                self.assertFalse(u.has(inst.GATE))
                self.assertFalse(u.has(inst.WAYBACK))
                self.assertFalse(u.has(S + '/slots/b.meta') or u.has(S + '/slot-volumes-618') or u.has(S + '/slots/b.state'))
                self.assertEqual(u.fs[S + '/active'], b'a\n')
                self.assertEqual(u.misc_writes, 0)

    def test_abort_refuses_after_boot_b_started(self):
        for mode in ('before', 'after'):
            u = self.cut_at_write('boot_b', mode)
            n = len(u.writes)
            msg, _ = self.refused(u, abort=True)
            self.assertRegex(msg, 'boot_b was written|runs on 4.9')
            self.assertTrue(u.has(inst.GATE))
            self.assertEqual(len(u.writes), n)
        u = self.cut_at_write('boot_b', 'before')      # the way on is a rerun, which resumes
        self.quiet(u)
        self.done_state(u)

    def test_abort_after_active_set_is_refused(self):
        u = self.cut_at_write(S + '/active', 'after')
        self.refused(u, 'abort', abort=True)
        self.assertEqual(bytes(u.vols['boot_b'][:len(BOOT618)]), BOOT618)

    def test_abort_with_a_changed_misc_or_slot_a_refuses(self):
        u = self.cut_at_write('system_b', 'after')
        u.vols['misc'][inst.MISC_SLOT_B_OFFSET] = 0x8F
        self.refused(u, 'misc', exc=Fail, abort=True)
        u = self.cut_at_write('system_b', 'after')
        u.vols['tee1'][3] = 9
        self.refused(u, 'protected', exc=Freeze, abort=True)

    def test_abort_dry_run_writes_nothing(self):
        u = self.cut_at_write('system_b', 'after')
        n = len(u.writes)
        self.quiet(u, abort=True, dry_run=True)
        self.assertEqual(len(u.writes), n)

    def test_abort_with_no_gate_or_unknown_backup(self):
        u = FakeUnit()
        self.refused(u, 'no install to abort', abort=True)
        u = self.cut_at_write('system_b', 'after')
        import shutil
        for d in os.listdir(os.path.join(self.backups, unit_id())):
            if d != 'known_hosts':
                shutil.rmtree(os.path.join(self.backups, unit_id(), d))
        self.refused(u, 'SHA256SUMS', abort=True)

    def test_abort_in_a_rescue_store_refuses(self):
        u = self.cut_at_write('system_b', 'after')
        u.store_bound = False
        self.refused(u, 'not there', abort=True)

    def test_release_gate_by_state(self):
        u = FakeUnit()
        self.quiet(u)
        gates = {}
        for st in ('opened', 'preflight', 'backup', 'prepared', 'go'):
            k = [i for i, w in enumerate(u.writes, 1) if w == ('store', inst.GATE)][('opened', 'preflight', 'backup', 'prepared', 'go').index(st)]
            v = FakeUnit()
            v.cut = (k, 'after')
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(PowerCut):
                    self.run_inst(v)
            v.cut = None
            v.power_cycle()
            self.assertIn('state=' + st, v.fs[inst.GATE].decode())
            if st == 'go':
                self.refused(v, 'never released by hand', release_gate=True)
                self.assertTrue(v.has(inst.GATE))
            else:
                self.quiet(v, release_gate=True)
                self.assertFalse(v.has(inst.GATE))
                self.assertFalse(v.has(inst.MOVE_DIR))
            self.assertEqual(self.vol_writes(v), [])

    def test_release_gate_in_prepared_compares_the_volumes(self):
        u = FakeUnit()
        self.quiet(u)
        k = [i for i, w in enumerate(u.writes, 1) if w == ('store', inst.GATE)][3]
        v = FakeUnit()
        v.cut = (k, 'after')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(PowerCut):
                self.run_inst(v)
        v.cut = None
        v.power_cycle()
        v.vols['system_b'][500] ^= 1
        self.refused(v, 'differs from the backup', exc=Freeze, release_gate=True)
        self.assertTrue(v.has(inst.GATE))

    def at_prepared(self, prepared=True):
        """A unit whose run stopped with the gate in prepared; prepared=False: cut between the intent's go and the gate's."""
        u = FakeUnit()
        self.quiet(u)
        k = [i for i, w in enumerate(u.writes, 1) if w == ('store', inst.GATE)][3]
        v = FakeUnit()
        v.cut = (k + (0 if prepared else 1), 'after')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(PowerCut):
            self.run_inst(v)
        v.cut = None
        v.power_cycle()
        self.assertEqual([kv_of(v.fs[p].decode())['state'] for p in (inst.GATE, inst.INTENT)],
                         ['prepared', 'prepared' if prepared else 'go'])
        return v

    def other_runs(self, u):
        """The ways a second run takes a prepared gate down: a refusal in a resumed run, --release-gate, --abort."""
        def declined():
            b = self.make(u)

            def no():
                inst.fail('stopped; nothing was changed on the unit')
            b.confirm = no
            return b
        return {'declined': declined, 'release': lambda: self.make(u, release_gate=True), 'abort': lambda: self.make(u, abort=True)}

    def test_going_and_releasing_in_prepared_cannot_mix(self):
        # `inner` is a whole run (clean-up included) started while `outer` waits for the lock with everything else read
        for name in ('declined', 'release', 'abort'):
            for first in ('mover', 'other'):
                u = self.at_prepared()
                mover, other = self.make(u), self.other_runs(u)[name]()
                outer, inner = (other, mover) if first == 'mover' else (mover, other)
                script = inst.AUTHORIZE_GO if outer is mover else inst.release_script(inst.WAYBACK)
                real, seen, errs = outer.locked, [], {}

                def go(i):
                    try:
                        i.go()
                    except Fail as e:
                        errs['mover' if i is mover else 'other'] = str(e)

                def locked(s, *x, **k):
                    if s == script and not seen:
                        seen.append(1)
                        if inner is mover:              # it stops right after its go; the volumes come later
                            mover.run_steps = lambda: None
                        go(inner)
                    return real(s, *x, **k)
                outer.locked = locked
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    go(outer)
                self.assertTrue(seen, (name, first))
                if first == 'mover':
                    self.assertNotIn('mover', errs)
                    self.assertEqual(kv_of(u.fs[inst.GATE].decode())['state'], 'go', name)
                    self.assertTrue(u.has(inst.INTENT) and u.has(inst.WAYBACK + '/SHA256SUMS'), name)
                    self.assertIn('other', errs)
                    self.quiet(u)
                    self.done_state(u)
                    self.assertTrue(u.has(inst.WAYBACK + '/SHA256SUMS'), name)
                else:
                    self.assertIn('nothing was written', errs['mover'])
                    self.gate_gone(u)
                    self.assertFalse(u.has(inst.WAYBACK))
                    self.assertEqual(self.vol_writes(u), [])

    def test_the_intent_decides_when_the_gate_is_behind(self):
        for kw, text in (({'release_gate': True}, 'never released by hand'), ({'one_slot': True}, 'already under way')):
            u = self.at_prepared(False)
            fs = dict(u.fs)
            self.refused(u, text, **kw)
            self.assertEqual(u.fs, fs)
        self.quiet(u)
        self.done_state(u)
        u = self.at_prepared(False)
        self.quiet(u, abort=True)
        self.gate_gone(u)
        self.assertEqual(self.vol_writes(u), [])

    def test_a_cut_release_in_prepared_can_be_released_again(self):
        w = self.at_prepared()
        n = w.nwrites
        self.quiet(w, release_gate=True)
        self.assertEqual(w.nwrites - n, 4)
        for k in range(1, 5):
            for how in ('before', 'after'):
                u = self.at_prepared()
                u.cut = (u.nwrites + k, how)
                with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(PowerCut):
                    self.run_inst(u, release_gate=True)
                u.cut = None
                u.power_cycle()
                if u.has(inst.GATE) and not u.has(inst.WAYBACK + '/SHA256SUMS'):
                    self.assertIn(b'state=backup', u.fs[inst.GATE])
                    self.refused(u, '--release-gate')           # never resumed without the way-back set
                self.quiet(u, release_gate=True)
                self.gate_gone(u)
                self.assertFalse(u.has(inst.WAYBACK))

    def test_abort_cut_at_every_write_finishes_with_another_abort(self):
        orig = FakeUnit()
        clean = self.cut_at_write(S + '/slots/b.state')
        n = clean.nwrites
        self.quiet(clean, abort=True)
        total = clean.nwrites - n
        self.assertGreater(total, 8)
        for k in range(1, total + 1):
            for how in ('before', 'after'):
                u = self.cut_at_write(S + '/slots/b.state')
                u.cut = (u.nwrites + k, how)
                with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(PowerCut):
                    self.run_inst(u, abort=True)
                u.cut = None
                u.power_cycle()
                state = kv_of(u.fs.get(inst.GATE, b'').decode()).get('state')
                if state in ('go', 'aborting'):         # a move that could still go on has its way-back set
                    self.assertTrue(u.has(inst.WAYBACK + '/SHA256SUMS') and u.has(inst.INTENT), (k, how))
                if state == 'aborting':
                    self.refused(u, 'run --abort again')
                    self.refused(u, 'never released by hand', release_gate=True)
                if state:
                    self.quiet(u, abort=True)
                self.gate_gone(u)
                self.assertFalse(u.has(inst.WAYBACK), (k, how))
                for v in inst.WRITE_VOLS:
                    self.assertEqual(bytes(u.vols[v]), bytes(orig.vols[v]), (k, how, v))

    def test_a_move_that_goes_on_while_abort_asks(self):
        # the other run, resumed at step 4, gets to `until` while the typed question of --abort is open
        orig = FakeUnit()
        for until, wins in ((4, 'abort'), (5, 'move')):
            u = self.cut_at_write(S + '/slots/b.state')
            mover, ab = self.make(u), self.make(u, abort=True)
            step = mover.do_step

            def do_step(n):
                if n > until:
                    raise KeyboardInterrupt
                step(n)
            mover.do_step = do_step
            asked = inst.confirm_go

            def ask(yes, lines, word='INSTALL'):
                if word == 'ABORT':
                    with self.assertRaises(KeyboardInterrupt):
                        mover.go()
                return asked(yes, lines, word)
            inst.confirm_go = ask
            self.addCleanup(setattr, inst, 'confirm_go', asked)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                if wins == 'abort':
                    ab.go()
                    self.gate_gone(u)
                    for v in inst.WRITE_VOLS:
                        self.assertEqual(bytes(u.vols[v]), bytes(orig.vols[v]), v)
                    mover.do_step = step
                    with self.assertRaises(Fail):       # and the mover, still alive, writes nothing more
                        mover.set_journal(5, 'started')
                else:
                    with self.assertRaises(Fail) as cm:
                        ab.go()
                    self.assertIn('Run the installer again', str(cm.exception))
                    self.assertIn(b'state=go', u.fs[inst.GATE])
                    self.assertTrue(u.has(inst.WAYBACK + '/SHA256SUMS'))
            inst.confirm_go = asked
            if wins == 'move':
                for cut in (False, True):               # also when that --abort was cut before it gave the gate back
                    if cut:
                        u.fs[inst.GATE] = u.fs[inst.GATE].replace(b'state=go', b'state=aborting')
                        self.refused(u, 'put nothing back', abort=True)
                        u.fs[inst.GATE] = u.fs[inst.GATE].replace(b'state=go', b'state=aborting')
                self.quiet(u)
                self.done_state(u)

    def test_a_restore_that_was_cut_is_done_again_by_the_next_abort(self):
        orig = FakeUnit()
        for vol in ('system_b', 'uboot_b'):
            for power in (True, False):         # the power goes, or only the connection and the unit stays up
                if power and vol == 'uboot_b':
                    continue                    # a torn loader does not start: USB only, and nothing can change that
                u = self.cut_at_write(S + '/slots/b.state')
                k = u.nwrites
                clean = self.cut_at_write(S + '/slots/b.state')
                self.quiet(clean, abort=True)
                u.cut = (clean.writes.index(('vol', vol), k) + 1, 'torn')
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(PowerCut):
                    self.run_inst(u, abort=True)
                u.cut = None
                self.assertEqual(u.torn, {vol})
                if power:
                    u.power_cycle()
                self.quiet(u, abort=True)
                self.gate_gone(u)
                self.assertFalse(u.torn)
                for v in inst.WRITE_VOLS:
                    self.assertEqual(bytes(u.vols[v]), bytes(orig.vols[v]), (vol, power, v))

    def test_a_restart_of_the_move_does_not_cut_into_an_abort(self):
        # the move is about to restart the unit (steps 2 and 7) or has just done so, when --abort runs
        for nth, stops in ((1, True), (2, False)):
            for first in ('abort', 'move'):
                u = FakeUnit()
                mover, seen, errs = self.make(u), [], []
                real = mover.locked

                def locked(s, *x, **k):
                    if s != inst.RESTART:
                        return real(s, *x, **k)
                    seen.append(1)
                    if len(seen) != nth:
                        return real(s, *x, **k)
                    if first == 'abort':
                        with contextlib.redirect_stderr(io.StringIO()):
                            try:
                                self.run_inst(u, abort=True)
                            except Fail as e:
                                errs.append(str(e))
                        self.assertFalse(u.rebooted)
                        return real(s, *x, **k)
                    rc = real(s, *x, **k)       # the script holds the lock until the unit is down
                    u.lock_busy = True
                    u.rebooted = False
                    with contextlib.redirect_stderr(io.StringIO()):
                        try:
                            self.run_inst(u, abort=True)
                        except Fail as e:
                            errs.append(str(e))
                    u.lock_busy, u.rebooted = False, True
                    return rc
                mover.locked = locked
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    if first == 'abort' and stops:
                        boots = u.boots
                        with self.assertRaises(Fail) as cm:
                            mover.go()
                        self.assertIn('the restart: the gate', str(cm.exception))
                        self.assertEqual((u.boots, u.rebooted, errs), (boots, False, []))
                        self.gate_gone(u)
                        self.assertEqual(bytes(u.vols['uboot_b']), bytes(FakeUnit().vols['uboot_b']))
                    else:
                        mover.go()
                        self.assertEqual(len(errs), 1)
                        self.done_state(u)
                self.backups = os.path.join(self.tmp, 'b%d%s' % (nth, first))

    def test_a_lost_reply_to_the_go_is_settled_by_reading(self):
        u = FakeUnit()
        u.lose_reply = 'authorize'
        self.quiet(u)
        self.assertIsNone(u.lose_reply)
        self.done_state(u)

    def test_the_real_go_and_release_scripts(self):
        import subprocess
        store = os.path.join(self.tmp, 'store')
        gate, intent, w = (p.replace(S, store) for p in (inst.GATE, inst.INTENT, inst.WAYBACK))
        release, done = inst.release_script(inst.WAYBACK), inst.release_script(inst.WAYBACK, abort=True)
        shells = [(['sh'], None)]
        bb = os.environ.get('TECHO5_BUSYBOX')
        if bb and os.access(bb, os.X_OK) and subprocess.run([bb, 'true'], stderr=subprocess.DEVNULL).returncode == 0:
            applets = os.path.join(self.tmp, 'applets')
            os.mkdir(applets)
            for n in subprocess.run([bb, '--list'], stdout=subprocess.PIPE).stdout.decode().split():
                os.symlink(bb, os.path.join(applets, n))
            shells.append(([bb, 'sh'], dict(os.environ, PATH=applets)))
        g = self.make(FakeUnit())
        g.mid = 'x1'

        def put(gs, i, iid='x1'):
            import shutil
            shutil.rmtree(store, ignore_errors=True)
            os.makedirs(os.path.dirname(intent))
            os.makedirs(w)
            for p, t in ((gate, 'id=x1\nowner=installer\nstate=%s\n' % gs), (intent, i and 'id=%s\nstate=%s\nfig=1\n' % (iid, i)),
                         (w + '/SHA256SUMS', 's')):
                if t:
                    with open(p, 'w') as fh:
                        fh.write(t)
        for shell, env in shells:
            def start(s, states=('prepared',)):
                return subprocess.Popen(shell + ['-c', (LOCK_PRE + g.guard(states) + s).replace(S, store)], stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, env=env)

            def sh(s, states=('prepared',)):
                p = start(s, states)
                p.communicate()
                return p.returncode
            for i in ('prepared', 'go'):
                put('prepared', i)
                self.assertEqual(sh(inst.AUTHORIZE_GO), 0)
                self.assertEqual((rt(gate), rt(intent)), ('id=x1\nowner=installer\nstate=go\n', 'id=x1\nstate=go\nfig=1\n'))
                self.assertEqual(sh(release), 66)
                self.assertTrue(os.path.exists(w + '/SHA256SUMS'))
            for i, iid in ((None, 'x1'), ('done', 'x1'), ('prepared', 'x2')):
                put('prepared', i, iid)
                self.assertEqual(sh(inst.AUTHORIZE_GO), 68)
                self.assertIn('state=prepared', rt(gate))
            put('prepared', 'go')
            self.assertEqual(sh(release), 68)
            self.assertTrue(os.path.exists(w + '/SHA256SUMS') and os.path.exists(intent))
            for i in ('prepared', None):
                put('prepared', i)
                self.assertEqual(sh(release), 0)
                self.assertFalse(any(os.path.exists(p) for p in (gate, os.path.dirname(intent), w)))
                self.assertEqual(sh(inst.AUTHORIZE_GO), 66)
            put('backup', None)                     # a full disk (no aside file can be written) does not stop the removal
            os.mkdir(gate + '.new')
            self.assertEqual(sh(release, ('backup',)), 0)
            self.assertFalse(any(os.path.exists(p) for p in (gate, w)))
            put('aborting', 'go')
            self.assertEqual(sh(release, ('aborting',)), 68)
            self.assertEqual(sh(done.replace('rm -rf', 'false', 1), ('aborting',)), 1)
            self.assertIn('state=backup', rt(gate))
            self.assertIn('state=prepared', rt(intent))
            put('aborting', 'go')
            self.assertEqual(sh(done, ('aborting',)), 0)
            self.assertFalse(any(os.path.exists(p) for p in (gate, os.path.dirname(intent), w)))
            put('prepared', 'prepared')             # a release that stops half way leaves the gate in backup
            self.assertNotEqual(sh(release.replace('rm -rf', 'false', 1)), 0)
            self.assertIn('state=backup', rt(gate))
            for _ in range(4):                      # both at once on the real lock: one wins whole, the other writes nothing
                put('prepared', 'prepared')
                two = [start(inst.AUTHORIZE_GO), start(release)]
                for p in two:
                    p.communicate()
                self.assertEqual(sorted(p.returncode for p in two), [0, 66])
                self.assertEqual(os.path.exists(w + '/SHA256SUMS') and 'state=go' in rt(gate), two[0].returncode == 0)

    def test_release_gate_never_takes_a_foreign_gate(self):
        u = FakeUnit()
        u.fs[inst.GATE] = b'id=q\nowner=echod\ndirection=return\nstate=active\n'
        self.refused(u, 'not this installer', release_gate=True)
        self.assertIn(inst.GATE, u.fs)

    def test_release_gate_without_gate(self):
        u = FakeUnit()
        self.quiet(u, release_gate=True)
        self.assertEqual(u.writes, [])


class Stubs(Base):
    def test_no_misc_writer_exists(self):
        src = rt(os.path.join(HERE, 'install-brownie618.py'))
        self.assertNotIn('patched_misc(', src)
        self.assertNotIn('SLOT_B_GOOD_BYTE', src)
        self.assertNotIn('MISC_B_PRE', src)


class Rows59(Base):
    """9.5 rows the installer touches: the return phase appears while the installer runs; the gate it keeps."""

    def test_a_return_phase_stops_every_write_and_release(self):
        u = FakeUnit()
        u.fs[inst.PHASE] = b'armed\n'
        self.refused(u, 'return phase')
        self.assertEqual(u.writes, [])

    def test_installer_does_not_touch_return_files(self):
        u = FakeUnit()
        self.quiet(u)
        for w in u.writes:
            p = w[1] if isinstance(w[1], str) else ' '.join(w[1])
            self.assertNotIn('return-49/', p)
            self.assertNotIn('update-618', p)


class Readers63(Base):
    """6.3: on a unit that is not TECHO5 only, the old marker name is never written or cleared by the installer."""

    def test_only_the_new_marker_is_written(self):
        u = FakeUnit()
        self.quiet(u)
        self.assertNotIn(S + '/slot-volumes', u.fs)
        self.assertTrue(all(w[1] != S + '/slot-volumes' for w in u.writes if w[0] == 'store'))
        self.assertFalse(any(w[0] == 'rm' and S + '/slot-volumes' in w[1] for w in u.writes))

    def test_old_marker_in_returned_state_is_refused_not_cleared(self):
        make_original(self.backups, unit_id())
        u = FakeUnit(returned=True)
        u.fs[S + '/slot-volumes'] = b'system_b\n'
        self.refused(u, 'is not in use there', choose_618=True)
        self.assertIn(S + '/slot-volumes', u.fs)

    def test_the_4_9_boots_of_the_move_ignore_the_new_marker(self):
        # at the step-2 reboot the new marker is not there yet (step 4); at no 4.9 boot does the old name exist
        u = FakeUnit()
        seen = []
        u.hooks.append(lambda unit, cmd: seen.append((unit.running, unit.has(S + '/slot-volumes'), unit.has(inst.MARKER_618)))
                       if inst.RESTART in cmd else None)
        self.quiet(u)
        self.assertEqual(seen[0], ('49', False, False))
        self.assertEqual(seen[1], ('49', False, True))     # the second reboot is into 6.18 with the marker in place


class Review2(Base):
    """The second review's findings, one test each."""

    def test_6_18_self_test_line_is_not_a_storage_error_but_a_second_one_is(self):
        u = FakeUnit()                      # the 6.18 dmesg has the expected self-test line; the move must not freeze on it
        self.quiet(u)
        self.done_state(u)
        u = FakeUnit()
        u.dmesg618 = GOOD618_DMESG + SELF_LINE + '\n'
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(Freeze):
                self.run_inst(u)
        u = FakeUnit()
        u.dmesg = GOOD_DMESG + SELF_LINE + '\n'          # on 4.9 the line is an error
        self.refused(u, 'storage not healthy', exc=Freeze)

    def test_resume_inside_the_tries_window_of_a_6_18_boot(self):
        u = FakeUnit()
        k = [i for i, w in enumerate(FakeUnit().writes, 1)]
        t = FakeUnit()
        self.quiet(t)
        cut = [i for i, w in enumerate(t.writes, 1) if w[0] == 'store' and w[1].endswith('move-618/steps')]
        # cut after the step-7 journal 'done' write: 6.18 is up, tries is still a bare count
        k = [i for i in cut][-3]
        u.cut = (k, 'after')
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(PowerCut):
                self.run_inst(u)
        u.cut = None
        u.power_cycle()
        self.assertEqual(u.running, '618')
        self.assertEqual(u.fs[S + '/tries'], b'1\n')
        self.quiet(u)
        self.done_state(u)

    def test_low_space_wording_is_the_owners_card(self):
        self.assertEqual(inst.LOW_SPACE_TEXT, 'This Dot 4 does not have room for any way back to 4.9 after this update. '
                         'Going back would need a full reinstall over USB from a computer.')
        self.assertIn('has not been shown to work yet', inst.LOW_SPACE_CAVEAT)
        u = FakeUnit()
        u.avail_kb = 50000
        a = self.args()
        a.yes = False
        out = io.StringIO()
        saved = (inst.interactive, __builtins__['input'] if isinstance(__builtins__, dict) else __builtins__.input)
        import builtins
        answers = iter(['USB-ONLY', 'INSTALL'])
        inst.interactive = lambda: True
        builtins.input = lambda prompt='': next(answers)
        try:
            with contextlib.redirect_stdout(out):
                inst.Install(a, u, sleep=lambda n: None, clock=iter(range(1, 10 ** 6)).__next__, wallclock=lambda: 1000000).go()
        finally:
            inst.interactive, builtins.input = saved
        self.assertIn(inst.LOW_SPACE_TEXT, out.getvalue())
        self.assertIn(inst.LOW_SPACE_CAVEAT, out.getvalue())
        self.assertNotIn('the installer', out.getvalue().split(inst.LOW_SPACE_TEXT)[1].split('Type')[0])

    def test_way_back_set_counts_against_the_space_on_a_standard_unit(self):
        ok, need = inst.way_back_check(10 ** 9, inst.tree_credit(40000 * 1024), len(IMAGE618), 44 * 10 ** 6, 50 * 10 ** 6)
        self.assertTrue(ok)
        probe = FakeUnit()
        self.quiet(probe)
        w = 5000 + 2000 + 4096 + inst.MB // 10
        u = FakeUnit()
        u.avail_kb = -(-need // 1024) + 20          # 20 KiB over the need, less than W
        self.assertGreater(w, 20 * 1024)
        self.refused(u, '--accept-usb-only')
        self.assertEqual(self.vol_writes(u), [])
        # the same unit with W's worth more room keeps the way back
        u = FakeUnit()
        u.avail_kb = -(-need // 1024) + 20 + w // 1024 + 1
        self.quiet(u)
        self.assertTrue(u.has(inst.WAYBACK))

    def test_the_22_mb_short_case_is_the_usb_only_path(self):
        u = FakeUnit()
        u.avail_kb = 90000 - 22000
        self.refused(u, '--accept-usb-only')
        u = FakeUnit()
        u.avail_kb = 90000 - 22000
        self.quiet(u, accept_usb_only=True)
        self.assertTrue(u.fs[inst.RETURN_MODE].startswith(b'mode=usb-only\n'))
        self.assertFalse(u.has(inst.WAYBACK))

    def test_reset_stale_of_the_6_18_records_passes_prepare(self):
        u = FakeUnit()
        for m in ('slot-volumes-618', 'slots/b.meta', 'slots/a.meta', 'return-49-mode'):
            u.fs['%s/%s' % (S, m)] = b'stale\n'
        self.quiet(u, reset_stale_618=True)
        self.done_state(u)

    def test_reset_stale_then_abort_does_not_bring_the_stale_records_back(self):
        t = FakeUnit()
        self.quiet(t)
        k = [i for i, w in enumerate(t.writes, 1) if w == ('vol', 'system_b')][0]
        u = FakeUnit()
        for m in ('slot-volumes-618', 'slots/b.meta'):
            u.fs['%s/%s' % (S, m)] = b'stale\n'
        u.cut = (k + 3, 'after')
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(PowerCut):
                self.run_inst(u, reset_stale_618=True)
        u.cut = None
        u.power_cycle()
        self.quiet(u, abort=True)
        self.assertFalse(u.has(S + '/slot-volumes-618'))
        self.assertFalse(u.has(S + '/slots/b.meta'))

    def test_step_2_needs_the_payload_and_the_committed_boot(self):
        u = FakeUnit()
        u.hooks.append(lambda unit, cmd: (unit.fs.__setitem__(S + '/tries', b'1\n'), setattr(unit, 'commit_in', 10 ** 9)) if unit.boots == 2 else None)
        self.refused(u, 'commit its boot')
        self.assertNotIn('2 done', u.fs[inst.STEPS].decode())
        u = FakeUnit()
        u.hooks.append(lambda unit, cmd: unit.vols['system_b'].__setitem__(slice(0, 4), b'junk') if unit.boots == 2 else None)
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(Fail):
                self.run_inst(u)
        self.assertNotIn('2 done', u.fs[inst.STEPS].decode())

    def test_a_journal_done_alone_does_not_skip_the_reboot_steps(self):
        u = FakeUnit()
        i = self.make(u)
        i.running = '618'
        i.journal = {2: ('done', 'boot_id=' + u.boot_id), 7: ('done', 'boot_id=' + u.boot_id)}
        i.vols = {n: {'name': n, 'dev': KEY % k, 'data': SIZES[n]} for k, n in enumerate(SIZES)}
        i.target = {n: 'a' * 64 for n in inst.MOVE_VOLS}
        self.assertFalse(i.evidence(2))
        self.assertFalse(i.evidence(7))

    def test_step_8_needs_a_boot_id_that_differs_from_step_7s(self):
        u = FakeUnit()
        self.quiet(u)
        i = self.make(u)
        i.running = '618'
        i.vols = {n: {'name': n, 'dev': KEY % k, 'data': SIZES[n]} for k, n in enumerate(SIZES)}
        i.target = {n: 'a' * 64 for n in inst.MOVE_VOLS}
        i.journal = {7: ('done', 'boot_id=' + u.boot_id)}
        with self.assertRaises(Freeze) as cm:
            i.step8()
        self.assertIn('boot id recorded before the step-7 reboot', str(cm.exception))

    def test_abort_with_an_unknown_started_volume_freezes(self):
        t = FakeUnit()
        self.quiet(t)
        k = [i for i, w in enumerate(t.writes, 1) if w == ('vol', 'system_b')][0]
        u = FakeUnit()
        u.cut = (k, 'before')
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(PowerCut):
                self.run_inst(u)
        u.cut = None
        u.power_cycle()
        u.set_vol('system_b', b'garbage' * 300)
        self.refused(u, 'in-flight', exc=Freeze, abort=True)

    def test_no_built_in_figures_for_the_signed_4_9_tree(self):
        self.assertFalse(hasattr(inst, 'DOC_T49'))
        u = FakeUnit()
        i = self.make(u)
        i.a.t49_bytes = None
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(Fail) as cm:
                i.go()
        self.assertIn('--t49-bytes', str(cm.exception))
        self.assertEqual(self.vol_writes(u), [])
        self.assertIsNone(inst.parse_args(['--host', HOST]).t49_bytes)

    def test_rescue_text_says_usb_until_section_8(self):
        self.assertIn('every rescue is USB', inst.RESCUE)
        self.assertIn('FREEZE', inst.FREEZE_RESCUE)


class Review3(Base):
    def cut_before_vol(self, name, mode='before'):
        t = FakeUnit()
        self.quiet(t)
        k = [i for i, w in enumerate(t.writes, 1) if w == ('vol', name)][0]
        u = FakeUnit()
        u.cut = (k, mode)
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(PowerCut):
                self.run_inst(u)
        u.cut = None
        u.power_cycle()
        return u

    def abort_args(self, u, **kw):
        a = self.args(abort=True, **kw)
        return a

    def test_abort_of_a_marked_volume_needs_no_inputs_and_never_reads_it(self):
        u = self.cut_before_vol('system_b', 'torn')
        self.assertIn('system_b', u.torn)
        a = self.args(abort=True)
        a.uboot = a.kernel_fit = a.rootfs = None
        with contextlib.redirect_stdout(io.StringIO()):
            inst.Install(a, u, sleep=lambda x: None, wallclock=lambda: 1000000).go()
        self.assertNotIn('damaged volume', u.dmesg)                # no read of the marked volume was tried
        self.assertNotIn('system_b', u.torn)
        self.assertEqual(bytes(u.vols['system_b']), bytes(FakeUnit().vols['system_b']))
        self.assertFalse(u.has(inst.GATE))

    def test_abort_without_inputs_refuses_plainly_when_a_volume_is_unknown(self):
        u = self.cut_before_vol('system_b', 'before')
        u.vols['system_b'][5:30] = b'garbage-not-a-prefix-x'
        for drop in (('uboot', 'kernel_fit', 'rootfs'), ('rootfs',), ('kernel_fit',)):
            a = self.args(abort=True)
            for d in drop:
                setattr(a, d, None)
            n = len(u.writes)
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(Fail) as cm:
                    inst.Install(a, u, sleep=lambda x: None, wallclock=lambda: 1000000).go()
            self.assertNotIsInstance(cm.exception, Freeze)
            self.assertRegex(str(cm.exception), 'with the same --kernel-fit, --rootfs|together')
            self.assertEqual(len(u.writes), n)
            self.assertNotIn('FREEZE:', err.getvalue())
        a = self.args(abort=True, dry_run=True)
        a.uboot = a.kernel_fit = a.rootfs = None
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(Fail):
                inst.Install(a, u, sleep=lambda x: None, wallclock=lambda: 1000000).go()      # --dry-run detects it too

    def test_abort_without_inputs_is_fine_when_volumes_are_known(self):
        t = FakeUnit()
        self.quiet(t)
        k = [i for i, w in enumerate(t.writes, 1) if w == ('store', S + '/slots/b.meta')][0]
        u = FakeUnit()
        u.cut = (k, 'after')
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(PowerCut):
                self.run_inst(u)
        u.cut = None
        u.power_cycle()
        a = self.args(abort=True)
        a.uboot = a.kernel_fit = a.rootfs = None
        with contextlib.redirect_stdout(io.StringIO()):
            inst.Install(a, u, sleep=lambda x: None, wallclock=lambda: 1000000).go()
        self.assertFalse(u.has(inst.GATE))

    def test_abort_checks_the_files_against_the_move_record(self):
        u = self.cut_before_vol('system_b', 'torn')
        other = sqfs(12000, 'other-image')
        with open(self.paths['rootfs'], 'wb') as f:
            f.write(other)
        self.refused(u, 'not the ones this move was started with', abort=True, expect_rootfs_sha256=sha(other))

    def test_tries_on_4_9_must_be_the_exact_step_4_record(self):
        i = self.make(FakeUnit())
        i.running = '49'
        i.intent = {'release': 'x', 'min_abi': '1', 'image_sha256': 'a' * 64, 'image_size': '1', 'installed_at': '1'}
        i.unit.fs[S + '/tries'] = b'0 healthy\n'
        self.assertFalse(i.record_ok('tries'))
        i.unit.fs[S + '/tries'] = b'1\n'
        self.assertFalse(i.record_ok('tries'))
        i.unit.fs[S + '/tries'] = b'0 b618\n'
        self.assertTrue(i.record_ok('tries'))
        i.running = '618'
        i.unit.fs[S + '/tries'] = b'3\n'
        self.assertTrue(i.record_ok('tries'))

    def test_a_cut_at_the_tries_write_leaves_0_b618_before_boot_b(self):
        t = FakeUnit()
        self.quiet(t)
        k = [i for i, w in enumerate(t.writes, 1) if w == ('store', S + '/tries')][0]
        u = FakeUnit()
        u.cut = (k, 'after')
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(PowerCut):
                self.run_inst(u)
        self.assertEqual(u.fs[S + '/tries'], b'0 b618\n')
        self.assertEqual(bytes(u.vols['boot_b'][8:11]), b'K49')
        u.cut = None
        u.power_cycle()                  # a 4.9 boot has since committed `0 healthy` or counted: step 4 is not done
        self.quiet(u)
        self.done_state(u)

    def test_step_2_rerun_does_not_reboot_again_when_the_unit_already_did(self):
        t = FakeUnit()
        self.quiet(t)
        v = [i for i, w in enumerate(t.writes, 1) if w == ('vol', 'uboot_b')][0]
        steps = [i for i, w in enumerate(t.writes, 1) if w == ('store', inst.STEPS) and i > v]
        u = FakeUnit()
        u.cut = (steps[2], 'before')           # the journal write that says step 2 is done
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(PowerCut):
                self.run_inst(u)
        u.cut = None
        u.fs[S + '/tries'] = b'1\n'            # the 4.9 boot has not committed yet
        u.commit_in = 3
        self.assertEqual(u.boots, 2)
        self.assertIn('2 started', u.fs[inst.STEPS].decode())
        seen = []
        u.hooks.append(lambda unit, cmd: seen.append(unit.boots) if 'ubiupdatevol' in cmd and unit.vols['system_b'][:4] == b'hsqs' else None)
        self.quiet(u)
        self.done_state(u)
        self.assertEqual(seen[0], 2)
        self.assertEqual(u.boots, 3)          # only the step-7 reboot followed


class ShellHealth(unittest.TestCase):
    """The real health() shell string, run under dash and the ramdisk's busybox sh, against real-format dmesg."""

    SELF = '[   48.712345] ubi0 error: 0xffff80008049f968: cannot open device 0, volume 2, error -30'
    ERR = '[    1.000000] ubifs error: bad thing'
    SHELLS = [['dash', '-c'], [os.environ.get('TECHO5_BUSYBOX', ''), 'sh', '-c']]

    def count(self, shell, running, dm, tolerate=False):
        import subprocess
        cap = {}

        class I:
            pass
        o = I()
        o.running = running
        o.tolerate_damaged = tolerate
        o.allow_marker = set()

        def sh_rc(cmd):
            cap['c'] = cmd
            raise SystemExit
        o.sh_rc = o.read_rc = sh_rc
        try:
            inst.Install.health(o)
        except SystemExit:
            pass
        script = 'dmesg() { printf "%s" \'' + dm.replace("'", "'\\''") + '\'; }; ' + cap['c']
        r = subprocess.run(shell + [script], capture_output=True, text=True, timeout=30)
        return [ln for ln in r.stdout.splitlines() if ln.startswith('DMESG')]

    def test_counts(self):
        import shutil
        ran = 0
        for sh in self.SHELLS:
            if not (shutil.which(sh[0]) or os.path.exists(sh[0])):
                continue
            ran += 1
            ok = 'ok\n'
            cases = [('618', ok + self.SELF + '\n', 'DMESG 0'), ('618', ok + self.SELF + '\n' + self.SELF + '\n', 'DMESG 1'),
                     ('618', ok + self.SELF + '\n' + self.ERR + '\n', 'DMESG 1'), ('618', ok + self.ERR + '\n', 'DMESG 1'),
                     ('618', ok, 'DMESG 0'), ('49', ok + self.SELF + '\n', 'DMESG 1')]
            for running, dm, want in cases:
                self.assertEqual(self.count(sh, running, dm), [want], (sh[0], running, dm))
            dam = '[   2.0] ubi0 error: vol_cdev_read: damaged volume, update marker is set'
            # the one expected line is not counted while a known cut is handled; any other UBI error still is
            self.assertEqual(self.count(sh, '49', ok + dam + '\n', tolerate=True), ['DMESG 0'])
            self.assertEqual(self.count(sh, '49', ok + dam + '\n'), ['DMESG 1'])
            self.assertEqual(self.count(sh, '49', ok + dam + '\n' + self.ERR + '\n', tolerate=True), ['DMESG 1'])
        self.assertGreaterEqual(ran, 1)


class Containment(unittest.TestCase):
    """The test-only module is not in this repository (design 14.2): the shipped installer has no such flag and no
    file in the tree names the module or the flag. No allow-list. The names are built here so this file does not name them."""

    MODULE = 'install_brownie618_' + 'testunit'
    FLAG = '--test-unit-a-' + 'nonstock'
    ENV = 'T5_TEST_UNIT_' + 'ONLY'

    @classmethod
    def scan_artifacts(cls, paths):
        bad = []
        for p in paths:
            if cls.MODULE in os.path.basename(p):
                bad.append(p)
                continue
            try:
                with open(p, 'rb') as f:
                    blob = f.read()
            except OSError:
                continue
            if any(n.encode() in blob for n in (cls.FLAG, cls.MODULE, cls.ENV)):
                bad.append(p)
        return bad

    def test_nothing_in_the_tree_names_the_module_or_the_flag(self):
        root = os.path.dirname(HERE)
        files = []
        for dp, dn, fn in os.walk(root):
            dn[:] = [d for d in dn if d not in ('.git', '__pycache__', 'build', 'backups')]
            files += [os.path.join(dp, f) for f in fn if not f.endswith('.pyc')]
        self.assertGreater(len(files), 20)
        self.assertEqual(self.scan_artifacts(files), [])

    def test_shipped_installer_has_no_flag_and_refuses_a_non_stock_a(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit):
                inst.parse_args(['--host', HOST, self.FLAG, 'x'])
        self.assertIn('unrecognized arguments', err.getvalue())

    def test_the_scan_catches_a_leak(self):
        with tempfile.TemporaryDirectory() as d:
            ok, name, flag = (os.path.join(d, n) for n in ('ok.txt', self.MODULE + '.py', 'doc.md'))
            with open(ok, 'w'):
                pass
            with open(name, 'w'):
                pass
            with open(flag, 'w') as f:
                f.write('use ' + self.FLAG)
            self.assertEqual(self.scan_artifacts([ok, name, flag]), [name, flag])


class NoPrivateData(unittest.TestCase):
    def test_no_private_paths(self):
        pats = [r'192\.168\.', r'/home/', r'/srv/dev', r'\b10\.\d+\.\d+\.\d+\b', r'\bG[0-9A-Z]{15}\b']
        for name in ('install-brownie618.py', 'test_install_brownie618.py', os.path.join('..', 'docs', 'install-brownie.md'),
                     os.path.join('..', 'docs', 'dot4-details.md')):
            text = rt(os.path.join(HERE, name))
            if name.endswith('install-brownie.md'):
                text = text[text.index('## Dot 4 on Linux 6.18'):]
            for line in text.splitlines():
                if 'pats = [' in line:
                    continue
                for p in pats:
                    self.assertIsNone(re.search(p, line), '%s: %r' % (name, line))

    def test_no_tool_names_in_files(self):
        for name in ('install-brownie618.py', 'test_install_brownie618.py'):
            text = rt(os.path.join(HERE, name)).lower()
            for word in ('cla' + 'ude', 'anthro' + 'pic', 'gem' + 'ini', 'son' + 'net', 'o' + 'pus', 'co' + 'dex'):
                self.assertNotIn(word, text)


if __name__ == '__main__':
    unittest.main()
