#!/usr/bin/env python3
"""Take an Echo 4th gen (laser) to TECHO5 Linux in slot B, keeping Fire OS in slot A.

    python3 tools/install-laser.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \\
        --rootfs build/techo5-laser-rootfs.tar.gz --dry-run
    python3 tools/install-laser.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \\
        --rootfs build/techo5-laser-rootfs.tar.gz --wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub

The Echo Dot 4th gen's installer (install-brownie.py) on the board its route comes from: Gamer92000's
firebreak reaches the Echo 4th gen's preloader, which opens MediaTek's legacy USB download (0e8d:2000) for
about a second at power-on, and RAM-boots firebreak's access loader, the stock U-Boot with its fastboot
gates patched and re-sealed, whose fastboot writes. Nothing of Fire OS needs rooting. Read
docs/install-laser.md first: it says how to bring out the board's USB.

What differs from the Echo Dot 4th gen's: no loader of ours is written. Slot B's stock U-Boot boots the
-recovery configuration of the boot image (its ramdisk, TECHO5's) whenever misc selects slot B and begins
with "boot-recovery", which it never clears (firebreak's misc_image(recovery=True), the way firebreak puts
TWRP there), so misc is written that way. The system image is ext4, the store has room for two root
filesystem slots on userdata, and there is no TECHO5-only step (the Echo 4th gen's root filesystem has
no techo5-only: its eMMC has none of the UBI volumes the Dot 4's tool writes).

What it does, stopping at the first thing not right:
  1. fetches the 8349 OTA through firebreak (its pinned download) and takes boot, uboot and system out of it,
     each checked against firebreak's hashes; nothing of Amazon's is redistributed: everything is built
     on this computer
  2. builds the access loader (firebreak's patch table, checked against the image that ran on a Laser),
     slot B's boot image (tools/linux/build-brownie-image.py --board laser) and the rescue payload for
     system_b, whose wpa_supplicant is --rootfs's; misc's block selecting slot B with its recovery
  3. waits for the preloader window (power the Echo on when asked), uploads the access loader into RAM,
     checks the unit's identity and partition sizes, and writes boot_b, system_b and, last, misc. Slot A,
     both U-Boots, the LK, the TEE and userdata are never written
  4. has the Echo power-cycled into the TECHO5 rescue and, over its USB console: Wi-Fi (the passphrase
     never leaves this computer), the Home Assistant key and name, an SSH key; then pushes the root
     filesystem (--rootfs, build-dot-rootfs.py --board laser's) into the store on userdata and reboots
     into it, waiting for a healthy boot

--dry-run does 1 and 2 and touches no unit. --select-a writes only misc's block selecting slot A (the way
back to Fire OS, as firebreak's `unlock --device laser --select-a` does).

misc is written whole, and what it held before is not saved here: the access loader's fastboot writes and
reports, and reads no partition back, so nothing on a stock Echo can be read before the first write. The
block written is empty but for the slot's selection. Where a copy of the Echo's misc from before exists
(firebreak's backup of it, or one read as root from /dev/mmcblk0p8), --select-a --misc <file> writes that
copy back instead, with slot A selected in it and every other byte as saved. Linux; Python 3, mksquashfs, cpio
and fastboot, run with firebreak's virtual environment (it re-runs itself under <firebreak>/.venv/bin/python).
"""
import argparse
import importlib.util
import os
import pathlib
import shutil
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from techo5lib import WIFI_FROM_HELP, take_wifi_from  # noqa: E402
from techo5lib import (CONSOLE_TECHO5, Console, ask_name, check_serial_access,  # noqa: E402
                       check_ssh_identity, fail, note, repo_root, run_main, step, valid_api_key)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# The Echo Dot 4th gen's installer: the RAM loader, the rescue's console steps and the checks before the
# unit is touched are the same on this board, given its Board.
ib = _load('install_brownie', os.path.join(HERE, 'install-brownie.py'))

