#!/usr/bin/env python3
"""Offline tests for install-crumpet.py. No device: the installer runs whole, main() and all, against a made-up
Echo Dot, a folder with its flash as files that a stand-in for adb runs the installer's own shell commands in.

    python3 tools/test_install_crumpet.py

The runs against that Dot need a Linux shell (GNU or BusyBox tools) and are skipped elsewhere. FAKE_DOT_PATH names a
folder to take the Dot's commands from, such as one with links to the rescue system's own BusyBox.
"""
import contextlib
import gzip
import hashlib
import importlib.util
import io
import json
import ntpath
import os
import posixpath
import plistlib
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import techo5lib  # noqa: E402

spec = importlib.util.spec_from_file_location('install_crumpet', os.path.join(HERE, 'install-crumpet.py'))
ic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ic)

LINUX = sys.platform.startswith('linux')
SERIAL = 'G0TESTDOT0000001'
PARTS = {'misc': 'mtd9', 'boot_a': 'mtd13', 'boot_b': 'mtd15', 'userdata': 'mtd17', 'idme_nand': 'mtd6',
         'brhgptpl_0': 'mtd0', 'tee1': 'mtd12'}

# What runs as adb: `devices`, and shell, push and exec-out with the Dot's paths led into its folder.
ADB = r'''
import os, re, shutil, subprocess, sys
root = os.environ['FAKE_DOT']
fault = lambda n: os.path.exists(root + '/faults/' + n)
state = open(root + '/state').read()
a = sys.argv[1:]
if a[0] == 'devices':
    print('List of devices attached')
    if state == 'rescue':
        print('0123456789ABCDEF       recovery product:crumpet model:x device:crumpet')
        if fault('two-dots'):
            print('0123456789ABCDEF       recovery product:crumpet model:x device:crumpet')
    sys.exit(0)
if state != 'rescue':
    sys.stderr.write('error: device not found\n')
    sys.exit(1)
assert a[:2] == ['-s', '0123456789ABCDEF'], a
a = a[2:]
def lead(t):
    return re.sub(r'(?<![\w.*$}/])/(?=proc/|sys/class/|dev/mtd|dev/ubi|tmp/techo5-install|mnt/techo5)', root + '/', t)
env = dict(os.environ, PATH=root + '/bin:' + os.environ.get('FAKE_DOT_PATH', os.environ['PATH']))
if a[0] == 'push':
    if fault('push-short') or fault('push-short-once'):
        open(lead(a[2]), 'wb').write(open(a[1], 'rb').read()[:-1])
        if fault('push-short-once'):
            os.remove(root + '/faults/push-short-once')
    else:
        shutil.copyfile(a[1], lead(a[2]))
    n = root + '/faults/unplugged-at-piece'
    if 'piece' in a[2] and os.path.exists(n):
        left = int(open(n).read()) - 1
        open(n, 'w').write(str(left))
        if not left:
            open(root + '/state', 'w').write('off')
elif a[0] in ('shell', 'exec-out'):
    with open(root + '/commands', 'a') as f:
        f.write(a[1] + '\n')
    r = subprocess.run(['sh', '-c', lead(a[1])], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
    out = r.stdout
    if a[0] == 'shell':
        out = out.replace(root.encode(), b'')
    elif fault('copy-short'):
        out = out[:-4096]
    sys.stdout.buffer.write(out)
else:
    sys.exit('adb: ' + a[0])
'''

# The unlock project's two flash tools, on the folder's files. The slot bytes, what selecting does to them, and the
# lines printed are the real ones' (recovery/nand/crumpet-mtd.c, crumpet-ubi.c).
MTD = r'''
import os, sys
root = os.environ['FAKE_DOT']
fault = lambda n: os.path.exists(root + '/faults/' + n)
verb, dev, rest = sys.argv[1], sys.argv[2], sys.argv[3:]
part = dev[len(root):]
data = bytearray(open(dev, 'rb').read())
if verb.startswith('bcb-') and part != '/dev/mtd/mtd9':
    sys.exit('not misc: ' + part)
if verb == 'check':
    # The first bad block of the range; the fault's file has their offsets, or nothing for the second block.
    assert rest[0] == '0' and 0 < int(rest[1]) <= len(data) and int(rest[1]) % 262144 == 0, rest
    if fault('bad-block-' + part[-5:]):
        for at in sorted(int(n, 16) for n in (open(root + '/faults/bad-block-' + part[-5:]).read() or '40000').split()):
            if at < int(rest[1]):
                sys.stderr.write('mtdtool: bad block at 0x%x (erase block 0x40000)\n' % at)
                sys.exit(1)
elif verb == 'bcb-write-page':
    new = open(rest[0], 'rb').read()
    assert len(new) == 4096 and new[0x360:0x365] == b'\0ABB\1'
    data[:4096] = new
    open(dev, 'wb').write(data)
elif verb == 'bcb-status':
    print('record_block=0 slot_a=%02x slot_b=%02x' % (data[0x365], data[0x366]))
elif verb == 'bcb-read-page':
    open(rest[0], 'wb').write(data[:4096])
elif verb == 'bcb-success':
    s = 0x365 if rest[0] == 'a' else 0x366
    data[s] = data[s] & 15 | 0x80
    open(dev, 'wb').write(data)
elif verb == 'bcb-select':
    if fault('no-select'):
        sys.exit(0)
    s, o = (0x365, 0x366) if rest[0] == 'a' else (0x366, 0x365)
    data[s] = data[s] & 0xf0 | 15
    if data[o] & 15 == 15:
        data[o] = data[o] & 0xf0 | 14
    if fault('select-more'):
        data[0x100] ^= 1
    open(dev, 'wb').write(data)
elif verb == 'write':
    if part not in ('/dev/mtd/mtd13', '/dev/mtd/mtd15') or rest[0] != '0':
        sys.exit('refused: ' + part)
    if fault('write-fails'):
        sys.stderr.write('mtdtool: MEMERASE: Input/output error\n')
        sys.exit(1)
    if fault('write-cut'):
        # Cut off by USB or power: the first block erased, nothing written yet, the rest as it was.
        data[:262144] = b'\xff' * 262144
        open(dev, 'wb').write(data)
        sys.exit(1)
    new = open(rest[1], 'rb').read()
    data[:len(new)] = new
    if fault('boot-byte'):
        data[5000] ^= 1
    open(dev, 'wb').write(data)
    for i in range(0, len(new), 262144):
        print('wrote block offset=%#x size=0x40000 verify=1' % i)
    if fault('misc-moves'):
        m = bytearray(open(root + '/dev/mtd/mtd9', 'rb').read())
        m[0x200] ^= 1
        open(root + '/dev/mtd/mtd9', 'wb').write(m)
    if fault('flash-errors'):
        open(root + '/dmesg', 'a').write('[ 60.0] UBIFS error (ubi1:1 pid 300): something\n')
else:
    sys.exit(2)
'''
UBI = r'''
import os, shutil, sys
root = os.environ['FAKE_DOT']
a = sys.argv[1:]
if a[0] == 'attach':
    assert a[1] == 'userdata'
    print('userdata: mtd17 -> ubi1')
elif a[0] == 'volume':
    print(open(root + '/sys/class/ubi/' + os.path.basename(a[1]) + '/name').read().strip())
elif a[0] == 'restore':
    assert a[1] == root + '/dev/ubi1_1', a
    assert 'ubifs' not in open(root + '/proc/mounts').read()
    n, new = os.path.getsize(a[1]), open(a[2], 'rb').read()
    open(a[1], 'wb').write(new + b'\xff' * (n - len(new)))
    shutil.rmtree(root + '/volume_b', ignore_errors=True)
    open(root + '/sys/class/ubi/ubi1_1/upd_marker', 'w').write('0')
    print('system_b: verified 0 image bytes')
else:
    sys.exit(2)
'''
# Mounting moves the volume's folder into place and unmounting moves it out, so nothing is read from a volume that is
# not mounted. An empty volume is formatted, and one with SquashFS in it does not mount, as with the kernel's UBIFS.
MOUNT = r'''
import os, sys
root = os.environ['FAKE_DOT']
a = sys.argv[1:]
if a[:2] == ['-t', 'tmpfs']:
    size = int(a[3].split(',')[0][5:])
    assert a[5] == root + '/tmp/techo5-install/image' and size > os.path.getsize(root + '/dev/ubi1_1'), a
    open(root + '/proc/mounts', 'a').write('tmpfs /tmp/techo5-install/image tmpfs rw 0 0\n')
    sys.exit(0)
assert a[:3] == ['-t', 'ubifs', '-o'] and a[4] == 'ubi1:system_b' and a[5] == root + '/mnt/techo5', a
ro = a[3] == 'ro'
assert ro or a[3] == 'noatime,compr=zlib', a
vol, at = root + '/dev/ubi1_1', a[5]
head = open(vol, 'rb').read(4)
if head == b'\xff' * 4 and not ro:
    with open(vol, 'r+b') as f:
        f.write(bytes.fromhex('31181006'))
    os.mkdir(root + '/volume_b')
elif head != bytes.fromhex('31181006'):
    sys.exit('mount: mounting ubi1:system_b failed: Invalid argument')
os.rmdir(at)
os.rename(root + '/volume_b', at)
open(root + '/proc/mounts', 'a').write('ubi1:system_b /mnt/techo5 ubifs rw 0 0\n')
'''
UMOUNT = r'''
import os, sys
root = os.environ['FAKE_DOT']
at = root + '/mnt/techo5'
if sys.argv[1:] == [root + '/tmp/techo5-install/image']:
    assert 'tmpfs' in open(root + '/proc/mounts').read()
    for f in os.listdir(sys.argv[1]):
        os.remove(sys.argv[1] + '/' + f)
    open(root + '/proc/mounts', 'w').write('rootfs / rootfs rw 0 0\n')
    sys.exit(0)
assert sys.argv[1:] == [at] and 'ubifs' in open(root + '/proc/mounts').read()
os.rename(at, root + '/volume_b')
os.mkdir(at)
open(root + '/proc/mounts', 'w').write('rootfs / rootfs rw 0 0\n')
f = root + '/volume_b/techo5-store/techo5/slots/a/usr/local/bin/echod'
if os.path.exists(root + '/faults/rot') and os.path.exists(f):
    b = bytearray(open(f, 'rb').read())
    b[-1] ^= 1
    open(f, 'wb').write(b)
'''
ENTER = r'''
import json, os, sys
root = os.environ['FAKE_DOT']
state = open(root + '/state').read()
assert '--bundle' in sys.argv and '--adb' in sys.argv
if state != 'fastboot':
    print(json.dumps({'success': False, 'error': 'RuntimeError', 'detail': 'no fastboot device'}))
    sys.exit(1)
if '--check' in sys.argv and os.path.exists(root + '/faults/check-says'):
    print(json.dumps({'success': False, 'error': 'RuntimeError', 'detail': open(root + '/faults/check-says').read()}, indent=2),
          file=sys.stderr)
    sys.exit(1)
if '--execute' in sys.argv:
    n = root + '/faults/no-start'
    left = int(open(n).read()) if os.path.exists(n) else 0
    if left:
        open(n, 'w').write(str(left - 1))
        print(json.dumps({'success': False, 'error': 'No authorized transport before timeout'}))
        sys.exit(1)
    open(root + '/state', 'w').write('rescue')
print(json.dumps({'success': True}))
'''


