#!/usr/bin/env python3
"""Install TECHO5 on an Echo Dot 3rd gen with clock (2019, 36EBT3, doebrite), in one run.

    python3 tools/install-doebrite.py --mt8167 <folder> --rootfs <file> --inputs <folder> --dry-run   everything but the writing
    python3 tools/install-doebrite.py --mt8167 <folder> --rootfs <file> --inputs <folder>             install
    python3 tools/install-doebrite.py --mt8167 <folder> --select a   back to Fire OS (b: to TECHO5 again)
    python3 tools/install-doebrite.py --mt8167 <folder> --restore    slot B as it was before TECHO5

<folder> is the echo-mt8167-installer (https://github.com/Devily0204/echo-mt8167-installer) the Dot was unlocked
with. No TECHO5 release is made for this Dot yet, so --rootfs and --inputs name your own (docs/install-doebrite.md).

This is install-crumpet.py, for the 2019 Dot without a clock, with what differs on this one in its place:

  - the unlock leaves the loader as Amazon made it and makes the boot slots larger in the partition table, so that is
    what is looked for before anything is written
  - the boot image goes in the container the unlock starts (tools/linux/build-doebrite-image.py)
  - TECHO5 goes in slot B only: --boot-slot a is refused

Everything else, and the order it is done in, is as that script says.
"""
import importlib.util
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# A copy of its own, so that nothing set here reaches install-crumpet.py.
base = load('install_crumpet_for_doebrite', os.path.join(HERE, 'install-crumpet.py'))
image = load('build_doebrite_image', os.path.join(HERE, 'linux', 'build-doebrite-image.py'))
fail, note = base.fail, base.note

BOARD = 'doebrite'
LK_BYTES = 0x180000


class Unlock:
    """The unlock project's side: its module, a Python that has what it needs, and the Dot's loader once read."""
    chain = folder = python = lk = None


