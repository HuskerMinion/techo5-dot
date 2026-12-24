#!/usr/bin/env python3
"""Offline tests for the two installer modes of install-brownie618.py: --way-back (item 7) and --usb-reinstall (item 10).

    cd tools && python3 -m unittest test_install_brownie618_modes

They run on the FakeUnit of test_install_brownie618.py, extended here with the return phase machine of the 6.18 boot ramdisk, a
4.9 side with and without the unit's own hook, and a rescue. The USB side is a fake transport; fastboot, ssh and the network are
never called (a PATH guard fails the run if one is). Every address is nohost.invalid.
"""
import base64
import contextlib
import gzip
import hashlib
import io
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tarfile
import types
import unittest

import test_install_brownie618 as T

inst = T.inst
S = inst.STORE
Fail, Freeze = T.Fail, T.Freeze
RealUsb = inst.UsbTransport           # the tests put another in its place
kv_of = T.kv_of
sha = T.sha


class Sized(bytes):
    """A file whose size (what `wc -c` reports) is larger than its bytes: for the space figures."""

    def __new__(cls, data, size):
        o = super().__new__(cls, data)
        o.size = size
        return o

    def __len__(self):
        return self.size


lib = sys.modules['techo5lib']


def sign(msg):
    """An ed25519 signature (RFC 8032, 5.1.6) with a key made up here, and that key's public half, in base64."""
    h = hashlib.sha512(hashlib.sha256(b'made up for the tests').digest()).digest()
    a = int.from_bytes(h[:32], 'little') & ((1 << 254) - 8) | (1 << 254)

    def enc(p):
        z = pow(p[2], lib._P - 2, lib._P)
        return (p[1] * z % lib._P | (p[0] * z % lib._P & 1) << 255).to_bytes(32, 'little')

    def num(*parts):
        return int.from_bytes(hashlib.sha512(b''.join(parts)).digest(), 'little') % lib._L
    pub = enc(lib._point_mul(a, lib._G))
    n = num(h[32:], msg)
    r = enc(lib._point_mul(n, lib._G))
    return base64.b64encode(r + ((n + num(r, pub, msg) * a) % lib._L).to_bytes(32, 'little')), base64.b64encode(pub).decode()


NEW_TREE = {'sbin/init': b'init2', 'etc/techo5/boot.sh': b'#!/bin/sh\n#2\n', 'etc/techo5-release': b'4.9 new\n'}


def first_word(b):
    t = b.decode().split('\n', 1)[0].split()
    return t[0] if t else ''


class RUnit(T.FakeUnit):
    """The moved unit (6.18), with a return phase machine in the boot ramdisk, a 4.9 side and a rescue."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.return_tools = ['boot_b_writer']
        self.slotctl_tools = None
        self.hook = False
        self.rescue_mode = False
        self.held = {}              # path under the store -> KB it holds while it exists (for the df figures)
        self.ramdisk_phase = 'boot-written'
        self.phase_log = []
        self.phase_lines = []
        self.auth_seen = []
        self.dmesg_err = False
        self.dmesg_fails = False
        self.fill_after_flash = 0
        self.flashed = False
        self.ramdisk_ran = 0

    # --- the commands this adds
    def exec(self, cmd, data=None, shield=False, timeout=None):
        if self.rescue_mode:
            cmd = cmd.replace(inst.RESCUE_STORE, S)
        return super().exec(cmd, data, shield, timeout)

    def dispatch(self, cmd, data, shield):
        if self.hook and self.running == '49':
            self.run_hook()
        if cmd == 'slotctl verify b':
            return '' if self.fs.get(S + '/slots/b.state') == b'good\n' else (1, b'')
        if cmd == 'cat ' + inst.RETURN_TOOLS:
            return '\n'.join(self.return_tools) + '\n'
        m = re.match(r'm=\$\(cat /sys/class/ubi/(\S+)/upd_marker\); d=\$\(dmesg\)', cmd)
        if m:
            if self.dmesg_fails or not self.dmesg.strip():
                return 4, b''
            text = '\n'.join(ln for ln in self.dmesg.splitlines() if inst.DAMAGED_LINE not in ln)     # the expected line is not counted
            errs = len(re.findall(inst.DMESG_ERRORS, text, re.I | re.M)) + (1 if self.dmesg_err else 0)
            return 'MARK=%d ERR=%d' % (1 if 'system_b' in self.torn else 0, errs)
        if cmd.startswith('df -k /data'):
            return 'ubi0:userdata 180000 1000 %d 2%% /data' % self.avail()
        return super().dispatch(cmd, data, shield)

    def avail(self):
        extra = sum(kb for rel, kb in self.held.items() if not self.has(S + '/' + rel))
        return self.avail_kb + extra - (self.fill_after_flash if self.flashed else 0)

    # --- the locked writes: the return direction's guards
    GATE_CASE = re.compile(r"case \"\$\(sed -n 's/\^id=//p' (\S+)\) \$\(sed -n 's/\^state=//p' \S+\) \$\(sed -n 's/\^direction=//p' \S+\)\" "
                           r"in (.+?)\) ;; \*\) exit 66;; esac; ")
    PHASE_CASE = re.compile(r"case \"\$\(sed -n '1\{s/ \.\*//;p\}' (\S+)\)\" in (.+?)\) ;; \*\) exit 67;; esac; ")

    def locked_script(self, script, data):
        before = (self.fs.get(inst.PHASE), self.fs.get(inst.RETURN_AUTH))
        r = self.locked_script_inner(script, data)
        if self.fs.get(inst.PHASE) != before[0] and self.fs.get(inst.PHASE) is not None and \
                (not self.phase_lines or self.phase_lines[-1] != self.fs[inst.PHASE].decode()):
            self.phase_log.append(first_word(self.fs[inst.PHASE]))
            self.phase_lines.append(self.fs[inst.PHASE].decode())
        if self.fs.get(inst.RETURN_AUTH) != before[1] and self.fs.get(inst.RETURN_AUTH) is not None:
            self.auth_seen.append(self.fs[inst.RETURN_AUTH].decode())
        return r

    def locked_script_inner(self, script, data):
        m = self.GATE_CASE.match(script)
        if m:
            g = kv_of(self.fs.get(m.group(1), b'').decode())
            have = '%s %s %s' % (g.get('id', ''), g.get('state', ''), g.get('direction', ''))
            if have not in re.findall(r'"([^"]+)"', m.group(2)):
                return 66, b''
            rest = script[m.end():]
            mp = re.match(r'\[ ! -e (\S+) \] \|\| exit 67; ', rest)
            if mp:
                if self.has(mp.group(1)):
                    return 67, b''
                rest = rest[mp.end():]
            else:
                mp = self.PHASE_CASE.match(rest)
                if mp:
                    word = first_word(self.fs.get(mp.group(1), b''))
                    if word not in re.findall(r'"([^"]*)"', mp.group(2)):
                        return 67, b''
                    rest = rest[mp.end():]
            return self.body(rest, data)
        if script.startswith('[ ! -e ') or script.startswith('case "$(sed'):
            return super().locked_script(script, data)
        return self.body(script, data)

    def body(self, rest, data):
        if rest == 'slotctl return49':
            return self.slotctl_return49()
        m = re.fullmatch(r'ubiupdatevol -s (\d+) (\S+) - && sync && \[ "\$\(head -c (\d+) (\S+) \| sha256sum \| cut -d" " -f1\)" = (\w+) \] '
                         r'&& echo (.+) > (\S+)\.new && mv -f \S+\.new \S+ && sync', rest)
        if m:                       # the payload write: volume, hash check of what was written, phase rename: one locked call
            name = self.dev_name(m.group(2))
            r = self.vol_write(name, int(m.group(1)), data)
            if r not in ('', b''):
                return r
            if sha(bytes(self.vols[name][:int(m.group(3))])) != m.group(5):
                return 1, b''
            self.writes.append(('store', inst.PHASE))
            self.fs[inst.PHASE] = (shlex.split(m.group(6))[0] + '\n').encode()
            return 0, b''
        m = re.fullmatch(r'ubiupdatevol -s (\d+) (\S+) - && sync', rest)
        if m:
            return self.vol_write(self.dev_name(m.group(2)), int(m.group(1)), data)
        return super().locked_script('[ ! -e /nonexistent ] || exit 66; [ ! -e /nonexistent ] || exit 67; ' + rest, data)

    def die(self, text):
        return 1, text.encode() + b'\n'

    def slotctl_return49(self):
        """cmd_return49 of slotctl: the mode first, then the assets and slot b, then requested and armed (two writes)."""
        if self.has(inst.RETURN_MODE):
            m = inst.parse_return_mode(self.fs[inst.RETURN_MODE].decode())
            return self.die(inst.NO_WIRELESS_TEXT if m == 'installer-only' else inst.USB_ONLY_TEXT)
        if 'boot_b_writer' not in (self.slotctl_tools if self.slotctl_tools is not None else self.return_tools):
            return self.die('this unit\'s boot ramdisk has no boot_b writer yet; the way back is not available')
        if self.has(inst.PHASE):
            return self.die('a return is already in progress')
        g = kv_of(self.fs.get(inst.GATE, b'').decode())
        if g.get('direction') != 'return' or g.get('state') != 'active':
            return self.die('the return assets are not staged')
        auth = kv_of(self.fs.get(inst.RETURN_AUTH, b'').decode())
        fit = self.fs.get(inst.RETURN_FIT, b'')
        if sha(self.fs.get(inst.RETURN_TREE_LIST, b'')) != auth.get('tree_list_sha256'):
            return self.die('the staged tree.list does not match return-49/auth')
        if sha(fit) != auth.get('fit_sha256') or str(len(fit)) != auth.get('fit_size'):
            return self.die('the staged boot image does not match return-49/auth')
        if self.fs.get(S + '/slots/b.state') != b'good\n':
            return self.die('slot b is not good; the way back needs it as the fallback')
        for word in ('requested', 'armed'):
            self.writes.append(('store', inst.PHASE))
            cut = self.tick('store')
            if cut == 'before':
                raise T.PowerCut()
            self.fs[inst.PHASE] = ('%s id=%s entry=wireless\n' % (word, auth['id'])).encode()
            self.phase_log.append(word)
            self.phase_lines.append(self.fs[inst.PHASE].decode())
            if cut in ('after', 'torn'):
                raise T.PowerCut()
        return 0, b'slotctl: return armed\n'

    # --- the boot ramdisk's return mode (init-brownie, simplified to what the installer can observe)
    def power_cycle(self):
        g = kv_of(self.fs.get(inst.GATE, b'').decode())
        if self.has(inst.PHASE) and g.get('direction') == 'return' and self.boot_decision() == '618' and not self.rescue_mode:
            self.ramdisk()
        super().power_cycle()

    def cancel_ramdisk(self):
        self.drop(inst.PHASE)
        self.drop(inst.RETURN_DIR)
        self.drop(inst.GATE)

    def ramdisk(self):
        line = self.fs[inst.PHASE].decode().split('\n', 1)[0].split()
        word, fields = line[0], dict(p.split('=', 1) for p in line[1:] if '=' in p)
        if word != 'armed':
            return
        self.ramdisk_ran += 1
        self.fs[inst.RETURN_ATTEMPTS] = str(self.ramdisk_ran).encode()
        auth = kv_of(self.fs.get(inst.RETURN_AUTH, b'').decode())
        fit = self.fs.get(inst.RETURN_FIT, b'')
        entry = fields.get('entry', 'wireless')
        mode = inst.parse_return_mode(self.fs[inst.RETURN_MODE].decode()) if self.has(inst.RETURN_MODE) else None
        if sha(fit) != auth.get('fit_sha256') or sha(self.fs.get(inst.RETURN_TREE_LIST, b'')) != auth.get('tree_list_sha256') or \
                mode == 'usb-only' or (mode == 'installer-only' and entry == 'wireless') or 'boot_b_writer' not in self.return_tools:
            return self.cancel_ramdisk()
        if entry == 'streamed':
            return                                  # no installer answered the hello (U31): booting normally, phase armed
        base = S + '/slots/a/'
        listing = ''.join('%s  %s\n' % (sha(v), k[len(base):]) for k, v in sorted(self.fs.items()) if k.startswith(base)).encode()
        reuse = 'verified'
        if auth.get('kind') == 'manifest':          # what t5-sigverify and rp_install_tree do, on the staged files
            raw, tar = self.fs.get(inst.RETURN_MANIFEST, b''), self.fs.get(inst.RETURN_TREE_TAR, b'')
            lib.verify_manifest(raw, self.fs.get(inst.RETURN_SIG, b''))
            e = json.loads(raw)['rootfs']['arm-brownie']
            if sha(raw) != auth.get('manifest_sha256') or sha(tar) != e['sha256'] or 'sig_verifier' not in self.return_tools:
                return self.cancel_ramdisk()
            self.drop(S + '/slots/a')
            self.drop(S + '/slots/a.img')
            with tarfile.open(fileobj=io.BytesIO(tar)) as t:
                for m in t:
                    if m.isfile():
                        self.fs[base + m.name[2:]] = t.extractfile(m).read()
            reuse = 'replacement'
            self.fs[base + 'usr/sbin/slotctl'] = b'link'        # what the first 4.9 boot adds (WayBackDownload has the real script)
            self.fs[base + 'etc/resolv.conf'] = b'nameserver 198.51.100.1\n'
        elif listing != self.fs.get(inst.RETURN_TREE_LIST):
            return self.cancel_ramdisk()
        self.fs[S + '/active'] = b'a\n'
        self.fs[S + '/slots/a.state'] = b'good\n'
        self.fs[S + '/tries'] = b'0 back49\n'
        self.fs[inst.PHASE] = ('%s id=%s entry=%s reuse=%s\n' % (self.ramdisk_phase, fields.get('id', ''), entry, reuse)).encode()
        self.vols['boot_b'][:] = bytes(fit).ljust(T.SIZES['boot_b'], b'\xff')

    def run_hook(self):
        """The unit's own 4.9 hook (U16): moves the phase along and restores the payload itself."""
        if not self.has(inst.PHASE):
            return
        word = first_word(self.fs[inst.PHASE])
        if word in ('records', 'boot-written', 'on-49'):
            self.vols['system_b'][:] = T.PAYLOAD.ljust(T.SIZES['system_b'], b'\xff')
            self.fs[inst.PHASE] = ('payload-restored id=%s entry=wireless\n' % kv_of(self.fs[inst.GATE].decode())['id']).encode()

    # --- the USB side
    def usb_flash(self, part, data):
        self.writes.append(('vol', part))
        if part == 'misc':
            self.misc_writes += 1
        self.vols[part][:] = data.ljust(T.SIZES[part], b'\xff')

    def enter_rescue(self):
        self.flashed = True
        self.boots += 1
        self.running = '49'
        self.rescue_mode = True


