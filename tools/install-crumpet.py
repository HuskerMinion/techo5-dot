#!/usr/bin/env python3
"""Install TECHO5 on an Echo Dot 3rd gen, 2019 refresh (C78MP8, crumpet), in one run.

    python3 tools/install-crumpet.py --mt8167 <folder>              install; asks for a name and the Wi-Fi
    python3 tools/install-crumpet.py --mt8167 <folder> --dry-run    everything but the writing
    python3 tools/install-crumpet.py --mt8167 <folder> --select a   back to Fire OS (b: to TECHO5 again)
    python3 tools/install-crumpet.py --mt8167 <folder> --restore    slot B as it was before TECHO5
    python3 tools/install-crumpet.py --mt8167 <folder> --boot-slot a
                                                   install in slot A, for a boot_b with a bad block; Fire OS goes

<folder> is the echo-mt8167-installer (https://github.com/Devily0204/echo-mt8167-installer) the Dot was
unlocked with. This uses its rescue system, which runs from the Dot's memory, and its tools for this Dot's
flash; the Dot stays wired to the computer as for the unlock. Keep the full backup that project makes: this
script copies only what it replaces.

What it does, stopping at the first thing that is not right:

  1. checks this computer's side and asks its questions: name, Wi-Fi network, passphrase
  2. gets the release, checks its signature, and that it was made for this Dot too
  3. starts the rescue system in the Dot's memory, from fastboot (nothing is written)
  4. checks the Dot: board, that it is unlocked, flash layout, bad blocks in the boot slots, what is in each
     slot and which one starts
  5. copies to backups/<serial>/ what it will replace, each copy checked against the Dot
  6. builds this Dot's boot image from its own kernel (tools/linux/build-crumpet-image.py)
  7. after asking once, empties system_b, puts the root filesystem in it and reads every file back
  8. writes boot_b and reads it back
  9. selects slot B, last of all: until then the Dot starts Fire OS as before
 10. waits on the Dot's USB console for a healthy start

Never written: slot A with Fire OS in it (boot_a, system_a), Fire OS's own data, the loader, the Dot's
identity. boot_a, system_a and whatever else a step should have left alone are read before and after it.

--boot-slot a is for a Dot whose boot_b has a bad block, which neither the loader nor the tool that writes a boot
slot goes round. The boot image goes in boot_a and slot A is selected, so Fire OS does not start on that Dot
again. system_a stays, for the Wi-Fi and Bluetooth driver and firmware TECHO5 takes from it, and the root
filesystem goes in system_b as ever; boot_b is neither read nor written. Before boot_a is written, a mark in
backups/<serial>/ names the copy of Fire OS's boot_a; from then on an install and --restore both take that copy,
whatever boot_a holds, so a write cut off by USB or power can be run again. --restore puts boot_a, system_b and misc
back from the copies; --select has nothing to choose there.

A Dot that has TECHO5 already is installed afresh: its settings, Wi-Fi and Home Assistant key are erased
(the key is kept when backups/<serial>/home-assistant.key is there). There is no --for-someone-else yet: a
Dot installed that way gets its network over Bluetooth, not tried on a fresh install of this one. To give one
away, give --wifi its new owner's network, and --let-home-assistant-add.

Needs Python 3, adb, and pyusb for the way into the rescue, which echo-mt8167-installer has installed for
itself. Linux and macOS; tried once from Windows 11 (docs/install-crumpet.md, Windows).
"""
import argparse
import hashlib
import io
import json
import os
import posixpath
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import time
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from techo5lib import wifi_conf as techo5_wifi_conf  # noqa: E402
from techo5lib import WIFI_FROM_HELP, take_wifi_from  # noqa: E402
from techo5lib import (CONSOLE_TECHO5, IS_MACOS, LET_ADD_HELP, LET_ADD_MARKER, Console, adb_devices, ask,  # noqa: E402
                       ask_name, ask_wifi, check_let_add, check_serial_access, confirm, default_dir,
                       fail, hash_file, interactive, is_serial, let_add_done, list_consoles, need, new_api_key, note,
                       repo_root, run_main, step, tar_read, tool, valid_api_key, wait_for, write_private)
from dotimage import DotRelease  # noqa: E402

BOARD = 'crumpet'
# The file that says a Dot 3 root filesystem was made for this board too; the daemon's updater asks the same.
BOARD_MARK = 'etc/techo5/boards/' + BOARD
# The rescue system gives every unit this serial number.
RESCUE_SERIAL = '0123456789ABCDEF'
RESCUE_IMAGE = 'crumpet-recovery'
# Whose root filesystem a release has for this Dot (dotimage.ROOTFS_KEYS): the Dot 3's, which this board runs too.
RELEASE_BOARD = 'donut'
# Whether the rescue may be the one that mounts nothing. install-pascal.py, which runs this script's code, takes either.
READONLY_TOO = False

# The flash, as every unit seen has it. A boot slot is used up to BOOT_BYTES whatever size its partition is.
ERASE, BOOT_BYTES = 262144, 15990784
LEBS, LEB = 538, 253952
SQUASHFS, UBIFS = '68737173', '31181006'
# What misc has above a slot's priority once the slot is known to start; below that, the tries it has left.
WORKS = 8

# What the unlock leaves in the flash, the same on every unit: the first four blocks of tee1, and the older preloader
# it puts in brhgptpl_0, from the first of these offsets to the second. Its slot loader, in tee1's block 11, has parts
# of the unit's own in it: block 4 has the sha256 the unlock starts it by.
UNLOCK_TEE1 = '6804e1b56fb2df5d2b4edfee4e0cc77ad17468e660b4c6d711be8a03279d9ec1'
UNLOCK_PRELOADER = 'c273aa81041d8eb9bbfcb253a9f26d0ed06ceaf0e6eddfa3ade981b069d78861'
PRELOADER_AT = (0x8000, 0x2c890)

# On the Dot, in the rescue system. Not /data: there that is Fire OS's userdata.
TMP, MNT = '/tmp/techo5-install', '/mnt/techo5'
STORE = MNT + '/techo5-store/techo5'
STATE = MNT + '/misc/echolocal'
# The rescue's /tmp is half of the Dot's 256 MB, so the root filesystem goes over in pieces.
PIECE = 18000000


# ------------------------------------------------------------------------------------------ this computer

def unlock_tools(folder):
    """The unlock project's folder, checked: (rescue image, {flash tool: path}, its way into the rescue)."""
    folder = os.path.abspath(os.path.expanduser(folder))
    pins = os.path.join(folder, 'assets', 'rollback', 'tools.json')
    enter = os.path.join(folder, 'tools', 'run_echo_fastboot.py')
    if os.path.exists(enter) and not os.path.exists(pins):
        fail("%s is echo-mt8167-installer's source, which has no %s; only its release zip does. Give the folder you unlocked "
             "the Dot with. If you don't have one, get echo-mt8167-installer.zip from that project's Releases page and unpack "
             'it into a new folder' % (folder, os.path.relpath(pins, folder)))
    for f in (pins, enter):
        if not os.path.exists(f):
            fail("%s is not echo-mt8167-installer's folder: it has no %s" % (folder, os.path.relpath(f, folder)))
    with open(pins) as f:
        want = json.load(f)
    tools = {}
    for name in ('crumpet-rollback-mtd', 'crumpet-rollback-ubi'):
        path = os.path.join(os.path.dirname(pins), name)
        if not os.path.exists(path) or hash_file(path) != want.get(name):
            fail('%s is missing, or not the file its tools.json names; get that project again' % path)
        tools[name] = path
    image, about = (os.path.join(folder, RESCUE_IMAGE + e) for e in ('.bin', '.json'))
    if not os.path.exists(image) or not os.path.exists(about):
        fail("%s has no %s.bin: that project makes it on its first run, so this has to be the folder the Dot was "
             'unlocked with' % (folder, RESCUE_IMAGE))
    with open(about, encoding='utf-8-sig') as f:
        about = json.load(f)
    if about.get('board') != BOARD or about.get('readonly') and not READONLY_TOO or about.get('persistent_operations'):
        fail('%s is not the rescue system for this Dot (%s)' % (image, about.get('variant') or 'it does not say what it is'))
    if about.get('bundle_sha256') != hash_file(image):
        fail('%s is not the file its .json describes' % image)
    return image, tools, enter


def usb_env():
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
    if IS_MACOS:  # where Homebrew puts libusb, which pyusb does not look in by itself
        env['DYLD_FALLBACK_LIBRARY_PATH'] = ':'.join(
            x for x in (env.get('DYLD_FALLBACK_LIBRARY_PATH'), '/opt/homebrew/lib', '/usr/local/lib') if x)
    return env