BUILD = '8349'
# The unit, as its RAM loader reports it (partition-size:<name>): the sizes in firebreak's laser.PARTITIONS
# (the first unit's sysfs agrees, 2026-12-20), and misc as fastboot reports it (firebreak's docs/laser.md).
PARTITIONS = {'boot_b': 0x1000000, 'system_b': 0x3E800000, 'misc': 0x80000,
              'boot_a': 0x1000000, 'system_a': 0x3E800000, 'uboot_a': 0x100000, 'uboot_b': 0x100000}
WRITABLE = {'boot_b', 'system_b', 'misc'}
LASER = ib.Board('laser', PARTITIONS, WRITABLE, 'techo5-laser', 'Echo 4th gen', 'Echo')
# The unit's MT7663 driver and firmware and the HiFi DSP's firmware, from the OTA's system image: the
# Echo Dot 4th gen's names, at the same paths in the Echo 4th gen's ext4 system (read 2026-12-20).
SYSTEM_FILES = ib.SYSTEM_FILES


def firebreak_pins():
    """firebreak's Laser: the OTA download, the stock images' hashes, its loaders and misc block."""
    from firebreak import laser
    from firebreak.devices import laser as device
    return laser, device


def fetch_ota():
    """The 8349 OTA through firebreak, which downloads it from the address it pins into its cache once and
    checks it against its pinned sha256."""
    from firebreak import updates
    _, device = firebreak_pins()
    note('the %s OTA (%s), through firebreak\'s cache' % (BUILD, device.BUILDS[BUILD].name))
    return str(updates.download(build=BUILD, builds=device.BUILDS))


def stock_hashes():
    """What each image taken out of the OTA must hash to: firebreak's pins for the Laser."""
    _, device = firebreak_pins()
    return {'boot.img': device.BOOT[BUILD][1], 'uboot.img': device.NAND.stock['uboot_a'][1],
            'system.img': device.ROOTFS[BUILD][1]}


def extract(ota, img):
    """boot, uboot and system out of the OTA's payload.bin (laser_os.ota), each checked."""
    from laser_os import ota as laser_ota
    want = stock_hashes()
    os.makedirs(img, exist_ok=True)
    if all(os.path.exists(os.path.join(img, n)) and ib.sha_file(os.path.join(img, n)) == w for n, w in want.items()):
        return
    with zipfile.ZipFile(ota) as archive:
        laser_ota.extract_payload(archive=archive, wanted=('boot', 'uboot', 'system'), work=pathlib.Path(img))
    for name, w in want.items():
        ib.need_sha(os.path.join(img, name), w)


def unit_files(img, unit):
    """The unit folder build-brownie-image.py reads: boot.img and m0/ (modules/, firmware/) from the
    system image, which is ext4 on this board."""
    from firebreak import ext4
    with open(os.path.join(img, 'system.img'), 'rb') as f:
        tree = ext4.read(f.read())
    for kind, names in SYSTEM_FILES.items():
        d = os.path.join(unit, 'm0', kind)
        os.makedirs(d, exist_ok=True)
        for n in names:
            src = ('system/lib/modules/%s.ko' % n) if kind == 'modules' else ('system/vendor/firmware/%s' % n)
            with open(os.path.join(d, os.path.basename(src)), 'wb') as f:
                f.write(tree.at(src).content)
    shutil.copyfile(os.path.join(img, 'boot.img'), os.path.join(unit, 'boot.img'))


def access_loader(img):
    """firebreak's access loader for the Laser, built from the OTA's U-Boot by its patch table and
    re-sealed, and checked against the image that ran on a Laser (laser.LOADERS)."""
    from firebreak import cannoli_build
    laser, device = firebreak_pins()
    with open(os.path.join(img, 'uboot.img'), 'rb') as f:
        made = cannoli_build.loaders(f.read(), 0, nand=device.NAND)
    data = made['access']
    if ib.sha(data) != laser.LOADERS['access']:
        fail('the access loader came out as %s, not the image that ran on a Laser (%s)'
             % (ib.sha(data), laser.LOADERS['access']))
    return data