class FakeUsb:
    """install-brownie.py's USB side, as the installer calls it. Nothing here touches fastboot or a network."""

    def __init__(self, unit, tmp, push_rc=0):
        self.unit, self.tmp, self.log, self.push_rc = unit, tmp, [], push_rc
        self.at_push = None
        self.key_error = None
        self.misc_flashes = 0

    def prepare(self, a):
        self.log.append('prepare')

    def rootfs_error(self, path):
        return None

    def public_key(self, path):
        return 'ssh-ed25519 AAAA'

    def check_key(self, identity, pub):
        if self.key_error:
            raise Fail(self.key_error)

    def build(self, a):
        self.log.append('build')
        out = {}
        for k, data in (('access', b'access'), ('boot_b', T.BOOT49), ('payload', T.PAYLOAD), ('techo5b', T.UBOOT49),
                        ('misc_b', T.misc_record())):
            out[k] = os.path.join(self.tmp, 'usb-' + k)
            with open(out[k], 'wb') as f:
                f.write(data)
        return out

    def load(self, images):
        self.log.append('load')

    def flash(self, part, path):
        self.log.append('flash:' + part)
        if part == 'misc':
            self.misc_flashes += 1
        with open(path, 'rb') as f:
            self.unit.usb_flash(part, f.read())

    def rescue(self, a, pub, name):
        self.log.append('rescue')
        self.unit.enter_rescue()
        known = os.path.join(self.tmp, 'known-rescue')
        with open(known, 'w') as f:
            f.write('nohost.invalid ssh-ed25519 AAAA\n')
        return 'nohost.invalid', 'key', known

    def connect(self, ip, key, known, ssh):
        return self.unit

    def push(self, ip, identity, known, tarball):
        u = self.unit
        self.log.append('push')
        self.at_push = {'stale': [m for m in inst.L_MEMBERS + inst.OWN_LEFTOVERS if u.has('%s/%s' % (S, m))],
                        'avail': u.avail(), 'writes': list(u.writes)}
        return self.push_rc

    def reboot_and_wait(self):
        self.log.append('reboot')
        return True


class Modes(T.Base):
    def setUp(self):
        super().setUp()
        # fastboot and ssh must never run: a PATH of scripts that fail and leave a marker
        self.guard = os.path.join(self.tmp, 'bin')
        os.makedirs(self.guard)
        self.marker = os.path.join(self.tmp, 'called')
        for exe in ('fastboot', 'ssh', 'adb', 'scp'):
            p = os.path.join(self.guard, exe)
            with open(p, 'w') as f:
                f.write('#!/bin/sh\necho %s >> %s\nexit 99\n' % (exe, self.marker))
            os.chmod(p, os.stat(p).st_mode | stat.S_IEXEC)
        saved = os.environ.get('PATH', '')
        os.environ['PATH'] = self.guard
        self.addCleanup(lambda: os.environ.__setitem__('PATH', saved))
        real = inst.UsbTransport

        class Boom:
            def __init__(self):
                raise AssertionError('the real USB transport was created in a test')
        inst.UsbTransport = Boom
        self.addCleanup(lambda: setattr(inst, 'UsbTransport', real))
        self.addCleanup(lambda: self.assertFalse(os.path.exists(self.marker), 'a real fastboot/ssh/adb was called'))

    # --- helpers
    def moved(self, mode=None, tree=None, **kw):
        """A unit after a completed move: 6.18 running, slot a the legacy 4.9 tree, the way-back set on it, the backup on the computer."""
        u = RUnit(**kw)
        u.avail_kb = 400000
        for k, v in (tree or {}).items():
            u.fs['%s/slots/a/%s' % (S, k)] = v
        self.quiet(u)
        self.done_state(u)
        u.avail_kb = 90000
        if mode:
            u.fs[inst.RETURN_MODE] = ('mode=%s\ntxn=x\n' % mode).encode()
        return u

    def back(self, u, **kw):
        kw.setdefault('hook_seconds', 3)
        kw.setdefault('expect_uboot_sha256', self.pins['uboot'])
        return self.run_inst(u, way_back=True, **kw)

    def back_ok(self, u, **kw):
        with contextlib.redirect_stdout(io.StringIO()):
            return self.back(u, **kw)

    def back_refused(self, u, text, exc=Fail, **kw):
        kw.setdefault('hook_seconds', 3)
        return self.refused(u, text, exc=exc, way_back=True, **kw)

    def returned_state(self, u):
        self.assertEqual(u.running, '49')
        self.assertEqual(bytes(u.vols['boot_b'][:len(T.BOOT49)]), T.BOOT49)
        self.assertEqual(bytes(u.vols['system_b'][:len(T.PAYLOAD)]), T.PAYLOAD)
        self.assertEqual(bytes(u.vols['uboot_b'][:len(T.UBOOT618)]), T.UBOOT618)
        self.assertEqual(u.fs[S + '/active'], b'a\n')
        self.assertEqual(u.fs[S + '/slots/a.state'], b'good\n')
        self.assertTrue(u.has(S + '/chose-4.9'))
        for m in ('slot-volumes-618', 'slots/b.state', 'slots/b.meta', 'return-49', 'return-49-mode', 'migrating-618', 'update-618'):
            self.assertFalse(u.has('%s/%s' % (S, m)), m)
        self.assertTrue(u.has(inst.WAYBACK + '/SHA256SUMS'))                  # W stays: state returned-49

    def untouched(self, u, ref):
        for n in inst.PROTECTED + ('misc',):
            self.assertEqual(bytes(u.vols[n]), bytes(ref.vols[n]), n)
        self.assertEqual(u.misc_writes, 0)

    def assert_clean_refusal(self, u):
        self.assertEqual([w for w in u.writes], [])
        self.assertFalse(u.has(inst.GATE))
        self.assertFalse(u.has(inst.RETURN_DIR))


class WayBackHappy(Modes):
    def test_wireless_reuse_goes_back_and_writes_only_system_b(self):
        u = self.moved()
        ref = RUnit()
        before = {k: v for k, v in u.fs.items()}
        self.back_ok(u)
        self.returned_state(u)
        self.untouched(u, ref)
        self.assertEqual(self.vol_writes(u)[3:], ['system_b'])          # after the move's own three: only the payload
        self.assertEqual(u.gate_log[-3:], ['staging', 'active', 'done'])
        self.assertEqual(u.phase_log, ['requested', 'armed', 'on-49', 'payload-restored'])
        self.assertEqual(u.fs[inst.WAYBACK + '/boot_b.img'], before[inst.WAYBACK + '/boot_b.img'])

    def test_order_of_the_writes_gate_first_then_files_then_active(self):
        u = self.moved()
        n0 = len(u.writes)
        self.back_ok(u)
        w = u.writes[n0:]
        self.assertEqual(w[0], ('store', inst.GATE))
        order = [p for k, p in w if k == 'store']
        self.assertLess(order.index(inst.RETURN_FIT), order.index(inst.RETURN_AUTH))
        self.assertLess(order.index(inst.RETURN_AUTH), order.index(inst.GATE, 1))      # then the gate goes active
        self.assertEqual(u.gate_log[-3], 'staging')

    def test_every_write_is_under_the_lock_with_a_guard(self):
        u = self.moved()
        n0 = len(u.cmds)
        self.back_ok(u)
        for c in u.cmds[n0:]:
            if re.search(r'\b(mv -f|rm -rf|ubiupdatevol|slotctl return49)\b', c) and 'grep' not in c[:5]:
                self.assertTrue(c.startswith('sh -c ') and 'flock -x -n 7' in c and 'flock -x -w' not in c, c[:100])
                self.assertIn('exit 66', c)         # the gate is this return's, rechecked under the lock

    def test_dry_run_writes_nothing(self):
        u = self.moved()
        n0 = len(u.writes)
        self.back_ok(u, dry_run=True)
        self.assertEqual(len(u.writes), n0)
        self.assertEqual(u.running, '618')

    def test_the_installer_hands_over_to_a_unit_hook_that_does_the_work(self):
        u = self.moved()
        u.hook = True
        self.back_ok(u)
        self.returned_state(u)
        self.assertEqual(self.vol_writes(u)[3:], [])                      # the hook restored the payload, not the installer
        self.assertEqual(u.phase_log.count('on-49'), 0)

    def test_the_boot_stopping_at_phase_records_is_taken_over_too(self):
        u = self.moved()
        u.ramdisk_phase = 'records'
        self.back_ok(u)
        self.returned_state(u)

    def test_rerun_of_a_finished_return_does_nothing(self):
        u = self.moved()
        self.back_ok(u)
        n = len(u.writes)
        self.back_ok(u)
        self.assertEqual(len(u.writes), n)


class WayBackModes(Modes):
    def test_usb_only_refuses_with_the_owners_message_and_writes_nothing(self):
        u = self.moved('usb-only')
        n0 = len(u.writes)
        self.back_refused(u, inst.USB_ONLY_TEXT)
        self.assertEqual(len(u.writes), n0)
        self.assertFalse(u.has(inst.GATE))
        self.assertFalse(any('slotctl return49' in c for c in u.cmds))
        self.assertFalse(u.has(inst.RETURN_DIR))

    def test_a_mode_file_that_is_not_understood_is_the_usb_message(self):
        u = self.moved()
        u.fs[inst.RETURN_MODE] = b'garbage\n'
        self.back_refused(u, inst.USB_ONLY_TEXT)

    def test_installer_only_never_uses_slotctl_return49_and_stops_at_the_missing_channel(self):
        u = self.moved('installer-only')
        n0 = len(u.writes)
        self.back_refused(u, 'TODO(U31)')
        self.assertEqual(len(u.writes), n0)
        self.assertFalse(any('slotctl return49' in c for c in u.cmds))

    def test_installer_only_with_a_channel_stages_the_streamed_entry_then_cancels_before_anything_is_destroyed(self):
        u = self.moved('installer-only')
        u.return_tools = ['boot_b_writer', 'channel_tool']
        ref = RUnit()
        a_tree = {k: v for k, v in u.fs.items() if k.startswith(S + '/slots/a')}
        self.back_refused(u, 'TODO(U31)')
        self.assertEqual(u.phase_log, ['requested', 'armed'])
        self.assertTrue(all('entry=streamed' in ln for ln in u.phase_lines))
        self.assertIn('entry=streamed', u.auth_seen[0])
        self.assertEqual({k: v for k, v in u.fs.items() if k.startswith(S + '/slots/a')}, a_tree)       # slot a untouched
        self.assertFalse(u.has(inst.GATE))
        self.assertFalse(u.has(inst.RETURN_DIR))
        self.assertEqual(u.running, '618')
        self.assertEqual(self.vol_writes(u)[-1:], ['boot_b'])        # only the move's own writes; none after it
        self.untouched(u, ref)
        self.assertEqual(u.gate_log[-3:], ['staging', 'active', 'cancelling'])
        self.assertTrue(u.has(inst.RETURN_MODE))                     # a cancel leaves the mode as it was

    def test_without_a_reusable_tree_an_older_ramdisk_is_refused(self):
        u = self.moved()
        u.drop(S + '/slots/a')
        u.fs[S + '/slots/a.img'] = Sized(b'img', 51000000)
        n0 = len(u.writes)
        self.back_refused(u, 'cannot check one')
        self.assertEqual(len(u.writes), n0)

    def test_a_tree_that_changed_is_not_reused(self):
        u = self.moved()
        u.fs[S + '/slots/a/etc/extra'] = b'new'
        self.back_refused(u, 'cannot check one')

    def test_flags_that_do_not_go_with_way_back(self):
        for flag in ('abort', 'release_gate', 'choose_618', 'usb_reinstall'):
            u = self.moved()
            kw = {flag: True}
            n0 = len(u.writes)
            err = self.refused(u, 'different runs' if flag == 'usb_reinstall' else 'does not go with', way_back=True, **kw)
            self.assertEqual(len(u.writes), n0)