def keystone_python(folder, given=None):
    venv = os.path.join(os.path.expanduser(folder), '.venv')
    tried = ([given] if given else []) + [os.path.join(venv, 'bin', 'python'), os.path.join(venv, 'Scripts', 'python.exe'),
                                          sys.executable]
    for py in tried:
        try:
            if subprocess.run([py, '-c', 'import keystone'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                return py
        except OSError:
            continue
    fail('no Python with keystone (tried %s): run echo-mt8167-installer once, which makes its own, or name one with '
         '--python' % ', '.join(tried))


crumpet_unlock_tools = base.unlock_tools


def unlock_tools(folder):
    out = crumpet_unlock_tools(folder)
    try:
        Unlock.chain, Unlock.folder = image.bootchain(folder), folder
    except SystemExit as e:
        fail(str(e))
    return out


def made_for_this_dot(rootfs, what):
    # Only an install asks this, and before the Dot is touched: the time to say what the boot image will want.
    Unlock.python = keystone_python(Unlock.folder, option('--python'))
    if base.tar_read(rootfs, base.BOARD_MARK) is None:
        fail('%s was not made for this Dot: its root filesystem has no /%s. TECHO5 has no release for the Dot 3rd gen with '
             'clock yet: give your own with --rootfs and --inputs (docs/install-doebrite.md)' % (what, base.BOARD_MARK))


class Flash(base.Flash):
    def check_unlock(self):
        """Stops unless the unlock is in the flash: the larger boot slots in the partition table, which this rescue
        system has also started with, both slots marked as ones that work, and the loader the boot image is made for."""
        chain, at = Unlock.chain, {}
        for line in self.u.sh('cat /proc/mtd').splitlines():
            m = re.match(r'(mtd\d+): ([0-9a-f]+) [0-9a-f]+ "(brhgptpl_0|lk_a|lk_b|boot_a|boot_b)"$', line)
            if m:
                at[m[3]] = (m[1], int(m[2], 16))
        if at.get('brhgptpl_0', (0, 0))[1] != base.ERASE or any(at.get(n, (0, 0))[1] != LK_BYTES for n in ('lk_a', 'lk_b')):
            fail("this Dot's loader partitions are not where this script knows them; nothing was written")
        table = self.pull(at['brhgptpl_0'][0], 1, 'brhgptpl_0')
        try:
            unlocked = chain.is_gpt_64m(table)
            state = chain.classify_boot_slot_safety(table, self.u.sh)
        except ValueError as e:
            fail("this Dot's partition table is not one echo-mt8167-installer knows (%s); nothing was written" % e)
        if state != 'independent' or unlocked and any(at[n][1] != chain.BOOT_SLOT_CHAINB_SIZE for n in ('boot_a', 'boot_b')):
            fail('the unlock was changed since this rescue system started, or is an old one where both boot slots are the same '
                 'flash. Nothing was written. Unplug the Dot, plug it in again and run this again; if it says the same, run '
                 "echo-mt8167-installer's option 2 first")
        if not unlocked:
            fail("echo-mt8167-installer's unlock is not on this Dot (the boot slots have Amazon's size), and without it slot B "
                 "would not start. Nothing was written. Run that project's option 2 first; an update of Amazon's can take "
                 'it off again')
        if any(s >> 4 != base.WORKS for s in self.slots):
            # The unlock marks both. Fire OS marks its own again once it is up, and slot B gets the mark when it is
            # selected, so this is not in the way: it says that something wrote misc since.
            note('not both slots are marked as ones that work, as the unlock left them (slot A %02x, slot B %02x)' % self.slots)
        loaders = [self.pull(at[n][0], LK_BYTES // base.ERASE, n) for n in ('lk_a', 'lk_b')]
        for name, lk in zip(('lk_a', 'lk_b'), loaders):
            try:
                chain.validate_lk(lk)
            except ValueError as e:
                fail("this Dot's loader is not the one echo-mt8167-installer's boot images are made for (%s: %s); nothing was "
                     'written' % (name, e))
        Unlock.lk = loaders[0]
        note('unlocked')

    def pull(self, mtd, blocks, name):
        """A small partition's bytes, checked against the Dot."""
        dev = '/dev/mtd/' + mtd
        want = self.read(dev, base.ERASE, blocks, 'sha256sum').split(' ')[0]
        local = os.path.join(self.work, '%s-%d.bin' % (name, os.getpid()))
        os.makedirs(self.work, exist_ok=True)
        self.u.get('dd if=%s bs=%d count=%d 2>/dev/null' % (dev, base.ERASE, blocks), local, blocks * base.ERASE, want)
        try:
            with open(local, 'rb') as f:
                return f.read()
        finally:
            os.remove(local)

    work = base.default_dir('TECHO5_WORK', 'build')


def build_boot_image(boot_a, inputs, mt8167, version, out, any_packages=False):
    lk = out + '.lk'
    with open(lk, 'wb') as f:
        f.write(Unlock.lk)
    cmd = [Unlock.python, os.path.join(HERE, 'linux', 'build-doebrite-image.py'), '--boot', boot_a, '--lk', lk,
           '--mt8167', mt8167, '--slot', 'b', '--inputs', inputs, '-o', out, '--release', version or 'own build']
    if version or any_packages:
        cmd.append('--any-packages')
    try:
        r = subprocess.run(cmd, env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    finally:
        os.remove(lk)
    if r.returncode != 0:
        fail("this Dot's boot image could not be built, and nothing was written: %s"
             % r.stdout.decode('utf-8', 'replace').strip()[-600:])
    note("boot image from this Dot's own kernel, in the container its loader starts: %d bytes" % os.path.getsize(out))


crumpet_is_techo5_boot = base.is_techo5_boot


def is_techo5_boot(data):
    """Whether a copy of a boot slot is one build-doebrite-image.py made: by the name in its ramdisk."""
    if not image.is_wrapped(data):
        return crumpet_is_techo5_boot(data)
    found = image.wrapped_ramdisk(data)
    try:
        return bool(found) and b'techo5-crumpet' in base.zlib.decompress(found[1], 31)
    except base.zlib.error:
        return False


def crumpet_fail(message):
    """install-crumpet.py's own words for a wrong Dot name the one it is for."""
    fail(message.replace('this is not an Echo Dot 3rd gen of 2019 without a clock', 'this is not an Echo Dot 3rd gen with clock'))


base.__doc__ = __doc__
base.BOARD, base.BOARD_MARK, base.RESCUE_IMAGE = BOARD, 'etc/techo5/boards/' + BOARD, BOARD + '-recovery'
base.fail = crumpet_fail
base.unlock_tools, base.made_for_this_dot, base.Flash = unlock_tools, made_for_this_dot, Flash
base.build_boot_image, base.is_techo5_boot = build_boot_image, is_techo5_boot


crumpet_main = base.main


def option(name):
    """An option's value on the command line, before install-crumpet.py's own parser reads it."""
    for i, arg in enumerate(sys.argv):
        if arg == name and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
        if arg.startswith(name + '='):
            return arg[len(name) + 1:]
    return None


def main():
    # As argparse takes it: any start of the name that only this option has.
    if any(re.match(r'--boot(-(s(l(ot?)?)?)?)?(=|$)', arg) for arg in sys.argv[1:]):
        fail('--boot-slot is not for the Dot with clock: TECHO5 goes in slot B, and Fire OS stays in slot A')
    Flash.work = option('--work') or base.default_dir('TECHO5_WORK', 'build')
    crumpet_main()


if __name__ == '__main__':
    base.run_main(main)
