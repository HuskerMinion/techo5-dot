#!/usr/bin/env python3
"""Install TECHO5 on an Echo 3rd gen (R9P2A5, pascal), in one run.

    python3 tools/install-pascal.py --mt8167 <folder>              install; asks for a name and the Wi-Fi
    python3 tools/install-pascal.py --mt8167 <folder> --dry-run    everything but the writing
    python3 tools/install-pascal.py --mt8167 <folder> --select a   back to Fire OS (b: to TECHO5 again)
    python3 tools/install-pascal.py --mt8167 <folder> --restore    slot B as it was before TECHO5

<folder> is the echo-mt8167-installer (https://github.com/Devily0204/echo-mt8167-installer) the Echo was unlocked
with. This uses its rescue system, which runs from the Echo's memory, and its tools for this Echo's flash; the Echo
stays wired to the computer as for the unlock. Keep the full backup that project makes: this script copies only what
it replaces.

What it does, stopping at the first thing that is not right:

  1. checks this computer's side and asks its questions: name, Wi-Fi network, passphrase
  2. gets the release, checks its signature, and that it was made for this Echo too
  3. starts the rescue system in the Echo's memory, from fastboot (nothing is written)
  4. checks the Echo: board, loader, that its boot slots are enlarged, flash layout, bad blocks, what is in each slot
     and which one starts
  5. copies to backups/<serial>/ what it will replace, each copy checked against the Echo
  6. builds this Echo's boot image (tools/linux/build-pascal-image.py)
  7. after asking once, empties system_b, puts the root filesystem in it and reads every file back
  8. writes boot_b and reads it back
  9. selects slot B, last of all: until then the Echo starts Fire OS as before
 10. waits on the Echo's USB console for a healthy start

It writes system_b, boot_b and the slot record in misc, and nothing else. An Echo that has TECHO5 already is installed
afresh: its settings, Wi-Fi and Home Assistant key are erased (the key is kept when backups/<serial>/home-assistant.key
is there).

This Echo has the storage of the 2019 Echo Dot 3, so the work is install-crumpet.py's, with what differs in here.
Linux; not tried on Windows or macOS.
"""
import argparse
import importlib.util
import os
import re
import struct
import subprocess
import sys
import types
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from techo5lib import fail, hash_file, repo_root, run_main  # noqa: E402

_spec = importlib.util.spec_from_file_location('install_crumpet_for_pascal', os.path.join(HERE, 'install-crumpet.py'))
ic = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ic)

BOARD = 'pascal'
# The flash is addressed in pages of 4096 bytes. Where the two boot slots are once the unlock has enlarged them.
WIDE = {'boot_a': (0x1300, 0x52ff), 'boot_b': (0x2740, 0x673f)}
GPT_AT, GPT_BYTES = 0x3000, 0x8000
# The name the loader finds the image by, where doebrite_bootchain puts it, and where the kernel and ramdisk start.
SLOT_NAME_AT, PAYLOAD_AT, STAGING = 0x1800, 0x100000, 0x45000000


class Run:
    """What this run knows that install-crumpet.py's functions are not handed."""
    args = None
    lk = None
    python = None
    own_words = ()


# ------------------------------------------------------------------------------------------ what it says

WORDS = (('an Echo Dot 3rd gen of 2019 without a clock', 'an Echo 3rd gen'), ('the 2019 refresh', 'the Echo 3rd gen'),
         ('--board donut', '--board pascal'), ('TECHO5 Dot ', 'TECHO5 '), ('Echo Dot', 'Echo'))


def words(text):
    """install-crumpet.py's messages, about an Echo. The names and folders the person gave stay as they are."""
    text, kept = str(text), sorted({w for w in Run.own_words if w and 'Dot' in w}, key=len, reverse=True)
    for n, w in enumerate(kept):
        text = text.replace(w, '\0%d\0' % n)
    for a, b in WORDS:
        text = text.replace(a, b)
    text = re.sub(r'\bDot(s?)\b', r'Echo\1', text)
    for n, w in enumerate(kept):
        text = text.replace('\0%d\0' % n, w)
    return text