class Release(Modes):
    """A signed release behind the installer, in place of GitHub."""

    def setUp(self):
        super().setUp()
        t = self
        self.version, self.expires, self.flash, self.key, self.asked = 'v1.0.113', '2030-01-01T00:00:00Z', 20000000, 'arm-brownie', []
        self.abi, self.image = 1, T.IMAGE618
        saved = lib.RELEASE_KEY, inst.Install.RELEASE, inst.GATE_RELEASE_MIN
        self.addCleanup(lambda: (setattr(lib, 'RELEASE_KEY', saved[0]), setattr(inst.Install, 'RELEASE', saved[1])))
        lib.RELEASE_KEY = sign(b'')[1]
        self.tar = os.path.join(self.tmp, 'rootfs.tar.gz')
        with tarfile.open(self.tar, 'w:gz') as f:
            made = set()
            for name, data in sorted(NEW_TREE.items()):
                parts = name.split('/')[:-1]
                for i in range(len(parts)):
                    d = './' + '/'.join(parts[:i + 1])
                    if d not in made:
                        made.add(d)
                        m = tarfile.TarInfo(d)
                        m.type, m.mode = tarfile.DIRTYPE, 0o755
                        f.addfile(m)
                m = tarfile.TarInfo('./' + name)
                m.size = len(data)
                f.addfile(m, io.BytesIO(data))

        class Fake:
            def __init__(self, repo, tag, work):
                t.asked.append((repo, tag))
                data = T.rb(t.tar)
                self.manifest = {'version': t.version, 'expires': t.expires, 'rootfs': {t.key: {
                    'url': 'x', 'sha256': sha(data), 'size': len(data), 'tree_flash_bytes': t.flash},
                    'arm64-brownie618': {'url': 'y', 'sha256': sha(t.image), 'size': len(t.image), 'min_kernel_abi': t.abi}},
                    'assets': {'techo5-boot-brownie618-%s.fit' % t.version: {'url': 'z', 'sha256': t.pins['fit']}}}
                self.raw, self.version = json.dumps(self.manifest).encode(), t.version
                self.sig = sign(self.raw)[0] + b'\n'

            def rootfs(self, arch):
                if arch == 'arm-brownie':
                    return t.tar
                t.assertEqual(arch, 'arm64-brownie618')
                p = os.path.join(t.tmp, 'image.sqfs')
                with open(p, 'wb') as f:
                    f.write(t.image)
                return p

            def signed(self, name):
                return self.manifest['assets'].get(name)

            def asset(self, name):
                t.assertEqual(name, 'techo5-boot-brownie618-%s.fit' % self.version)
                return t.paths['fit']
        inst.Install.RELEASE = Fake


class MoveFromRelease(Release):
    """The move with nothing but --host and --ssh-key: the files come from the release, the loader from the Dot."""

    def setUp(self):
        super().setUp()
        real = inst.make_uboot_618
        self.addCleanup(lambda: setattr(inst, 'make_uboot_618', real))
        # the made-up loaders are not related the way the real ones are (Images.loader has a pair that is)
        inst.make_uboot_618 = lambda raw, model='brownie': T.UBOOT618 if raw[:4096] in (T.UBOOT49, T.UBOOT618) else None

    def move(self, u, **kw):
        argv = ['--host', T.HOST, '--backups', self.backups, '--work', self.tmp, '--yes', '--wait-seconds', '30', '--healthy-seconds', '30']
        for k, v in kw.items():
            argv += ['--' + k.replace('_', '-')] + ([] if v is True else [v])
        n = iter(range(1, 10 ** 7))
        i = inst.Install(inst.parse_args(argv), u, sleep=lambda s: None, clock=lambda: next(n), wallclock=lambda: 1000000)
        with contextlib.redirect_stdout(io.StringIO()):
            i.go()
        return i

    def refuse(self, u, text, **kw):
        with self.assertRaises(Fail) as cm:
            self.move(u, **kw)
        self.assertIn(text, str(cm.exception))

    def test_the_whole_move_and_back(self):
        u = RUnit()
        u.avail_kb = 400000
        self.move(u)
        self.done_state(u)
        self.assertEqual(kv_of(u.fs[S + '/slots/b.meta'].decode())['release'], 'v1.0.113')
        self.assertEqual(self.asked, [(inst.REPO, 'latest')])
        u.avail_kb = 90000
        self.move(u, way_back=True, hook_seconds='3')
        self.returned_state(u)
        self.move(u, choose_618=True)
        self.assertEqual(u.running, '618')

    def test_a_dry_run_writes_nothing(self):
        u = RUnit()
        u.avail_kb = 400000
        self.move(u, dry_run=True, release='dot-v1.0.113')
        self.assertEqual((u.writes, self.asked[-1][1]), ([], 'dot-v1.0.113'))

    def test_releases_that_are_refused_before_the_unit_is_asked(self):
        for field, value, text in (('abi', 0, 'which kernel'), ('flash', 0, 'how large'), ('version', 'v0.9.9', 'older than'),
                                   ('image', b'not one', 'SquashFS')):
            with self.subTest(field=field):
                was = getattr(self, field)
                setattr(self, field, value)
                u = RUnit()
                self.refuse(u, text)
                self.assertEqual(u.cmds, [])
                setattr(self, field, was)

    def test_a_newer_kernel_than_the_image_needs_is_fine_and_an_older_one_is_not(self):
        for abi, ok in (('2', True), ('1', True), ('0', False), ('', False)):
            u = RUnit()
            u.avail_kb, u.abi = 400000, abi
            if ok:
                self.move(u)
                self.done_state(u)
            else:
                self.refuse(u, 'did not pass every check')
            self.backups = os.path.join(self.tmp, 'abi' + abi)

    def test_an_expired_release_starts_no_move(self):
        self.expires = '1970-01-01T00:00:00Z'
        for kw in ({}, {'dry_run': True}, {'one_slot': True}):
            u = RUnit()
            self.refuse(u, 'expired', **kw)
            self.assertEqual(u.writes, [])

    def test_a_loader_it_does_not_know(self):
        u = RUnit()
        u.vols['uboot_b'][100] ^= 1
        self.refuse(u, 'neither the 4.9 loader')
        self.assertEqual(u.writes, [])

    def test_every_cut_goes_on_also_when_the_loader_is_torn(self):
        clean = RUnit()
        clean.avail_kb = 400000
        self.move(clean)
        first = [i for i, w in enumerate(clean.writes, 1) if w[0] == 'vol'][0]        # before it, --release-gate is the way on
        for k in range(first, clean.nwrites + 1):
            for how in ('before', 'torn', 'after'):
                self.backups = os.path.join(self.tmp, 'c%d%s' % (k, how))
                u = RUnit()
                u.avail_kb = 400000
                u.cut = (k, how)
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(T.PowerCut):
                    self.move(u)
                u.cut = None
                u.rebooted = False
                if not u.has(inst.GATE):    # it was the very last write
                    self.done_state(u)
                    continue
                if how != 'torn':           # torn: only the connection was lost (a power cut in the loader needs USB)
                    u.power_cycle()
                self.move(u)
                self.done_state(u)

    def test_a_torn_loader_is_taken_from_the_backup(self):
        u = RUnit()
        u.avail_kb = 400000
        self.move(u)
        i = inst.Install(inst.parse_args(['--host', T.HOST, '--backups', self.backups]), u)
        i.unit_id = i.unit_identity()
        u.torn.add('uboot_b')
        with contextlib.redirect_stdout(io.StringIO()):
            i.unit_loader()
            self.assertEqual(i.uboot, T.UBOOT618)
            i.uboot, i.a.backups = b'', os.path.join(self.tmp, 'none')
            with self.assertRaises(Fail):
                i.unit_loader()

    def cut_at(self, name, n, how):
        self.backups = os.path.join(self.tmp, name)
        u = RUnit()
        u.avail_kb = 400000
        u.cut = (n, how)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(T.PowerCut):
            self.move(u)
        u.cut = None
        u.rebooted = False
        return u

    def test_a_started_move_is_finished_or_aborted_after_the_release_expired(self):
        clean = RUnit()
        clean.avail_kb = 400000
        self.move(clean)
        vols = [i for i, w in enumerate(clean.writes, 1) if w[0] == 'vol']
        for n, how in [(v, h) for v in vols for h in ('before', 'torn', 'after')] + [(clean.nwrites, 'before')]:
            with self.subTest(n=n, how=how):
                u = self.cut_at('e%d%s' % (n, how), n, how)
                self.expires = '1970-01-01T00:00:00Z'
                self.move(u, release='dot-v1.0.113')
                self.done_state(u)
                self.expires = '2030-01-01T00:00:00Z'
        for how in ('before', 'torn', 'after'):
            u = self.cut_at('ea' + how, vols[1], how)
            self.expires = '1970-01-01T00:00:00Z'
            self.move(u, abort=True, release='dot-v1.0.113')
            self.assertFalse(u.has(inst.GATE))
            self.assertEqual(bytes(u.vols['system_b']), bytes(RUnit().vols['system_b']))
            self.expires = '2030-01-01T00:00:00Z'

    def test_other_files_at_the_last_moment_before_go_write_no_volume(self):
        clean = RUnit()
        clean.avail_kb = 400000
        self.move(clean)
        first = [i for i, w in enumerate(clean.writes, 1) if w[0] == 'vol'][0]
        seen = 0
        for n in range(1, first):
            u = self.cut_at('p%d' % n, n, 'after')
            if kv_of(u.fs.get(inst.GATE, b'').decode()).get('state') != 'prepared' or \
                    kv_of(u.fs.get(inst.INTENT, b'').decode()).get('state') != 'prepared':
                continue
            seen += 1
            self.version, self.image = 'v1.0.114', T.sqfs(12000, 'newer')
            self.refuse(u, 'Add --release dot-v1.0.113')
            self.assertEqual([w for w in u.writes if w[0] == 'vol'], [])
            self.version, self.image = 'v1.0.113', T.IMAGE618
        self.assertTrue(seen)

    def test_the_kernel_it_expects_is_the_one_in_the_fit(self):
        banner = b'\0' * 50 + b'Linux version 6.18.60-mt8512 (techo5) #1' + b'\0' * 50
        for body in (gzip.compress(banner), banner):
            self.assertEqual(inst.kernel_release(T.fit(200, 'K') + b'\x1f\x8b\x08junk' + body + b'\0' * 90), '6.18.60-mt8512')
        self.assertIsNone(inst.kernel_release(T.BOOT618))
        for name, ok in (('6.18.60-mt8512', True), ('4.9.337', False)):
            real, inst.kernel_release = inst.kernel_release, lambda fit: name
            self.addCleanup(setattr, inst, 'kernel_release', real)
            u = RUnit()
            u.avail_kb, u.kernel618 = 400000, '6.18.60-mt8512'
            if ok:
                self.move(u)
                self.done_state(u)
            else:
                self.refuse(u, 'not 6.18')
                self.assertEqual(u.cmds, [])
            inst.kernel_release = real

    def test_a_newer_release_in_the_middle_of_a_move(self):
        clean = RUnit()
        clean.avail_kb = 400000
        self.move(clean)
        n = [i for i, w in enumerate(clean.writes, 1) if w[0] == 'vol'][0] + 1
        u = RUnit()
        u.avail_kb = 400000
        u.cut = (n, 'after')
        self.backups = os.path.join(self.tmp, 'newer')
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(T.PowerCut):
            self.move(u)
        u.cut = None
        u.power_cycle()
        self.version, self.image = 'v1.0.114', T.sqfs(12000, 'newer')
        self.refuse(u, 'Add --release dot-v1.0.113')
        self.version, self.image = 'v1.0.113', T.IMAGE618
        self.move(u, release='dot-v1.0.113')
        self.done_state(u)