def script(path, body):
    with open(path, 'w') as f:
        f.write('#!%s -IS\n' % sys.executable + body)
    os.chmod(path, 0o755)


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb' if isinstance(data, bytes) else 'w') as f:
        f.write(data)


def read(path):
    with open(path, 'rb') as f:
        return f.read()


def boot_image(ramdisk, kernel=b'k' * 5000):
    head = b'ANDROID!' + struct.pack('<4I', len(kernel), 0x40008000, len(ramdisk), 0x44000000)
    return b''.join(x.ljust((len(x) + 2047) // 2048 * 2048, b'\0') for x in (head, kernel, ramdisk))


def idme(serial):
    """The identity partition: one block of eight in use, as on the first unit."""
    records = b''.join(struct.pack('<16s3I', name, len(value), 1, 0o444) + value for name, value in (
        (b'board_id', b'0' * 16), (b'odd', b'12345\0\0\0'), (b'serial', serial.encode().ljust(16, b'\0')), (b'other', b'x' * 16)))
    blank = b'\xff' * 262144
    return blank * 3 + (b'beefdeed2.1\0' + struct.pack('<I', 4) + records).ljust(262144, b'\0') + blank * 4


# An unlocked bootchain, in shape: what the installer looks at, and other bytes round it.
_head, _stage, _code = b'atf' * 349525 + b'!', b's' * 262144, b'preloader' * 16628 + b'....'[:149648 - 9 * 16628]
TEE1 = b''.join((_head, (b'4' * 0x11000 + hashlib.sha256(_stage).digest()).ljust(262144, b'4'), b'5' * 6 * 262144, _stage,
                 b'\xff' * 8 * 262144))
PRELOADER = b''.join((b'BRLYT'.ljust(0x8000, b'\0'), _code, b'x' * (262144 - 0x2c890)))


class Dot:
    """The made-up Dot: its flash and what it answers, as files in one folder."""

    def __init__(self, folder, lebs=4, boot_bytes=8 * 262144, boot_a=None, boot_b=None, system_a=None, system_b=None,
                 misc=None, tee1=None, preloader=None):
        self.root = r = os.path.realpath(folder)
        for d in ('bin', 'faults', 'mnt/techo5', 'tmp', 'proc', 'dev/mtd'):
            os.makedirs(os.path.join(r, d))
        # dd, with a device that does not read: the one the fault names.
        write(os.path.join(r, 'bin/dd'), '''#!/bin/sh
bad=$(cat "$FAKE_DOT/faults/unreadable" 2>/dev/null)
case "$bad:$*" in :*) ;; *"$bad "*) echo "dd: $bad: I/O error" >&2; exit 1 ;; esac
PATH=${PATH#*:} exec dd "$@"
''')
        os.chmod(os.path.join(r, 'bin/dd'), 0o755)
        write(r + '/proc/meminfo', 'MemTotal:         233000 kB\nMemAvailable:     190000 kB\n')
        for name, body in (('mount', MOUNT), ('umount', UMOUNT)):
            script(os.path.join(r, 'bin', name), body)
        for name, body in (('getprop', 'grep "^$1=" "$FAKE_DOT/props" | cut -d= -f2'), ('id', 'echo 0'),
                           ('dmesg', 'cat "$FAKE_DOT/dmesg"')):
            write(os.path.join(r, 'bin', name), '#!/bin/sh\n%s\n' % body)
            os.chmod(os.path.join(r, 'bin', name), 0o755)
        write(r + '/state', 'fastboot')
        write(r + '/commands', '')
        write(r + '/dmesg', '[ 1.0] ubi1: good PEBs: 1785, bad PEBs: 5, corrupted PEBs: 0\n')
        self.props(product='crumpet', readonly='0')
        write(r + '/proc/mounts', 'rootfs / rootfs rw 0 0\n')
        write(r + '/proc/crypto', 'name         : deflate\ndriver       : deflate-generic\n\nname         : lzo\n')
        write(r + '/proc/mtd', 'dev:    size   erasesize  name\n' + ''.join('%s: %08x 00040000 "%s"\n' % (dev, {
            'misc': 2097152, 'userdata': 0x1bf80000, 'idme_nand': 2097152, 'brhgptpl_0': 262144, 'tee1': 5242880}.get(name, 15990784), name)
            for name, dev in PARTS.items()))
        for name, dev in PARTS.items():
            write('%s/sys/class/mtd/%s/name' % (r, dev), name)
        self.volumes(lebs)
        record = bytearray(b'\xff' * 2097152)
        record[0x360:0x367] = b'\0ABB\1\x8f\x8e'
        for name, data in (('misc', misc or bytes(record)), ('idme_nand', idme(SERIAL)),
                           ('boot_a', boot_a or boot_image(b'fire os a').ljust(boot_bytes, b'\xff')),
                           ('tee1', tee1 or TEE1), ('brhgptpl_0', preloader or PRELOADER),
                           ('boot_b', boot_b or boot_image(b'fire os b').ljust(boot_bytes, b'\xff'))):
            write(self.part(name), data)
        for n, data in enumerate((system_a or b'hsqs' + b'A' * 5000, system_b or b'hsqs' + b'B' * 5000)):
            write('%s/dev/ubi1_%d' % (r, n), data.ljust(lebs * ic.LEB, b'\xff'))

    def props(self, product, readonly):
        write(self.root + '/props', 'ro.product.device=%s\nro.echo.recovery=mini-1\nro.echo.readonly=%s\n' % (product, readonly))

    def volumes(self, lebs):
        for n, name in enumerate(('system_a', 'system_b', 'cache', 'userdata')):
            for k, v in dict(name=name, type='dynamic', reserved_ebs=lebs, usable_eb_size=ic.LEB, upd_marker=0,
                             corrupted=0).items():
                write('%s/sys/class/ubi/ubi1_%d/%s' % (self.root, n, k), '%s\n' % v)
        write(self.root + '/sys/class/ubi/ubi1/mtd_num', '17\n')

    def part(self, name):
        return '%s/dev/mtd/%s' % (self.root, PARTS[name])

    def fault(self, name, text=''):
        write(self.root + '/faults/' + name, text)

    def slots(self):
        return tuple(read(self.part('misc'))[0x365:0x367])

    def fingerprint(self, but=()):
        """The whole flash, less the parts named."""
        out = {n: hashlib.sha256(read(self.part(n))).hexdigest() for n in PARTS if n != 'userdata' and n not in but}
        for n, name in enumerate(('system_a', 'system_b')):
            if name not in but:
                out[name] = hashlib.sha256(read('%s/dev/ubi1_%d' % (self.root, n))).hexdigest()
        return out

    def file(self, path):
        return os.path.join(self.root, 'volume_b', path)


def unlock_folder(folder):
    """echo-mt8167-installer's folder, with what the installer uses of it."""
    for name, body in (('crumpet-rollback-mtd', MTD), ('crumpet-rollback-ubi', UBI)):
        os.makedirs(folder + '/assets/rollback', exist_ok=True)
        script(folder + '/assets/rollback/' + name, body)
    pins = {n: techo5lib.hash_file(folder + '/assets/rollback/' + n) for n in ('crumpet-rollback-mtd', 'crumpet-rollback-ubi')}
    write(folder + '/assets/rollback/tools.json', json.dumps(pins))
    write(folder + '/tools/run_echo_fastboot.py', ENTER)
    write(folder + '/crumpet-recovery.bin', b'rescue')
    write(folder + '/crumpet-recovery.json', json.dumps({
        'board': 'crumpet', 'persistent_operations': [], 'bundle_sha256': hashlib.sha256(b'rescue').hexdigest()}))
    return folder


FILES = {'sbin/init': (b'#!/bin/sh\n', 0o755), 'bin/busybox.static': (os.urandom(3000), 0o755),
         'etc/techo5/boot.sh': (b'boot', 0o755), 'etc/techo5/boards/crumpet': (b'', 0o644),
         'usr/local/bin/echod': (os.urandom(9000), 0o755), 'etc/shadow': (b'root::\n', 0o640),
         'usr/share/a name with spaces': (b'x', 0o644)}


def rootfs(path, files=FILES):
    with tarfile.open(path, 'w:gz') as t:
        def add(name, kind, mode=0o755, data=None, link=''):
            m = tarfile.TarInfo('./' + name if name else './')
            m.type, m.mode, m.uid, m.gid, m.linkname = kind, mode, os.getuid(), os.getgid(), link
            m.size = len(data or b'')
            t.addfile(m, io.BytesIO(data) if data is not None else None)
        add('', tarfile.DIRTYPE)
        for d in sorted({'/'.join(f.split('/')[:n]) for f in files for n in range(1, f.count('/') + 1)}):
            add(d, tarfile.DIRTYPE)
        add('tmp', tarfile.DIRTYPE, 0o1777)
        for name, (data, mode) in files.items():
            add(name, tarfile.REGTYPE, mode, data)
        add('bin/sh', tarfile.SYMTYPE, 0o777, link='/bin/busybox.static')
        # A second name for a file that went over pieces ago, as releases have.
        add('zz-same-as-busybox', tarfile.LNKTYPE, 0o755, link='./bin/busybox.static')
    return path


OUR_BOOT = boot_image(gzip.compress(b'etc/techo5-release techo5-crumpet rescue test', mtime=0))


class Bench(unittest.TestCase):
    """A Dot, the unlock project's folder and a root filesystem, and the installer run against them."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.mt8167 = unlock_folder(self.tmp + '/mt8167')
        self.adb = self.tmp + '/adb'
        script(self.adb, ADB)
        self.rootfs = rootfs(self.tmp + '/rootfs.tar.gz')
        write(self.tmp + '/pass', 'correct horse\n')
        self.built = []

        def build(boot_a, inputs, mt8167, version, out, any_packages=False):
            self.built.append(read(boot_a))
            write(out, OUR_BOOT)
        patches = [mock.patch.dict(os.environ, {'TECHO5_NO_PROMPT': '1'}), mock.patch.object(ic, 'LEBS', 4),
                   mock.patch.object(ic, 'UNLOCK_TEE1', hashlib.sha256(TEE1[:4 * 262144]).hexdigest()),
                   mock.patch.object(ic, 'UNLOCK_PRELOADER', hashlib.sha256(PRELOADER[0x8000:0x2c890]).hexdigest()),
                   mock.patch.object(ic, 'BOOT_BYTES', 8 * ic.ERASE), mock.patch.object(ic, 'PIECE', 8000),
                   mock.patch.object(ic, 'usb_python', lambda folder, given: sys.executable),
                   mock.patch.object(ic, 'build_boot_image', build), mock.patch.object(ic.time, 'sleep', lambda s: None),
                   mock.patch.object(ic, 'wait_for', self.wait_for)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def wait_for(self, what, seconds, test, every=5, hint=None):
        if not test():
            techo5lib.fail('timed out waiting for ' + what)

    def dot(self, name='dot', **kw):
        d = Dot(os.path.join(self.tmp, name), **kw)
        p = mock.patch.dict(os.environ, {'FAKE_DOT': d.root})
        p.start()
        self.addCleanup(p.stop)
        return d

    def run_installer(self, *args, name='Kitchen', wifi=True):
        """(what it printed, why it stopped or None)."""
        cmd = ['install-crumpet.py', '--mt8167', self.mt8167, '--adb', self.adb, '--backups', self.tmp + '/backups',
               '--work', self.tmp + '/work'] + list(args)
        if '--select' not in args and '--restore' not in args:
            cmd += ['--rootfs', self.rootfs, '--inputs', self.tmp, '--no-wait'] + (['--name', name] if name else [])
            cmd += ['--wifi', 'Casa ñ', '--wifi-passphrase-file', self.tmp + '/pass'] if wifi else []
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', cmd), contextlib.redirect_stdout(out):
            try:
                ic.main()
            except techo5lib.Fail as e:
                return out.getvalue(), str(e)
        return out.getvalue(), None

    def backup(self, name):
        return os.path.join(self.tmp, 'backups', SERIAL, name)


@unittest.skipUnless(LINUX, 'needs a Linux shell')
class Install(Bench):
    def test_a_new_install(self):
        d = self.dot()
        was = {n: read(d.part(n)) for n in ('boot_a', 'boot_b', 'misc')}
        system_b, kept = read(d.root + '/dev/ubi1_1'), d.fingerprint(but=('boot_b', 'misc', 'system_b'))
        out, stopped = self.run_installer('--force')
        self.assertIsNone(stopped, out)
        # Slot B starts, and nothing in misc changed but the two slots' bytes.
        self.assertEqual(d.slots(), (0x8e, 0x8f))
        misc = read(d.part('misc'))
        self.assertEqual([i for i in range(len(misc)) if misc[i] != was['misc'][i]], [0x365, 0x366])
        self.assertEqual(read(d.part('boot_b')), OUR_BOOT.ljust(ic.BOOT_BYTES, b'\xff'))
        self.assertEqual(d.fingerprint(but=('boot_b', 'misc', 'system_b')), kept)
        # The boot image is made from this Dot's own boot_a.
        self.assertEqual(self.built, [was['boot_a']])
        # The store, as the ramdisk and slotctl want it.
        store = 'techo5-store/techo5/'
        for f, text in (('active', b'a\n'), ('tries', b'0 installed\n'), ('slots/a.state', b'good\n'), ('.techo5-store', b'')):
            self.assertEqual(read(d.file(store + f)), text, f)
        for f, (data, mode) in FILES.items():
            self.assertEqual(read(d.file(store + 'slots/a/' + f)), data, f)
            self.assertEqual(stat.S_IMODE(os.stat(d.file(store + 'slots/a/' + f)).st_mode), mode, f)
        self.assertEqual(os.readlink(d.file(store + 'slots/a/bin/sh')), '/bin/busybox.static')
        self.assertTrue(os.path.samefile(d.file(store + 'slots/a/zz-same-as-busybox'), d.file(store + 'slots/a/bin/busybox.static')))
        self.assertEqual(stat.S_IMODE(os.stat(d.file(store + 'slots/a/tmp')).st_mode), 0o1777)
        for f, mode in (('techo5-store', 0o700), (store, 0o700), ('misc', 0o755), ('misc/echolocal', 0o700),
                        ('misc/echolocal/ssh', 0o700), ('techo5-linux', 0o755)):
            self.assertEqual(stat.S_IMODE(os.stat(d.file(f)).st_mode), mode, f)
        # The settings, for root alone.
        self.assertEqual(read(d.file('misc/echolocal/name')), b'Kitchen')
        key = read(d.file('misc/echolocal/psk')).decode()
        self.assertTrue(techo5lib.valid_api_key(key))
        self.assertEqual(read(self.backup('home-assistant.key')).decode(), key)
        self.assertIn(key, out)
        self.assertEqual(read(d.file('techo5-linux/wifi.conf')).decode(), techo5lib.wifi_conf('Casa ñ', 'correct horse'))
        for f in ('misc/echolocal/name', 'misc/echolocal/psk', 'techo5-linux/wifi.conf'):
            self.assertEqual(stat.S_IMODE(os.stat(d.file(f)).st_mode), 0o600, f)
        # The copies are what was there.
        for n, data in was.items():
            self.assertEqual(read(self.backup(n + '.img')), data, n)
        self.assertEqual(read(self.backup('system_b.img')), system_b)
        # No secret in a command, on the screen or left on either side.
        psk = techo5lib.wifi_conf('Casa ñ', 'correct horse').split('psk=')[1].strip()
        commands = read(d.root + '/commands').decode()
        for secret in (psk, 'correct horse', key):
            self.assertNotIn(secret, commands)
        self.assertNotIn(psk, out)
        self.assertNotIn('correct horse', out)
        self.assertEqual(os.listdir(self.tmp + '/work'), [])
        self.assertFalse(os.path.exists(d.root + '/tmp/techo5-install'))

    def test_the_slot_is_chosen_last(self):
        d = self.dot()
        self.run_installer('--force')
        commands = read(d.root + '/commands').decode().split('\n')

        def first(word):
            return next(i for i, c in enumerate(commands) if word in c)
        order = [first(w) for w in ('restore /dev/ubi1_1', 'piece.tar.gz -C', '> active', ' write /dev/mtd/mtd15', 'bcb-select')]
        self.assertEqual(order, sorted(order))
        self.assertEqual(sum('bcb-select' in c for c in commands), 1)
        for c in commands:
            self.assertNotRegex(c, r'(of=|> *)/dev/(?!null)')
            self.assertNotRegex(c, r'(write|restore|-page) /dev/(mtd/mtd13|ubi1_0)')

    def test_a_dry_run_writes_nothing(self):
        d = self.dot()
        before = d.fingerprint()
        out, stopped = self.run_installer('--dry-run', wifi=False, name=None)
        self.assertIsNone(stopped)
        self.assertIn('nothing written', out)
        self.assertEqual(d.fingerprint(), before)
        self.assertNotIn('bcb-select', read(d.root + '/commands').decode())
        self.assertEqual(read(self.backup('techo5-crumpet-boot_b.img')), OUR_BOOT)

    def test_it_asks_before_erasing(self):
        d = self.dot()
        before = d.fingerprint()
        _, stopped = self.run_installer()
        self.assertIn('--force', stopped)
        self.assertEqual(d.fingerprint(), before)

    def test_installing_again(self):
        d = self.dot()
        self.run_installer('--force')
        first = {n: read(self.backup(n + '.img')) for n in ('boot_a', 'boot_b', 'misc', 'system_b')}
        key = read(d.file('misc/echolocal/psk'))
        write(d.file('misc/echolocal/state.json'), 'old')
        write(d.root + '/state', 'fastboot')
        write(d.root + '/commands', '')
        out, stopped = self.run_installer('--force', name='Bedroom')
        self.assertIsNone(stopped, out)
        self.assertEqual(d.slots(), (0x8e, 0x8f))
        # Slot A first: until the end, a cut leaves a Dot that starts Fire OS.
        commands = read(d.root + '/commands').decode()
        self.assertEqual(re.findall(r'bcb-select \S+ (\w)', commands), ['a', 'b'])
        self.assertLess(commands.index('bcb-select'), commands.index('restore /dev/ubi1_1'))
        self.assertEqual(read(d.file('misc/echolocal/name')), b'Bedroom')
        self.assertFalse(os.path.exists(d.file('misc/echolocal/state.json')))
        # Home Assistant knows it by the same key, and the copies of Fire OS's are still those.
        self.assertEqual(read(d.file('misc/echolocal/psk')), key)
        self.assertEqual({n: read(self.backup(n + '.img')) for n in first}, first)
        self.assertEqual(len([f for f in os.listdir(self.backup('')) if re.match('system_b.*img$', f)]), 1)

    def test_a_cut_in_the_middle_and_again(self):
        d = self.dot()
        d.fault('unplugged-at-piece', '2')
        _, stopped = self.run_installer('--force')
        self.assertIn('does not answer', stopped)
        self.assertEqual(d.slots(), (0x8f, 0x8e))
        # What the Dot is when it is plugged in again: nothing mounted, and the volume half filled.
        if 'ubifs' in read(d.root + '/proc/mounts').decode():
            os.rename(d.root + '/mnt/techo5', d.root + '/volume_b')
            os.mkdir(d.root + '/mnt/techo5')
            write(d.root + '/proc/mounts', 'rootfs / rootfs rw 0 0\n')
        self.assertFalse(os.path.exists(d.file('techo5-store/techo5/.techo5-store')))
        self.assertEqual(read(d.file('techo5-store/techo5/slots/a.state')), b'installing\n')
        shutil.rmtree(d.root + '/faults')
        write(d.root + '/state', 'fastboot')
        out, stopped = self.run_installer('--force')
        self.assertIsNone(stopped, out)
        self.assertEqual(d.slots(), (0x8e, 0x8f))

    def test_a_slot_b_that_was_never_seen_to_start(self):
        for name, b in (('new', 0x7e), ('tried', 0x3d), ('dead', 0x0e)):
            d = self.dot(name)
            misc = bytearray(read(d.part('misc')))
            misc[0x366] = b
            write(d.part('misc'), bytes(misc))
            out, stopped = self.run_installer('--force')
            self.assertIsNone(stopped, out)
            # Marked as working, or the loader would go back to slot A after a few starts; and before it is chosen.
            self.assertEqual(d.slots(), (0x8e, 0x8f))
            self.assertEqual(re.findall(r'bcb-(success|select) \S+ (\w)', read(d.root + '/commands').decode()),
                             [('success', 'b'), ('select', 'b')])

    def test_an_emptying_cut_short_is_not_in_the_way(self):
        d = self.dot()
        write(d.root + '/sys/class/ubi/ubi1_1/upd_marker', '1\n')
        read_ = ic.Flash.starts_with

        def starts_with(flash, vol):
            self.assertEqual(vol, 'ubi1_0')  # the kernel refuses to read the other
            return read_(flash, vol)
        with mock.patch.object(ic.Flash, 'starts_with', starts_with):
            self.assertIsNone(self.run_installer('--force')[1])

    def test_stopped_with_system_b_mounted_and_again(self):
        d = self.dot()
        with mock.patch.object(ic, 'check_files', side_effect=techo5lib.Fail('stopped here')):
            self.assertEqual(self.run_installer('--force')[1], 'stopped here')
        self.assertIn('ubifs', read(d.root + '/proc/mounts').decode())
        out, stopped = self.run_installer('--force')
        self.assertIsNone(stopped, out)
        self.assertIn('unmounted /mnt/techo5', out)
        self.assertEqual(d.slots(), (0x8e, 0x8f))

    def test_it_says_to_leave_the_wires_on(self):
        self.dot()
        with mock.patch.object(techo5lib, 'interactive', lambda: True), mock.patch('builtins.input', lambda q: 'ERASE'):
            out, stopped = self.run_installer()
        self.assertIsNone(stopped, out)
        self.assertEqual(out.count('Leave the USB wires on'), 2)

    def test_the_question_promises_only_copies_that_are_there(self):
        def asked(d, *args):
            write(d.root + '/state', 'fastboot')
            with mock.patch.object(techo5lib, 'interactive', lambda: True), mock.patch('builtins.input', lambda q: 'no'):
                out, stopped = self.run_installer(*args)
            self.assertIn('stopped', stopped)
            return out
        can, cannot = '--restore can put Fire OS back', '--restore will not be able to'
        d = self.dot()
        write(d.root + '/sys/class/ubi/ubi1_1/upd_marker', '1\n')
        out = asked(d)
        self.assertIn(cannot, out)
        self.assertIn('nothing whole in system_b', out)
        self.assertNotIn(can, out)
        # Fire OS whole in slot B: copied now, and still promised when TECHO5 is in its place.
        d = self.dot('whole')
        elsewhere = ('--backups', self.tmp + '/backups-2')
        self.assertIn(can, asked(d, *elsewhere))
        write(d.root + '/state', 'fastboot')
        self.assertIsNone(self.run_installer('--force', *elsewhere)[1])
        out = asked(d, *elsewhere)
        self.assertIn('The TECHO5 on this Dot goes', out)
        self.assertIn(can, out)
        # With TECHO5 there and no copies on this computer.
        self.assertIn(cannot, asked(d, '--backups', self.tmp + '/backups-3'))

    def test_home_assistant_adds_it(self):
        d = self.dot()
        out, stopped = self.run_installer('--force', '--let-home-assistant-add')
        self.assertIsNone(stopped)
        self.assertTrue(os.path.exists(d.file('misc/echolocal/adopt-on-first-start')))
        self.assertFalse(os.path.exists(d.file('misc/echolocal/psk')))
        self.assertIn('choose Add', out)

    def test_home_assistant_adds_it_with_a_published_release(self):
        d = self.dot()
        with mock.patch.object(ic, 'get_release', lambda a: (self.rootfs, self.tmp, 'v1.0.114')):
            self.assertIsNone(self.run_installer('--force', '--let-home-assistant-add')[1])
        self.assertTrue(os.path.exists(d.file('misc/echolocal/adopt-on-first-start')))

    def test_an_ssh_key_and_no_network(self):
        d = self.dot()
        write(self.tmp + '/id.pub', 'ssh-ed25519 AAAAC3Nz test\n')
        out, stopped = self.run_installer('--force', '--no-wifi', '--ssh-key', self.tmp + '/id.pub', wifi=False)
        self.assertIsNone(stopped, out)
        self.assertEqual(read(d.file('misc/echolocal/ssh/authorized_keys')), b'ssh-ed25519 AAAAC3Nz test\n')
        self.assertFalse(os.path.exists(d.file('techo5-linux/wifi.conf')))

    def test_a_dot_already_in_the_rescue(self):
        d = self.dot()
        write(d.root + '/state', 'rescue')
        with mock.patch.object(ic, 'usb_python', side_effect=AssertionError('not needed')):
            self.assertIsNone(self.run_installer('--force')[1])

    def test_the_rescue_starts_at_the_third_try(self):
        self.dot().fault('no-start', '2')
        self.assertIsNone(self.run_installer('--force')[1])

    def test_a_dropped_push_is_sent_again(self):
        self.dot().fault('push-short-once')
        self.assertIsNone(self.run_installer('--force')[1])

    def test_a_dot_that_does_not_know_its_serial(self):
        d = self.dot()
        write(d.part('idme_nand'), b'idme' * 524288)
        self.assertIsNone(self.run_installer('--force')[1])
        self.assertEqual(os.listdir(self.tmp + '/backups'), ['crumpet-' + hashlib.sha256(b'idme' * 524288).hexdigest()[:12]])


@unittest.skipUnless(LINUX, 'needs a Linux shell')
class Stops(Bench):
    """What stops it, before anything is written and after; the Dot always starts Fire OS then."""

    def stops(self, d, words, untouched=True, args=('--force',)):
        before = d.fingerprint()
        out, stopped = self.run_installer(*args)
        self.assertIsNotNone(stopped, out)
        self.assertIn(words, stopped)
        self.assertNotIn('Installed', out)
        now = d.fingerprint()
        if untouched:
            self.assertEqual(now, before)
        else:
            self.assertEqual((now['boot_a'], now['system_a']), (before['boot_a'], before['system_a']))
        return stopped

    def test_the_wrong_dot(self):
        d = self.dot()
        d.props('doebrite', '0')
        self.stops(d, 'without a clock')

    def test_the_read_only_rescue(self):
        d = self.dot()
        d.props('crumpet', '1')
        self.stops(d, 'read-only rescue')

    def test_two_dots(self):
        d = self.dot()
        d.fault('two-dots')
        self.stops(d, '2 Dots')

    def test_a_rescue_that_never_starts(self):
        d = self.dot()
        d.fault('no-start', '9')
        self.stops(d, 'nothing was written')

    def test_a_rescue_made_for_another_bootloader(self):
        d = self.dot()
        d.fault('check-says', "Unexpected LK build: connected 'OKAYdf24712-20210312_072713' does not match bundle LK "
                              "'6f7225e-20230407_002912'")
        self.stops(d, 'is made for another version of its bootloader')

    def test_the_way_to_the_right_rescue_image(self):
        d = self.dot()
        d.fault('check-says', "Unexpected LK build: connected 'OKAYdf24712-20210312_072713' does not match bundle LK "
                              "'6f7225e-20230407_002912'")
        self.stops(d, 'pick 2 (Bootchain)')

    def test_a_bootloader_the_unlock_tool_does_not_know(self):
        d = self.dot()
        d.fault('check-says', "Unexpected LK build: 'OKAY1234567-20200101_000000' (supported: 6f7225e-20230407_002912)")
        self.stops(d, "doesn't know the version of its bootloader")

    def test_what_the_check_says_is_shown(self):
        self.dot().fault('check-says', 'Access denied (insufficient "permissions")')
        out, stopped = self.run_installer('--force')
        self.assertIn('timed out', stopped)
        self.assertIn('the check for the Dot in fastboot says: Access denied (insufficient "permissions")', out)

    def test_no_dot_yet_is_not_news(self):
        for said in ('no fastboot device', 'Fastboot device 0bb4:0c01 not found'):
            self.assertEqual(ic.check_said(json.dumps({'detail': said}).encode()), '')
        self.assertEqual(ic.check_said(b''), '')
        self.assertEqual(ic.check_said(b"Traceback (most recent call last):\nModuleNotFoundError: No module named 'usb'\n"),
                         "ModuleNotFoundError: No module named 'usb'")

    def test_a_flash_laid_out_otherwise(self):
        d = self.dot()
        d.volumes(5)
        self.stops(d, 'system_a volume is not what this script knows')
        d = self.dot('other')
        text = read(d.root + '/proc/mtd').decode()
        write(d.root + '/proc/mtd', text.replace('"boot_b"', '"boot_x"'))
        self.stops(d, 'boot_b partition is not where')

    def test_a_damaged_system_a(self):
        d = self.dot()
        write(d.root + '/sys/class/ubi/ubi1_0/corrupted', '1\n')
        self.stops(d, 'marked as damaged')

    def test_no_fire_os_in_slot_a(self):
        self.stops(self.dot(system_a=b'\xff' * 100), 'no Fire OS in system_a')

    def test_no_compression(self):
        d = self.dot()
        write(d.root + '/proc/crypto', 'name         : lzo\n')
        self.stops(d, 'compressed files')

    def test_flash_mounted(self):
        d = self.dot()
        write(d.root + '/proc/mounts', 'ubi1:userdata /data ubifs rw 0 0\n')
        self.stops(d, 'is mounted')

    def test_no_unlock(self):
        stock = b'z' * len(TEE1)
        stage = bytearray(TEE1)
        stage[11 * 262144 + 9] ^= 1
        for name, kw, words in (('none', dict(tee1=stock, preloader=b'z' * 262144), '(tee1 and the preloader)'),
                                ('tee1', dict(tee1=stock), '(tee1)'), ('stage', dict(tee1=bytes(stage)), '(the slot loader in tee1)'),
                                ('preloader', dict(preloader=b'z' * 262144), '(the preloader)')):
            for args in (('--force',), ('--force', '--dry-run'), ('--select', 'b')):
                self.stops(self.dot(name + args[-1], **kw), words, args=args)

    @staticmethod
    def long_boot():
        """A boot slot whose image goes into the second erase block."""
        image = bytearray(boot_image(b'fire os', kernel=b'k' * 300000).ljust(ic.BOOT_BYTES, b'\xff'))
        struct.pack_into('<I', image, 36, 2048)  # the page size, as the real one has
        return bytes(image)

    def test_a_bad_block_in_a_boot_slot(self):
        # In boot_a only one in the image counts: the image here goes into the second block.
        for part, name, at in (('mtd13', 'boot_a', '40000'), ('mtd13', 'boot_a', '0'), ('mtd15', 'boot_b', '1c0000')):
            d = self.dot(name + at, boot_a=self.long_boot())
            d.fault('bad-block-' + part, at)
            self.assertIn('bad block at 0x' + at, self.stops(d, name + ' cannot be used'))

    def test_a_bad_block_in_boot_a_and_no_boot_image(self):
        d = self.dot(boot_a=b'x' * ic.BOOT_BYTES)
        d.fault('bad-block-mtd13', '1c0000')
        self.stops(d, 'boot_a cannot be used')

    def test_a_bad_block_after_the_image_in_boot_a(self):
        # Slot A is only read, and up to the first bad block (techo5-dot#205).
        fire_os = self.long_boot()
        d = self.dot(boot_a=fire_os)
        d.fault('bad-block-mtd13', '180000 1c0000')
        before = d.fingerprint()
        out, stopped = self.run_installer('--force', '--dry-run')
        self.assertIsNone(stopped, out)
        self.assertIn('boot_a has a bad block at 0x180000, after its boot image', out)
        self.assertEqual(d.fingerprint(), before)
        write(d.root + '/state', 'fastboot')
        out, stopped = self.run_installer('--force')
        self.assertIsNone(stopped, out)
        now = d.fingerprint()
        self.assertEqual((now['boot_a'], now['system_a']), (before['boot_a'], before['system_a']))
        copy = [os.path.join(r, f) for r, _, fs in os.walk(self.tmp + '/backups') for f in fs if f == 'boot_a.img']
        self.assertEqual([read(f) for f in copy], [fire_os[:0x180000]])
        for args, slots in ((('--select', 'a'), (0x8f, 0x8e)), (('--restore', '--force'), (0x8f, 0x8e))):
            write(d.root + '/state', 'fastboot')
            out, stopped = self.run_installer(*args)
            self.assertIsNone(stopped, out)
            self.assertEqual(d.slots(), slots)
        self.assertEqual(d.fingerprint()['boot_a'], before['boot_a'])

    def test_a_bad_block_anywhere_in_boot_a_keeps_techo5_out_of_it(self):
        d = self.dot(boot_a=self.long_boot())
        d.fault('bad-block-mtd13', '1c0000')
        self.stops(d, 'boot_a cannot be used', args=('--force', '--boot-slot', 'a'))

    def test_a_part_that_does_not_read(self):
        for n, dev in enumerate(('/dev/ubi1_0', '/dev/ubi1_1', '/dev/mtd/mtd0', '/dev/mtd/mtd9', '/dev/mtd/mtd12', '/dev/mtd/mtd13',
                                 '/dev/mtd/mtd15')):
            d = self.dot('dot%d' % n)
            d.fault('unreadable', dev)
            self.stops(d, dev + ' was not read whole')

    def test_a_part_that_stops_reading(self):
        d = self.dot()
        select = ic.Flash.write_boot

        def then_unreadable(flash, image, part='boot_b'):
            select(flash, image, part)
            d.fault('unreadable', '/dev/ubi1_0')
        with mock.patch.object(ic.Flash, 'write_boot', then_unreadable):
            self.stops(d, 'was not read whole', untouched=False)
        self.assertEqual(d.slots(), (0x8f, 0x8e))

    def test_a_write_that_fails_says_why(self):
        d = self.dot()
        d.fault('write-fails')
        self.stops(d, 'MEMERASE', untouched=False)
        self.assertEqual(d.slots(), (0x8f, 0x8e))

    def test_slots_it_must_not_take(self):
        for name, a, b, words in (('b', 0x8e, 0x8f, 'starts Fire OS from slot B'), ('same', 0x8f, 0x8f, 'which slot starts'),
                                  ('dead', 0x0f, 0x8e, 'no way back'), ('spent', 0x8e, 0x0f, 'which slot starts')):
            d = self.dot(name)
            misc = bytearray(read(d.part('misc')))
            misc[0x365:0x367] = bytes((a, b))
            write(d.part('misc'), bytes(misc))
            self.stops(d, words)

    def test_a_copy_that_does_not_match(self):
        d = self.dot()
        d.fault('copy-short')
        self.stops(d, 'does not match the Dot')
        self.assertEqual([f for f in os.listdir(self.backup('')) if f.endswith(('.img', '.partial'))], [])

    def test_a_push_that_never_arrives_whole(self):
        d = self.dot()
        d.fault('push-short')
        self.stops(d, 'does not reach the Dot whole')

    def test_a_root_filesystem_for_another_dot(self):
        d = self.dot()
        rootfs(self.rootfs, {k: v for k, v in FILES.items() if 'boards' not in k})
        self.stops(d, 'was not made for this Dot')
        self.assertEqual(read(d.root + '/state'), b'fastboot')

    def test_a_file_that_reads_back_wrong(self):
        d = self.dot()
        d.fault('rot')
        self.stops(d, '1 of the files', untouched=False)
        self.assertEqual(d.slots(), (0x8f, 0x8e))

    def test_a_boot_slot_that_reads_back_wrong(self):
        d = self.dot()
        d.fault('boot-byte')
        self.stops(d, 'boot_b does not read back', untouched=False)
        self.assertEqual(d.slots(), (0x8f, 0x8e))

    def test_something_else_changing(self):
        d = self.dot()
        d.fault('misc-moves')
        self.stops(d, 'misc changed', untouched=False)
        self.assertEqual(d.slots(), (0x8f, 0x8e))

    def test_flash_errors_on_the_way(self):
        d = self.dot()
        d.fault('flash-errors')
        self.stops(d, 'reported errors', untouched=False)
        self.assertEqual(d.slots(), (0x8f, 0x8e))

    def test_a_slot_that_is_not_taken(self):
        d = self.dot()
        d.fault('no-select')
        self.stops(d, 'slot B was not selected', untouched=False)
        self.assertEqual(d.slots(), (0x8f, 0x8e))
        d = self.dot('more')
        d.fault('select-more')
        self.stops(d, 'changed more of misc', untouched=False)


@unittest.skipUnless(LINUX, 'needs a Linux shell')
class Select(Bench):
    def test_there_and_back(self):
        d = self.dot()
        self.run_installer('--force')
        installed = d.fingerprint(but=('misc',))
        for slot, bytes_, words in (('a', (0x8f, 0x8e), 'it starts Fire OS'), ('a', (0x8f, 0x8e), 'already'),
                                    ('b', (0x8e, 0x8f), 'it starts TECHO5')):
            write(d.root + '/state', 'fastboot')
            out, stopped = self.run_installer('--select', slot)
            self.assertIsNone(stopped, out)
            self.assertIn(words, out)
            self.assertEqual('Keep Fire OS off the network' in out, slot == 'a')
            self.assertEqual(d.slots(), bytes_)
            self.assertEqual(d.fingerprint(but=('misc',)), installed)

    def test_from_fire_os_in_slot_b_to_the_one_in_slot_a(self):
        d = self.dot()
        misc = bytearray(read(d.part('misc')))
        misc[0x365:0x367] = b'\x8e\x8f'
        write(d.part('misc'), bytes(misc))
        out, stopped = self.run_installer('--select', 'a')
        self.assertIsNone(stopped, out)
        self.assertIn('Keep Fire OS off the network', out)
        self.assertEqual(d.slots(), (0x8f, 0x8e))
        write(d.root + '/state', 'fastboot')
        out, stopped = self.run_installer('--force')
        self.assertIsNone(stopped, out)
        self.assertEqual(d.slots(), (0x8e, 0x8f))

    def test_no_fire_os_to_go_to(self):
        d = self.dot()
        self.run_installer('--force')
        misc = bytearray(read(d.part('misc')))
        misc[0x365] = 0x0e
        write(d.part('misc'), bytes(misc))
        write(d.root + '/state', 'fastboot')
        self.assertIn('one that does not start', self.run_installer('--select', 'a')[1])
        self.assertEqual(d.slots(), (0x0e, 0x8f))

    def test_no_techo5_to_go_to(self):
        d = self.dot()
        before = d.fingerprint()
        self.assertIn('no whole TECHO5', self.run_installer('--select', 'b')[1])
        self.assertEqual(d.fingerprint(), before)
        # Files in place but the boot slot still Fire OS's: cut between the two.
        d = self.dot('half')
        d.fault('boot-byte')
        self.run_installer('--force')
        write(d.root + '/state', 'fastboot')
        write(d.part('boot_b'), boot_image(b'fire os b').ljust(ic.BOOT_BYTES, b'\xff'))
        self.assertIn('no whole TECHO5', self.run_installer('--select', 'b')[1])
        self.assertEqual(d.slots(), (0x8f, 0x8e))

    def test_slots_that_only_look_selected(self):
        for name, slot, a, b in (('spent', 'b', 0x8e, 0x0f), ('same', 'b', 0x8f, 0x8f), ('same', 'a', 0x8f, 0x8f), ('counted', 'b', 0x8e, 0x3f)):
            d = self.dot(name + slot)
            self.assertIsNone(self.run_installer('--force')[1])
            misc = bytearray(read(d.part('misc')))
            misc[0x365:0x367] = bytes((a, b))
            write(d.part('misc'), bytes(misc))
            write(d.root + '/state', 'fastboot')
            out, stopped = self.run_installer('--select', slot)
            self.assertIsNone(stopped, out)
            self.assertNotIn('already', out)
            self.assertEqual(d.slots(), (0x8f, 0x8e) if slot == 'a' else (0x8e, 0x8f))

    def test_a_bad_block_in_boot_b_does_not_keep_fire_os_away(self):
        d = self.dot()
        self.run_installer('--force')
        d.fault('bad-block-mtd15')
        write(d.root + '/state', 'fastboot')
        self.assertIsNone(self.run_installer('--select', 'a')[1])
        self.assertEqual(d.slots(), (0x8f, 0x8e))


@unittest.skipUnless(LINUX, 'needs a Linux shell')
class BootSlotA(Bench):
    """--boot-slot a: for a Dot whose boot_b has a bad block. TECHO5 goes in slot A; boot_b is never read or written."""

    def bad_b(self, name='dot', **kw):
        d = self.dot(name, **kw)
        d.fault('bad-block-mtd15')
        d.fault('unreadable', '/dev/mtd/mtd15')
        return d

    def test_a_bad_block_in_boot_b_says_what_to_do(self):
        d = self.bad_b()
        before = d.fingerprint(but=('boot_b',))
        stopped = self.run_installer('--force')[1]
        self.assertIn('boot_b cannot be used', stopped)
        self.assertIn('--boot-slot a', stopped)
        self.assertEqual(d.fingerprint(but=('boot_b',)), before)

    def test_installed_in_slot_a(self):
        d = self.bad_b()
        was = {n: read(d.part(n)) for n in ('boot_a', 'misc')}
        system_b, kept = read(d.root + '/dev/ubi1_1'), d.fingerprint(but=('boot_a', 'misc', 'system_b', 'boot_b'))
        boot_b = read(d.part('boot_b'))
        out, stopped = self.run_installer('--force', '--boot-slot', 'a')
        self.assertIsNone(stopped, out)
        self.assertEqual(read(d.part('boot_a')), OUR_BOOT.ljust(ic.BOOT_BYTES, b'\xff'))
        self.assertEqual(read(d.part('boot_b')), boot_b)
        self.assertEqual(d.fingerprint(but=('boot_a', 'misc', 'system_b', 'boot_b')), kept)
        self.assertEqual(d.slots(), (0x8f, 0x8e))
        self.assertEqual(self.built, [was['boot_a']])
        self.assertEqual(read(d.file('techo5-store/techo5/slots/a/etc/techo5/boot.sh')), b'boot')
        # Copies of what was replaced, and none of boot_b.
        self.assertEqual(read(self.backup('boot_a.img')), was['boot_a'])
        self.assertEqual(read(self.backup('system_b.img')), system_b)
        self.assertFalse(os.path.exists(self.backup('boot_b.img')))
        self.assertIn('Fire OS DOES NOT START', out)
        self.assertIn('--restore puts Fire OS back in slot A', out)
        self.assertNotIn('--select a', out)
        commands = read(d.root + '/commands').decode()
        self.assertNotIn('mtd15', commands)
        self.assertLess(commands.index(' write /dev/mtd/mtd13'), commands.index('bcb-select'))

    def test_it_asks_first_and_says_fire_os_goes(self):
        d = self.bad_b()
        before = d.fingerprint(but=('boot_b',))
        with mock.patch.dict(os.environ, {'TECHO5_NO_PROMPT': '1'}):
            out, stopped = self.run_installer('--boot-slot', 'a')
        self.assertIn('--force', stopped)
        self.assertIn('Fire OS DOES NOT START', out)
        self.assertEqual(d.fingerprint(but=('boot_b',)), before)

    def test_a_dry_run_writes_nothing(self):
        d = self.bad_b()
        before = d.fingerprint(but=('boot_b',))
        out, stopped = self.run_installer('--dry-run', '--boot-slot', 'a')
        self.assertIsNone(stopped, out)
        self.assertEqual(d.fingerprint(but=('boot_b',)), before)

    def test_from_fire_os_in_slot_b_and_a_slot_a_not_yet_marked(self):
        for name, slots in (('from-b', b'\x8e\x8f'), ('unmarked', b'\x3f\x8e')):
            d = self.bad_b(name)
            misc = bytearray(read(d.part('misc')))
            misc[0x365:0x367] = slots
            write(d.part('misc'), bytes(misc))
            out, stopped = self.run_installer('--force', '--boot-slot', 'a', '--backups', self.tmp + '/backups-' + name)
            self.assertIsNone(stopped, out)
            self.assertEqual(ic.Flash.chosen(d.slots()), 'a', name)
            self.assertEqual(d.slots()[0] >> 4, ic.WORKS, name)

    def test_installing_again_makes_the_image_from_fire_os(self):
        d = self.bad_b()
        fire_os = read(d.part('boot_a'))
        self.assertIsNone(self.run_installer('--force', '--boot-slot', 'a')[1])
        write(d.root + '/state', 'fastboot')
        out, stopped = self.run_installer('--force', '--boot-slot', 'a')
        self.assertIsNone(stopped, out)
        self.assertEqual(self.built, [fire_os, fire_os])
        self.assertIn('a slot A install was started', out)
        self.assertEqual(read(self.backup('boot_a.img')), fire_os)
        # A slot A install from before there was a mark: told by our image in boot_a.
        os.remove(self.backup('boot-slot-a'))
        write(d.root + '/state', 'fastboot')
        out, stopped = self.run_installer('--force', '--boot-slot', 'a')
        self.assertIsNone(stopped, out)
        self.assertIn('boot_a holds TECHO5', out)
        self.assertEqual(self.built, [fire_os] * 3)

    def test_not_again_into_slot_b(self):
        d = self.dot()
        self.assertIsNone(self.run_installer('--force', '--boot-slot', 'a')[1])
        write(d.root + '/state', 'fastboot')
        now = d.fingerprint()
        self.assertIn('--boot-slot a', self.run_installer('--force')[1])
        self.assertEqual(d.fingerprint(), now)

    def test_nothing_to_select(self):
        d = self.bad_b()
        self.assertIsNone(self.run_installer('--force', '--boot-slot', 'a')[1])
        now = d.fingerprint(but=('boot_b',))
        for slot in ('a', 'b'):
            write(d.root + '/state', 'fastboot')
            self.assertIn('nothing to choose', self.run_installer('--select', slot)[1])
        self.assertEqual(d.fingerprint(but=('boot_b',)), now)

    def test_restore_puts_fire_os_back_in_slot_a(self):
        d = self.bad_b()
        before = d.fingerprint(but=('boot_b',))
        self.assertIsNone(self.run_installer('--force', '--boot-slot', 'a')[1])
        write(d.root + '/state', 'fastboot')
        write(d.root + '/commands', '')
        out, stopped = self.run_installer('--restore', '--force')
        self.assertIsNone(stopped, out)
        self.assertEqual(d.fingerprint(but=('boot_b',)), before)
        self.assertEqual(ic.Flash.chosen(d.slots()), 'a')
        commands = read(d.root + '/commands').decode()
        self.assertNotIn('mtd15', commands)
        self.assertLess(commands.index('restore /dev/ubi1_1'), commands.index(' write /dev/mtd/mtd13'))
        self.assertIn('Done: Fire OS is back in slot A', out)
        self.assertNotIn('slot B is as it was', out)
        self.assertFalse(os.path.exists(self.backup('boot-slot-a')))
        # And TECHO5 goes on again after it.
        write(d.root + '/state', 'fastboot')
        self.assertIsNone(self.run_installer('--force', '--boot-slot', 'a')[1])

    def test_restore_cut_short_and_again(self):
        d = self.bad_b()
        before = d.fingerprint(but=('boot_b',))
        self.assertIsNone(self.run_installer('--force', '--boot-slot', 'a')[1])
        write(d.root + '/state', 'fastboot')
        with mock.patch.object(ic.Flash, 'write_boot', side_effect=techo5lib.Fail('cut here')):
            self.assertEqual(self.run_installer('--restore', '--force')[1], 'cut here')
        out, stopped = self.run_installer('--restore', '--force')
        self.assertIsNone(stopped, out)
        self.assertEqual(d.fingerprint(but=('boot_b',)), before)

    def cut(self, d, *args):
        """Runs it with the write to boot_a cut off partway, then without the fault."""
        d.fault('write-cut')
        out, stopped = self.run_installer(*args)
        self.assertIsNotNone(stopped, out)
        os.remove(d.root + '/faults/write-cut')
        write(d.root + '/state', 'fastboot')
        # Neither Fire OS's boot image nor ours.
        damaged = read(d.part('boot_a'))
        self.assertNotEqual(damaged[:8], b'ANDROID!')
        self.assertFalse(ic.is_techo5_boot(damaged))

    def test_an_install_cut_off_in_boot_a_and_again(self):
        d = self.bad_b()
        fire_os = read(d.part('boot_a'))
        self.cut(d, '--force', '--boot-slot', 'a')
        self.assertTrue(os.path.exists(self.backup('boot-slot-a')))
        out, stopped = self.run_installer('--force', '--boot-slot', 'a')
        self.assertIsNone(stopped, out)
        self.assertIn('a slot A install was started', out)
        # Both images made from Fire OS's boot_a, never from the damaged one.
        self.assertEqual(self.built, [fire_os, fire_os])
        self.assertEqual(read(d.part('boot_a')), OUR_BOOT.ljust(ic.BOOT_BYTES, b'\xff'))
        self.assertEqual(read(self.backup('boot_a.img')), fire_os)

    def test_an_install_cut_off_in_boot_a_then_restore(self):
        d = self.bad_b()
        before = d.fingerprint(but=('boot_b',))
        self.cut(d, '--force', '--boot-slot', 'a')
        out, stopped = self.run_installer('--restore', '--force')
        self.assertIsNone(stopped, out)
        self.assertEqual(d.fingerprint(but=('boot_b',)), before)
        self.assertNotIn('mtd15', read(d.root + '/commands').decode())

    def test_an_install_cut_off_in_boot_a_is_not_taken_for_slot_b(self):
        d = self.dot()
        self.cut(d, '--force', '--boot-slot', 'a')
        now = d.fingerprint()
        for args in (('--force',), ('--select', 'b'), ('--select', 'a')):
            write(d.root + '/state', 'fastboot')
            self.assertIn('slot A', self.run_installer(*args)[1])
        self.assertEqual(d.fingerprint(), now)

    def test_a_restore_cut_off_in_boot_a_and_again(self):
        d = self.bad_b()
        before = d.fingerprint(but=('boot_b',))
        self.assertIsNone(self.run_installer('--force', '--boot-slot', 'a')[1])
        write(d.root + '/state', 'fastboot')
        self.cut(d, '--restore', '--force')
        out, stopped = self.run_installer('--restore', '--force')
        self.assertIsNone(stopped, out)
        self.assertEqual(d.fingerprint(but=('boot_b',)), before)
        self.assertIn('Done: Fire OS is back in slot A', out)
        self.assertFalse(os.path.exists(self.backup('boot-slot-a')))

    def test_a_mark_whose_copy_changed(self):
        d = self.bad_b()
        self.cut(d, '--force', '--boot-slot', 'a')
        now = d.fingerprint(but=('boot_b',))
        good = read(self.backup('boot_a.img'))
        write(self.backup('boot_a.img'), good[:-1] + b'\0')
        for args in (('--force', '--boot-slot', 'a'), ('--restore', '--force')):
            write(d.root + '/state', 'fastboot')
            self.assertIn('missing or not what it was', self.run_installer(*args)[1])
        self.assertEqual(d.fingerprint(but=('boot_b',)), now)

    def test_not_with_select_or_restore(self):
        self.dot()
        for args in (('--select', 'a'), ('--restore',)):
            self.assertIn('--boot-slot is for installing', self.run_installer('--boot-slot', 'a', *args)[1])


@unittest.skipUnless(LINUX, 'needs a Linux shell')
class Restore(Bench):
    def installed(self, name='dot', b=0x7e, **kw):
        d = self.dot(name, **kw)
        misc = bytearray(read(d.part('misc')))
        misc[0x366] = b
        write(d.part('misc'), bytes(misc))
        before = d.fingerprint()
        out, stopped = self.run_installer('--force')
        self.assertIsNone(stopped, out)
        self.assertNotEqual(d.fingerprint(), before)
        write(d.root + '/state', 'fastboot')
        return d, before

    def test_everything_as_it_was(self):
        d, before = self.installed()
        write(d.root + '/commands', '')
        out, stopped = self.run_installer('--restore', '--force')
        self.assertIsNone(stopped, out)
        self.assertEqual(d.fingerprint(), before)
        self.assertEqual(d.slots(), (0x8f, 0x7e))
        commands = read(d.root + '/commands').decode()
        self.assertLess(commands.index('bcb-select'), commands.index('restore /dev/ubi1_1'))
        self.assertEqual([f for f in os.listdir(self.backup('')) if f.endswith(('.page', '.whole'))], [])
        # And TECHO5 goes on again after it.
        write(d.root + '/state', 'fastboot')
        self.assertIsNone(self.run_installer('--force')[1])
        self.assertEqual(d.slots(), (0x8e, 0x8f))

    def test_after_installing_twice(self):
        d, before = self.installed()
        self.assertIsNone(self.run_installer('--force')[1])
        self.assertIsNone(self.run_installer('--restore', '--force')[1])
        self.assertEqual(d.fingerprint(), before)

    def test_it_asks_first(self):
        d, _ = self.installed()
        now = d.fingerprint()
        self.assertIn('--force', self.run_installer('--restore')[1])
        self.assertEqual(d.fingerprint(), now)

    def test_copies_that_are_not_there_or_not_fire_os(self):
        d, _ = self.installed()
        now = d.fingerprint()
        for name, data in (('boot_b', OUR_BOOT.ljust(8 * 262144, b'\xff')), ('system_b', bytes.fromhex('31181006').ljust(4 * ic.LEB, b'\0')),
                           ('misc', b'short')):
            good = read(self.backup(name + '.img'))
            write(self.backup(name + '.img'), data)
            self.assertIn("no whole copy of Fire OS's " + name, self.run_installer('--restore', '--force')[1])
            os.remove(self.backup(name + '.img'))
            self.assertIn("no whole copy of Fire OS's " + name, self.run_installer('--restore', '--force')[1])
            write(self.backup(name + '.img'), good)
        self.assertEqual(d.fingerprint(), now)

    def test_too_little_memory(self):
        d, _ = self.installed()
        now = d.fingerprint()
        write(d.root + '/proc/meminfo', 'MemAvailable:   20000 kB\n')
        self.assertIn('memory', self.run_installer('--restore', '--force')[1])
        self.assertEqual(d.fingerprint(), now)

    def test_a_fire_os_in_slot_b_is_left_alone(self):
        d, _ = self.installed()
        newer = b'hsqs' + b'N' * 5000
        write(d.root + '/dev/ubi1_1', newer.ljust(4 * ic.LEB, b'\xff'))
        write(d.part('boot_b'), boot_image(b'newer fire os').ljust(ic.BOOT_BYTES, b'\xff'))
        # As an update of Amazon's leaves it, then with slot A selected, then with neither ahead.
        for a, b in ((0x8e, 0x7f), (0x8f, 0x7e), (0x8f, 0x8f)):
            misc = bytearray(read(d.part('misc')))
            misc[0x365:0x367] = bytes((a, b))
            write(d.part('misc'), bytes(misc))
            write(d.root + '/state', 'fastboot')
            now = d.fingerprint()
            self.assertIn('slot B has ', self.run_installer('--restore', '--force')[1])
            self.assertEqual(d.fingerprint(), now)

    def test_the_fire_os_of_the_copies_when_it_is_what_starts(self):
        d = self.dot()
        self.assertIsNone(self.run_installer('--dry-run')[1])
        misc = bytearray(read(d.part('misc')))
        misc[0x365:0x367] = b'\x8e\x8f'
        write(d.part('misc'), bytes(misc))
        write(d.root + '/state', 'fastboot')
        now = d.fingerprint()
        self.assertIn('slot B has Fire OS in it', self.run_installer('--restore', '--force')[1])
        self.assertEqual(d.fingerprint(), now)

    def test_cut_after_system_b_and_again(self):
        d, before = self.installed()
        with mock.patch.object(ic.Flash, 'write_boot', side_effect=techo5lib.Fail('cut here')):
            self.assertEqual(self.run_installer('--restore', '--force')[1], 'cut here')
        out, stopped = self.run_installer('--restore', '--force')
        self.assertIsNone(stopped, out)
        self.assertEqual(d.fingerprint(), before)
        self.assertIn('Keep Fire OS off the network', out)

    def test_a_better_mark_of_slot_a_is_kept(self):
        for name, then, now, after in (('better', 0x5f, 0x8e, 0x8f), ('tries', 0x3f, 0x5e, 0x5f), ('worse', 0x8f, 0x5e, 0x8f)):
            d = self.dot(name)
            misc = bytearray(read(d.part('misc')))
            misc[0x365:0x367] = bytes((then, 0x7e))
            write(d.part('misc'), bytes(misc))
            args = ('--force', '--backups', self.tmp + '/backups-' + name)
            self.assertIsNone(self.run_installer(*args)[1])
            misc = bytearray(read(d.part('misc')))
            misc[0x365] = now
            write(d.part('misc'), bytes(misc))
            write(d.root + '/state', 'fastboot')
            out, stopped = self.run_installer('--restore', *args)
            self.assertIsNone(stopped, out)
            self.assertEqual(d.slots(), (after, 0x7e), name)
            self.assertEqual('which is better' in out, name != 'worse')

    def test_a_copy_that_was_damaged_since(self):
        d, before = self.installed()
        now = d.fingerprint()
        for name in ('boot_b', 'system_b', 'misc'):
            good = read(self.backup(name + '.img'))
            self.assertEqual(read(self.backup(name + '.img.sha256')).decode(),
                             '%s  %s.img\n' % (hashlib.sha256(good).hexdigest(), name))
            write(self.backup(name + '.img'), good[:-1] + b'\0')
            stopped = self.run_installer('--restore', '--force')[1]
            self.assertIn("no whole copy of Fire OS's %s (%s.img is not what its checksum says)" % (name, name), stopped)
            write(self.backup(name + '.img'), good)
        self.assertEqual(d.fingerprint(), now)
        # Copies from before there were checksums are taken, and it says so.
        for name in ('boot_b', 'system_b', 'misc'):
            os.remove(self.backup(name + '.img.sha256'))
        out, stopped = self.run_installer('--restore', '--force')
        self.assertIsNone(stopped, out)
        self.assertEqual(out.count('no checksum was saved'), 3)
        self.assertEqual(d.fingerprint(), before)

    def test_not_with_the_others(self):
        self.dot()
        self.assertIn('do not go together', self.run_installer('--restore', '--dry-run')[1])



class UnlockFolder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = unlock_folder(tmp.name)

    def refused(self, words):
        with self.assertRaises(techo5lib.Fail) as e:
            ic.unlock_tools(self.folder)
        self.assertIn(words, str(e.exception))

    def test_as_it_should_be(self):
        image, tools, enter = ic.unlock_tools(self.folder)
        self.assertTrue(image.endswith('crumpet-recovery.bin'))
        self.assertEqual(set(tools), {'crumpet-rollback-mtd', 'crumpet-rollback-ubi'})

    def test_another_folder(self):
        os.remove(self.folder + '/tools/run_echo_fastboot.py')
        self.refused("is not echo-mt8167-installer's folder")
        os.remove(self.folder + '/assets/rollback/tools.json')
        self.refused("is not echo-mt8167-installer's folder")

    def test_the_source_and_not_the_release(self):
        os.remove(self.folder + '/assets/rollback/tools.json')
        self.refused('get echo-mt8167-installer.zip from')

    def test_a_tool_that_changed(self):
        write(self.folder + '/assets/rollback/crumpet-rollback-ubi', 'x')
        self.refused('not the file its tools.json names')

    def test_no_rescue_yet(self):
        os.remove(self.folder + '/crumpet-recovery.bin')
        self.refused('has to be the folder the Dot was unlocked with')

    def test_a_rescue_that_is_not_this_one(self):
        about = json.loads(read(self.folder + '/crumpet-recovery.json'))
        for change, words in ((dict(board='doebrite'), 'not the rescue system for this Dot'), (dict(readonly=True), 'not the rescue'),
                              (dict(persistent_operations=['x']), 'not the rescue'), (dict(bundle_sha256='0'), 'its .json describes')):
            write(self.folder + '/crumpet-recovery.json', json.dumps(dict(about, **change)))
            self.refused(words)


class Release(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def get(self, files, version='v1.7.0', **kw):
        import types
        os.makedirs(self.tmp + '/rel', exist_ok=True)
        write(self.tmp + '/alpine-minirootfs-1-armv7.tar.gz', 'alpine')
        rel = types.SimpleNamespace(rootfs=rootfs(self.tmp + '/r.tar.gz', files), version=version,
                                    alpine=self.tmp + '/alpine-minirootfs-1-armv7.tar.gz',
                                    rel=types.SimpleNamespace(dir=self.tmp + '/rel'))
        a = types.SimpleNamespace(rootfs=None, inputs=None, work=self.tmp, release='latest')
        a.__dict__.update(kw)
        with mock.patch.object(ic, 'DotRelease', return_value=rel) as dr, contextlib.redirect_stdout(io.StringIO()):
            out = ic.get_release(a)
        dr.assert_called_once_with(self.tmp, 'latest', 'donut')
        return out

    @unittest.skipIf(os.name == 'nt', 'needs POSIX owners')
    def test_a_release_for_this_dot(self):
        path, inputs, version = self.get(FILES)
        self.assertEqual((path, inputs, version), (self.tmp + '/r.tar.gz', self.tmp + '/rel', 'v1.7.0'))
        self.assertIn('alpine-minirootfs-1-armv7.tar.gz', os.listdir(inputs))

    @unittest.skipIf(os.name == 'nt', 'needs POSIX owners')
    def test_a_release_from_before(self):
        with self.assertRaises(techo5lib.Fail) as e:
            self.get({k: v for k, v in FILES.items() if 'boards' not in k})
        self.assertIn('release v1.7.0 was not made for this Dot', str(e.exception))

    @unittest.skipIf(os.name == 'nt', 'needs POSIX owners')
    def test_the_pieces_hold_it_all(self):
        with mock.patch.object(ic, 'PIECE', 4000):
            pieces, want = ic.split_rootfs(rootfs(self.tmp + '/r.tar.gz'), self.tmp + '/pieces')
        self.assertGreater(len(pieces), 1)
        names = [os.path.normpath(n) for p in pieces for n in techo5lib.tar_names(p)]
        self.assertEqual(sorted(names), sorted(want))
        self.assertEqual(want['etc/shadow'][:2], ('f', '640'))
        self.assertEqual(want['bin/sh'][4], '/bin/busybox.static')
        self.assertEqual(want['zz-same-as-busybox'], want['bin/busybox.static'])


class Console(unittest.TestCase):
    def devices(self):
        """Two serial devices on a Mac: somebody else's, and the Dot behind a hub."""
        other = {'idVendor': 0x303a, 'idProduct': 0x1001, 'USB Serial Number': 'AA:BB',
                 'IORegistryEntryChildren': [{'IOCalloutDevice': '/dev/cu.usbmodem1'}]}
        dot = {'idVendor': 0x1d6b, 'idProduct': 0x0104, 'USB Serial Number': SERIAL + '\n',
               'IORegistryEntryChildren': [{'idVendor': 0x1d6b, 'idProduct': 0x0104, 'IORegistryEntryChildren': [
                   {'IOCalloutDevice': '/dev/cu.usbmodem2'}]}]}
        return other, dot

    def port(self, *devices):
        out = mock.Mock(stdout=plistlib.dumps(list(devices)) if devices else b'')
        with mock.patch.object(ic, 'IS_MACOS', True), mock.patch.object(ic.subprocess, 'run', return_value=out):
            return ic.console_port(SERIAL)

    def test_on_a_mac_only_the_dots_own_port(self):
        other, dot = self.devices()
        self.assertEqual(self.port(other, dot), '/dev/cu.usbmodem2')
        hub = {'idVendor': 0x05e3, 'idProduct': 0x0610, 'IORegistryEntryChildren': [other, dot]}
        self.assertEqual(self.port(hub), '/dev/cu.usbmodem2')
        self.assertIsNone(self.port(other))
        self.assertIsNone(self.port())
        self.assertIsNone(self.port(other, dict(dot, **{'USB Serial Number': 'G0ANOTHER0000001'})))
        self.assertIsNone(self.port({k: v for k, v in dot.items() if k != 'USB Serial Number'}))
        self.assertIsNone(self.port(dict(other, **{'USB Serial Number': SERIAL})))

    def test_elsewhere_by_serial_number(self):
        with mock.patch.object(ic, 'IS_MACOS', False), \
                mock.patch.object(ic, 'list_consoles', return_value=[('/dev/ttyACM0', 'OTHER'), ('/dev/ttyACM1', SERIAL)]):
            self.assertEqual(ic.console_port(SERIAL), '/dev/ttyACM1')
            self.assertIsNone(ic.console_port('G0NOTHERE'))

    def test_a_console_with_no_serial_number(self):
        # Windows can list the port without one (techo5-dot#259): taken only when it is the one console there is.
        for ports, want, said in (
                ([('COM7', '')], 'COM7', 'COM7'),
                ([('COM7', ''), ('COM8', SERIAL)], 'COM8', 'COM8'),
                ([('COM7', ''), ('COM8', '')], None, 'COM7 (no serial number), COM8 (no serial number)'),
                ([('COM7', ''), ('COM8', 'OTHER')], None, 'COM8 (another serial number)'),
                ([('COM8', 'OTHER')], None, 'COM8 (another serial number)'),
                ([], None, 'none is on USB')):
            with self.subTest(ports=ports), mock.patch.object(ic, 'IS_MACOS', False), \
                    mock.patch.object(ic, 'list_consoles', return_value=ports):
                self.assertEqual(ic.console_port(SERIAL), want)
                self.assertIn(said, ic.console_hint(want))

    def watch(self, *answers):
        console = mock.Mock(blocked='')
        console.run.side_effect = list(answers)
        clock = iter(range(0, 100000, 10))
        with mock.patch.object(ic, 'Console', return_value=console), mock.patch.object(ic, 'console_port', return_value='x'), \
                mock.patch.object(ic.time, 'sleep'), mock.patch.object(ic.time, 'time', lambda: next(clock)), \
                contextlib.redirect_stdout(io.StringIO()):
            return ic.wait_healthy(SERIAL, minutes=2, patience=20)

    def test_the_first_start(self):
        up = 'slot=a\nrelease=v1.7.0\nip=\nechod=\ntries=1\n'
        self.assertIs(self.watch(None, up, up.replace('echod=', 'echod=300').replace('tries=1', 'tries=0 healthy')), True)
        self.assertIs(self.watch('slot=\nrelease=techo5-crumpet rescue v1.7.0\nip=\nechod=\ntries=5\n'), False)
        self.assertIsNone(self.watch(*[None] * 200))
        self.assertIsNone(self.watch(*[up] * 50))

    def test_the_minutes_count_from_its_first_answer(self):
        up = 'slot=a\nrelease=v1.7.0\nip=\nechod=\ntries=1\n'
        self.assertIs(self.watch(*[None] * 30 + [up] * 2 + [up.replace('tries=1', 'tries=0 healthy')]), True)


class Identity(unittest.TestCase):
    def test_the_serial_number_in_the_identity_block(self):
        block = idme(SERIAL)[3 * 262144:]
        self.assertEqual(ic.idme_serial(block[:1024]), SERIAL)
        for other in (b'', b'\xff' * 1024, block[:20], block[:16] + b'\0' * 1008, block[:16] + b'\xff' * 1008):
            self.assertEqual(ic.idme_serial(other), '')


class Slots(unittest.TestCase):
    def test_which_one_starts(self):
        for a, b, want in ((0x8f, 0x8e, 'a'), (0x8e, 0x8f, 'b'), (0x7e, 0x7f, 'b'), (0x8e, 0x3f, 'b'),
                           (0x8f, 0x7f, None), (0x8f, 0x8f, None), (0x8e, 0x0f, None), (0x0f, 0x8e, None), (0x00, 0x00, None)):
            self.assertEqual(ic.Flash.chosen((a, b)), want, (a, b))

    def test_our_boot_image_is_told_from_another(self):
        self.assertTrue(ic.is_techo5_boot(OUR_BOOT.ljust(ic.BOOT_BYTES, b'\xff')))
        for image in (boot_image(b'fire os'), boot_image(gzip.compress(b'other')), b'\xff' * 9000, b'ANDROID!'):
            self.assertFalse(ic.is_techo5_boot(image))


class FilesReadBack(unittest.TestCase):
    """The names come from the Dot with forward slashes, whatever this computer's own paths look like."""

    def test_on_windows_too(self):
        class Dot:
            def sh(self, command, wait=0):
                if 'stat -c' in command:
                    return 'directory|755|0|0|.\ndirectory|755|0|0|./bin\nregular file|755|0|0|./bin/arch\nsymbolic link|777|0|0|./bin/sh'
                return './bin/sh|arch' if 'readlink' in command else 'a' * 64 + '  ./bin/arch'
        want = {'bin': ['d', '755', 0, 0, ''], 'bin/arch': ['f', '755', 0, 0, 'a' * 64], 'bin/sh': ['l', '', 0, 0, 'arch']}
        for paths in (posixpath, ntpath):
            with mock.patch.object(ic.os, 'path', paths):
                self.assertEqual(ic.check_files(Dot(), want), 4, paths.__name__)


if __name__ == '__main__':
    unittest.main()