class Parser(argparse.ArgumentParser):
    def add_argument(self, *names, **kw):
        if names[:1] == ('--boot-slot',):
            kw['help'] = argparse.SUPPRESS  # never tried here: slot A stays Fire OS's
        elif isinstance(kw.get('help'), str) and kw['help'] != argparse.SUPPRESS:
            kw['help'] = words(kw['help'])
        return super().add_argument(*names, **kw)

    def parse_args(self, *args, **kw):
        a = super().parse_args(*args, **kw)
        if a.boot_slot == 'a':
            fail('this Echo takes TECHO5 in slot B only')
        Run.args = a
        Run.own_words = [v for v in vars(a).values() if isinstance(v, str)]
        return a


def ask_name(given, default):
    name = _ask_name(given, 'Echo')
    Run.own_words.append(name)
    return name


# ------------------------------------------------------------------------------------------ this Echo

def enlarged(table):
    """Whether the partition table (the start of brhgptpl_0) is whole and has both boot slots enlarged, as the unlock
    leaves them: an image of TECHO5's in an ordinary slot does not start."""
    head = table[GPT_AT:GPT_AT + 92]
    if head[:8] != b'EFI PART':
        return False
    size, crc = struct.unpack_from('<2I', head, 12)
    at, count, stride, entries_crc = struct.unpack_from('<Q3I', head, 72)
    at = 0x2000 + at * 4096
    entries = table[at:at + count * stride]
    if not 92 <= size <= 4096 or stride != 128 or len(entries) != count * stride:
        return False
    whole = bytearray(table[GPT_AT:GPT_AT + size])
    whole[16:20] = bytes(4)
    if zlib.crc32(whole) != crc or zlib.crc32(entries) != entries_crc:
        return False
    found = {}
    for n in range(count):
        e = entries[n * stride:(n + 1) * stride]
        name = e[56:128].decode('utf-16le', 'replace').split('\0')[0]
        if name in WIDE:
            found[name] = struct.unpack_from('<2Q', e, 32)
    return found == WIDE


def is_techo5_boot(image):
    """Whether a copy of a boot slot is one build-pascal-image.py made: by the name in its ramdisk, which the kernel
    options say the place of."""
    m = re.search(rb'initrd=0x([0-9a-f]+),0x([0-9a-f]+)', image[:2048])
    if image[:8] != b'ANDROID!' or image[SLOT_NAME_AT:SLOT_NAME_AT + 7] != b'boot_b\0' or not m:
        return False
    at, size = PAYLOAD_AT + int(m[1], 16) - STAGING, int(m[2], 16)
    try:
        return at > 0 and b'techo5-crumpet rescue' in zlib.decompress(image[at:at + size], 31)
    except zlib.error:
        return False


# The rescue that mounts nothing makes no device files for the volumes either. They are in its memory, not the flash.
NODES = ('for d in /sys/class/ubi/ubi*_*; do case $(cat $d/name) in system_a|system_b) ;; *) continue ;; esac; '
         'n=/dev/ubi${d##*/ubi}; [ -e $n ] || { m=$(cat $d/dev); mknod -m 600 $n c ${m%:*} ${m#*:}; } || exit 1; done')


class Rescue(ic.Rescue):
    def sh(self, command, wait=60):
        out = super().sh(command, wait)
        if command.endswith(' attach userdata'):
            super().sh(NODES)
        return out