class WayBackDownload(Release):

    def updated(self, **kw):
        """A moved unit after a 6.18 update: slot a is an image and its 4.9 tree is gone."""
        u = self.moved()
        u.return_tools = ['boot_b_writer', 'sig_verifier']
        u.drop(S + '/slots/a')
        u.fs[S + '/slots/a.img'] = Sized(b'img', 35000000)
        for k, v in kw.items():
            setattr(u, k, v)
        return u

    def test_the_way_back_with_a_download(self):
        for hook in (False, True):
            u = self.updated(hook=hook)
            n0 = len(u.writes)
            self.back_ok(u, release='dot-v1.0.113')
            self.returned_state(u)
            self.assertEqual({k: u.fs['%s/slots/a/%s' % (S, k)] for k in NEW_TREE}, NEW_TREE)
            self.assertFalse(u.has(S + '/slots/a.img'))
            self.assertEqual(self.asked[-1], (inst.REPO, 'dot-v1.0.113'))
            order = [w[1] for w in u.writes[n0:] if w[0] == 'store'][:8]
            self.assertEqual(order, [inst.GATE, inst.RETURN_FIT, inst.RETURN_TREE_LIST, inst.RETURN_TREE_TAR, inst.RETURN_MANIFEST,
                                     inst.RETURN_SIG, inst.RETURN_AUTH, inst.GATE])
            auth = kv_of(u.auth_seen[-1])
            self.assertEqual((auth['kind'], auth['entry']), ('manifest', 'wireless'))
            self.assertNotIn('tar_sha256', auth)            # the signed manifest says it, nothing else
            self.backups = os.path.join(self.tmp, 'second')

    def test_a_changed_tree_is_replaced(self):
        u = self.moved()
        u.return_tools = ['boot_b_writer', 'sig_verifier']
        u.avail_kb = 90000
        u.fs[S + '/slots/a/etc/extra'] = b'new'
        self.back_ok(u)
        self.returned_state(u)
        self.assertFalse(u.has(S + '/slots/a/etc/extra'))

    def test_a_kept_tree_needs_no_download(self):
        u = self.moved()
        u.return_tools = ['boot_b_writer', 'sig_verifier']
        self.back_ok(u)
        self.returned_state(u)
        self.assertEqual(self.asked, [])

    def test_releases_that_are_refused(self):
        for field, value, text in (('version', 'v0.9.9', 'older than'), ('version', 'v1.0.113-rc1', 'older than'),
                                   ('expires', '1970-01-01T00:00:00Z', 'expired'), ('expires', 'soon', 'cannot be read'),
                                   ('flash', 0, 'how large'), ('key', 'arm-cannoli', 'how large')):
            with self.subTest(value=value):
                was = getattr(self, field)
                setattr(self, field, value)
                u = self.updated()
                n0 = len(u.writes)
                self.back_refused(u, text)
                self.assertEqual(len(u.writes), n0)
                self.assertFalse(u.has(inst.GATE))
                setattr(self, field, was)
                self.backups = os.path.join(self.tmp, 'r' + sha(str(value).encode())[:6])

    def test_the_room_for_the_tarball_and_the_tree(self):
        m = inst.MARGIN + inst.GROWTH_RESERVE + len(T.BOOT49)
        os.truncate(self.tar, 1000000)          # gzip takes trailing zeros
        for flash, img, kb, ok in ((20000000, 35000000, 25000, True),       # the image's room counts
                                   (20000000, 0, 25000, False), (20000000, 0, 45000, True),
                                   (60000000, 35000000, 40000, False), (1, 35000000, (m + 500000) // 1024, False)):
            with self.subTest(flash=flash, img=img, kb=kb):
                self.flash = flash
                u = self.updated(avail_kb=kb)
                u.fs[S + '/slots/a.img'] = Sized(b'img', img)
                n0 = len(u.writes)
                if ok:
                    self.back_ok(u, dry_run=True)
                else:
                    self.back_refused(u, 'does not fit', dry_run=True)
                self.assertEqual(len(u.writes), n0)
                self.backups = os.path.join(self.tmp, 'm%d%d%d' % (flash, img, kb))

    def test_every_cut_while_staging_and_arming_goes_on(self):
        clean = self.updated()
        n0 = clean.nwrites
        self.back_ok(clean)
        total = clean.nwrites - n0
        for k in range(1, total + 1):
            for how in ('before', 'after'):
                self.backups = os.path.join(self.tmp, 'c%d%s' % (k, how))
                u = self.updated()
                u.cut = (u.nwrites + k, how)
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(T.PowerCut):
                        self.back(u)
                u.cut = None
                u.rebooted = False
                u.power_cycle()
                for _ in range(3):
                    if u.running == '49' and not u.has(inst.GATE):
                        break
                    self.back_ok(u)
                self.returned_state(u)
                self.assertEqual(u.fs[S + '/slots/a/sbin/init'], b'init2', (k, how))

    def test_staged_files_are_checked_again_before_a_resume_arms(self):
        for path, text in ((inst.RETURN_TREE_TAR, 'not the one the release signed'), (inst.RETURN_MANIFEST, 'names'),
                           (inst.RETURN_SIG, 'signature|NOT signed'), (inst.RETURN_TREE_LIST, 'names')):
            u = self.updated()
            i = self.make(u, way_back=True, expect_uboot_sha256=self.pins['uboot'])
            i.request_and_arm = lambda entry: (_ for _ in ()).throw(KeyboardInterrupt())
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(KeyboardInterrupt):
                i.go()
            u.fs[path] = (b'A' if u.fs[path][:1] != b'A' else b'B') + u.fs[path][1:]
            n0 = len(u.writes)
            err, _ = self.back_refused(u, None)
            self.assertRegex(err, text)
            self.assertEqual(len(u.writes), n0)
            self.assertNotIn(inst.PHASE, u.fs)
            self.backups = os.path.join(self.tmp, 's' + sha(path.encode())[:6])

    def test_what_the_real_boot_script_does_to_a_fresh_tree_is_no_drift(self):
        text = T.rt(os.path.join(T.HERE, 'linux', 'rootfs-brownie', 'etc', 'techo5', 'boot.sh')).split('\n')

        def block(first, last):
            i = next(n for n, ln in enumerate(text) if first in ln)
            return text[i:next(n for n in range(i, len(text)) if last in text[n]) + 1]
        lines = (block('for t in slotctl wifi-set', 'done') + block('for l in /lib/firmware', '/system/vendor/firmware') +
                 block('for v in /vendor /system/vendor', 'done') + block('[ -L /root/.ssh ]', '$HOSTKEYS /etc/dropbear'))
        root = os.path.join(self.tmp, 'a')
        for p in ('sbin/init', 'lib/firmware/x.bin', 'root/.ssh/known', 'etc/dropbear/k', 'etc/passwd', 'usr/sbin/tool', 'vendor/keep'):
            os.makedirs(os.path.dirname(os.path.join(root, p)), exist_ok=True)
            with open(os.path.join(root, p), 'w') as f:
                f.write(p)

        def listing():
            rows = []
            for d, dirs, files in os.walk(root):
                for n in files + [x for x in dirs if os.path.islink(os.path.join(d, x))]:
                    p = os.path.join(d, n)
                    r = os.path.relpath(p, root)
                    rows.append('l  %s  %s' % (r, os.readlink(p)) if os.path.islink(p) else '%s  %s' % (sha(T.rb(p)), r))
            return ''.join(r + '\n' for r in sorted(rows)).encode()
        before = listing()
        script = '\n'.join(lines).replace('$BB ', '')
        for top in ('usr/sbin', 'lib', 'etc', 'vendor', 'system', 'root'):
            script = re.sub(r'(?<=[ ])/%s(?=[/ ;]|$)' % top, root + '/' + top, script, flags=re.M)
        self.assertNotRegex(script.replace(root + '/', ''), r'(rm -rf|mkdir -p) /')      # nothing outside the test's folder
        subprocess.run(['/bin/sh', '-ec', 'FW=/store/techo5/firmware AA=/store/techo5/audio KEYS=/data/k HOSTKEYS=/data/h\n' + script], check=True,
                       env={'PATH': '/usr/bin:/bin'})
        after = listing()
        self.assertIn(b'l  etc/dropbear  /data/h', after)
        self.assertIn(b'l  usr/sbin/slotctl  /usr/local/sbin/slotctl', after)
        self.assertNotIn(b'known', after)
        self.assertNotEqual(inst.tree_drift(before, after), [])
        self.assertEqual(inst.tree_drift(before, after, fresh=True), [])
        for p in ('sbin/init', 'usr/sbin/tool', 'vendor/keep'):
            with open(os.path.join(root, p), 'a') as f:
                f.write('changed')
        os.unlink(os.path.join(root, 'usr/sbin/tool'))
        self.assertEqual(inst.tree_drift(before, listing(), fresh=True), ['sbin/init', 'usr/sbin/tool', 'vendor/keep'])

    def test_the_ramdisks_reason_is_shown(self):
        u = self.updated()
        u.dmesg618 += 'init-brownie: return mode: not enough room for the tree\n'
        u.ramdisk_phase = None
        i = self.make(u, way_back=True)
        self.assertEqual(i.ramdisk_words(), '. It said: not enough room for the tree')
        u.dmesg618 = ''
        self.assertEqual(i.ramdisk_words(), '')

    def test_a_release_that_expires_on_the_way_never_arms(self):
        end = 1893456000                # 2030-01-01
        for at in ('staged', 'armed', 'resume', 'resume requested', 'resume armed'):
            with self.subTest(at=at):
                self.backups = os.path.join(self.tmp, 'x' + at.replace(' ', ''))
                u = self.updated()
                i = self.make(u, way_back=True, hook_seconds=3)
                now = [1000000]
                i.wallclock = lambda: now[0]
                if at == 'staged':
                    real = i.stage_return
                    i.stage_return = lambda *a: (real(*a), now.__setitem__(0, end))
                elif at == 'armed':
                    real = i.request_and_arm
                    i.request_and_arm = lambda e: (real(e), now.__setitem__(0, end))
                else:
                    def stop(*a):
                        raise KeyboardInterrupt
                    if at == 'resume armed':
                        i.follow_return = stop
                    else:
                        i.request_and_arm = stop
                    with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(KeyboardInterrupt):
                        i.go()
                    if at == 'resume requested':
                        u.fs[inst.PHASE] = ('requested id=%s entry=wireless\n' % i.mid).encode()
                    i = self.make(u, way_back=True, hook_seconds=3)
                    i.wallclock = lambda: end
                boots = u.boots
                armed = []                  # every phase put on the unit from here on
                real_put = i.put
                i.put = lambda path, data, *a, **kw: (armed.append(data) if path == inst.PHASE else None, real_put(path, data, *a, **kw))[1]
                with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(Fail) as cm:
                    i.go()
                self.assertIn('expired', str(cm.exception))
                self.assertEqual((u.boots, u.running, armed), (boots, '618', []))
                for p in (inst.GATE, inst.PHASE, inst.RETURN_AUTH, inst.RETURN_TREE_TAR):
                    self.assertFalse(u.has(p), p)
                self.expires = '2031-01-01T00:00:00Z'
                self.back_ok(u)
                self.returned_state(u)
                self.expires = '2030-01-01T00:00:00Z'

    def test_the_file_list_is_the_one_the_unit_makes(self):
        tar = os.path.join(self.tmp, 'links.tar.gz')
        with tarfile.open(tar, 'w:gz') as f:
            for name, typ, data in (('./', tarfile.DIRTYPE, ''), ('./b', tarfile.REGTYPE, 'x'), ('./a', tarfile.LNKTYPE, './b'),
                                    ('./c', tarfile.SYMTYPE, '../b'), ('./a-d', tarfile.REGTYPE, '')):
                m = tarfile.TarInfo(name)
                m.type = typ
                if typ == tarfile.REGTYPE:
                    m.size = len(data)
                else:
                    m.linkname = data
                f.addfile(m, io.BytesIO(data.encode()) if typ == tarfile.REGTYPE else None)
        x = sha(b'x')
        self.assertEqual(inst.tree_list_from_tar(tar).decode(), '%s  a\n%s  a-d\n%s  b\nl  c  ../b\n' % (x, sha(b''), x))


class WayBackAdmission(Modes):
    def streamed(self, state, avail_kb, part_bytes=0):
        u = self.moved('installer-only')
        u.return_tools = ['boot_b_writer', 'channel_tool']
        u.avail_kb = avail_kb
        if state != 'S0':
            u.drop(S + '/slots/a')
        if state == 'S1':
            u.fs[S + '/slots/a.state'] = b'installing\n'
        if state == 'S2':
            u.fs[S + '/slots/a.img.part'] = Sized(b'p', part_bytes)
        if state == 'S3':
            u.fs[S + '/slots/a.img'] = Sized(b'i', part_bytes)
        return u

    def test_p1_refuses_before_anything_is_staged_even_when_p2_would_pass(self):
        # design vector: A_now 12 MB, I_act 51 MB: P2 passes, P1 fails
        u = self.streamed('S3', 12000, 51000000)
        n0 = len(u.writes)
        self.back_refused(u, 'P1')
        self.assertEqual(len(u.writes), n0)
        self.assertTrue(u.has(S + '/slots/a.img'))
        self.assertFalse(u.has(inst.GATE))

    def test_p2_refuses_and_names_the_check_and_the_shortfall(self):
        u = self.streamed('S3', 22000, 10000000)
        n0 = len(u.writes)
        err, _ = self.back_refused(u, 'P2')
        self.assertIn('short', err)
        self.assertEqual(len(u.writes), n0)

    def test_p2_counts_the_bytes_each_state_gives_back_and_w_never(self):
        # S3 with a 51 MB image passes where S1 (nothing to give back) does not, on the same free space
        u1 = self.streamed('S1', 22000)
        self.back_refused(u1, 'P2')
        u3 = self.streamed('S3', 22000, 51000000)
        self.back_refused(u3, 'TODO(U31)')              # past P1 and P2: stops at the stub, canceling its own staging
        u2 = self.streamed('S2', 22000, 51000000)
        self.back_refused(u2, 'TODO(U31)')
        self.assertTrue(u3.has(inst.WAYBACK + '/SHA256SUMS'))          # W was not deleted to make room

    def test_s0_with_a_verified_tree_needs_only_p1(self):
        u = self.streamed('S0', 22000)
        self.back_refused(u, 'TODO(U31)')

    def test_s0_with_a_changed_tree_needs_p2_with_no_credit(self):
        u = self.streamed('S0', 22000)
        u.fs[S + '/slots/a/etc/extra'] = b'new'
        self.back_refused(u, 'P2')

    def test_a_pending_update_is_refused(self):
        u = self.moved()
        u.fs[inst.UPDATE_TXN] = b'id=x\nstage=staged\n'
        n0 = len(u.writes)
        self.back_refused(u, 'update is pending')
        self.assertEqual(len(u.writes), n0)

    def test_slot_b_must_be_good(self):
        u = self.moved()
        u.fs[S + '/slots/b.state'] = b'bad\n'
        self.back_refused(u, 'slot b is not good')
        u = self.moved()
        u.fs[S + '/slots/b.state'] = b'installing\n'
        self.back_refused(u, 'slot b is not good')

    def test_p1_for_the_wireless_reuse(self):
        u = self.moved()
        u.avail_kb = 12000
        n0 = len(u.writes)
        self.back_refused(u, 'P1')
        self.assertEqual(len(u.writes), n0)

    def test_the_streamed_resume_past_a_installing_needs_the_channel_and_the_room(self):
        u = self.moved('installer-only')
        u.return_tools = ['boot_b_writer', 'channel_tool']
        # an earlier streamed run, past a-installing: gate active, the phase file, the staged files, the tree gone
        self.back_refused(u, 'TODO(U31)')
        u.drop(S + '/slots/a')
        auth = 'id=abc\nentry=streamed\ns49_new_bound=50000000\n'
        u.fs[inst.GATE] = b'id=abc\nowner=installer\ntime=1\ndirection=return\nstate=active\n'
        u.fs[inst.PHASE] = b'a-installing id=abc entry=streamed reuse=replacement\n'
        u.fs[inst.RETURN_AUTH] = auth.encode()
        u.avail_kb = 10000
        n0 = len(u.writes)
        self.back_refused(u, 'S4')
        u.avail_kb = 90000
        self.back_refused(u, 'TODO(U31)')
        self.assertEqual(len(u.writes), n0)


class WayBackRefusals(Modes):
    def test_the_backup_folder_is_required(self):
        u = self.moved()
        import shutil
        shutil.rmtree(self.backups)
        n0 = len(u.writes)
        self.back_refused(u, 'keep your installer backup folder')
        self.assertEqual(len(u.writes), n0)

    def test_a_backup_that_is_not_the_units_way_back_set_is_refused(self):
        u = self.moved()
        u.fs[inst.WAYBACK + '/SHA256SUMS'] = u.fs[inst.WAYBACK + '/SHA256SUMS'].replace(b'0', b'1', 3)
        self.back_refused(u, 'keep your installer backup folder')

    def test_the_loader_needs_no_pin_by_hand(self):
        for other in (True, False):
            u = self.moved()
            if other:
                inst.UBOOT_618_SHA256 = '0' * 64
            i = self.make(u, way_back=True, hook_seconds=3)
            i.a.expect_uboot_sha256 = None
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                if other:
                    with self.assertRaises(Fail) as cm:
                        i.go()
                    self.assertIn('not the pinned 6.18 loader', str(cm.exception))
                    self.assertFalse(u.has(inst.GATE))
                else:
                    i.go()
                    self.returned_state(u)
            inst.UBOOT_618_SHA256 = sha(T.UBOOT618)
            self.backups = os.path.join(self.tmp, 'second')

    def test_a_loader_that_is_not_the_pinned_one_is_a_refusal(self):
        u = self.moved()
        u.set_vol('uboot_b', T.fit(4000, 'U61X'))
        self.back_refused(u, 'not the pinned 6.18 loader')
        self.assertFalse(u.has(inst.GATE))

    def test_a_foreign_or_unknown_gate_is_not_touched(self):
        u = self.moved()
        u.fs[inst.GATE] = b'id=abc\nowner=installer\ntime=1\ndirection=move\nstate=go\n'
        self.back_refused(u, 'move to 6.18 is in progress')
        u.fs[inst.GATE] = b'id=abc\nowner=x\ntime=1\ndirection=sideways\nstate=active\n'
        self.back_refused(u, 'not a return this installer knows')

    def test_a_phase_without_a_gate_is_not_touched(self):
        u = self.moved()
        u.fs[inst.PHASE] = b'armed id=x entry=wireless\n'
        self.back_refused(u, 'without a gate')

    def test_the_typed_word_is_asked_unless_yes(self):
        u = self.moved()
        n0 = len(u.writes)
        i = self.make(u, way_back=True, hook_seconds=3)
        i.a.yes = False
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(Fail) as cm:
                i.go()
        self.assertIn('nobody is at the terminal', str(cm.exception))
        self.assertEqual(len(u.writes), n0)

    def test_no_boot_b_writer_is_refused_before_anything_is_staged(self):
        u = self.moved()
        u.return_tools = []
        n0 = len(u.writes)
        self.back_refused(u, 'no boot_b writer')
        self.assertEqual(len(u.writes), n0)
        self.assertFalse(u.has(inst.GATE))

    def test_slotctl_refusing_takes_the_staging_back(self):
        u = self.moved()
        u.slotctl_tools = []                     # what slotctl itself sees; the installer's own check passed
        self.back_refused(u, 'no boot_b writer')
        self.assertFalse(u.has(inst.GATE))
        self.assertFalse(u.has(inst.RETURN_DIR))
        self.assertEqual(u.gate_log[-3:], ['staging', 'active', 'cancelling'])
        self.assertEqual(u.running, '618')


class WayBackFreezes(Modes):
    def test_a_boot_b_that_is_not_the_staged_image_freezes_before_system_b_is_written(self):
        u = self.moved()
        orig = u.ramdisk

        def bad():
            orig()
            other = bytearray(T.BOOT49)
            other[-1] ^= 1
            u.vols['boot_b'][:] = bytes(other).ljust(T.SIZES['boot_b'], b'\xff')
        u.ramdisk = bad
        n = len(self.vol_writes(u))
        self.back_refused(u, 'FREEZE', exc=Freeze)
        self.assertEqual(len(self.vol_writes(u)), n)

    def test_a_changed_tree_on_4_9_freezes(self):
        u = self.moved()
        orig = u.ramdisk

        def bad():
            orig()
            u.fs[S + '/slots/a/etc/extra'] = b'x'
        u.ramdisk = bad
        n = len(self.vol_writes(u))
        self.back_refused(u, 'FREEZE', exc=Freeze)
        self.assertEqual(len(self.vol_writes(u)), n)

    def test_a_loader_that_changed_across_the_return_freezes(self):
        u = self.moved()
        orig = u.ramdisk

        def bad():
            orig()
            u.set_vol('uboot_b', T.fit(4000, 'U61Y'))
        u.ramdisk = bad
        self.back_refused(u, 'FREEZE', exc=Freeze)

    def test_a_cut_payload_write_is_retried_once_when_it_is_a_known_cut(self):
        u = self.moved()
        ref = RUnit()
        n = self.count_writes()
        # cut the system_b write itself, torn
        k = [i for i, w in enumerate(self.clean_writes()) if w == ('vol', 'system_b')][-1] + 1
        u = self.moved()
        base_writes = len(u.writes)
        u.cut = (u.nwrites + k, 'torn')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(T.PowerCut):
                self.back(u)
        u.cut = None
        u.rebooted = False
        u.power_cycle()
        self.assertIn('system_b', u.torn)
        self.back_ok(u)
        self.returned_state(u)
        self.untouched(u, ref)

    def test_a_cut_payload_write_with_storage_errors_is_not_retried(self):
        u = self.moved()
        k = [i for i, w in enumerate(self.clean_writes()) if w == ('vol', 'system_b')][-1] + 1
        u = self.moved()
        u.cut = (u.nwrites + k, 'torn')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(T.PowerCut):
                self.back(u)
        u.cut = None
        u.rebooted = False
        u.power_cycle()
        u.dmesg_err = True
        u.dmesg = 'ubi0 error: bad\n'
        w = len(self.vol_writes(u))
        self.back_refused(u, 'FREEZE', exc=Freeze)
        self.assertEqual(len(self.vol_writes(u)), w)

    def clean_writes(self):
        u = self.moved()
        n0 = len(u.writes)
        self.back_ok(u)
        return u.writes[n0:]

    def count_writes(self):
        return len(self.clean_writes())


class WayBackCuts(Modes):
    def test_every_cut_point_resumes_or_stops_safely(self):
        probe = self.moved()
        base = probe.nwrites
        self.back_ok(probe)
        total = probe.nwrites - base
        self.assertGreater(total, 15)
        ref = RUnit()
        for k in range(1, total + 1):
            for mode in ('before', 'after', 'torn'):
                u = self.moved()
                u.cut = (u.nwrites + k, mode)
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(T.PowerCut):
                        self.back(u)
                u.cut = None
                u.rebooted = False
                u.power_cycle()
                for attempt in range(3):
                    try:
                        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                            self.back(u)
                        break
                    except Fail as e:
                        self.fail('cut %s %s: the rerun stopped: %s' % (k, mode, e))
                self.returned_state(u)
                self.untouched(u, ref)
                # nothing but system_b was written by the installer after the move
                self.assertEqual([n for n in self.vol_writes(u)[3:]], ['system_b'] * len([n for n in self.vol_writes(u)[3:]]), (k, mode))

    def test_a_cut_while_staging_is_cleaned_up_and_started_again(self):
        u = self.moved()
        u.cut = (u.nwrites + 3, 'after')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(T.PowerCut):
                self.back(u)
        u.cut = None
        u.rebooted = False
        u.power_cycle()
        self.assertEqual(kv_of(u.fs[inst.GATE].decode())['state'], 'staging')
        self.back_ok(u)
        self.returned_state(u)
        self.assertIn('cancelling', u.gate_log)

    def test_the_rerun_of_a_requested_phase_arms_it(self):
        u = self.moved()
        # cut slotctl return49 between its two writes: the first write of the phase is `requested`
        k = None
        probe = self.moved()
        base = probe.nwrites
        self.back_ok(probe)
        idx = [i for i, w in enumerate(probe.writes[len(u.writes):]) if w == ('store', inst.PHASE)][0] + 1
        u.cut = (u.nwrites + idx, 'after')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(T.PowerCut):
                self.back(u)
        u.cut = None
        u.rebooted = False
        u.power_cycle()
        self.assertEqual(first_word(u.fs[inst.PHASE]), 'requested')
        self.assertEqual(u.running, '618')
        self.back_ok(u)
        self.returned_state(u)

    def test_a_cut_cleanup_is_repeated_from_the_gate_in_done(self):
        u = self.moved()
        probe = self.moved()
        n0 = len(probe.writes)
        self.back_ok(probe)
        w = probe.writes[n0:]
        i = [j for j, x in enumerate(w) if x == ('store', inst.CHOSE_49)][0] + 1
        u.cut = (u.nwrites + i, 'after')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(T.PowerCut):
                self.back(u)
        u.cut = None
        u.rebooted = False
        u.power_cycle()
        self.assertEqual(kv_of(u.fs[inst.GATE].decode())['state'], 'done')
        self.back_ok(u)
        self.returned_state(u)


class UsbBase(Modes):
    def unit(self, avail_kb=120000, mode='usb-only'):
        u = self.moved(mode)
        u.avail_kb = avail_kb
        # the stale 6.18 records of a unit that updated once and got no room
        for m, d in (('slots/a.img', Sized(b'i', 51000000)), ('slots/a.meta', b'm'), ('update-618/txn', b'x'), ('b.progress', b'1'),
                     ('return-49/phase', b'armed\n')):
            u.fs['%s/%s' % (S, m)] = d
        u.drop(S + '/slots/a')            # S3: the image replaced the tree
        u.held = {'slots/a.img': 50000}
        u.drop(inst.WAYBACK)
        u.writes.clear()                  # what follows is the USB route's own writes
        u.misc_writes = 0
        return u

    def usb(self, u, **kw):
        fake = FakeUsb(u, self.tmp, **kw)
        i = self.make(u, usb_reinstall=True, rootfs_tar='x.tar.gz', ssh_key='/nonexistent-key', **self.extra)
        i.usb = fake
        return i, fake

    extra = {}

    def go_ok(self, i):
        with contextlib.redirect_stdout(io.StringIO()):
            return i.go()


class UsbRealBuild(Modes):
    """UsbTransport.build through install-brownie.py's own build(), with the options this installer's parser gives. Only the
    download, the loaders and the image builder are stood in for: a fake build hid an option that was never set."""

    installer = 'install-brownie.py'

    def build(self, *extra):
        tar = os.path.join(self.tmp, 'rootfs.tar.gz')
        with tarfile.open(tar, 'w:gz') as t:
            m = tarfile.TarInfo('./sbin/wpa_supplicant')
            m.size = 4
            t.addfile(m, io.BytesIO(b'wpa!'))
        a = inst.parse_args(['--host', '198.51.100.7', '--usb-reinstall', '--rootfs-tar', tar, '--work', os.path.join(self.tmp, 'w'), *extra])
        usb = RealUsb(self.installer)
        ib, runs = usb.ib, []
        self.assertEqual(os.path.basename(ib.__file__), self.installer)

        def run(cmd, **kw):
            runs.append(cmd)
            with open(cmd[cmd.index('--payload' if '--payload' in cmd else '-o') + 1], 'wb') as f:
                f.write(b'x')
            return subprocess.CompletedProcess(cmd, 0)
        ib.fetch_ota = ib.extract = ib.unit_files = lambda *a: None
        ib.build_loader = lambda img, name: b'loader'
        ib.misc_image = lambda slot: b'misc'
        ib.subprocess = types.SimpleNamespace(run=run)
        with contextlib.redirect_stdout(io.StringIO()):
            images = usb.build(a)
        return images, runs, a

    def test_the_rescue_gets_the_4_9_tarballs_wpa_supplicant(self):
        for extra in ((), ('--rootfs', '/nonexistent/6.18.sqfs')):
            images, runs, a = self.build(*extra)
            self.assertTrue({k for _, k in inst.USB_WRITE_SET} <= set(images))
            payload = [c for c in runs if '--payload' in c]
            self.assertEqual(len(payload), 1)
            with open(payload[0][payload[0].index('--wpa-supplicant') + 1], 'rb') as f:
                self.assertEqual(f.read(), b'wpa!')
            self.assertEqual(a.rootfs, extra[1] if extra else None)       # the caller's own options stay as they were


class UsbRealBuildGanache(UsbRealBuild):
    installer = 'install-ganache.py'


class UsbHappy(UsbBase):
    def test_the_route_in_its_order(self):
        u = self.unit()
        i, usb = self.usb(u)
        before = self.snap(u)
        self.go_ok(i)
        self.assertEqual(usb.log, ['prepare', 'build', 'load', 'flash:boot_b', 'flash:system_b', 'flash:uboot_b', 'flash:misc',
                                   'rescue', 'push', 'reboot'])
        self.assertEqual(usb.at_push['stale'], [])                          # the cleanup finished before the push
        # the cleanup happened after the last flash write and before the push, each removal under the lock
        flashes = [j for j, w in enumerate(u.writes) if w[0] == 'vol']
        rms = [j for j, w in enumerate(u.writes) if w[0] == 'rm']
        self.assertTrue(rms and flashes and min(rms) > max(flashes) - 0 and max(rms) < len(usb.at_push['writes']))
        # slot A, the TEEs, idme and persist never written; misc whole and written once
        for n in inst.PROTECTED:
            self.assertEqual(bytes(u.vols[n]), before[n], n)
        self.assertEqual(u.misc_writes, 1)
        self.assertEqual(bytes(u.vols['misc']), T.misc_record())
        self.assertEqual(bytes(u.vols['boot_b'][:len(T.BOOT49)]), T.BOOT49)

    def test_the_stale_list_goes_in_a_fixed_order_gate_and_return_dir_last(self):
        u = self.unit()
        u.fs[S + '/migrating-618'] = b'id=a\nstate=go\n'
        u.fs[S + '/slot-volumes'] = b'old\n'
        i, usb = self.usb(u)
        self.go_ok(i)
        removed = [p[0].rsplit('/', 1)[-1] for k, p in [w for w in u.writes if w[0] == 'rm']]
        self.assertEqual(removed[-2:], ['return-49', 'migrating-618'])
        self.assertTrue(u.has(S + '/slot-volumes'))                     # the old marker is never cleared (U14)
        for m in inst.L_MEMBERS:
            self.assertFalse(u.has('%s/%s' % (S, m)), m)

    def test_cleanup_is_idempotent_and_repeats_after_a_cut(self):
        u = self.unit()
        i, usb = self.usb(u)
        i.unit = u
        u.rescue_mode = True
        i.lock_path = inst.RESCUE_STORE + '/.update.lock'
        u.cut = (u.nwrites + 2, 'after')
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(T.PowerCut):
                i.usb_cleanup()
            u.cut = None
            some = i.usb_cleanup()
            self.assertTrue(some)
            self.assertEqual(i.usb_cleanup(), [])
            self.assertEqual(i.usb_cleanup(), [])
        for m in inst.L_MEMBERS:
            self.assertFalse(u.has('%s/%s' % (S, m)), m)

    def test_the_write_set_is_install_brownies_own(self):
        src = T.rt(os.path.join(T.HERE, 'install-brownie.py'))
        seen = re.findall(r"loader\.flash\('(\w+)', images\['(\w+)'\]\)", src)
        self.assertEqual(seen[0], ('misc', 'misc_a'))                       # --select-a's own single write
        self.assertEqual(tuple(seen[1:]), inst.USB_WRITE_SET)
        self.assertEqual(tuple(p for p, _ in inst.USB_WRITE_SET), ('boot_b', 'system_b', 'uboot_b', 'misc'))

    def test_the_real_transport_reuses_install_brownie_and_refuses_what_it_does_not_write(self):
        # install-brownie.py itself, loaded by hand (the guard replaced the transport's name): the transport only imports it
        import importlib.util
        spec = importlib.util.spec_from_file_location('ib_for_test', os.path.join(T.HERE, 'install-brownie.py'))
        ib = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ib)
        self.assertEqual(ib.WRITABLE, {'boot_b', 'uboot_b', 'system_b', 'misc'})
        loader = ib.RamLoader()
        for args in (('flash', 'userdata', 'x'), ('flash', 'boot_a', 'x'), ('flash', 'tee1', 'x'), ('erase', 'misc')):
            with self.assertRaises(Fail):
                loader.fastboot(*args)                    # refused before fastboot is ever run

    def test_the_new_baseline_and_the_backup_are_recorded(self):
        u = self.unit()
        i, usb = self.usb(u)
        self.go_ok(i)
        d = os.path.join(self.backups, T.unit_id(), 'usb-reinstall-1')
        names = sorted(os.listdir(d))
        self.assertEqual(names, ['SHA256SUMS', 'baseline.json', 'flash-plan.json', 'preflight.json', 'record.json', 'settings-and-store.tar.gz'])
        import json
        self.assertEqual(json.loads(T.rt(os.path.join(d, 'baseline.json')))['misc_sha256'], T.sha(T.misc_record()))
        self.assertEqual(json.loads(T.rt(os.path.join(d, 'baseline.json')))['misc_rebuilt'], 'whole')

    def test_dry_run_writes_nothing_and_flashes_nothing(self):
        u = self.unit()
        i, usb = self.usb(u)
        i.dry = True
        n0 = len(u.writes)
        self.go_ok(i)
        self.assertEqual(usb.log, [])
        self.assertEqual(len(u.writes), n0)
        self.assertFalse(os.path.exists(os.path.join(self.backups, T.unit_id(), 'usb-reinstall-1')))

    def test_no_chip_reading_on_6_18_falls_back_to_the_recorded_chip(self):
        u = self.unit()
        u.chip = 'PROBE_END\n'
        i, usb = self.usb(u)
        self.go_ok(i)
        u = self.unit()
        u.chip = 'NAND_IDS 99999\nPROBE_END\n'
        i, usb = self.usb(u)
        with self.assertRaises(Fail) as cm:
            with contextlib.redirect_stdout(io.StringIO()):
                i.go()
        self.assertIn('different flash chip', str(cm.exception))
        self.assertEqual(usb.log, [])


class UsbRefusals(UsbBase):
    def refuse(self, i, usb, text, flashed=False):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(Fail) as cm:
                i.go()
        self.assertIn(text, str(cm.exception))
        if not flashed:
            self.assertEqual([x for x in usb.log if x not in ('prepare', 'build')], [])        # building is local; nothing flashed
            self.assertEqual([w for w in i.unit.writes if w[0] == 'vol'], [])
        return str(cm.exception)

    def test_the_capacity_preflight_refuses_before_any_flash_write_and_before_anything_on_the_unit(self):
        u = self.unit(avail_kb=40000)
        i, usb = self.usb(u)
        n0 = len(u.writes)
        err = self.refuse(i, usb, 'not enough free space')
        self.assertIn('short', err)
        self.assertEqual(len(u.writes), n0)               # not even the settings backup was taken
        self.assertFalse(u.hold)

    def test_rc_pre_is_zero_a_unit_that_would_fit_only_after_the_cleanup_is_refused(self):
        need = 50000000 + inst.MARGIN + inst.GROWTH_RESERVE
        # free now is 20 MB short of the need; the 50 MB image would give that back, but nothing is credited before a flash
        u = self.unit(avail_kb=(need - 20000000) // 1024)
        self.assertGreaterEqual(u.avail() * 1024 + 50000 * 1024, need)
        i, usb = self.usb(u)
        self.refuse(i, usb, 'no credit is taken')
        self.assertTrue(u.has(S + '/slots/a.img'))

    def test_forbidden_flags_are_refused_before_the_unit_is_contacted(self):
        for flag in ('techo5_only', 'select_a'):
            u = self.unit()
            i = self.make(u, usb_reinstall=True, **{flag: True})
            i.usb = FakeUsb(u, self.tmp)
            n0 = len(u.cmds)
            with self.assertRaises(Fail) as cm:
                i.go()
            self.assertIn('is not allowed with --usb-reinstall', str(cm.exception))
            self.assertEqual(i.usb.log, [])
            self.assertEqual(len(u.cmds), n0)                    # the unit was not even asked a question
        # and on any other run
        u = self.moved()
        i = self.make(u, techo5_only=True)
        with self.assertRaises(Fail):
            i.go()

    def test_the_backup_folder_is_required(self):
        u = self.unit()
        import shutil
        shutil.rmtree(self.backups)
        i, usb = self.usb(u)
        self.refuse(i, usb, 'keep your installer backup folder')

    def test_other_modes_do_not_mix(self):
        u = self.unit()
        for flag in ('abort', 'way_back', 'choose_618'):
            i = self.make(u, usb_reinstall=True, **{flag: True})
            i.usb = FakeUsb(u, self.tmp)
            with self.assertRaises(Fail):
                i.go()

    def test_the_proof_is_run_again_right_before_the_flash_and_never_cached(self):
        # free space at the start passes; by the time of the flash (after the backup) a user wrote 100 MB
        u = self.unit(avail_kb=120000)
        i, usb = self.usb(u)
        orig = i.usb_settings_backup

        def eat(avail, sizes):
            orig(avail, sizes)
            u.avail_kb = 20000
        i.usb_settings_backup = eat
        self.refuse(i, usb, 'right before the first flash write')

    def test_a_fresh_df_after_the_cleanup_stops_before_the_push_and_says_so(self):
        u = self.unit(avail_kb=120000)
        u.fill_after_flash = 110000                      # userdata filled up in between: the freed bytes do not save it
        i, usb = self.usb(u)
        err = self.refuse(i, usb, 'after the cleanup', flashed=True)
        self.assertNotIn('push', usb.log)
        self.assertIn('flash:misc', usb.log)
        self.assertEqual(usb.misc_flashes, 1)

    def test_the_failure_path_prints_the_rescue_text(self):
        u = self.unit(avail_kb=120000)
        u.fill_after_flash = 110000
        i, usb = self.usb(u)
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            with self.assertRaises(Fail):
                i.go()
        self.assertIn('USB reinstall stopped after the flash was written', err.getvalue())
        self.assertIn('owner', err.getvalue())

    def test_an_ssh_key_that_cannot_be_used_stops_it_before_anything_is_written(self):
        u = self.unit()
        fake = FakeUsb(u, self.tmp)
        fake.key_error = 'has a passphrase'
        i = self.make(u, usb_reinstall=True, rootfs_tar='x.tar.gz', ssh_key='/nonexistent-key')
        i.usb = fake
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(Fail) as cm:
            i.go()
        self.assertIn('has a passphrase', str(cm.exception))
        self.assertEqual([x for x in fake.log if x != 'prepare'], [])
        self.assertEqual(u.writes, [])

    def test_the_key_check_names_this_installers_own_option(self):
        seen = []
        real, inst.check_ssh_identity = inst.check_ssh_identity, lambda *a: seen.append(a)
        try:
            RealUsb.check_key(None, 'key', 'pub')
        finally:
            inst.check_ssh_identity = real
        self.assertEqual(seen[0][:2], ('key', 'pub'))
        self.assertIn('--ssh-pub', seen[0][2])

    def test_a_push_that_fails_says_where_the_rescue_is(self):
        u = self.unit()
        fake = FakeUsb(u, self.tmp, push_rc=1)
        i = self.make(u, usb_reinstall=True, rootfs_tar='x.tar.gz', ssh_key='/nonexistent-key')
        i.usb = fake
        self.refuse(i, fake, 'pushing the root filesystem failed', flashed=True)

    def failed_after_cleanup(self, **kw):
        u = self.unit()
        fake = FakeUsb(u, self.tmp, push_rc=1)
        i = self.make(u, usb_reinstall=True, rootfs_tar='x.tar.gz', ssh_key='/nonexistent-key')
        i.usb = fake
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(Fail):
                i.go()
        return u, fake

    def test_a_rerun_after_the_flash_does_not_flash_again_and_goes_on_from_the_cleanup(self):
        u, first = self.failed_after_cleanup()
        self.assertIn('flash:misc', first.log)
        flashed = [w for w in u.writes if w[0] == 'vol']
        misc_writes = u.misc_writes
        u.fs[S + '/b.progress'] = b'1'                                  # stale again: the cleanup repeats
        again = FakeUsb(u, self.tmp)
        i = self.make(u, usb_reinstall=True, rootfs_tar='x.tar.gz', ssh_key='/nonexistent-key')
        i.usb = again
        self.go_ok(i)
        self.assertEqual(again.log, ['push', 'reboot'])                  # no build, no load, no flash, no rescue
        self.assertEqual([w for w in u.writes if w[0] == 'vol'], flashed)
        self.assertEqual(u.misc_writes, misc_writes)
        self.assertEqual(again.at_push['stale'], [])
        self.assertFalse(u.has(S + '/b.progress'))
        d = os.path.join(self.backups, T.unit_id(), 'usb-reinstall-1')
        self.assertIn('record.json', os.listdir(d))

    def test_a_rerun_does_not_trust_a_b_set_that_is_not_the_recorded_one(self):
        u, first = self.failed_after_cleanup()
        u.vols['boot_b'][20] ^= 1
        again = FakeUsb(u, self.tmp)
        i = self.make(u, usb_reinstall=True, rootfs_tar='x.tar.gz', ssh_key='/nonexistent-key')
        i.usb = again
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(Freeze):
                i.go()
        self.assertEqual(again.log, [])

    def test_a_4_9_unit_with_no_reinstall_in_progress_is_not_taken_for_one(self):
        u = self.unit()
        u.running = '49'
        fake = FakeUsb(u, self.tmp)
        i = self.make(u, usb_reinstall=True, rootfs_tar='x.tar.gz', ssh_key='/nonexistent-key')
        i.usb = fake
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(Fail) as cm:
                i.go()
        self.assertIn('no USB reinstall of it is in progress', str(cm.exception))
        self.assertEqual(fake.log, [])
        self.assertEqual(u.writes, [])

    def test_a_finished_reinstall_is_not_resumed(self):
        u = self.unit()
        i, usb = self.usb(u)
        self.go_ok(i)
        again = FakeUsb(u, self.tmp)
        i = self.make(u, usb_reinstall=True, rootfs_tar='x.tar.gz', ssh_key='/nonexistent-key')
        i.usb = again
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(Fail) as cm:
                i.go()
        self.assertIn('already finished', str(cm.exception))
        self.assertEqual(again.log, [])

    def test_a_resume_checks_slot_a_against_the_preflight_hashes(self):
        u, first = self.failed_after_cleanup()
        u.vols['boot_a'][100] ^= 1                  # slot A changed while the flash was stopped
        again = FakeUsb(u, self.tmp)
        i = self.make(u, usb_reinstall=True, rootfs_tar='x.tar.gz', ssh_key='/nonexistent-key')
        i.usb = again
        n = len(u.writes)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(Freeze):
                i.go()
        self.assertEqual(again.log, [])
        self.assertEqual(len(u.writes), n)

    def test_a_dry_run_resume_writes_nothing_and_is_not_a_write(self):
        u, first = self.failed_after_cleanup()
        d = os.path.join(self.backups, T.unit_id(), 'usb-reinstall-1')
        os.remove(os.path.join(d, 'baseline.json'))
        before = sorted(os.listdir(d))
        again = FakeUsb(u, self.tmp)
        i = self.make(u, usb_reinstall=True, rootfs_tar='x.tar.gz', ssh_key='/nonexistent-key', dry_run=True)
        i.usb = again
        n = len(u.writes)
        wrote_before = i.wrote
        self.go_ok(i)
        self.assertFalse(i.wrote)
        self.assertEqual(sorted(os.listdir(d)), before)
        self.assertNotIn('baseline.json', os.listdir(d))
        self.assertEqual(len(u.writes), n)
        self.assertEqual(again.log, [])

    def test_a_flash_that_does_not_read_back_freezes_before_the_cleanup(self):
        u = self.unit()
        i, usb = self.usb(u)
        orig = u.usb_flash

        def bad(part, data):
            orig(part, data if part != 'system_b' else data[:10] + b'XX' + data[12:])
        u.usb_flash = bad
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(Freeze):
                i.go()
        self.assertTrue(u.has(S + '/slots/a.img'))        # no cleanup on a flash that is not what was written
        self.assertNotIn('push', usb.log)


class WayBackReview(Modes):
    def cut_at(self, u, pred):
        probe = self.moved()
        n0 = len(probe.writes)
        self.back_ok(probe)
        idx = [i for i, w in enumerate(probe.writes[n0:]) if pred(w)][0] + 1
        u.cut = (u.nwrites + idx, 'after')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(T.PowerCut):
                self.back(u)
        u.cut = None
        u.rebooted = False
        u.power_cycle()

    def test_a_real_cut_leaves_the_marker_and_the_resume_still_gets_its_one_retry(self):
        u = self.moved()
        self.cut_at_vol_write(u, 'system_b', 'torn')
        self.assertIn('system_b', u.torn)
        self.assertIn('VOL system_b 1 0', u.health_text())            # the fake now reports the marker, so health would freeze
        self.back_ok(u)
        self.returned_state(u)
        self.assertEqual(self.vol_writes(u)[3:], ['system_b', 'system_b'])    # the cut write and exactly one retry
        self.assertNotIn('damaged volume', u.dmesg)                          # the marked volume was never read before its rewrite

    def test_the_4_9_boots_own_damaged_volume_line_does_not_stop_the_retry(self):
        u = self.moved()
        self.cut_at_vol_write(u, 'system_b', 'torn')
        u.dmesg += '[    3.1] ubi0 error: vol_cdev_read: damaged volume, update marker is set\n'    # a tool read it through the character device
        self.back_ok(u)
        self.returned_state(u)
        self.assertEqual(self.vol_writes(u)[3:], ['system_b', 'system_b'])

    def test_a_failing_dmesg_before_the_blind_rewrite_freezes_with_no_write(self):
        for fails, empty in ((True, False), (False, True)):
            u = self.moved()
            self.cut_at_vol_write(u, 'system_b', 'torn')
            u.dmesg_fails = fails
            if empty:
                u.dmesg = ''
            n = len(self.vol_writes(u))
            self.back_refused(u, 'FREEZE', exc=Freeze)
            self.assertEqual(len(self.vol_writes(u)), n)

    def test_the_blind_rewrite_gets_the_full_health_check(self):
        u = self.moved()
        self.cut_at_vol_write(u, 'system_b', 'torn')
        u.bad_peb = '3'                                  # a bad block: health() freezes before the write
        n = len(self.vol_writes(u))
        self.back_refused(u, 'FREEZE', exc=Freeze)
        self.assertEqual(len(self.vol_writes(u)), n)

    def test_a_different_ubi_error_beside_it_freezes(self):
        u = self.moved()
        self.cut_at_vol_write(u, 'system_b', 'torn')
        u.dmesg += ('[    3.1] ubi0 error: vol_cdev_read: damaged volume, update marker is set\n'
                    '[    3.2] ubi0 error: ubi_io_read: error -74 (ECC error) while reading\n')
        n = len(self.vol_writes(u))
        self.back_refused(u, 'FREEZE', exc=Freeze)
        self.assertEqual(len(self.vol_writes(u)), n)

    def test_the_known_cut_is_the_only_retry(self):
        u = self.moved()
        self.cut_at_vol_write(u, 'system_b', 'torn')
        u.fail_vol['system_b'] = 'rc'
        n = len(self.vol_writes(u))
        self.back_refused(u, 'FREEZE', exc=Freeze)
        self.assertEqual(len(self.vol_writes(u)), n + 1)              # one write, no second try

    def cut_at_vol_write(self, u, name, mode):
        probe = self.moved()
        n0 = len(probe.writes)
        self.back_ok(probe)
        idx = [i for i, w in enumerate(probe.writes[n0:]) if w == ('vol', name)][-1] + 1
        u.cut = (u.nwrites + idx, mode)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(T.PowerCut):
                self.back(u)
        u.cut = None
        u.rebooted = False
        u.power_cycle()

    def test_payload_and_phase_are_one_locked_call(self):
        u = self.moved()
        n0 = len(u.cmds)
        self.back_ok(u)
        calls = [c for c in u.cmds[n0:] if 'ubiupdatevol' in c]
        self.assertEqual(len(calls), 1)
        self.assertIn('payload-restored', calls[0])
        self.assertIn('sha256sum', calls[0])
        self.assertEqual(u.phase_log[-1], 'payload-restored')

    def test_cut_between_the_payload_and_the_phase_writes_the_phase_on_resume(self):
        u = self.moved()
        self.cut_at_vol_write(u, 'system_b', 'after')                 # the volume is written, the phase rename never ran
        self.assertEqual(first_word(u.fs[inst.PHASE]), 'on-49')
        self.back_ok(u)
        self.returned_state(u)
        self.assertEqual(self.vol_writes(u)[3:], ['system_b'])          # not written twice

    def test_a_hook_written_on_49_is_waited_for_not_overwritten(self):
        u = self.moved()
        orig = u.ramdisk

        def hookphase():
            orig()
            u.fs[inst.PHASE] = ('on-49 id=%s entry=wireless\n' % kv_of(u.fs[inst.GATE].decode())['id']).encode()
        u.ramdisk = hookphase
        self.back_refused(u, 'not writing system_b at the same time')
        self.assertEqual(self.vol_writes(u)[3:], [])

    def test_the_installers_on_49_carries_by_installer(self):
        u = self.moved()
        n0 = len(u.writes)
        self.back_ok(u)
        self.assertIn('by=installer', ''.join(l for l in u.phase_lines if l.startswith('on-49')))

    def test_a_streamed_resume_without_the_channel_writes_no_phase(self):
        u = self.moved('installer-only')
        u.return_tools = ['boot_b_writer', 'channel_tool']
        probe = self.moved('installer-only')
        probe.return_tools = ['boot_b_writer', 'channel_tool']
        n0 = len(probe.writes)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(Fail):
                self.back(probe)
        gate_writes = [i for i, w in enumerate(probe.writes[n0:]) if w == ('store', inst.GATE)]
        idx = gate_writes[1] + 1                                        # the gate went active; no phase yet
        u.cut = (u.nwrites + idx, 'after')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(T.PowerCut):
                self.back(u)
        u.cut = None
        u.rebooted = False
        u.power_cycle()
        self.assertFalse(u.has(inst.PHASE))
        u.return_tools = ['boot_b_writer']                               # the channel is gone
        self.back_refused(u, 'TODO(U31)')
        self.assertEqual(u.phase_log, [])
        self.assertFalse(u.has(inst.GATE))

    def streamed_staged(self, phase_line):
        """A streamed return cut after its gate went active, then the phase file set by hand."""
        u = self.moved('installer-only')
        u.return_tools = ['boot_b_writer', 'channel_tool']
        probe = self.moved('installer-only')
        probe.return_tools = ['boot_b_writer', 'channel_tool']
        n0 = len(probe.writes)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(Fail):
                self.back(probe)
        idx = [i for i, w in enumerate(probe.writes[n0:]) if w == ('store', inst.GATE)][1] + 1
        u.cut = (u.nwrites + idx, 'after')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(T.PowerCut):
                self.back(u)
        u.cut = None
        u.rebooted = False
        u.power_cycle()
        gid = kv_of(u.fs[inst.GATE].decode())['id']
        if phase_line:
            u.fs[inst.PHASE] = (phase_line % gid).encode()
        u.return_tools = ['boot_b_writer']                               # the channel is gone
        return u

    def test_a_streamed_resume_without_the_channel_at_phase_requested_or_armed_takes_the_return_back(self):
        for line in ('requested id=%s entry=streamed\n', 'armed id=%s entry=streamed\n'):
            u = self.streamed_staged(line)
            self.back_refused(u, 'TODO(U31)')
            self.assertEqual(u.phase_lines, [], line)                     # no phase was written
            self.assertFalse(u.has(inst.GATE))
            self.assertFalse(u.has(inst.RETURN_DIR))
            self.assertEqual(u.running, '618')
            self.assertEqual(self.vol_writes(u)[3:], [])

    def test_4_9_may_rewrite_its_own_files_but_nothing_else(self):
        tree = {'etc/passwd': b'root', 'var/log/boot': b'x'}
        u = self.moved(tree=tree)
        orig = u.ramdisk

        def boot_writes():
            orig()
            u.fs[S + '/slots/a/etc/passwd'] = b'root+services'
            u.fs[S + '/slots/a/etc/group'] = b'new'
            u.fs[S + '/slots/a/var/log/boot'] = b'more'
            u.fs[S + '/slots/a/var/lib/new'] = b'n'
        u.ramdisk = boot_writes
        self.back_ok(u)
        self.returned_state(u)
        u = self.moved(tree=tree)
        orig = u.ramdisk

        def changes_a_binary():
            orig()
            u.fs[S + '/slots/a/sbin/init'] = b'changed'
        u.ramdisk = changes_a_binary
        self.back_refused(u, 'beyond what a 4.9 boot rewrites', exc=Freeze)
        self.assertEqual(self.vol_writes(u)[3:], [])

    def test_the_drift_rule(self):
        rec = b'aa  etc/passwd\nbb  sbin/init\nl  bin/sh  busybox\n'
        self.assertEqual(inst.tree_drift(rec, rec), [])
        self.assertEqual(inst.tree_drift(rec, b'cc  etc/passwd\nbb  sbin/init\nl  bin/sh  busybox\ndd  var/log/x\n'), [])
        self.assertEqual(inst.tree_drift(rec, b'aa  etc/passwd\nbb  sbin/init\nl  bin/sh  other\n'), ['bin/sh'])
        self.assertEqual(inst.tree_drift(rec, b'aa  etc/passwd\nl  bin/sh  busybox\n'), ['sbin/init'])
        self.assertEqual(inst.tree_drift(rec, rec + b'ee  etc/new\n'), ['etc/new'])


class TarPaths(Modes):
    def test_a_unit_without_techo5_linux_is_backed_up_from_what_is_there(self):
        u = RUnit()
        u.avail_kb = 400000
        u.tarball = T.make_settings_tar(files=('data/misc/echolocal/name', 'store/techo5/active'))
        self.quiet(u)
        self.done_state(u)
        tar_cmds = [c for c in u.cmds if c.startswith('tar -czf - ')]
        self.assertTrue(tar_cmds and 'do [ -e "$p" ]' in tar_cmds[0])

    def test_a_backup_with_no_settings_or_no_store_is_refused(self):
        for files in (('store/techo5/active',), ('data/techo5-linux/x',)):
            u = RUnit()
            u.tarball = T.make_settings_tar(files=files)
            self.refused(u, 'refusing an empty backup')
            self.assertEqual(self.vol_writes(u), [])


class StockA(Modes):
    def builds(self):
        out = {}
        for b in ('b1', 'b2'):
            out[b] = {n: (sha(self.img(b, n)), len(self.img(b, n))) for n in ('uboot_a', 'boot_a', 'system_a')}
        return out

    @staticmethod
    def img(build, n):
        return ('%s-%s' % (build, n)).encode().ljust(20, b'_')

    def setUp(self):
        super().setUp()
        inst.STOCK_A.clear()
        inst.STOCK_A.update(self.builds())

    def unit_with(self, mix):
        u = RUnit()
        for n in ('uboot_a', 'boot_a', 'system_a'):
            u.set_vol(n, self.img(mix.get(n, mix.get('*')), n))
        return u

    def dry(self, u):
        i = self.make(u, dry_run=True)
        with contextlib.redirect_stdout(io.StringIO()):
            i.go()
        return i

    def test_each_known_build_passes_and_is_named(self):
        for b in ('b1', 'b2'):
            u = self.unit_with({'*': b})
            self.assertEqual(self.dry(u).info['fireos_build'], b)
            self.assertEqual(u.writes, [])

    def test_a_mix_of_builds_is_refused(self):
        u = self.unit_with({'*': 'b1', 'boot_a': 'b2'})
        self.refused(u, 'not the stock Fire OS of a build this installer knows', dry_run=True)

    def test_an_unknown_build_is_refused_naming_the_known_ones(self):
        u = self.unit_with({'*': 'b3'})
        err, _ = self.refused(u, 'known builds: b1, b2', dry_run=True)
        self.assertIn('report it', err)
        self.assertEqual(u.writes, [])

    def test_the_tail_must_be_0xff_and_the_bytes_exact(self):
        u = self.unit_with({'*': 'b1'})
        u.vols['system_a'][100] = 0
        self.refused(u, 'known builds', dry_run=True)
        u = self.unit_with({'*': 'b2'})
        u.vols['uboot_a'][len(self.img('b2', 'uboot_a')) - 1] ^= 1
        self.refused(u, 'known builds', dry_run=True)

    def test_the_shipped_table_has_the_two_builds_and_hashes_only(self):
        real = importlib_reload()
        self.assertEqual(set(real.STOCK_A), {'6562', '8149', '8338', '8344', '8349', '8888'})
        for b, vols in real.STOCK_A.items():
            self.assertEqual(set(vols), {'uboot_a', 'boot_a', 'system_a'})
            for n, (h, ln) in vols.items():
                self.assertRegex(h, r'^[0-9a-f]{64}$')
                self.assertGreater(ln, 0)
        # the U-Boot is the same in every build; the boot and system images all differ
        self.assertEqual(len({v['uboot_a'] for v in real.STOCK_A.values()}), 1)
        self.assertEqual(len({v['boot_a'] for v in real.STOCK_A.values()}), 6)
        self.assertEqual(len({v['system_a'] for v in real.STOCK_A.values()}), 6)

    def test_every_shipped_build_passes_and_a_mix_of_two_is_refused(self):
        real = importlib_reload()
        builds = real.STOCK_A
        saved = {k: dict(v) for k, v in inst.STOCK_A.items()}
        inst.STOCK_A.clear()
        inst.STOCK_A.update(builds)
        try:
            def unit(parts):
                u = RUnit()
                for n in ('uboot_a', 'boot_a', 'system_a'):
                    h, ln = builds[parts.get(n, parts['*'])][n]
                    # a fake volume whose first ln bytes hash to h cannot be built, so the check is exercised through
                    # the pin table instead: the volume is the 8-byte stand-in and the table entry is rewritten to match it
                    u.set_vol(n, n.encode()[:8].ljust(8, b'_'))
                return u
            stand = {n: (sha(n.encode()[:8].ljust(8, b'_')), 8) for n in ('uboot_a', 'boot_a', 'system_a')}
            for b in builds:
                inst.STOCK_A.clear()
                inst.STOCK_A.update({b: stand})
                i = self.make(unit({'*': b}), dry_run=True)
                with contextlib.redirect_stdout(io.StringIO()):
                    i.go()
                self.assertEqual(i.info['fireos_build'], b)
            inst.STOCK_A.clear()
            inst.STOCK_A.update(builds)
            err, _ = self.refused(unit({'*': '8349'}), 'known builds: 6562, 8149, 8338, 8344, 8349, 8888', dry_run=True)
        finally:
            inst.STOCK_A.clear()
            inst.STOCK_A.update(saved)


def importlib_reload():
    import importlib.util
    spec = importlib.util.spec_from_file_location('ib618_fresh', os.path.join(T.HERE, 'install-brownie618.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class MovePathDamagedLine(Modes):
    def cut_move(self):
        probe = T.FakeUnit()
        self.quiet(probe)
        k = [i for i, w in enumerate(probe.writes, 1) if w == ('vol', 'system_b')][0]
        u = T.FakeUnit()
        u.cut = (k, 'torn')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(T.PowerCut):
                self.run_inst(u)
        u.cut = None
        u.rebooted = False
        u.power_cycle()
        return u

    def test_a_resume_with_the_expected_damaged_volume_line_in_the_log_goes_on(self):
        u = self.cut_move()
        u.dmesg += '[    3.1] ubi0 error: vol_cdev_read: damaged volume, update marker is set\n'
        self.quiet(u)
        self.done_state(u)

    def test_another_ubi_error_still_freezes_the_resume(self):
        u = self.cut_move()
        u.dmesg += ('[    3.1] ubi0 error: vol_cdev_read: damaged volume, update marker is set\n'
                    '[    3.2] ubi0 error: ubi_io_read: error -74 (ECC error)\n')
        self.refused(u, 'FREEZE', exc=Freeze)
        self.assertEqual(self.vol_writes(u), ['uboot_b', 'system_b'])


# --- the model with clock (ganache)


class GRUnit(RUnit, T.GanacheUnit):
    """The clock model with the return phase machine."""


class GanacheModes(Modes, T.GanacheBase):
    def moved(self, mode=None):
        u = GRUnit()
        u.avail_kb = 400000
        self.quiet(u)
        self.done_state(u)
        u.avail_kb = 90000
        if mode:
            u.fs[inst.RETURN_MODE] = ('mode=%s\ntxn=x\n' % mode).encode()
        return u

    def test_move_way_back_and_choose_618_again(self):
        u = self.moved()
        i = self.make(u, way_back=True, hook_seconds=3)
        i.a.expect_uboot_sha256 = None          # args() always pins one; the model's own hash is what must be used
        with contextlib.redirect_stdout(io.StringIO()):
            i.go()
        self.assertEqual(u.running, '49')
        self.assertEqual(bytes(u.vols['boot_b'][:len(T.BOOT49)]), T.BOOT49)
        self.assertEqual(bytes(u.vols['uboot_b'][:len(T.GUBOOT618)]), T.GUBOOT618)
        self.quiet(u, choose_618=True)
        self.done_state(u)

    def usb_unit(self):
        u = self.moved('usb-only')
        u.avail_kb = 120000
        u.drop(S + '/slots/a')
        u.drop(inst.WAYBACK)
        u.writes.clear()
        u.misc_writes = 0
        return u

    def reinstall(self, u):
        made = []
        test = self

        class Fake(FakeUsb):
            def __init__(self, script='install-brownie.py'):
                made.append(script)
                super().__init__(u, test.tmp)
                test.fake = self
        inst.UsbTransport = Fake          # Modes puts the real one back
        i = self.make(u, usb_reinstall=True, rootfs_tar='x.tar.gz', ssh_key='/nonexistent-key')
        with contextlib.redirect_stdout(io.StringIO()):
            i.go()
        return made

    def test_usb_reinstall_uses_the_clock_models_installer(self):
        u = self.usb_unit()
        self.assertEqual(self.reinstall(u), ['install-ganache.py'])
        self.assertEqual([x for x in self.fake.log if x.startswith('flash:')], ['flash:' + p for p, _ in inst.USB_WRITE_SET])

    def test_usb_reinstall_takes_the_micron_chip_from_the_record_when_6_18_cannot_read_it(self):
        u = self.usb_unit()
        u.chip = 'PROBE_END\n'
        self.assertEqual(self.reinstall(u), ['install-ganache.py'])

    def test_the_write_set_is_install_ganaches_own(self):
        src = T.rt(os.path.join(T.HERE, 'install-ganache.py'))
        seen = re.findall(r"loader\.flash\('(\w+)', images\['(\w+)'\]\)", src)
        self.assertEqual(tuple(seen[1:]), inst.USB_WRITE_SET)


class GanacheRelease(Release, T.GanacheBase):
    def setUp(self):
        super().setUp()
        real = inst.make_uboot_618
        self.addCleanup(lambda: setattr(inst, 'make_uboot_618', real))
        self.put_input('fit', T.GFIT)
        inst.make_uboot_618 = lambda raw, model='brownie': T.GUBOOT618 if (model, raw[:4096]) in (
            ('ganache', T.GUBOOT49), ('ganache', T.GUBOOT618)) else None

    move, refuse = MoveFromRelease.move, MoveFromRelease.refuse

    def test_move_from_a_release(self):
        self.version = 'v1.0.114'
        u = T.GanacheUnit()
        self.move(u)
        self.done_state(u)

    def test_an_older_release_is_refused_before_anything_is_written(self):
        self.version = 'v1.0.113'
        for kw in ({}, {'release': 'dot-v1.0.113'}):
            u = T.GanacheUnit()
            self.refuse(u, '1.0.114', **kw)
            self.assertEqual(u.writes, [])

    def test_the_downloaded_4_9_has_the_same_floor(self):
        i = inst.Install(inst.parse_args(['--host', T.HOST]), T.GanacheUnit())
        entry = {'sha256': '0' * 64, 'size': 1, 'tree_flash_bytes': 1}
        manifest = {'version': 'v1.0.113', 'rootfs': {inst.ROOTFS_KEY_49: entry}}
        inst.GATE_RELEASE_MIN = (1, 0, 113)
        i.model = 'ganache'
        with self.assertRaises(Fail):
            i.signed_49(manifest)
        self.assertEqual(i.signed_49(dict(manifest, version='v1.0.114')), entry)
        i.model = 'brownie'
        self.assertEqual(i.signed_49(manifest), entry)


class Containment(unittest.TestCase):
    def test_the_old_stubs_are_gone_and_the_todos_are_named(self):
        src = T.rt(os.path.join(T.HERE, 'install-brownie618.py'))
        self.assertNotIn('NOT WRITTEN YET', src)
        self.assertNotIn('is not written yet', src)
        for tag in ('TODO(U31)', 'TODO(U40)', 'TODO(U16)'):
            self.assertIn(tag, src)

    def test_no_misc_write_outside_the_usb_route(self):
        src = T.rt(os.path.join(T.HERE, 'install-brownie618.py'))
        self.assertIn("('misc', 'misc_b')", src)
        self.assertEqual(inst.FORBIDDEN_VOLS & set(inst.MOVE_VOLS), set())

    def test_no_private_data_in_the_new_code_or_tests(self):
        for name in ('install-brownie618.py', 'test_install_brownie618_modes.py'):
            text = T.rt(os.path.join(T.HERE, name))
            ips = [ip for ip in re.findall(r'\b(?:\d{1,3}\.){3}\d{1,3}\b', text) if not ip.startswith(('198.51.100.', '0.0.0.0', '127.0.0.1'))]
            self.assertEqual(ips, [], name)
            self.assertNotIn('/ho' + 'me/', text)


if __name__ == '__main__':
    unittest.main()