def usb_python(folder, given):
    """A Python with pyusb: the one given, that project's own, or this one."""
    venv = os.path.join(os.path.expanduser(folder), '.venv')
    tried = [given] if given else [os.path.join(venv, 'bin', 'python'), os.path.join(venv, 'Scripts', 'python.exe'),
                                   sys.executable]
    for py in tried:
        try:
            if subprocess.run([py, '-c', 'import usb.core'], env=usb_env(), stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 0:
                return py
        except OSError:
            continue
    fail('no Python with pyusb (tried %s): run echo-mt8167-installer once, which makes its own, or name one with '
         '--python' % ', '.join(tried))


def read_pubkey(path):
    try:
        with open(os.path.expanduser(path)) as f:
            key = f.read().strip()
    except OSError as e:
        fail('--ssh-key: %s' % e)
    if '\n' in key or not key.startswith(('ssh-', 'ecdsa-', 'sk-')) or len(key.split()) < 2:
        fail('%s does not look like one SSH public key' % path)
    return key


def ask_network(a):
    """wifi.conf's text, or None for no network. Only the derived key goes on, never the passphrase."""
    if a.no_wifi:
        note('no Wi-Fi network will be written: tools/set-wifi.py sets one later, over the USB console')
        return None
    if a.wifi_copied:
        return a.wifi_copied
    ssid = a.wifi
    if not ssid:
        if not interactive():
            fail('pass --wifi (the passphrase is asked for, or read from --wifi-passphrase-file) or --no-wifi')
        ssid = ask('Wi-Fi network name')
    if a.wifi_passphrase_file:
        with open(a.wifi_passphrase_file, encoding='utf-8-sig') as f:
            return techo5_wifi_conf(ssid, f.read().rstrip('\r\n'))
    return ask_wifi(ssid)


# ------------------------------------------------------------------------------------------ the release

def made_for_this_dot(rootfs, what):
    if tar_read(rootfs, BOARD_MARK) is None:
        fail('%s was not made for this Dot: its root filesystem has no /%s. It needs a TECHO5 release that says it '
             'supports the 2019 refresh' % (what, BOARD_MARK))


def get_release(a):
    """(root filesystem, folder with the boot image's inputs, version or None)."""
    if a.rootfs and a.inputs:
        made_for_this_dot(a.rootfs, a.rootfs)
        note('your own root filesystem and inputs; no release is fetched')
        return a.rootfs, a.inputs, None
    rel = DotRelease(a.work, a.release, RELEASE_BOARD)
    rootfs = a.rootfs or rel.rootfs
    made_for_this_dot(rootfs, a.rootfs or 'release %s' % rel.version)
    note('TECHO5 Dot %s: root filesystem and rescue packages checked' % rel.version)
    if a.inputs:
        return rootfs, a.inputs, None
    inputs = rel.rel.dir
    shutil.copyfile(rel.alpine, os.path.join(inputs, os.path.basename(rel.alpine)))
    return rootfs, inputs, None if a.rootfs else rel.version


def split_rootfs(rootfs, folder):
    """The root filesystem as .tar.gz pieces the Dot has room for, and what has to be there once they are
    unpacked: {path: (type, mode, uid, gid, sha256 or link target)}."""
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)
    want, pieces, size, out = {}, [], 0, None
    with tarfile.open(rootfs, 'r:*') as src:
        for m in src:
            name = os.path.normpath(m.name).replace(os.sep, '/').lstrip('/')
            if name.startswith('..') or '\n' in name or '|' in name:
                fail('the root filesystem has a file named %r' % m.name)
            data = src.extractfile(m).read() if m.isreg() else None
            if m.isreg():
                want[name] = ('f', '%o' % m.mode, m.uid, m.gid, hashlib.sha256(data).hexdigest())
            elif m.isdir():
                want[name] = ('d', '%o' % m.mode, m.uid, m.gid, '')
            elif m.issym():
                want[name] = ('l', '', m.uid, m.gid, m.linkname)
            elif m.islnk() and os.path.normpath(m.linkname).replace(os.sep, '/').lstrip('/') in want:
                # A second name for a file before it, which may have gone over in an earlier piece: it is on the Dot.
                want[name] = want[os.path.normpath(m.linkname).replace(os.sep, '/').lstrip('/')]
            else:
                fail('the root filesystem has something that is not a file, a folder or a link: %s' % m.name)
            if out is None or size and size + m.size > PIECE:
                if out:
                    out.close()
                pieces.append(os.path.join(folder, 'rootfs-%02d.tar.gz' % len(pieces)))
                out, size = tarfile.open(pieces[-1], 'w:gz', compresslevel=6), 0
            out.addfile(m, io.BytesIO(data) if data is not None else None)
            size += m.size
    if out is None:
        fail('%s is empty' % rootfs)
    out.close()
    return pieces, want


# ------------------------------------------------------------------------------------------ the rescue system