class Flash(ic.Flash):
    def check_unlock(self):
        first = '/dev/mtd/' + self.parts['brhgptpl_0']
        if not enlarged(bytes.fromhex(ic.u_hex(self.read(first, 4096, GPT_BYTES // 4096, 'od -An -v -tx1')))):
            fail("echo-mt8167-installer's unlock is not on this Echo (its boot slots are not enlarged), and without it slot B "
                 "would not start. Nothing was written. Run that project's unlock first; an update of Amazon's can take it "
                 'off again')
        self.copy_loader()
        ic.note('unlocked')

    def copy_loader(self):
        """The unit's own loader, which its boot image is made for. Each slot starts its own, so both have to be the same."""
        found = dict(re.findall(r'^(mtd\d+): \S+ \S+ "(lk_[ab])"$', self.u.sh('cat /proc/mtd'), re.M))
        devs = {name: '/dev/mtd/' + dev for dev, name in found.items()}
        if set(devs) != {'lk_a', 'lk_b'}:
            fail('this Echo has no lk_a and lk_b partitions; nothing was written')
        sums = {n: self.read(d, ic.ERASE, 6, 'sha256sum').split(' ')[0] for n, d in devs.items()}
        if sums['lk_a'] != sums['lk_b']:
            fail("this Echo's two loaders are not the same one. Going back to Fire OS or on to TECHO5 was only tried with the "
                 'same in both; nothing was written')
        os.makedirs(Run.args.work, exist_ok=True)
        Run.lk = os.path.join(Run.args.work, 'pascal-lk_b.img')
        self.u.get('dd if=%s bs=%d count=6 2>/dev/null' % (devs['lk_b'], ic.ERASE), Run.lk, 6 * ic.ERASE, sums['lk_b'])

    def write_boot(self, image, part='boot_b'):
        if part != 'boot_b':
            fail('%s is not for this script to write' % part)
        super().write_boot(image, part)


def unlock_tools(folder):
    out = _unlock_tools(folder)
    folder = os.path.abspath(os.path.expanduser(folder))
    for f, text in (('tools/doebrite_bootchain.py', b'"pascal"'), ('donor-cache/zImage-dtb', b'')):
        try:
            with open(os.path.join(folder, f), 'rb') as file:
                there = text in file.read()
        except OSError:
            there = False
        if not there:
            fail('%s has no %s for this Echo: this needs a version of echo-mt8167-installer that supports the Echo 3rd gen, and the '
                 'folder this Echo was unlocked with' % (folder, f))
    return out


def build_boot_image(boot_a, inputs, mt8167, version, out, any_packages=False):
    """boot_a is not used: see build-pascal-image.py for the kernel."""
    cmd = [ic.usb_python(mt8167, Run.args.python), os.path.join(repo_root(), 'tools', 'linux', 'build-pascal-image.py'),
           '--mt8167', mt8167, '--lk', Run.lk, '--inputs', inputs, '-o', out, '--release', version or 'own build']
    # A release's packages are vouched for by its signature, whatever list this copy of the tools has.
    if version or any_packages:
        cmd.append('--any-packages')
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
    said = r.stdout.decode('utf-8', 'replace').strip()
    os.remove(Run.lk)
    if r.returncode != 0:
        fail("this Echo's boot image could not be built, and nothing was written: %s" % said[-600:])
    with open(out, 'rb') as f:
        if not is_techo5_boot(f.read()):
            fail('the boot image does not read back as it was made; nothing was written')
    ic.note('boot image made for this Echo: %d bytes, sha256 %s' % (os.path.getsize(out), hash_file(out)[:16]))


# ------------------------------------------------------------------------------------------ install-crumpet.py, for this Echo

_ask_name, _unlock_tools = ic.ask_name, ic.unlock_tools


def _telling(function):
    return lambda text, *args, **kw: function(words(text), *args, **kw)


ic.__doc__ = __doc__
ic.BOARD, ic.BOARD_MARK, ic.RESCUE_IMAGE, ic.READONLY_TOO = BOARD, 'etc/techo5/boards/' + BOARD, BOARD + '-recovery-ro', True
ic.RELEASE_BOARD = BOARD
ic.Rescue, ic.Flash, ic.ask_name = Rescue, Flash, ask_name
ic.unlock_tools, ic.build_boot_image, ic.is_techo5_boot = unlock_tools, build_boot_image, is_techo5_boot
ic.argparse = types.SimpleNamespace(ArgumentParser=Parser, RawDescriptionHelpFormatter=argparse.RawDescriptionHelpFormatter)
ic.fail, ic.note, ic.step = (_telling(f) for f in (ic.fail, ic.note, ic.step))
_confirm, _wait_for = ic.confirm, ic.wait_for
ic.confirm = lambda force, lines, *args: _confirm(force, [words(x) for x in lines], *args)
ic.wait_for = lambda what, *args, **kw: _wait_for(words(what), *args, **kw)
ic.print = lambda *args, **kw: print(*(words(x) for x in args), **kw)


def main():
    try:
        return ic.main()
    finally:
        # The Echo's loader is Amazon's, and only the boot image needs it: no copy stays, however a run ends.
        if Run.lk and os.path.exists(Run.lk):
            os.remove(Run.lk)


if __name__ == '__main__':
    run_main(main)