MISC_SIZE, SLOT_MAGIC_AT, SLOT_MAGIC, RECOVERY = 0x80000, 0x360, 0x42424100, b'boot-recovery'


def misc_slot(image):
    """The slot a misc image selects, 'a' or 'b', and whether it asks for that slot's recovery; None where
    it is not a misc of this board's size holding a slot record (the magic at 0x360, then 1, then 0xBE for
    the selected slot and 0xBF for the other at 0x365 for slot B and 0x366 for slot A)."""
    if len(image) != MISC_SIZE or int.from_bytes(image[SLOT_MAGIC_AT:SLOT_MAGIC_AT + 4], 'little') != SLOT_MAGIC \
            or image[0x364] != 1:
        return None
    slot = {(0xBE, 0xBF): 'b', (0xBF, 0xBE): 'a'}.get((image[0x365], image[0x366]))
    return slot and (slot, image.startswith(RECOVERY + b'\0'))


def misc_select(image, slot):
    """image, a whole misc, with slot selected and nothing else changed: slot B with its recovery asked
    for ("boot-recovery" at the start), which stock U-Boot boots and never clears, so slot B boots
    TECHO5's ramdisk on every power-on; slot A with that request taken out, so it boots Fire OS. Another
    command at the start (Fire OS's own, to its recovery) is left as it is for slot A."""
    block = bytearray(image)
    if slot == 'b':
        block[:32] = RECOVERY.ljust(32, b'\0')
    elif block.startswith(RECOVERY + b'\0'):
        block[:len(RECOVERY)] = bytes(len(RECOVERY))
    block[SLOT_MAGIC_AT:0x367] = SLOT_MAGIC.to_bytes(4, 'little') + b'\1' + (b'\xBE\xBF' if slot == 'b' else b'\xBF\xBE')
    return bytes(block)


def misc_block(slot):
    """A misc that is empty but for selecting slot a or b (misc_select): the bytes read from a unit's misc
    (tools/fixtures/laser-misc.json, which the tests hold this to)."""
    return misc_select(bytes(MISC_SIZE), slot)


def misc_image(slot):
    """misc_block(slot), and only where firebreak's own block (laser.misc_image, the way firebreak puts
    TWRP in slot B) is the same, byte for byte: a firebreak that has come to write misc another way stops
    the install here."""
    laser, _ = firebreak_pins()
    image = misc_block(slot)
    if laser.MISC_SIZE != MISC_SIZE or laser.SLOT_MAGIC != SLOT_MAGIC \
            or laser.misc_image(slot, recovery=slot == 'b') != image:
        fail('firebreak\'s misc block would not select slot %s as expected' % slot)
    return image


def saved_misc(path):
    """--misc's file for --select-a: a copy of this Echo's misc from before (firebreak's backup, or one read
    from /dev/mmcblk0p8), written back with slot A selected and every other byte of it as saved."""
    try:
        with open(path, 'rb') as f:
            image = f.read(MISC_SIZE + 1)
    except OSError as e:
        fail('--misc: %s' % e)
    if misc_slot(image) is None:
        fail('--misc: %s is not a copy of an Echo 4th gen\'s misc (0x%x bytes with its slot record at 0x%x)'
             % (path, MISC_SIZE, SLOT_MAGIC_AT))
    return misc_select(image, 'a')