class Rescue:
    """The Dot running echo-mt8167-installer's rescue system from its memory, over adb."""

    def __init__(self, adb):
        self.adb = adb
        self.cmd = tool(adb) + ['-s', RESCUE_SERIAL]

    def up(self):
        return [d for d in adb_devices(self.adb) if d[0] == RESCUE_SERIAL and d[1] == 'recovery']

    def sh(self, command, wait=60):
        """What a command prints on the Dot. Stops when it fails: this adb does not pass exit codes on."""
        try:
            r = subprocess.run(self.cmd + ['shell', '( %s ) 2>&1; echo "__rc=$?"' % command], stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=wait)
        except subprocess.TimeoutExpired:
            fail('the Dot has not finished in %d s: %s' % (wait, command[:120]))
        out, mark, rc = r.stdout.decode('utf-8', 'replace').replace('\r', '').rpartition('__rc=')
        if not mark:
            fail('the Dot does not answer any more (%s)' % (rc.strip()[-200:] or 'adb said nothing'))
        if rc.strip() != '0':
            fail('a command failed on the Dot (%s): %s\n   %s' % (rc.strip(), command[:120], out.strip()[-600:]))
        return out.strip('\n')

    def put(self, local, remote):
        want = hash_file(local)
        for _ in range(3):
            subprocess.run(self.cmd + ['push', local, remote], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
            if self.sh('sha256sum %s 2>/dev/null || true' % remote, 120).split(' ')[0] == want:
                return
        fail('%s does not reach the Dot whole: check the USB wires' % os.path.basename(local))

    def get(self, command, local, size, want):
        """A command's raw output into a file, kept only when it has this size and sha256."""
        part = local + '.partial'
        with open(part, 'wb') as f:
            subprocess.run(self.cmd + ['exec-out', command], stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.DEVNULL)
        if os.path.getsize(part) != size or hash_file(part) != want:
            os.remove(part)
            fail('the copy of %s does not match the Dot: check the USB wires' % os.path.basename(local))
        os.replace(part, local)


def check_said(out):
    """What run_echo_fastboot.py --check gave as its reason, or '' while there is no Dot in fastboot."""
    text = out.decode('utf-8', 'replace').strip()
    m = re.findall(r'"detail": ("(?:[^"\\]|\\.)*")', text)
    said = json.loads(m[-1]) if m else (text.splitlines() or [''])[-1]
    return '' if re.search(r'no fastboot device|fastboot device \S+ not found', said, re.I) else said


def enter_rescue(a, u, image, enter, python):
    if not u.up():
        cmd = [python, enter, '--bundle', image, '--adb', tool(a.adb)[0], '--timeout', '60']

        told = set()

        def fastboot():
            if u.up():
                return True
            r = subprocess.run(cmd + ['--check'], env=usb_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT)
            if r.returncode == 0:
                return True
            said = check_said(r.stdout)
            if re.search(r'LK build.*does not match', said):
                # Waiting does not change this one: the rescue image is made for one version of the bootloader (LK).
                fail("the Dot is in fastboot, but the rescue image in %s is made for another version of its bootloader "
                     "(%s). Nothing was written. To make the right one, with the Dot still in fastboot:\n"
                     "   1. Start echo-mt8167-installer from that folder and pick 2 (Bootchain). Don't pick 0 or 1.\n"
                     "   2. Let it start the rescue on the Dot. Answer N when it offers a backup.\n"
                     "   3. When it says 'Type YES to install', type no. It says it was canceled, and nothing is written.\n"
                     "   4. Leave the Dot plugged in and run this again" % (os.path.dirname(image), said))
            if re.search(r'Unexpected LK build', said):
                fail("the Dot is in fastboot, but the echo-mt8167-installer in %s doesn't know the version of its "
                     "bootloader (%s). Nothing was written. Get that project's newest release, unpack it into a new "
                     "folder and give that one with --mt8167" % (os.path.dirname(image), said))
            if said and said not in told:
                told.add(said)
                note('the check for the Dot in fastboot says: %s' % said)
            return False
        print('   Unplug the Dot. Hold its Action button (the one with the dot), plug the power back in, and let go\n'
              '   when the ring stays green.')
        wait_for('the Dot in fastboot', 1800, fastboot, 2)
        note('found it: let go of the button and leave the Dot plugged in. Its ring goes dark while the rescue runs')
        for n in range(1, 4):
            if u.up():
                break
            r = subprocess.run(cmd + ['--execute'], env=usb_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT)
            if r.returncode == 0:
                break
            # Sometimes it is back in fastboot instead. Nothing has been written, so trying again is safe.
            note('the rescue did not start (try %d of 3)' % n)
            if n == 3:
                said = re.findall(r'"(?:error|detail)": "([^"]*)"', r.stdout.decode('utf-8', 'replace'))
                fail('the rescue does not start on this Dot, and nothing was written (%s). Unplug it, plug it in '
                     'again and it starts as before' % ('; '.join(said) or 'it gave no reason'))
            wait_for('the Dot in fastboot again', 60, fastboot, 2)
    if len(u.up()) != 1:
        fail('%d Dots are in the rescue system, all with the same serial number: leave only one connected' % len(u.up()))
    what = u.sh('getprop ro.product.device; getprop ro.echo.recovery; getprop ro.echo.readonly; id -u').split()
    if what[:1] != [BOARD]:
        fail("this is not an Echo Dot 3rd gen of 2019 without a clock (the rescue says '%s'); nothing was written"
             % ' '.join(what[:1]))
    if len(what) != 4 or what[3] != '0':
        fail('the rescue system is not one this script knows (%s); nothing was written' % ' '.join(what))
    if what[2] != '0' and not READONLY_TOO:
        fail('the Dot is in the read-only rescue: unplug it and run this again, so that it starts the other one')
    note('the rescue system is running from the Dot\'s memory; nothing has been written')


# ------------------------------------------------------------------------------------------ the Dot's flash

class Flash:
    """The Dot's slots: what is in them, and the only three writes there are (system_b, boot_b, misc)."""

    def __init__(self, u, tools):
        self.u, self.tools = u, tools
        self.mtd, self.ubi = (TMP + '/' + n for n in ('crumpet-rollback-mtd', 'crumpet-rollback-ubi'))
        self.boot_a_bytes = BOOT_BYTES  # less where a bad block after the image ends what is read of it (check_boot)

    def survey(self, boot_slots=('boot_a', 'boot_b'), hint='', write_a=False):
        """write_a: boot_a will be written, not only read, so all of it has to be good."""
        u = self.u
        self.clear_mounts()
        u.sh('umask 077; mkdir -p %s %s' % (TMP, MNT))
        for name, path in self.tools.items():
            u.put(path, TMP + '/' + name)
            u.sh('chmod 700 %s/%s' % (TMP, name))
        parts = {}
        for line in u.sh('cat /proc/mtd').splitlines():
            m = re.match(r'(mtd\d+): ([0-9a-f]+) ([0-9a-f]+) "([^"]+)"$', line)
            if m:
                parts.setdefault(m[4], []).append((m[1], int(m[2], 16), int(m[3], 16)))
        self.parts = {}
        for name, least in (('brhgptpl_0', ERASE), ('tee1', 12 * ERASE), ('boot_a', BOOT_BYTES), ('boot_b', BOOT_BYTES),
                            ('misc', 8 * ERASE), ('userdata', LEBS * ERASE)):
            found = parts.get(name, [])
            if len(found) != 1 or found[0][1] < least or found[0][2] != ERASE:
                fail("this Dot's %s partition is not where or what this script knows (%s); nothing was written" % (name, found))
            self.parts[name] = found[0][0]
        for name in boot_slots:
            self.check_boot(name, hint if name == 'boot_b' else '', only_read=name == 'boot_a' and not write_a)
        u.sh('%s attach userdata' % self.ubi)
        vols = {}
        for line in u.sh('for d in /sys/class/ubi/ubi*_*; do echo "${d##*/} $(cat $d/name) $(cat $d/type) '
                         '$(cat $d/reserved_ebs) $(cat $d/usable_eb_size) $(cat $d/upd_marker) $(cat $d/corrupted) '
                         'mtd$(cat ${d%_*}/mtd_num)"; done').splitlines():
            f = line.split()
            vols[f[1]] = f
        for name in ('system_a', 'system_b'):
            v = vols.get(name)
            if not v or v[2:5] != ['dynamic', str(LEBS), str(LEB)] or v[7] != self.parts['userdata']:
                fail("this Dot's %s volume is not what this script knows (%s); nothing was written" % (name, v))
            # An unfinished write is what an install cut short leaves in system_b, and emptying it clears that.
            if name == 'system_a' and v[5:7] != ['0', '0']:
                fail('system_a, with Fire OS in it, is marked as damaged; nothing was written')
        self.vol_a, self.vol_b = vols['system_a'][0], vols['system_b'][0]
        # Asked here, before anything is emptied: without it the root filesystem takes a fifth more room.
        if u.sh('grep -c "^name *: deflate$" /proc/crypto || true').strip() in ('', '0'):
            fail('the rescue system cannot write compressed files on this Dot; nothing was written')
        self.inside_a = self.starts_with(self.vol_a)
        # The kernel does not read a volume whose last write was cut short: there is nothing whole in it.
        self.inside_b = self.starts_with(self.vol_b) if vols['system_b'][5] == '0' else ''
        if self.inside_a != SQUASHFS:
            fail('there is no Fire OS in system_a, and TECHO5 takes its Wi-Fi driver from there; nothing was written')
        self.slots = self.read_slots()

    def clear_mounts(self):
        """Nothing of the flash may be mounted. What an earlier run of this left behind is unmounted."""
        ours, others = [], []
        for line in self.u.sh('cat /proc/mounts').splitlines():
            f = line.split()
            if f[1] in (MNT, TMP + '/image'):
                ours.append(f[1])
            elif f[2] in ('ubifs', 'squashfs'):
                others.append(f[1])
        if others:
            fail("something of the Dot's flash is mounted (%s): unplug it and start again" % ' '.join(others))
        for at in reversed(ours):
            self.u.sh('sync; umount %s' % at, 180)
            note('unmounted %s, left by a run that stopped' % at)

    def check_unlock(self):
        """Stops unless the unlock is in the flash: an ordinary loader refuses TECHO5's boot image, and the rescue
        system starts without the unlock too."""
        tee1, first = '/dev/mtd/' + self.parts['tee1'], '/dev/mtd/' + self.parts['brhgptpl_0']
        at, end = PRELOADER_AT
        missing = []
        if self.read(tee1, ERASE, 4, 'sha256sum').split(' ')[0] != UNLOCK_TEE1:
            missing.append('tee1')
        else:
            # At 0x11000 of block 4, read as a page of 4096 bytes.
            digest = u_hex(self.read(tee1, 4096, 1, '{ head -c 32; cat > /dev/null; } | od -An -v -tx1', (4 * ERASE + 0x11000) // 4096))
            if self.read(tee1, ERASE, 1, 'sha256sum', 11).split(' ')[0] != digest:
                missing.append('the slot loader in tee1')
        if self.read(first, ERASE, 1, 'tail -c +%d | { head -c %d; cat > /dev/null; } | sha256sum'
                     % (at + 1, end - at)).split(' ')[0] != UNLOCK_PRELOADER:
            missing.append('the preloader')
        if missing:
            fail("echo-mt8167-installer's unlock is not on this Dot (%s), and without it slot B would not start. Nothing was "
                 "written. Run that project's unlock first; an update of Amazon's can take it off again" % ' and '.join(missing))
        note('unlocked')

    def read(self, dev, bs, count, then, skip=0, wait=300):
        """What a command makes of blocks of the flash. dd's failure does not show in a pipe, and a command fed nothing
        answers all the same, so this stops unless dd has read every block."""
        return self.u.sh('dd if=%s bs=%d skip=%d count=%d 2> %s/dd | %s; grep -q "^%d+0 records in" %s/dd || '
                         '{ echo "%s was not read whole:"; cat %s/dd; exit 1; }'
                         % (dev, bs, skip, count, TMP, then, count, TMP, dev, TMP), wait)

    def check_flash(self, name, size):
        """'' when the first size bytes of a boot slot have no bad block, else what the tool says."""
        said = self.u.sh('%s check /dev/mtd/%s 0 %d || echo stopped' % (self.mtd, self.parts[name], size))
        return ' '.join(said.replace('stopped', '').split()) or 'it does not say why' if 'stopped' in said else ''

    def image_end(self, name):
        """Where the boot image in a slot ends, by its header; None when there is none the loader takes."""
        dev = self.extent(name)[0]
        head = bytes.fromhex(u_hex(self.read(dev, 4096, 1, '{ head -c 44; cat > /dev/null; } | od -An -v -tx1')))
        kernel, _, ramdisk, _, second, _, _, page, dt = struct.unpack('<9I', head[8:44])
        if head[:8] != b'ANDROID!' or not kernel or not ramdisk or page != 2048 or second or dt:
            return None
        return page + sum((n + page - 1) // page * page for n in (kernel, ramdisk))

    def check_boot(self, name, hint='', only_read=False):
        # Neither the loader nor the tool that writes a boot slot goes round a bad block.
        said = self.check_flash(name, BOOT_BYTES)
        if said and only_read:
            # A slot that is only read needs its image whole. What is after a bad block is left out: of the copy, and of
            # the hashes before and after.
            m = re.search(r'bad block at 0x([0-9a-f]+)', said)
            at = int(m[1], 16) // ERASE * ERASE if m else 0
            if 0 < at < BOOT_BYTES and not self.check_flash(name, at):
                end = self.image_end(name)
                if end and end <= at:
                    self.boot_a_bytes = at
                    note('%s has a bad block at %#x, after its boot image, which ends at %#x: it is read up to there'
                         % (name, at, end))
                    return
        if said:
            fail('%s cannot be used on this Dot, and nothing was written: %s%s'
                 % (name, said, hint))

    def holds_techo5(self, name, work):
        """Whether a boot slot holds a boot image of ours: read whole, then dropped."""
        os.makedirs(work, exist_ok=True)
        copy = os.path.join(work, 'crumpet-%s.img' % name)
        self.u.get(self.read_command(name), copy, self.boot_bytes(name), self.hash(name)[name])
        with open(copy, 'rb') as f:
            ours = is_techo5_boot(f.read())
        os.remove(copy)
        return ours

    def starts_with(self, vol):
        return u_hex(self.read('/dev/' + vol, 4096, 1, '{ head -c 4; cat > /dev/null; } | od -An -tx1'))

    def read_slots(self):
        """(slot A's byte, slot B's), as misc has them: the priority below, tries left or "it works" above."""
        out = self.u.sh('%s bcb-status /dev/mtd/%s' % (self.mtd, self.parts['misc']))
        m = re.search(r'slot_a=([0-9a-f]{2}) slot_b=([0-9a-f]{2})', out)
        if not m:
            fail('misc does not say which slot starts (%s)' % out[-200:])
        return int(m[1], 16), int(m[2], 16)

    @staticmethod
    def chosen(slots):
        """The slot the preloader starts, or None when misc leaves that open: with the same priority in both it writes
        the record anew, and a slot with no tries left loses its turn to the other one."""
        a, b = slots
        if a & 15 == b & 15:
            return None
        slot, byte = ('a', a) if a & 15 > b & 15 else ('b', b)
        return slot if byte >> 4 else None

    def boot_bytes(self, name):
        """How much of a boot slot is read."""
        return self.boot_a_bytes if name == 'boot_a' else BOOT_BYTES

    def extent(self, name):
        """(device, block size, how many blocks)."""
        if name in ('system_a', 'system_b'):
            return '/dev/' + (self.vol_a if name == 'system_a' else self.vol_b), LEB, LEBS
        return '/dev/mtd/' + self.parts[name], ERASE, 8 if name == 'misc' else self.boot_bytes(name) // ERASE

    def read_command(self, name):
        return 'dd if=%s bs=%d count=%d 2>/dev/null' % self.extent(name)

    def hash(self, *names):
        return {n: self.read(*self.extent(n), 'sha256sum').split(' ')[0] for n in names}

    def same(self, before, but=()):
        """Stops when a part that a step had no business with is not as it was."""
        names = [n for n in before if n not in but]
        now = self.hash(*names)
        changed = [n for n in names if now[n] != before[n]]
        if changed:
            fail('%s changed, and nothing here writes it. Do not unplug the Dot; please open an issue with this line'
                 % ' and '.join(changed))
        note('%s: as before' % ', '.join(names))

    def flash_errors(self):
        return self.u.sh('dmesg > %s/dmesg && { grep -ciE "ubi.* error|ubifs error|uncorrectable" %s/dmesg || true; }' % (TMP, TMP)).strip()

    # --- the writes

    def empty_system_b(self):
        if self.u.sh('%s volume /dev/%s' % (self.ubi, self.vol_b)).strip() != 'system_b':
            fail('/dev/%s is not system_b' % self.vol_b)
        self.u.sh(': > %s/nothing; %s restore /dev/%s %s/nothing' % (TMP, self.ubi, self.vol_b, TMP), 180)

    def room_for(self, copy):
        """Stops when the Dot's memory cannot take system_b's copy, which is more than half of it."""
        free = re.search(r'^MemAvailable: +(\d+) kB', self.u.sh('cat /proc/meminfo'), re.M)
        if not free or int(free[1]) * 1024 < os.path.getsize(copy) + (32 << 20):
            fail('the Dot has not enough memory free for system_b; nothing was written. Unplug it, plug it in again and run '
                 'this again')

    def restore_system_b(self, copy, then='The Dot still starts Fire OS from slot A; run this again'):
        """Fire OS's system_b back from its copy, which gets a tmpfs of its own on the Dot."""
        size, image = os.path.getsize(copy), TMP + '/image'
        if self.u.sh('%s volume /dev/%s' % (self.ubi, self.vol_b)).strip() != 'system_b':
            fail('/dev/%s is not system_b' % self.vol_b)
        self.u.sh('mkdir -p %s; mount -t tmpfs -o size=%d,mode=0700 tmpfs %s' % (image, size + (4 << 20), image))
        self.u.put(copy, image + '/system_b.img')
        self.u.sh('%s restore /dev/%s %s/system_b.img' % (self.ubi, self.vol_b, image), 600)
        self.u.sh('rm -f %s/system_b.img; umount %s; rmdir %s' % (image, image, image))
        if self.hash('system_b')['system_b'] != hash_file(copy):
            fail('system_b does not read back as its copy. ' + then)
        note('system_b written, and read back the same')

    def mount(self):
        self.u.sh('mount -t ubifs -o noatime,compr=zlib %s:system_b %s' % (self.vol_b.split('_')[0], MNT), 180)

    def has_store(self):
        """Whether system_b holds a finished install."""
        if self.inside_b != UBIFS:
            return False
        self.u.sh('mount -t ubifs -o ro %s:system_b %s' % (self.vol_b.split('_')[0], MNT), 180)
        there = self.u.sh('[ -e %s/.techo5-store ] && echo yes || true' % STORE).strip()
        self.unmount()
        return there == 'yes'

    def unmount(self):
        self.u.sh('sync; umount %s' % MNT, 180)

    def write_boot(self, image, part='boot_b'):
        with open(image, 'rb') as f:
            data = f.read()
        if data[:8] != b'ANDROID!' or len(data) > BOOT_BYTES:
            fail('%s is not a boot image for this Dot' % image)
        whole = image + '.whole'
        with open(whole, 'wb') as f:  # every block, so that what is read back is known to the last byte
            f.write(data + b'\xff' * (BOOT_BYTES - len(data)))
        want = hash_file(whole)
        self.u.put(whole, '%s/%s.img' % (TMP, part))
        os.remove(whole)
        out = self.u.sh('%s write /dev/mtd/%s 0 %s/%s.img' % (self.mtd, self.parts[part], TMP, part), 300)
        self.u.sh('rm -f %s/%s.img' % (TMP, part))
        blocks = out.count('verify=1')
        if blocks != BOOT_BYTES // ERASE or self.hash(part)[part] != want:
            fail('%s does not read back as it was written (%d blocks checked). %s' % (part, blocks, {
                'boot_b': 'The Dot still starts Fire OS; run this again'}.get(
                    part, "Fastboot and the rescue are not touched: run this again, over the USB wires")))
        note('%s written, and read back the same' % part)

    def misc_page(self):
        """The page with misc's record in it, as a list of hex bytes."""
        page = self.u.sh('%s bcb-read-page /dev/mtd/%s %s/page > /dev/null && od -An -v -tx1 %s/page'
                         % (self.mtd, self.parts['misc'], TMP, TMP)).split()
        if len(page) != 4096:
            fail("misc's record does not read whole (%d bytes)" % len(page))
        return page

    def only_slots_changed(self, before, what):
        changed = [i for i, (x, y) in enumerate(zip(before, self.misc_page())) if x != y]
        if not set(changed) <= {0x365, 0x366}:
            fail('%s changed more of misc than it should (%d bytes). Do not unplug the Dot; please open an issue with '
                 'this line' % (what, len(changed)))

    def select(self, slot, mark=None):
        """Makes slot the one that starts, and checks that nothing else in misc's record changed. Slot B is marked
        as one that works; slot A only when mark says so, for TECHO5 in it (--boot-slot a)."""
        misc = '/dev/mtd/' + self.parts['misc']
        before = self.misc_page()
        mark, i = slot == 'b' if mark is None else mark, 'ab'.index(slot)
        if mark and self.slots[i] >> 4 != WORKS:
            # Fire OS marks its slot as one that works once it is up; TECHO5 does not touch misc. Without the mark the
            # preloader takes one of the slot's tries at every start, good or not, and with none left it gives the slot
            # up for good and starts slot A. Slot A is still chosen here.
            self.u.sh('%s bcb-success %s %s' % (self.mtd, misc, slot))
        self.u.sh('%s bcb-select %s %s' % (self.mtd, misc, slot))
        self.slots = self.read_slots()
        if self.chosen(self.slots) != slot or mark and self.slots[i] >> 4 != WORKS:
            fail('slot %s was not selected (slot A %02x, slot B %02x)' % ((slot.upper(),) + self.slots))
        self.only_slots_changed(before, 'selecting slot ' + slot.upper())

    def restore_slots(self, copy):
        """The two slots' bytes in misc as its copy has them. The rest of the record stays as it is now."""
        with open(copy, 'rb') as f:
            data = f.read()
        # The record is in one of misc's blocks, and moves to another each time it is written.
        old = next((data[i + 0x365:i + 0x367] for i in range(0, len(data), ERASE) if data[i + 0x360:i + 0x365] == b'\0ABB\1'), b'')
        if len(old) != 2 or self.chosen(old) != 'a':
            note('misc: slot A selected; its copy does not say that slot A starts, so nothing is taken from it')
            return
        # Slot A may have been seen to start since the copy, or have more tries left now: that is kept.
        a, b = old
        kept = self.slots[0] >> 4 > a >> 4
        if kept:
            a = self.slots[0] & 0xf0 | a & 15
        before = self.misc_page()
        page = bytearray(int(x, 16) for x in before)
        page[0x365:0x367] = bytes((a, b))
        local = copy + '.page'
        with open(local, 'wb') as f:
            f.write(page)
        try:
            self.u.put(local, TMP + '/new-page')
        finally:
            os.remove(local)
        self.u.sh('%s bcb-write-page /dev/mtd/%s %s/new-page' % (self.mtd, self.parts['misc'], TMP))
        self.slots = self.read_slots()
        if self.slots != (a, b):
            fail('misc does not have the slots it was given (slot A %02x, slot B %02x)' % self.slots)
        self.only_slots_changed(before, 'putting the slots back')
        note('misc: slot A %02x, slot B %02x, as in its copy%s'
             % (self.slots + (", but with slot A's mark of now, which is better" if kept else '',)))


def u_hex(od):
    return ''.join(od.split())


# ------------------------------------------------------------------------------------------ the install

def idme_serial(data):
    """The serial number in the Dot's identity block: a 16-byte header, then records of name, size, two flags, value."""
    at = 16
    while data.startswith(b'beefdeed') and at + 28 <= len(data):
        name, size = data[at:at + 16].split(b'\0')[0], struct.unpack_from('<I', data, at + 16)[0]
        if name == b'serial':
            return data[at + 28:at + 28 + size].split(b'\0')[0].decode('ascii', 'replace')
        if not name:
            break
        at += 28 + (size + 3) // 4 * 4
    return ''


def unit_id(u, flash):
    """The Dot's serial number, or what stands for it. The rescue system gives every unit the same one, so it is read
    where the loader keeps it, in whichever block of idme_nand is in use."""
    n = u.sh("sed -n 's/^\\(mtd[0-9]*\\): .* \"idme_nand\"$/\\1/p' /proc/mtd").strip()
    if not re.match(r'^mtd\d+$', n):
        fail('this Dot has no idme_nand partition to tell it by; nothing was written')
    for block in range(8):
        # A block that does not read is passed over: the serial number may be in another.
        head = u.sh('dd if=/dev/mtd/%s bs=%d skip=%d count=1 2>/dev/null | head -c 1024 | od -An -v -tx1' % (n, ERASE, block))
        serial = idme_serial(bytes.fromhex(u_hex(head)))
        if re.match(r'^[A-Za-z0-9]{8,32}$', serial):
            return serial, True
    return 'crumpet-' + flash.read('/dev/mtd/' + n, ERASE, 8, 'sha256sum')[:12], False


def save_checksum(path, digest):
    """Beside a copy that was just checked against the Dot, as sha256sum writes it."""
    with open(path + '.sha256', 'w') as f:
        f.write('%s  %s\n' % (digest, os.path.basename(path)))


def checksum_says(path):
    """Whether a copy is still what its checksum says; None when it has none, as copies made before there were any."""
    try:
        with open(path + '.sha256') as f:
            want = f.read().split()
    except FileNotFoundError:
        return None
    return bool(want) and hash_file(path) == want[0]


# Left in backups/<serial>/ before a slot A install writes boot_a: the copy of Fire OS's boot_a, and its sha256.
SLOT_A_MARK = 'boot-slot-a'


def slot_a_mark(folder):
    """The copy of Fire OS's boot_a that a slot A install started from, checked, or None when none started here. Once the
    mark is there, boot_a may hold TECHO5, Fire OS or a write that was cut off: the copy is what is taken."""
    path = os.path.join(folder, SLOT_A_MARK)
    try:
        with open(path) as f:
            name, digest = f.read().split()[:2]
    except FileNotFoundError:
        return None
    except ValueError:
        fail('%s is not whole; nothing was written. It names the copy of Fire OS\'s boot_a a slot A install started from'
             % path)
    copy = os.path.join(folder, os.path.basename(name))
    if not os.path.isfile(copy) or hash_file(copy) != digest:
        fail("%s says a slot A install started from %s, and that copy is missing or not what it was; nothing was written. "
             'The full backup of the unlock has boot_a too' % (path, name))
    return copy


def mark_slot_a(folder, copy):
    """Says, before boot_a is written, which copy of Fire OS's boot_a this Dot's slot A install started from."""
    path = os.path.join(folder, SLOT_A_MARK)
    with open(path + '.new', 'w') as f:
        f.write('%s %s\n' % (os.path.basename(copy), hash_file(copy)))
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + '.new', path)


def back_up(u, flash, folder, slot='b'):
    """What will be replaced, and boot_a, which the new boot image is made from. Returns the copy of boot_a as it is now.
    With slot A, boot_b is not read: it has a bad block."""
    os.makedirs(folder, exist_ok=True)
    if shutil.disk_usage(folder).free < 200 * 1000 * 1000:
        fail('%s needs 200 MB free for the copies' % folder)
    names = ['boot_a', 'boot_b', 'misc'] if slot == 'b' else ['boot_a', 'misc']
    if flash.inside_b == SQUASHFS:
        names.append('system_b')
    where = {}
    for name in names:
        size = {'misc': 8 * ERASE, 'system_b': LEBS * LEB}.get(name, flash.boot_bytes(name))
        want = flash.hash(name)[name]
        first = os.path.join(folder, name + '.img')
        have = [f for f in sorted(os.listdir(folder)) if re.match(name + r'(-\d{8}-\d{6})?\.img$', f)]
        for f in have:
            if hash_file(os.path.join(folder, f)) == want:
                where[name] = os.path.join(folder, f)
                note('%s already copied (%s)' % (name, f))
                break
        else:
            # An earlier copy is what was there before TECHO5: never written over.
            where[name] = first if not have else os.path.join(folder, '%s-%s.img' % (name, time.strftime('%Y%m%d-%H%M%S')))
            u.get(flash.read_command(name), where[name], size, want)
            note('%s copied and checked, %d bytes' % (name, size))
        save_checksum(where[name], want)
    if 'system_b' not in names:
        note('system_b has no Fire OS in it: not copied')
    return where['boot_a']


def fire_os_boot_a(folder, now):
    """The copy of Fire OS's boot_a to make the boot image from, given the copy of boot_a as it is now, and whether a
    slot A install was there before: the mark's copy once there is one, whatever boot_a holds."""
    marked = slot_a_mark(folder)
    if marked:
        note("a slot A install was started on this Dot: the boot image is made from the copy of Fire OS's boot_a, %s"
             % os.path.basename(marked))
        return marked, True
    with open(now, 'rb') as f:
        data = f.read()
    if not is_techo5_boot(data):
        if data[:8] != b'ANDROID!':
            fail("boot_a holds neither Fire OS nor TECHO5, and there is no mark of a slot A install in %s; nothing was "
                 'written' % folder)
        return now, False
    # TECHO5 in slot A from before there was a mark: the copy of Fire OS's from before it.
    fire_os = copies_of_fire_os(folder, 'boot_a')[0].get('boot_a')
    if not fire_os:
        fail("boot_a holds TECHO5, and %s has no whole copy of Fire OS's boot_a to make the boot image from; nothing was "
             'written' % folder)
    note("boot_a holds TECHO5: the boot image is made from the copy of Fire OS's, %s" % os.path.basename(fire_os))
    return fire_os, True


def build_boot_image(boot_a, inputs, mt8167, version, out, any_packages=False):
    cmd = [sys.executable, os.path.join(repo_root(), 'tools', 'linux', 'build-crumpet-image.py'), '--boot', boot_a,
           '--inputs', inputs, '-o', out, '--release', version or 'own build']
    stub = os.path.join(os.path.expanduser(mt8167), 'assets', 'root-adb', 'slot-entry.bin')
    if os.path.exists(stub):
        cmd += ['--slot-entry', stub]
    # A release's packages are vouched for by its signature, whatever list this copy of the tools has.
    if version or any_packages:
        cmd.append('--any-packages')
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    said = r.stdout.decode('utf-8', 'replace').strip()
    if r.returncode != 0:
        fail("this Dot's boot image could not be built, and nothing was written: %s" % said[-600:])
    note('boot image from this Dot\'s own kernel: %d bytes' % os.path.getsize(out))


def check_files(u, want):
    """Reads the whole root filesystem back: contents, permissions, owners and links."""
    root, have = STORE + '/slots/a', {}
    kinds = {'regular file': 'f', 'regular empty file': 'f', 'directory': 'd', 'symbolic link': 'l'}
    for line in u.sh('cd %s && find . -exec stat -c "%%F|%%a|%%u|%%g|%%n" {} +' % root, 300).splitlines():
        kind, mode, uid, gid, name = line.split('|', 4)
        kind = kinds.get(kind, kind)
        have[posixpath.normpath(name)] = [kind, '' if kind == 'l' else mode, int(uid), int(gid), '']
    for line in u.sh('cd %s && find . -type f -exec sha256sum {} +' % root, 600).splitlines():
        have[posixpath.normpath(line[66:])][4] = line[:64]
    for line in u.sh('cd %s && find . -type l | while read -r l; do echo "$l|$(readlink "$l")"; done' % root, 300).splitlines():
        name, target = line.split('|', 1)
        have[posixpath.normpath(name)][4] = target
    wrong = [n for n in sorted(set(want) | set(have))
             if n != '.' and list(want.get(n, ())) != have.get(n, [])]
    if wrong:
        fail('%d of the files on the Dot are not as they should be (%s ...). It still starts Fire OS; run this again'
             % (len(wrong), wrong[0]))
    return len(have)


def put_text(u, work, text, remote):
    """A small file only root reads. It goes as a file, not in a command, which adb logs on the Dot."""
    local = os.path.join(work, 'setting-%d' % os.getpid())
    write_private(local, text.encode('utf-8'))
    try:
        u.put(local, TMP + '/setting')
    finally:
        os.remove(local)
    u.sh('umask 077; cat %s/setting > %s; rm -f %s/setting' % (TMP, remote, TMP))


def fill_system_b(u, flash, pieces, want, settings, work):
    flash.empty_system_b()
    flash.mount()
    if u.sh('ls -A %s' % MNT).strip():
        fail('system_b is not empty after emptying it; the Dot still starts Fire OS')
    # "installing" until it is all there: neither the ramdisk nor slotctl starts such a slot.
    u.sh('umask 022; mkdir -p %s/slots/a; chmod 700 %s/techo5-store %s; echo installing > %s/slots/a.state'
         % (STORE, MNT, STORE, STORE))
    for n, piece in enumerate(pieces, 1):
        u.put(piece, TMP + '/piece.tar.gz')
        u.sh('umask 022; tar xpzf %s/piece.tar.gz -C %s/slots/a && rm -f %s/piece.tar.gz && sync' % (TMP, STORE, TMP), 600)
        note('root filesystem: %d of %d' % (n, len(pieces)))
    u.sh('umask 022; mkdir -p %s/ssh %s/techo5-linux; chmod 700 %s %s/ssh' % (STATE, MNT, STATE, STATE))
    for remote, text in settings:
        put_text(u, work, text, remote)
    # From the flash, not from what the Dot still has in memory.
    flash.unmount()
    flash.mount()
    note('%d files, folders and links read back, all as in the release' % check_files(u, want))
    for remote, text in settings:
        if u.sh('sha256sum %s' % remote).split(' ')[0] != hashlib.sha256(text.encode('utf-8')).hexdigest():
            fail('%s does not read back as it was written; the Dot still starts Fire OS' % remote[len(MNT):])
    u.sh('cd %s && echo a > active && echo "0 installed" > tries && echo good > slots/a.state && : > .techo5-store' % STORE)
    free = u.sh('df -Pk %s | tail -n 1' % MNT).split()
    note('room left for updates: %d MB' % (int(free[3]) // 1000))
    flash.unmount()


def home_assistant_key(a, folder):
    """The key Home Assistant asks for: the one kept from an earlier install of this Dot, or a new one."""
    path = a.key_file or os.path.join(folder, 'home-assistant.key')
    if os.path.exists(path):
        with open(path) as f:
            key = f.read().strip()
        if not valid_api_key(key):
            fail('the key in %s is not 32 bytes of base64' % path)
        note('the Home Assistant key from %s' % path)
    else:
        key = new_api_key()
        write_private(path, key)
        note('new Home Assistant key, kept in %s' % path)
    return key, path


# ------------------------------------------------------------------------------------------ the first start

def console_port(serial):
    """The Dot's own serial port. macOS lists every USB serial device there is and says nothing of whose it is,
    so there the system is asked for the one with TECHO5's USB ids: nothing is ever typed into another."""
    if not IS_MACOS:
        ports = list_consoles(CONSOLE_TECHO5)
        for port, usb_serial in ports:
            if is_serial(usb_serial, serial):
                return port
        # Windows can list the port with no serial number (techo5-dot#259). When it is the only console there is,
        # it is watched: what Console.run types does nothing on a unit with another serial number.
        return ports[0][0] if len(ports) == 1 and not ports[0][1] else None
    import plistlib
    r = subprocess.run(['ioreg', '-a', '-r', '-c', 'IOUSBHostDevice', '-l'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    ids = tuple(int(x, 16) for x in CONSOLE_TECHO5)

    def walk(node, mine):
        # The device says its serial number; the interfaces below it have its ids again, and no serial number.
        if 'USB Serial Number' in node:
            mine = str(node['USB Serial Number']).strip().upper() == serial.upper()
        if 'idVendor' in node:
            mine = mine and (node['idVendor'], node.get('idProduct')) == ids
        if mine and node.get('IOCalloutDevice'):
            return node['IOCalloutDevice']
        for child in node.get('IORegistryEntryChildren', []):
            port = walk(child, mine)
            if port:
                return port
        return None
    for node in plistlib.loads(r.stdout) if r.stdout.strip() else []:
        port = walk(node, False)
        if port:
            return port
    return None


def console_hint(port):
    """What was seen of the console while it does not answer, for somebody watching the wait."""
    if port:
        return 'there is one on %s, and it has not answered as this Dot' % port
    if IS_MACOS:
        return ''
    ports = list_consoles(CONSOLE_TECHO5)
    if not ports:
        return 'none is on USB yet'
    return 'on USB now, and not known to be this Dot: %s. Leave only this Dot plugged in' % ', '.join(
        '%s (%s)' % (p, 'another serial number' if s else 'no serial number') for p, s in ports)


def wait_healthy(serial, minutes=12, patience=30):
    """Watches the first start on the USB console. True: healthy; False: it is in rescue; None: cannot tell.
    The minutes count from its first answer: until then it waits, up to patience minutes, for somebody to plug it in."""
    console = Console(serial, CONSOLE_TECHO5)
    query = ('echo slot=$(cat /run/techo5/slot 2>/dev/null); echo release=$(cat /etc/techo5-release 2>/dev/null); '
             "echo ip=$(ifconfig wlan0 2>/dev/null | sed -n 's/.*inet addr:\\([0-9.]*\\).*/\\1/p'); echo echod=$(pidof echod); "
             'echo tries=$(cat /data/techo5-store/techo5/tries 2>/dev/null)')
    start = ticked = time.time()
    said, begun = '', None
    while time.time() < (start + patience * 60 if begun is None else begun + minutes * 60):
        console.port = port = console_port(serial)
        out = console.run(query, 8) if console.port else None
        if out:
            begun = begun or time.time()
            kv = dict(re.findall(r'^(\w+)=(.*)$', out, re.M))
            now = 'its own slot %s, %s, address %s, echod %s' % (kv.get('slot') or 'none', kv.get('release'), kv.get('ip') or 'none yet',
                                                         'running' if kv.get('echod') else 'not running')
            if now != said:
                note(now)
                said = now
            if kv.get('slot') and 'healthy' in kv.get('tries', ''):
                return True
            if not kv.get('slot') and 'rescue' in kv.get('release', ''):
                return False
        elif time.time() - ticked >= 60:
            hint = console.blocked or console_hint(port)
            note('still waiting for the console (%d s)%s' % (time.time() - start, ': ' + hint if hint else ''))
            ticked = time.time()
        time.sleep(5)
    return None


# ------------------------------------------------------------------------------------------ main

def is_techo5_boot(image):
    """Whether a copy of a boot slot is one build-crumpet-image.py made: by the name in its ramdisk."""
    try:
        size, _, ramdisk = struct.unpack_from('<3I', image, 8)
        at = 2048 + (size + 2047) // 2048 * 2048
        return image[:8] == b'ANDROID!' and b'techo5-crumpet' in zlib.decompress(image[at:at + ramdisk], 31)
    except (struct.error, zlib.error):
        return False


# The unlock patches the slot that is not running, and switches to it, when both hold the same Fire OS.
OFF_THE_NETWORK = ("Keep Fire OS off the network. The unlock's update blocker may have been only in the Fire OS of slot B, and without\n"
                   'it an update of Amazon\'s can write over TECHO5 and take the unlock off.')


def switch_slot(u, flash, slot, work):
    names = {'a': 'Fire OS', 'b': 'TECHO5'}
    if slot == 'a' and flash.slots[0] >> 4 == 0:
        fail('slot A is marked as one that does not start; nothing was written')
    # A slot B that still has its tries counted starts now, and not for long: it is selected again, with the mark.
    if flash.chosen(flash.slots) == slot and (slot == 'a' or flash.slots[1] >> 4 == WORKS):
        print('\nSlot %s, with %s, is the one that starts already. Unplug the Dot and plug it in again.' % (slot.upper(), names[slot]))
        if slot == 'a':
            print(OFF_THE_NETWORK)
        return
    if slot == 'b':
        flash.check_unlock()
        if not flash.holds_techo5('boot_b', work) or not flash.has_store():
            fail('there is no whole TECHO5 in slot B, and a Dot that starts from it would not start; nothing was written')
    flash.select(slot)
    print('\nDone. Unplug the Dot and plug it in again, with no button held: it starts %s.' % names[slot])
    if slot == 'a':
        print(OFF_THE_NETWORK)


def copies_of_fire_os(folder, boot='boot_b'):
    """({part: its copy}, [what is missing or damaged]) from before TECHO5. Copies made later have the time in their name,
    and come after the first."""
    def looks(name, data):
        return data[:4] == b'hsqs' if name == 'system_b' else name == 'misc' or data[:8] == b'ANDROID!' and not is_techo5_boot(data)
    out, wrong = {}, []
    for name, size in (('system_b', LEBS * LEB), (boot, BOOT_BYTES), ('misc', 8 * ERASE)):
        damaged = []
        dated = sorted(f for f in (os.listdir(folder) if os.path.isdir(folder) else ()) if re.match(name + r'-\d{8}-\d{6}\.img$', f))
        for path in (os.path.join(folder, f) for f in [name + '.img'] + dated):
            if not os.path.exists(path):
                continue
            if checksum_says(path) is False:
                damaged.append(os.path.basename(path))
            elif os.path.getsize(path) == size:
                with open(path, 'rb') as f:
                    if looks(name, f.read()):
                        out[name] = path
                        break
        else:
            wrong.append(name + (' (%s is not what its checksum says)' % ', '.join(damaged) if damaged else ''))
    return out, wrong


def restore(u, flash, a, slot='b'):
    """Slot B and misc as they were before the first install, from the copies it made. Slot A is only read. With
    TECHO5 in slot A (--boot-slot a): boot_a, system_b and misc, and boot_b is not touched."""
    boot = 'boot_' + slot
    folder = os.path.join(a.backups, unit_id(u, flash)[0])
    copies, wrong = copies_of_fire_os(folder, boot)
    marked = slot_a_mark(folder) if slot == 'a' else None
    if marked:
        # Whatever boot_a holds now, a write to it cut short included.
        copies['boot_a'] = marked
        wrong = [w for w in wrong if not w.startswith('boot_a')]
    if wrong:
        fail("%s has no whole copy of Fire OS's %s; nothing was written. The installer only makes one of a Dot that still "
             'has it. The full backup of the unlock has it too' % (folder, ' and '.join(wrong)))
    for name in copies:
        note('%s from %s%s' % (name, copies[name], '' if checksum_says(copies[name]) else ' (no checksum was saved with it)'))
    if flash.inside_b == SQUASHFS:
        # Not TECHO5: a restore that was cut short after system_b, which goes on, or a Fire OS there is no copy of here.
        if flash.chosen(flash.slots) != 'a':
            fail('slot B has Fire OS in it, not TECHO5, and slot A is not the one that starts. It may be a newer Fire OS than '
                 'the copies, from an update of Amazon\'s; nothing was written')
        if flash.hash('system_b')['system_b'] != hash_file(copies['system_b']):
            fail('slot B has a Fire OS in it that is not the one of the copies, maybe a newer one from an update of Amazon\'s, '
                 'and there is no TECHO5 to take off; nothing was written')
    if flash.slots[0] >> 4 == 0:
        fail('slot A is marked as one that does not start; nothing was written')
    flash.room_for(copies['system_b'])
    confirm(a.force, ['system_b and %s are written over with the copies above. The TECHO5 on this Dot goes, with its settings.' % boot,
                      'Fire OS, in slot A, is not touched, and is what starts. Do not unplug the Dot until this says so.'
                      if slot == 'b' else 'Fire OS starts from slot A again. Do not unplug the Dot until this says so.'])
    errors = flash.flash_errors()
    if flash.chosen(flash.slots) != 'a':
        step('slot A selected')
        flash.select('a')
    before = flash.hash('boot_a', 'system_a') if slot == 'b' else flash.hash('system_a')
    step('system_b')
    if slot == 'b':
        flash.restore_system_b(copies['system_b'])
        step('boot_b')
        flash.write_boot(copies['boot_b'], 'boot_b')
        step('misc')
        flash.restore_slots(copies['misc'])
    else:
        # boot_a last: until it is written, a run that was cut short finds TECHO5 in slot A and goes on.
        flash.restore_system_b(copies['system_b'], 'TECHO5 is still in boot_a; run this again')
        step('misc')
        flash.restore_slots(copies['misc'])
        step('boot_a')
        flash.write_boot(copies['boot_a'], 'boot_a')
    flash.same(before)
    if flash.flash_errors() != errors:
        fail("the Dot's flash reported errors on the way (dmesg on the Dot has them). It still starts Fire OS from slot A")
    u.sh('rm -rf %s; sync' % TMP)
    if slot == 'b':
        print('\nDone: slot B is as it was before TECHO5. Unplug the Dot and plug it in again, with no button held: it starts Fire OS.')
    else:
        if marked:
            os.remove(os.path.join(folder, SLOT_A_MARK))
        print('\nDone: Fire OS is back in slot A, and system_b as it was before TECHO5. Unplug the Dot and plug it in again,\n'
              'with no button held: it starts Fire OS.')
    print(OFF_THE_NETWORK)


WIRES_A = ('Leave the USB wires on the board until TECHO5 has started once. Fire OS does not start on this Dot any more: if TECHO5\n'
           'does not, its rescue is on the USB console, and --restore puts Fire OS back in slot A over those wires.')
WIRES = ('Leave the USB wires on the board until TECHO5 has started once. Slot B is marked as one that works, so the Dot does not go\n'
         'back to Fire OS by itself if TECHO5 does not start: --select a does that, over those wires.\n'
         'Keep Fire OS off the network then.')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--mt8167', required=True, metavar='FOLDER', help='the echo-mt8167-installer the Dot was unlocked with')
    ap.add_argument('--name', help='the name Home Assistant shows (asked for when missing)')
    ap.add_argument('--wifi', metavar='NAME', help='the Wi-Fi network to join (the passphrase is asked for)')
    ap.add_argument('--wifi-passphrase-file', help='a file holding the --wifi passphrase, for running from a script')
    ap.add_argument('--wifi-from', metavar='ADDRESS', help=WIFI_FROM_HELP)
    ap.add_argument('--no-wifi', action='store_true', help='write no network; tools/set-wifi.py sets one later over USB')
    ap.add_argument('--key-file', help='where the Home Assistant key is kept (default backups/<serial>/home-assistant.key)')
    ap.add_argument('--let-home-assistant-add', action='store_true', help=LET_ADD_HELP)
    ap.add_argument('--ssh-key', help='an SSH public key allowed to log in as root once SSH is switched on')
    ap.add_argument('--release', default='latest', help='a release tag (dot-vX.Y.Z), or latest')
    ap.add_argument('--rootfs', help='a root filesystem you built (tools/linux/build-dot-rootfs.py --board donut)')
    ap.add_argument('--inputs', help="your own inputs folder (docs/building.md) for the boot image, instead of the release's")
    ap.add_argument('--any-packages', action='store_true',
                    help='with --inputs: take the packages in it as they are, whatever versions the list names')
    ap.add_argument('--dry-run', action='store_true', help='download, checks, copies and boot image; write nothing on the Dot')
    ap.add_argument('--select', choices=('a', 'b'), help='only choose what starts: a is Fire OS, b the TECHO5 installed before')
    ap.add_argument('--restore', action='store_true', help='put system_b, boot_b and misc back from the copies in backups/<serial>')
    ap.add_argument('--boot-slot', choices=('a', 'b'),
                    help='b (the default): TECHO5 in slot B, Fire OS kept in slot A. a: for a Dot whose boot_b has a bad block; '
                         'TECHO5 in slot A, and Fire OS does not start again')
    ap.add_argument('--force', action='store_true', help='do not ask before erasing')
    ap.add_argument('--no-wait', action='store_true', help='do not watch the first start on the USB console')
    ap.add_argument('--python', help="a Python with pyusb, when echo-mt8167-installer's own is not in its folder")
    ap.add_argument('--backups', default=default_dir('TECHO5_BACKUPS', 'backups'))
    ap.add_argument('--work', default=default_dir('TECHO5_WORK', 'build'))
    ap.add_argument('--adb', default='adb')
    a = ap.parse_args()
    if a.no_wifi and (a.wifi or a.wifi_passphrase_file):
        fail('--no-wifi and --wifi do not go together')
    take_wifi_from(a, **{'--no-wifi': a.no_wifi})
    if sum((bool(a.select), a.restore, a.dry_run)) > 1:
        fail('--select, --restore and --dry-run do not go together')
    if a.boot_slot and (a.select or a.restore):
        fail('--boot-slot is for installing: --select and --restore find the slot TECHO5 is in')
    slot = a.boot_slot or 'b'
    check_let_add(a, **{'--key-file': a.key_file})
    need(a.adb, 'install the Android platform tools (adb)')

    step('this computer')
    image, tools, enter = unlock_tools(a.mt8167)
    u = Rescue(a.adb)
    python = None if u.up() else usb_python(a.mt8167, a.python)
    flash = Flash(u, tools)
    if a.select or a.restore:
        step("the rescue system, in the Dot's memory")
        enter_rescue(a, u, image, enter, python)
        # The way back to Fire OS asks nothing of slot B, nor does a Dot with TECHO5 in slot A.
        flash.survey(('boot_a',))
        if slot_a_mark(os.path.join(a.backups, unit_id(u, flash)[0])) or flash.holds_techo5('boot_a', a.work):
            flash.check_boot('boot_a')  # --restore writes it
            if a.select:
                fail('TECHO5 is in slot A on this Dot (--boot-slot a), and Fire OS does not start on it: there is nothing to '
                     'choose, and nothing was written. --restore puts Fire OS back')
            restore(u, flash, a, 'a')
            return
        if a.select != 'a':
            flash.check_boot('boot_b')
        if a.restore:
            restore(u, flash, a)
        else:
            switch_slot(u, flash, a.select, a.work)
        return
    ssh_key = read_pubkey(a.ssh_key) if a.ssh_key else None
    name = ask_name(a.name, 'Echo Dot') if not a.dry_run or a.name else None
    wifi = ask_network(a) if not a.dry_run else None
    os.makedirs(a.work, exist_ok=True)

    step('the release')
    rootfs, inputs, version = get_release(a)
    pieces, want = split_rootfs(rootfs, os.path.join(a.work, 'crumpet-pieces'))
    note('%d files, folders and links, in %d pieces' % (len(want), len(pieces)))

    step("the rescue system, in the Dot's memory")
    enter_rescue(a, u, image, enter, python)

    step('the Dot')
    if slot == 'b':
        flash.survey(hint='. --boot-slot a puts TECHO5 in slot A instead, and Fire OS does not start on this Dot again')
    else:
        flash.survey(('boot_a',), write_a=True)
    flash.check_unlock()
    serial, known = unit_id(u, flash)
    starts = flash.chosen(flash.slots)
    note('%s; %s; Fire OS in system_a, %s in system_b' % (
        serial, 'slot %s starts' % starts.upper() if starts else 'neither slot is clearly the one that starts',
        {SQUASHFS: 'Fire OS', UBIFS: 'TECHO5'}.get(flash.inside_b, 'nothing whole')))
    if slot == 'a':
        note('--boot-slot a: TECHO5 goes in slot A, and Fire OS DOES NOT START on this Dot again. boot_b is not read or '
             'written')
    elif flash.slots[0] >> 4 == 0:
        fail('slot A is marked as one that does not start, so there would be no way back to Fire OS; nothing was written')
    elif starts is None:
        fail('misc does not say which slot starts (slot A %02x, slot B %02x); nothing was written. Run this with --select a, '
             'see that Fire OS starts, off the network, and then install' % flash.slots)
    elif starts == 'b' and flash.inside_b == SQUASHFS:
        fail('this Dot starts Fire OS from slot B, which is where TECHO5 goes; nothing was written. Fire OS has to '
             'start from slot A first (--select a, if the one in slot A is good). Keep it off the network there: the update '
             'blocker may be only in slot B')

    folder = os.path.join(a.backups, serial)
    step('copies to %s' % folder)
    boot_a, slot_a_before = fire_os_boot_a(folder, back_up(u, flash, folder, slot))
    if slot_a_before and slot == 'b':
        fail('TECHO5 is in slot A on this Dot, or a slot A install was started: install it again with --boot-slot a; '
             'nothing was written')

    boot = 'boot_' + slot
    step("this Dot's boot image")
    image_file = os.path.join(folder, 'techo5-%s-%s.img' % (BOARD, boot))
    build_boot_image(boot_a, inputs, a.mt8167, version, image_file, a.any_packages)
    if a.dry_run:
        print('\nDry run: checks, copies and boot image done, and nothing written on the Dot. Unplug it and plug it in '
              'again:\nit starts as before.')
        return

    lines = ['system_b is emptied and %s replaced. ' % boot + {
        UBIFS: 'The TECHO5 on this Dot goes, with its settings and Wi-Fi.', SQUASHFS: "They are Fire OS's spare copy."}.get(
            flash.inside_b, 'There is nothing whole in system_b now.')]
    wrong = copies_of_fire_os(folder, boot)[1]
    where = 'slot %s' % slot.upper()
    lines.append("--restore can put Fire OS back in %s, from the copies in %s." % (where, folder) if not wrong else
                 "--restore will not be able to put Fire OS back in %s: there is no whole copy of its %s." % (where, ' and '.join(wrong)))
    if slot == 'b':
        lines.append('Fire OS itself, in slot A, is not touched. Do not unplug the Dot until this says so.')
    else:
        lines.append('--boot-slot a: Fire OS DOES NOT START on this Dot again. Its boot_a is replaced; system_a stays, for the '
                     'driver and firmware TECHO5 takes from it. Do not unplug the Dot until this says so.')
    lines.append((WIRES if slot == 'b' else WIRES_A).replace('\n', '\n   '))
    confirm(a.force, lines)

    settings = [(STATE + '/name', name)]
    key = key_file = None
    if a.let_home_assistant_add:
        settings.append((STATE + '/' + LET_ADD_MARKER, ''))
    else:
        key, key_file = home_assistant_key(a, folder)
        settings.append((STATE + '/psk', key))
    if wifi:
        settings.append((MNT + '/techo5-linux/wifi.conf', wifi))
    if ssh_key:
        settings.append((STATE + '/ssh/authorized_keys', ssh_key + '\n'))

    errors = flash.flash_errors()
    if slot == 'b' and starts == 'b':
        step('back to slot A while slot B is written')
        flash.select('a')
    before = flash.hash('boot_a', 'boot_b', 'misc', 'system_a') if slot == 'b' else flash.hash('boot_a', 'misc', 'system_a')
    step('root filesystem into system_b')
    fill_system_b(u, flash, pieces, want, settings, a.work)
    flash.same(before)
    if slot == 'a':
        # From here on boot_a may be cut off half written: an install or --restore takes this copy, whatever it holds.
        mark_slot_a(folder, boot_a)
    step('boot image into ' + boot)
    flash.write_boot(image_file, boot)
    flash.same(before, but=(boot,))
    if flash.flash_errors() != errors:
        fail("the Dot's flash reported errors during the install (dmesg on the Dot has them)." +
             (' It still starts Fire OS' if slot == 'b' else ''))
    step('slot %s selected' % slot.upper())
    flash.select(slot, mark=True)
    flash.same(before, but=(boot, 'misc'))
    u.sh('rm -rf %s; sync' % TMP)
    shutil.rmtree(os.path.join(a.work, 'crumpet-pieces'), ignore_errors=True)

    print('\nInstalled. Unplug the Dot and plug it in again, with no button held.\n' + (WIRES if slot == 'b' else WIRES_A))
    healthy = None
    if known and not a.no_wait:
        check_serial_access(must=False)
        note('watching its first start on USB, which takes a few minutes; Ctrl-C stops only the watching')
        try:
            healthy = wait_healthy(serial)
        except KeyboardInterrupt:
            print()
    if healthy:
        print('\nDone: it is running TECHO5, and healthy.')
    elif healthy is False:
        fail("TECHO5 did not start, and the Dot is in its rescue: a root shell on the USB console, where\n"
             '   /data/techo5-linux/first-boot.log says why. ' + ('--select a goes back to Fire OS; keep that off the network'
                                                              if slot == 'b' else '--restore puts Fire OS back in slot A'))
    elif not a.no_wait:
        print('\nThis computer could not see how the first start went. That alone is not a failure: look for the Dot in\n'
              'Home Assistant in a few minutes.')
    if a.let_home_assistant_add:
        print(let_add_done(name))
    else:
        print("Home Assistant finds '%s' under Settings, Devices & services. When it asks for the key:\n\n    %s\n\n"
              '(also in %s)' % (name, key, key_file))
    if slot == 'b':
        print("Back to Fire OS at any time: this script with --select a, and --select b to return.\n"
              'It needs the USB wires on the board. ' + OFF_THE_NETWORK.replace('\n', ' ', 1))
    else:
        print('Fire OS does not start on this Dot any more. --restore puts it back in slot A, over the USB wires.')


if __name__ == '__main__':
    run_main(main)