def build(a, work):
    img, unit, out = (os.path.join(work, d) for d in ('img', 'unit', 'out'))
    os.makedirs(out, exist_ok=True)
    step('1. the %s OTA and its images' % BUILD)
    extract(fetch_ota(), img)
    images = {'access': os.path.join(out, 'access.img')}
    if a.select_a:
        step('2. the access loader and misc\'s slot A block')
        with open(images['access'], 'wb') as f:
            f.write(access_loader(img))
        images['misc_a'] = os.path.join(out, 'misc_a.img')
        with open(images['misc_a'], 'wb') as f:
            f.write(saved_misc(a.misc) if a.misc else misc_image('a'))
        return images
    step('2. the access loader, slot B\'s boot image and payload, misc')
    with open(images['access'], 'wb') as f:
        f.write(access_loader(img))
    unit_files(img, unit)
    builder = os.path.join(HERE, 'linux', 'build-brownie-image.py')
    images['boot_b'] = os.path.join(out, 'techo5-laser-boot_b.img')
    images['payload'] = os.path.join(out, 'techo5-laser-payload.sqfs')
    wpa = ib.payload_wpa_supplicant(a, out, LASER)
    payload = ['--payload', images['payload']] + (['--wpa-supplicant', wpa] if wpa else [])
    for args in (['-o', images['boot_b']], payload):
        r = subprocess.run([sys.executable, builder, '--board', 'laser', '--unit', unit, '--release', 'install-laser']
                           + args)
        if r.returncode:
            fail('build-brownie-image.py --board laser failed')
    for slot in 'ab':
        images['misc_' + slot] = os.path.join(out, 'misc_%s.img' % slot)
        with open(images['misc_' + slot], 'wb') as f:
            f.write(misc_image(slot))
    for k, p in sorted(images.items()):
        note('%-8s %s %s' % (k, ib.sha_file(p)[:16], os.path.basename(p)))
    return images


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--firebreak', required=True, help="a firebreak checkout (Gamer92000's, with the laser route), uv synced")
    ap.add_argument('--laser-os-builder', required=True, help="a laser-os-builder checkout (Gamer92000's)")
    ap.add_argument('--rootfs', help="build-dot-rootfs.py --board laser's tarball (needed unless --dry-run or --select-a)")
    ap.add_argument('--wpa-supplicant', help="the patched wpa_supplicant for the rescue's Wi-Fi (default: the one "
                    "in --rootfs, else build/wpa_supplicant/wpa_supplicant from build-wpa-supplicant.sh)")
    ap.add_argument('--work', default=os.path.join(repo_root(), 'laser-work'), help='where the built images go')
    ap.add_argument('--name', help='the name Home Assistant shows (default: asked, "Echo")')
    ap.add_argument('--wifi', help="the Wi-Fi network's name; its passphrase is asked for (default: the one the rescue already has)")
    ap.add_argument('--wifi-from', metavar='ADDRESS', help=WIFI_FROM_HELP)
    ap.add_argument('--key-file', help="a Home Assistant key to use (32 bytes of base64); default: the Echo's own, else a new one")
    ap.add_argument('--ssh-key', help='an SSH public key allowed in as root; its private key pushes the root filesystem')
    ap.add_argument('--identity', help='the private key for the push (default: --ssh-key without .pub)')
    ap.add_argument('--dry-run', action='store_true', help='build everything, touch no unit')
    ap.add_argument('--select-a', action='store_true', help="write misc's slot A block only: back to Fire OS")
    ap.add_argument('--misc', help="with --select-a: a saved copy of this Echo's misc to put back, slot A selected in it")
    a = ap.parse_args()
    if a.misc and not a.select_a:
        fail('--misc goes with --select-a')
    a.work = os.path.abspath(a.work)
    # Always firebreak's own environment, so another firebreak installed elsewhere is never the one used.
    venv = os.path.join(os.path.abspath(a.firebreak), '.venv')
    py = os.path.join(venv, 'bin', 'python')
    if os.path.realpath(sys.prefix) != os.path.realpath(venv):
        if os.environ.get('TECHO5_LASER_REEXEC') or not os.path.exists(py):
            fail('run with firebreak\'s environment (%s); `uv sync` in the firebreak checkout first' % py)
        os.environ['TECHO5_LASER_REEXEC'] = '1'
        os.execv(py, [py, os.path.abspath(__file__)] + sys.argv[1:])
    sys.path.insert(0, os.path.abspath(a.laser_os_builder))
    try:
        import firebreak  # noqa: F401
        import laser_os  # noqa: F401
        firebreak_pins()
    except ImportError as e:
        fail('firebreak or laser-os-builder could not be loaded (%s)' % e)
    for exe in ('fastboot',) if a.select_a else ('mksquashfs', 'cpio', 'fastboot'):
        if not shutil.which(exe):
            fail('%s is not installed' % exe)
    # Everything the install needs from you is checked here, before the Echo is touched.
    if a.rootfs:
        err = ib.load_push().board_error(a.rootfs, 'laser') if os.path.isfile(a.rootfs) else 'no ' + a.rootfs
        if err:
            fail('--rootfs: ' + err)
    install = not (a.dry_run or a.select_a)
    pub = name = None
    if install:
        if not a.rootfs:
            fail('--rootfs: build-dot-rootfs.py --board laser\'s tarball is needed')
        if not a.ssh_key:
            fail('--ssh-key is needed: the root filesystem goes over SSH to the rescue')
        pub = ib.read_pubkey(a.ssh_key)
        ib.check_ssh_key_fits(pub, LASER)
        a.identity = os.path.expanduser(a.identity or (a.ssh_key[:-4] if a.ssh_key.endswith('.pub') else ''))
        if not a.identity or not os.path.isfile(a.identity):
            fail('the private key for the push was not found; give --identity')
        check_ssh_identity(a.identity, pub)
        take_wifi_from(a)
        if a.key_file and os.path.exists(a.key_file):
            with open(a.key_file) as f:
                if not valid_api_key(f.read().strip()):
                    fail('%s is not 32 bytes of base64' % a.key_file)
        name = ask_name(a.name, 'Echo')
        if ib.CONTROL.search(name):
            fail('the name cannot hold control characters')
        check_serial_access()
    os.makedirs(a.work, exist_ok=True)
    images = build(a, a.work)
    if a.dry_run:
        step('dry run: built in %s; no unit touched' % a.work)
        return
    loader = ib.RamLoader(LASER)
    step('3. slot B, through the preloader\'s USB window' if install else '3. misc, through the preloader\'s USB window')
    loader.load(images['access'])
    if a.select_a:
        loader.flash('misc', images['misc_a'])
        step('slot A selected: power-cycle the Echo and it boots Fire OS')
        return
    loader.flash('boot_b', images['boot_b'])
    loader.flash('system_b', images['payload'])
    loader.flash('misc', images['misc_b'])
    step('4. the rescue, the root filesystem, Home Assistant')
    console = Console(loader.serial, CONSOLE_TECHO5)
    ip, key, known = ib.rescue_setup(a, loader.serial, console, pub, name, LASER)
    # --only, as on the Dot 4: from the rescue, the store's slots emptied and this one put in, so a
    # reinstall replaces what was there.
    push = [sys.executable, os.path.join(HERE, 'linux', 'push-brownie-rootfs.py'), '--board', 'laser', '--only',
            '--installer', '--host', ip, '-i', a.identity, '--known-hosts', known, a.rootfs]
    if subprocess.run(push).returncode:
        fail('pushing the root filesystem failed; the rescue is still up at %s' % ip)
    console.run('sync; reboot', 5)
    keep = a.key_file or os.path.join(a.work, 'techo5-%s-assistant.key' % loader.serial)
    if not ib.wait_healthy(console, LASER):
        fail('the root filesystem did not report healthy in 5 minutes. The unit falls back to the rescue on '
             'its own; its USB console and /data/techo5-linux/*.log say why. The key is in %s.' % keep)
    ip = ib.address(console.run(ib.ADDRESS, 10)) or ip
    step('done: healthy at %s' % ip)
    print('   Add it to Home Assistant: Settings > Devices & services > ESPHome, host %s, port 6053,\n'
          '   with the encryption key in %s. It is "%s" there.' % (ip, keep, name))


if __name__ == '__main__':
    run_main(main)
