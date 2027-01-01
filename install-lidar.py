#!/usr/bin/env python3
"""Put TECHO5 on an unlocked Echo Plus 2nd gen (lidar), keeping Fire OS in slot A, or go back to Fire OS.

    python3 tools/install-lidar.py --unlock-kit ../echo-plus-2-bootchain-v0.2.1 --wifi "My network"
    python3 tools/install-lidar.py --boot-a my-boot_a.bin --wifi "My network"
    python3 tools/install-lidar.py --restore

Windows, Linux and macOS alike; needs Python 3 and fastboot. The Echo must already be unlocked with
davidwatters/echo-plus-2-unlock v0.2.1 and have its USB pads wired up. Read docs/install-lidar.md first.

What it does, stopping at the first thing not right:
  1. gets the release's U-Boot and system image, checked against its signed manifest, and asks for Wi-Fi
  2. makes sure it has a checked copy of this Echo's own boot_a, the way back to Fire OS. Kaeru's fastboot
     cannot read a partition, so --unlock-kit reads it over the chip's USB recovery mode (BROM) with the
     unlock kit's own reader; --boot-a takes a copy made earlier
  3. from Kaeru's fastboot: U-Boot to boot_a
  4. from U-Boot's fastboot: checks that Fire OS is in slot A with the files TECHO5 reads from it, then
     the system image to system_b, and U-Boot's setting that slot B is the one to start
  5. over the Echo's USB console: Wi-Fi, the name, the Home Assistant key, and an SSH key when given

It flashes boot_a and system_b and nothing else. U-Boot keeps its own settings at the end of misc, in a
part Fire OS does not use, and step 4 saves them there. Run it again after any interruption: it goes on
from what is already there.

--restore writes the copy of boot_a back. That worked on the one Echo it was tried on.
"""
import argparse
import gzip
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from techo5lib import WIFI_FROM_HELP, take_wifi_from  # noqa: E402
from techo5lib import (CONSOLE_TECHO5, Console, Release, ask, ask_name, ask_wifi, check_serial_access,  # noqa: E402
                       confirm, console_exchange, ConsoleGone, Fail, fail, hash_file, interactive, IS_MACOS,
                       list_consoles, need, new_api_key, note, repo_root, run_main, serial_access_problems, step,
                       tool, valid_api_key, wifi_conf, write_private)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# The Echo Dot 4th gen's installer, for its steps on a TECHO5 console: they are the same here.
ib = _load('install_brownie', os.path.join(HERE, 'install-brownie.py'))
STATE = ib.STATE
LIDAR = ib.Board('lidar', {}, set(), 'techo5-lidar', 'Echo Plus 2nd gen', 'Echo')

REPO = 'HuskerMinion/techo5-dot'
UBOOT_ASSET = 'techo5-lidar-uboot-%s.img'
SYSTEM_ASSET = 'techo5-lidar-system-%s.ext4.gz'
KIT_VERSION = '0.2.1'

WRITABLE = ('boot_a', 'system_b')
SECTOR = 512
CHUNK = 64  # sectors in one of the DA's multi-block reads; more than that stops answering on this DA
MAX_REATTACH = 6  # times the reader may be loaded again in one run, the loads that fail included
MTK_HEADER = bytes.fromhex('88168858')  # 512 bytes that MediaTek puts before a kernel or ramdisk
BOOT_SIZE = 32768 * SECTOR  # boot_a, from the partition table of the unit this was made on
# Partitions as (first sector, sectors), for telling a lidar from another board: the first two are what the
# unlock kit itself insists on, the others were read from one unit.
LAYOUT = {'tee1': (8192, 10240), 'expdb': (30720, 20480), 'boot_a': (84992, 32768), 'misc': (51200, 1024)}

# LK's slot record, at 0x360 of misc: this magic, a version, then a byte each for slots a and b (4 bits of
# priority, 3 of tries, 1 for a good start). Read out of the lidar LK the unlock installs.
SLOT_AT, SLOT_MAGIC = 0x360, bytes.fromhex('00414242')

# What TECHO5 copies out of Fire OS at every start (rootfs-lidar's boot.sh) and has no Wi-Fi without.
FIRMWARE = '/system/vendor/firmware'
FIRE_OS_FILES = ('WIFI_RAM_CODE_MT7668.bin', 'EEPROM_MT7668.bin')

# Every command U-Boot is ever given over fastboot (`oem run:`). At most 56 characters each, since an older
# fastboot refuses a longer one. The tmp_ variables are gone again before saveenv.
IS_LIDAR = 'test "$fdtfile" = mediatek/mt8516-amazon-lidar.dtb'
FIND_SYSTEM_A = 'part number mmc 0 system_a tmp_a'
FIND_SYSTEM_B = 'part number mmc 0 system_b tmp_b'
FIND_MISC = 'part start mmc 0 misc tmp_m'
SET_FIRMWARE = 'setenv tmp_d ' + FIRMWARE
HAS_FILE = tuple('size mmc 0:$tmp_a $tmp_d/' + f for f in FIRE_OS_FILES)
HAS_BOOT = 'size mmc 0:$tmp_b /boot/extlinux/extlinux.conf'
READ_RECORD = ('mmc dev 0', 'mmc read 0x44000000 $tmp_m 2')
SHOW_RECORD = 'md.b 0x44000360 8'
# Its settings from new, so nothing of an earlier install or a half-done update stays, then system_b to start.
# saveenv matters even so: TECHO5's updates need a saved copy.
SELECT_B = ('env default -a', 'setenv lidar_slot b', 'saveenv')
UBOOT_COMMANDS = frozenset((IS_LIDAR, FIND_SYSTEM_A, FIND_SYSTEM_B, FIND_MISC, SET_FIRMWARE, HAS_BOOT, SHOW_RECORD)
                           + HAS_FILE + READ_RECORD + SELECT_B)

# What a fastboot says that has no serial number of its own.
NO_SERIAL = ('0123456789ABCDEF', '0123456789abcdef')

KAERU_HOW = ('Unplug the Echo\'s power. Hold the Action button (the one with the dot), plug the power in, and keep\n'
             '   holding for about 15 seconds, until the ring is green.')
UBOOT_HOW = ('Unplug the Echo\'s power. Hold Volume Up, plug the power in, and keep holding for about 20 seconds.')
UDEV_HOW = ('This user may not open the Echo\'s USB. Add the udev rules from docs/install-lidar.md, step 2, then unplug '
            'the USB cable and plug it back in.')


# ------------------------------------------------------------------------------------------ boot images

def boot_image(data):
    """An Android boot image as this board's LK takes it: (the unpacked kernel, what follows it in the kernel
    part, the byte ranges the gzip checksums vouch for). Fails on one that is damaged or cut short."""
    if len(data) < 2048 or data[:8] != b'ANDROID!':
        fail('it is not an Android boot image')
    ksize, _, rsize, _, _, _, _, page = struct.unpack_from('<8I', data, 8)
    if page != 2048 or not ksize:
        fail('it is not a boot image of this Echo (page size %d)' % page)
    ramdisk = page + -(-ksize // page) * page
    if ramdisk + rsize > len(data):
        fail('it is cut short: %d bytes of at least %d' % (len(data), ramdisk + rsize))
    kernel = data[page:page + ksize]
    skip = 512 if kernel[:4] == MTK_HEADER else 0
    good = []

    def gunzip(blob, at, what):
        d = zlib.decompressobj(31)
        try:
            out = d.decompress(blob)
        except zlib.error as e:
            fail('its %s is damaged (%s)' % (what, e))
        if not d.eof:
            fail('its %s is cut short' % what)
        good.append((at, at + len(blob) - len(d.unused_data)))
        return out, d.unused_data
    image, tail = gunzip(kernel[skip:], page + skip, 'kernel')
    if rsize:
        skip = 512 if data[ramdisk:ramdisk + 4] == MTK_HEADER else 0
        gunzip(data[ramdisk + skip:ramdisk + rsize], ramdisk + skip, 'ramdisk')
    return image, tail, good


def check_stock_boot(data):
    """Stops unless data is a whole, undamaged boot_a of Fire OS for this Echo. Returns boot_image's ranges."""
    if len(data) != BOOT_SIZE:
        fail('it is %d bytes; the whole boot_a partition is %d' % (len(data), BOOT_SIZE))
    image, tail, good = boot_image(data)
    if b'U-Boot 20' in image:
        fail('it holds U-Boot, not Fire OS: it was read after an install, so it is no way back')
    if b'Linux version ' not in image or b'amzn,lidar' not in tail:
        fail('it is not Fire OS\'s boot image for an Echo Plus 2nd gen')
    at = 0
    while tail[at:at + 4] == b'\xd0\x0d\xfe\xed':  # each device tree begins with its own length
        size = int.from_bytes(tail[at + 4:at + 8], 'big')
        if size < 40 or at + size > len(tail):
            fail('its device tree is cut short')
        at += size
    if not at:
        fail('its device tree is damaged')
    return good


def check_uboot_image(path):
    """Stops unless the file is a U-Boot packed for this Echo."""
    with open(path, 'rb') as f:
        data = f.read(BOOT_SIZE + 1)
    if len(data) > BOOT_SIZE:
        fail('%s is larger than boot_a' % path)
    try:
        image, tail, _ = boot_image(data)
    except Exception as e:
        fail('%s cannot be used: %s' % (path, e))
    if b'U-Boot 20' not in image or b'amzn,lidar' not in tail:
        fail('%s is not U-Boot for an Echo Plus 2nd gen' % path)


def check_system_image(path):
    with open(path, 'rb') as f:
        f.seek(1024)
        head = f.read(64)
        size = f.seek(0, 2)
    if head[56:58] != b'\x53\xef':
        fail('%s is not a TECHO5 system image (no ext4 file system in it)' % path)
    blocks, scale = struct.unpack_from('<I', head, 4)[0], struct.unpack_from('<I', head, 24)[0]
    if scale > 6 or size < blocks * (1024 << scale):
        fail('%s is cut short: its file system is larger than the file' % path)


# ------------------------------------------------------------------------------------------ the slot record

def slot_record(raw):
    """What LK does with a slot record (its 8 bytes): (the slot it starts, whether that slot is marked as having
    started well), or None where there is no record and LK would write a new one."""
    if len(raw) < 7 or raw[:4] != SLOT_MAGIC:
        return None
    a, b = raw[5], raw[6]
    if a & 15 == b & 15:
        return None
    slot, byte = ('a', a) if a & 15 > b & 15 else ('b', b)
    if not byte & 0x80 and not byte >> 4 & 7:
        slot, byte = ('b', b) if slot == 'a' else ('a', a)  # out of tries: LK changes over
        if not byte & 15:
            return slot, False  # priority 0: marked as not to be started
    return slot, bool(byte & 0x80)


def check_slot(record, back=''):
    """Stops unless the Echo starts from slot A and always will. back is said after the reason: how to undo."""
    if record is None or record[0] == 'a' and not record[1]:
        fail('the Echo has not marked slot A as started well. After a few starts without that mark it would change '
             'over to slot B by itself, where TECHO5 goes. Start Fire OS once, leave it on for ten minutes, and run '
             'this again.' + back)
    if record[0] != 'a':
        fail('Fire OS runs from slot B on this Echo. TECHO5 goes into slot B, so installing would erase the Fire OS '
             'files it needs for Wi-Fi and sound. This installer only does an Echo with Fire OS in slot A.' + back)


# ------------------------------------------------------------------------------------------ the backup

def private(path, data):
    """write_private to a new file that then takes path's place, so a file that others could read does not stay so."""
    if os.path.exists(path + '.new'):
        os.remove(path + '.new')
    write_private(path + '.new', data)
    os.replace(path + '.new', path)


def _echo_marks(work):
    try:
        with open(os.path.join(work, 'this-echo.json')) as f:
            got = json.load(f)
        bytes.fromhex(got['salt'])
        return got
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError):
        fail('%s is damaged, so this folder does not say which Echo it is for. Use a new --work folder, with '
             '--boot-a and the copy of boot_a you know is this Echo\'s' % os.path.join(work, 'this-echo.json'))


def _echo_hash(salt, value):
    return hashlib.pbkdf2_hmac('sha256', value.encode(), bytes.fromhex(salt), 200000).hex()


def known_echo(work, kind, value):
    """Whether this folder is for the Echo with this number (kind: 'fastboot' for its serial number there, 'chip'
    for its flash chip's): True, False, or None where the folder or the Echo does not say."""
    marks = _echo_marks(work)
    if not value or kind not in marks:
        return None
    return _echo_hash(marks['salt'], value) == marks[kind]


def remember_echo(work, kind, value):
    """Keeps which Echo this folder is for. Only a salted hash is kept, never the number."""
    marks = _echo_marks(work) or {'salt': os.urandom(16).hex()}
    if value and kind not in marks:
        marks[kind] = _echo_hash(marks['salt'], value)
        private(os.path.join(work, 'this-echo.json'), json.dumps(marks))


def must_ask(lines, word, instead):
    """A question --force does not answer. instead is what to do where nobody is there to ask."""
    if not interactive():
        fail('%s\n   --force does not answer this. %s' % ('\n   '.join(lines), instead))
    confirm(False, lines, word)


def backup_dir(work):
    return os.path.join(work, 'backup')


def make_backup_dir(work):
    folder = backup_dir(work)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    if os.name == 'posix':
        os.chmod(folder, 0o700)  # one that was copied here can be open to others
    return folder


def _sums(folder):
    path = os.path.join(folder, 'SHA256SUMS')
    try:
        with open(path) as f:
            rows = [line.split(None, 1) for line in f.read().splitlines() if line.strip()]
    except OSError:
        return {}
    except ValueError:
        rows = [()]
    if any(len(row) != 2 for row in rows):
        fail('%s is damaged. Put your second copy of the backup folder back in its place' % path)
    return {name: digest for digest, name in rows}


def save_backup(work, files):
    """Files (name to bytes) into the backup folder with their checksums, each read back."""
    folder = make_backup_dir(work)
    sums = _sums(folder)
    for name, data in files.items():
        path = os.path.join(folder, name)
        if os.path.exists(path + '.new'):
            os.remove(path + '.new')
        write_private(path + '.new', data)
        sums[name] = hashlib.sha256(data).hexdigest()
        if hash_file(path + '.new') != sums[name]:
            fail('%s did not read back as it was written; is the disk full?' % path)
        os.replace(path + '.new', path)
    private(os.path.join(folder, 'SHA256SUMS'), ''.join('%s  %s\n' % (s, n) for n, s in sorted(sums.items())))


def load_backup(work):
    """The checked copy of this Echo's boot_a: its path, or None where there is none. A copy that does not match
    its checksum or is not a whole Fire OS boot image stops everything."""
    path = os.path.join(backup_dir(work), 'boot_a.img')
    if not os.path.exists(path):
        return None
    with open(path, 'rb') as f:
        data = f.read()
    if hashlib.sha256(data).hexdigest() != _sums(backup_dir(work)).get('boot_a.img'):
        fail('%s does not match its checksum any more. Do not install over the only other copy: find a good one and '
             'give it with --boot-a and another --work folder' % path)
    try:
        check_stock_boot(data)
    except Exception as e:
        fail('%s cannot be used: %s' % (path, e))
    return path


def import_backup(work, given):
    """A boot_a copy the user has, checked and kept in the backup folder."""
    try:
        with open(os.path.expanduser(given), 'rb') as f:
            data = f.read(BOOT_SIZE + 1)
    except OSError as e:
        fail('--boot-a: %s' % e)
    try:
        check_stock_boot(data)
    except Exception as e:
        fail('--boot-a: %s cannot be used: %s' % (given, e))
    have = load_backup(work)
    if have and hash_file(have) != hashlib.sha256(data).hexdigest():
        fail('--boot-a: %s already holds another copy of boot_a. Use one --work folder for each Echo' % work)
    if not have:
        if os.path.exists(os.path.join(backup_dir(work), 'partition-table.sha256')):
            fail('--boot-a: %s already has a copy that was started over USB. Finish that with --unlock-kit, or use '
                 'another --work folder' % work)
        save_backup(work, {'boot_a.img': data})


def kit_python(kit):
    """The Python the unlock kit was set up with (its .venv, which has pyusb), else this one."""
    for p in (os.path.join('.venv', 'bin', 'python'), os.path.join('.venv', 'Scripts', 'python.exe')):
        if os.path.exists(os.path.join(kit, p)):
            return os.path.join(kit, p)
    return sys.executable


def check_kit(kit):
    """The unlock kit's folder, or the reason it is not one."""
    kit = os.path.abspath(os.path.expanduser(kit))
    main = os.path.join(kit, 'tools', 'install_lidar_bootchain.py')
    try:
        with open(main, encoding='utf-8') as f:
            text = f.read()
    except OSError:
        fail('--unlock-kit: %s is not the unpacked echo-plus-2-bootchain-v%s folder' % (kit, KIT_VERSION))
    if "VERSION = '%s'" % KIT_VERSION not in text:
        fail('--unlock-kit: this needs v%s of the unlock kit' % KIT_VERSION)
    if not os.path.exists(os.path.join(kit, 'third_party', 'kamakiri', 'modules', 'device.py')):
        fail('--unlock-kit: %s lacks third_party/kamakiri. Use the release\'s ZIP, not "Source code"' % kit)
    return kit


def gpt_partitions(entries):
    """Partition name to (first sector, sectors), from the partition table's entries."""
    parts = {}
    for at in range(0, len(entries) - 127, 128):
        e = entries[at:at + 128]
        if e[:16] != bytes(16):
            first, last = struct.unpack_from('<QQ', e, 32)
            parts[e[56:].decode('utf-16le').rstrip('\0')] = (first, last - first + 1)
    return parts


BROM_VENDOR, BROM_PRODUCT = 0x0e8d, 0x0003  # the Echo in BROM mode, while it is there to be caught


def refuse_write(*_):
    raise RuntimeError('this step only reads')


def only_reads(dev):
    """Gives the reader nothing to do but read: its write taken away, the chip selected, and a short timeout so
    that a link that has gone raises instead of holding the run up."""
    dev.timeout = 5
    dev.emmc_write = refuse_write
    dev.emmc_switch(0)
    return dev


def brom_reboot(unit):
    """Asks the Echo to reboot so that the next BROM window comes round: whether it could.

    Only when it is the only fastboot device on USB and it says it is an Echo Plus 2nd gen. `fastboot reboot` with
    more than one device plugged in, or with the one there not told apart, reboots whatever is on the other end of
    the cable. No fastboot program, or one that does not answer, is not a reason to stop the run: it only means
    there is no way to ask this Echo.
    """
    if unit is None:
        return False
    try:
        if unit.count() != 1 or not unit.is_lidar():
            return False
        code, _ = unit.call('reboot', timeout=30)
    except Fail as e:  # it cannot be told apart from another Echo, so it is not asked
        note('not asking the Echo to reboot: %s' % e)
        return False
    except OSError:  # no fastboot program there at all
        return False
    return code == 0


def brom_reattach(unit=None, seconds=60):
    """Catches the Echo coming back as a BROM device and loads the reader into it again: the device, or a stop.

    The Echo drops the USB session by itself after 10 to 30 seconds in BROM mode and comes back, for a second or
    two only, as a fresh BROM device; left alone it goes on to start whatever it has, and a run that waited for it
    would wait for nothing. Where that window is missed the Echo is asked to reboot, and the next one waited for,
    so that no power cycle and no button are needed.

    Every way this can go wrong raises, and the caller counts each one as a try: a run that keeps dropping has to
    end rather than go on for hours.
    """
    import usb.core
    import load_payload
    from device import Device
    for window in (0, 1):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if usb.core.find(idVendor=BROM_VENDOR, idProduct=BROM_PRODUCT) is not None:
                fresh = Device().find()
                load_payload.load_payload(fresh)
                return only_reads(fresh)
            time.sleep(0.2)
        if window or not brom_reboot(unit):
            break
        note('the Echo had booted past BROM mode; asked it to reboot, and waited for it again')
    raise OSError('the Echo did not come back as a BROM device')


def brom_backup(dev, kit, work, unit=None, reattach=None):
    """Reads misc and boot_a from an Echo in BROM mode whose reader is loaded, and keeps them as the backup.
    dev and kit are the unlock kit's. Nothing is written to the Echo: its write is taken away first.
    reattach is how a reader that stopped answering is taken again (a test gives its own); unit is the fastboot
    that may be asked for a reboot where one has to be."""
    reattach = reattach or (lambda: brom_reattach(unit))
    only_reads(dev)
    header, entries = kit.read_gpt(dev)
    parts = gpt_partitions(entries)
    for name, want in LAYOUT.items():
        if parts.get(name) != want:
            fail('partition %s is not where an Echo Plus 2nd gen has it' % name)
    folder = make_backup_dir(work)
    # Which Echo a half-finished copy came from, so it is never completed from another one.
    table = hashlib.sha256(header + entries).hexdigest()
    mark = os.path.join(folder, 'partition-table.sha256')
    if os.path.exists(mark):
        with open(mark) as f:
            if f.read().strip() != table:
                fail('%s was started with another Echo. Use one --work folder for each Echo' % work)
    elif load_backup(work):
        fail('%s already holds a copy of boot_a that was given with --boot-a. Use another --work folder to read one '
             'over USB' % work)
    else:
        write_private(mark, table + '\n')

    # A run that keeps dropping has to stop: the tries are one budget for the whole read, not a fresh set for
    # every chunk, and a reader that will not load again uses one up too.
    used = 0

    def recover():
        """Takes the reader again, and carries on only if the Echo that comes back is the one this copy was
        started on and there is a try left."""
        nonlocal dev, used
        try:
            dev.close()
        except Exception:  # a link that has already gone has nothing to close
            pass
        while True:
            if used >= MAX_REATTACH:
                fail('the Echo stopped answering on USB %d times, so this backup cannot be finished: a copy taken '
                     'through that many drops is not worth trusting. Shorten the USB wires, then run this again: '
                     'it goes on from what it has. Nothing was written to the Echo' % used)
            used += 1
            try:
                dev = reattach()
            except (RuntimeError, OSError) as exc:
                note('the reader did not load into the Echo again (%s)' % exc)
                continue
            header, again = kit.read_gpt(dev)
            with open(mark) as f:
                if hashlib.sha256(header + again).hexdigest() != f.read().strip():
                    fail('%s was started on this Echo, and another one answered when the reader was loaded again. '
                         'Use one --work folder for each Echo' % work)
            note('the Echo stopped answering; caught it back in BROM mode and went on')
            return

    def read(name, first, count):
        """Read `count` sectors with the DA's multi-block command (0x1004).

        The single-sector 0x1000 path stops answering after a few hundred consecutive reads on this DA, and the
        session itself is dropped by the Echo after a while either way, so 64 sectors go in one command and a
        dropped session is picked up again instead of ending the run.
        """
        nonlocal dev
        out = bytearray()
        base, whole = parts[name][0], parts[name][1]
        for n0 in range(0, count, CHUNK):
            n = min(CHUNK, count - n0)
            while True:
                try:
                    dev.kick_watchdog()
                    dev.write(0xf00dd00d, 4)
                    dev.write(0x1004, 4)
                    dev.write(base + first + n0, 4)
                    dev.write(n, 4)
                    status = bytes(dev.read(4))
                    if status != b'\xd0\xd0\xd0\xd0':
                        raise RuntimeError('status %s' % status.hex())
                    block = bytes(dev.read(n * SECTOR))
                    if len(block) != n * SECTOR:
                        raise RuntimeError('short %d of %d bytes' % (len(block), n * SECTOR))
                    break
                except (RuntimeError, OSError) as exc:  # the DA's own answer, or the USB link going
                    note('%s: the read stopped at sector %d of %d (%s)' % (name, first + n0, whole, exc))
                    recover()
            out += block
        return bytes(out)

    misc = read('misc', 0, parts['misc'][1])
    check_slot(slot_record(misc[SLOT_AT:SLOT_AT + 8]))
    if 'misc.img' not in _sums(folder):
        save_backup(work, {'misc.img': misc})
    note('Fire OS is in slot A')
    if load_backup(work):
        note('boot_a is already saved')
        return
    part, total = os.path.join(folder, 'boot_a.img.part'), parts['boot_a'][1]
    done = os.path.getsize(part) // SECTOR if os.path.exists(part) else 0
    if done:
        note('going on from %d%% of an earlier run' % (100 * done // total))
    with open(os.open(part, os.O_RDWR | os.O_CREAT, 0o600), 'r+b') as f:
        f.truncate(done * SECTOR)
        f.seek(done * SECTOR)
        while done < total:
            chunk = read('boot_a', done, min(CHUNK, total - done))
            f.write(chunk)
            f.flush()
            done += len(chunk) // SECTOR
            if done % 3200 < CHUNK:
                note('boot_a: %d%%' % (100 * done // total))
    with open(part, 'rb') as f:
        data = f.read()
    try:
        good = check_stock_boot(data)
    except Exception as e:
        os.remove(part)
        fail('the copy of boot_a is no good: %s. Nothing was written to the Echo' % e)
    # The kernel and ramdisk carry checksums of their own. The rest is read again, up to 64 sectors past the last
    # one that is not empty: a sector that reads as zeros can be a bad read too.
    end = min(total, -(-len(data.rstrip(b'\0')) // SECTOR) + 64)
    again = [s for s in range(end) if not any(a <= s * SECTOR and (s + 1) * SECTOR <= b for a, b in good)]
    note('checking the copy')
    for s in again:
        if read('boot_a', s, 1) != data[s * SECTOR:(s + 1) * SECTOR]:
            os.remove(part)
            fail('two reads of boot_a differ, so the USB link is not reliable. Shorten the wires and run this again. '
                 'Nothing was written to the Echo')
    save_backup(work, {'boot_a.img': data})
    os.remove(part)


def brom_read(kit_dir, work, fastboot='fastboot'):
    """Runs under the unlock kit's Python: loads its reader into the Echo's memory, then brom_backup.
    fastboot is the program the Echo may be asked for a reboot with, where the reader has to be loaded again."""
    sys.path[:0] = [os.path.join(kit_dir, 'tools'), os.path.join(kit_dir, 'third_party', 'kamakiri', 'modules')]
    try:
        import install_lidar_bootchain as kit
        keep = kit.windows_usb_runtime()  # noqa: F841  (holds the USB library's folder open)
        import load_payload
        from device import Device
    except (ImportError, RuntimeError) as e:
        fail('the unlock kit does not run here (%s). Set it up as its own guide says, with its .venv' % e)
    kit.validate_assets()
    original = load_payload.load_payload_file
    load_payload.load_payload_file = lambda p: original(
        os.path.join(kit_dir, kit.FILES[os.path.basename(p).split('.')[0]][0]))
    print('   Unplug the Echo\'s power. Hold the Action button, plug the power in, and let go once this says it\n'
          '   found a device. It asks about a short next: there is none, so press Enter.', flush=True)
    try:
        dev = Device().find()
        load_payload.load_payload(dev)
        dev.timeout = 5
        brom_backup(dev, kit, work, unit=Unit(os.path.expanduser(fastboot), work))
    except (RuntimeError, OSError) as e:
        fail('reading over USB stopped (%s). Nothing was written to the Echo. Run this again: it goes on from what '
             'it has' % e)


def make_backup(a, unit=None):
    """A checked copy of boot_a in the work folder, or a stop. After a read over USB, the Echo is asked for its
    fastboot (unit) once, so that the folder is tied to it."""
    if a.boot_a:
        import_backup(a.work, a.boot_a)
    make_backup_dir(a.work)
    path = load_backup(a.work)
    if not path or a.backup_only and a.unlock_kit:
        if not a.unlock_kit:
            fail('there is no copy of this Echo\'s boot_a yet, and without one there is no way back to Fire OS. Give '
                 '--unlock-kit with the unlock\'s unpacked folder to read it, or --boot-a with a copy you have')
        had = bool(path)
        note('checking the Echo again' if had else
             'reading boot_a from the Echo. This took about 10 minutes on the unit it was tried on')
        r = subprocess.run([kit_python(a.unlock_kit), os.path.abspath(__file__), '--brom-read', a.unlock_kit,
                            '--work', a.work, '--fastboot', a.fastboot])
        if r.returncode:
            fail('there is no copy of boot_a, so nothing was written to the Echo')
        path = load_backup(a.work)
        if not path:
            fail('there is no copy of boot_a, so nothing was written to the Echo')
        note('boot_a is safe in %s' % path)
        note('now the installer looks at the Echo in fastboot, so that this copy can never go onto another one')
        unit.wait('kaeru', KAERU_HOW)
        unit.check_same(sure=not had)
        note('this copy belongs to the Echo that is connected now')
        if a.backup_only:
            note('unplug the Echo\'s power now')
    note('this Echo\'s boot_a is saved and checked: %s' % path)
    note('copy that folder somewhere safe. It is the way back to Fire OS')
    return path


# ------------------------------------------------------------------------------------------ fastboot

class Unit:
    """The Echo in one of its two fastboots. Every fastboot command goes through call(), which knows the whole
    list of what may be sent and refuses the rest."""

    def __init__(self, exe, work):
        self.base, self.work, self.serials = tool(exe), work, set()
        self.serial = ''   # of the one Echo that answers now, where its fastboot says: Kaeru's may, U-Boot's does not
        self.same = None   # that serial, once check_same found the Echo to be this folder's

    @staticmethod
    def allowed(args):
        if args[:3] == ('-S', '64M', 'flash'):
            return len(args) == 5 and args[3] == 'system_b' and not args[4].startswith('-')
        if args[0] == 'flash':
            return len(args) == 3 and args[1] == 'boot_a' and not args[2].startswith('-')
        if args[0] == 'getvar':
            return len(args) == 2
        if args[0] == 'oem' and len(args) == 2:
            return args[1] in ('kaeru-version', 'partitions', 'console') or \
                args[1].startswith('run:') and args[1][4:] in UBOOT_COMMANDS
        return args in (('devices',), ('reboot',))

    def call(self, *args, timeout=20):
        """(exit code, what fastboot printed, with any serial number in it taken out)."""
        if not self.allowed(args):
            fail('refusing to run fastboot %s' % ' '.join(args[:4]))
        try:
            one = ['-s', self.serial] if self.serial and args != ('devices',) else []
            r = subprocess.run(self.base + one + list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               stdin=subprocess.DEVNULL, timeout=timeout)
        except subprocess.TimeoutExpired:
            return -1, 'no answer in %d s' % timeout
        except OSError as e:  # no fastboot program where it was looked for
            return -1, str(e)
        text = r.stdout.decode('utf-8', 'replace').replace('\r', '')
        if args != ('devices',):
            for s in self.serials:
                text = text.replace(s, '<serial>')
        return r.returncode, text

    def count(self):
        """How many fastboot devices are on USB."""
        n, listed = 0, self.call('devices', timeout=30)[1]
        if 'no permissions' in listed:
            time.sleep(3)  # udev may still be at it: the Echo has only just appeared
            listed = self.call('devices', timeout=30)[1]
            if 'no permissions' in listed:
                fail(UDEV_HOW)
        found = []
        for line in listed.splitlines():
            serial, _, state = line.partition('\t')
            if 'fastboot' in state.lower():
                n += 1
                if serial.strip(' ?'):
                    self.serials.add(serial.strip())
                    found.append(serial.strip())
        self.serial = found[0] if n == 1 and found else ''
        return n

    def getvar(self, name):
        code, text = self.call('getvar', name)
        m = re.search(r'^(?:\(bootloader\) )?%s: *(.*)$' % re.escape(name), text, re.M)
        return m.group(1).strip() if code == 0 and m else ''

    def which(self):
        """Which fastboot answers now: 'kaeru', 'uboot', or None with nothing on USB. Anything that is not an
        unlocked Echo Plus 2nd gen, or more than one device, stops here."""
        n = self.count()
        if not n:
            return None
        if n > 1:
            fail('more than one fastboot device is on USB. Leave only this Echo connected, and run this again')
        if self.getvar('version-bootloader').startswith('U-Boot'):
            if not self.run(IS_LIDAR):
                fail('the U-Boot that answers is not for an Echo Plus 2nd gen; nothing was written to it')
            return 'uboot'
        unlock = self.getvar('unlock_status')
        version = re.search(r'kaeru v\S+', self.call('oem', 'kaeru-version')[1])
        if not unlock and not version:
            if not self.count():
                return None  # it left while it was asked
            fail('the fastboot device on USB is not an Echo Plus 2nd gen; nothing was written to it')
        if unlock != 'true':
            fail('this Echo is not unlocked (unlock_status is not true). Unlock it first, as docs/install-lidar.md says')
        if not version:
            fail('this fastboot is not Kaeru\'s, so this is not an Echo unlocked with davidwatters\' kit')
        if not self.is_lidar():
            fail('Kaeru answers, but not on an Echo Plus 2nd gen; nothing was written to it')
        return 'kaeru'

    def check_same(self, sure=False):
        """In Kaeru's fastboot, before anything is written: stops unless this is the Echo the work folder is for.
        sure: the user has just said so, or the copy was read a moment ago."""
        serial = '' if self.serial in NO_SERIAL else self.serial
        known = known_echo(self.work, 'fastboot', serial)
        if known is False:
            fail('this is not the Echo that %s is for. Its copy of boot_a is another Echo\'s, so nothing was written. '
                 'Use one --work folder for each Echo' % self.work)
        if known is None and not sure:
            must_ask(['The installer cannot tell whether the copy of boot_a in this folder is from the Echo that is',
                      'connected now: %s' % self.work, 'With another Echo\'s copy there is no way back to Fire OS.',
                      'Is it this Echo\'s own copy?'], 'SAME',
                     'If the copy is this Echo\'s, give it with --boot-a.')
        remember_echo(self.work, 'fastboot', serial)
        self.same = self.serial

    def is_lidar(self):
        """Whether Kaeru is on this board: by its product name, else by where its partitions are."""
        product = self.getvar('product').lower()
        if product:
            return 'lidar' in product
        rows = re.findall(r'^(?:\(bootloader\) )?(\w+) +(\d+) +(\d+) *$', self.call('oem', 'partitions')[1], re.M)
        found = {name: (int(first), int(count)) for name, first, count in rows}
        return all(found.get(name) == want for name, want in LAYOUT.items())

    def run(self, command):
        """One of U-Boot's commands: whether it worked. A lost connection is not an answer, and stops."""
        code, text = self.call('oem', 'run:' + command)
        if code and 'remote' not in text:
            fail('the Echo stopped answering on USB (%s). Run this again' % (text.strip().splitlines() or ['?'])[-1])
        return code == 0

    def need_run(self, command, what):
        if not self.run(command):
            fail('U-Boot could not %s' % what)

    def wait(self, want, how, seconds=1800, every=2, hint_after=0):
        """Waits for one of the two fastboots, saying how to get there (after hint_after seconds)."""
        start, told, wrong = time.monotonic(), False, None
        while time.monotonic() - start < seconds:
            now = self.which()
            if now == want:
                return
            if now and now != wrong:
                wrong = now
                note('that is %s\'s fastboot; this step needs the other one' % ('Kaeru' if now == 'kaeru' else 'U-Boot'))
                told = False
            if not told and (now or time.monotonic() - start >= hint_after):
                print('   ' + how, flush=True)
                told = True
            time.sleep(every)
        fail('the Echo did not show up on USB in time. Check the three USB wires, then run this again')

    def flash(self, part, path, sha):
        """Writes one of the two partitions. Everything that has to be true for that is checked again here."""
        if part not in WRITABLE:
            fail('refusing to write %s' % part)
        if not load_backup(self.work):
            fail('refusing to write %s without a checked copy of boot_a' % part)
        if hash_file(path) != sha:
            fail('%s changed since it was checked; nothing was written' % path)
        want = 'kaeru' if part == 'boot_a' else 'uboot'
        if self.which() != want:
            fail('the Echo is not in the fastboot that writes %s; nothing was written' % part)
        # U-Boot has no serial number: there it is the Echo that Kaeru restarted in this same run.
        if self.same is None or part == 'boot_a' and self.same != self.serial:
            fail('refusing to write %s: it is not known whether this is the Echo the copy of boot_a is from' % part)
        size = self.getvar('partition-size:' + part)
        try:
            room = int(size, 16)
        except ValueError:
            if part == 'system_b':
                fail('U-Boot does not say how large system_b is; nothing was written')
            room = BOOT_SIZE
        if part == 'boot_a' and room != BOOT_SIZE:
            fail('boot_a has another size on this Echo (%s); nothing was written' % size)
        if part == 'boot_a':
            args = ('flash', part, path)
        else:
            with open(path, 'rb') as f:
                if f.seek(0, 2) > room:
                    fail('%s does not fit into system_b; nothing was written' % path)
            args = ('-S', '64M', 'flash', part, path)
        note('writing %s. Do not touch the power or the USB wires' % part)
        code, text = self.call(*args, timeout=5400)
        if code:
            fail('writing %s failed: %s\n   The Echo can still be reached: %s\n   Then run this again.'
                 % (part, (text.strip().splitlines() or ['no answer'])[-1], KAERU_HOW))
        note('%s written' % part)

    def record(self):
        """The slot record as U-Boot reads it from misc, or None where its answer cannot be read."""
        self.need_run(FIND_MISC, 'find misc')
        for c in READ_RECORD:
            self.need_run(c, 'read misc')
        self.call('oem', 'console')  # what is there from before
        self.need_run(SHOW_RECORD, 'show the slot record')
        m = re.search(r'44000360:((?: [0-9a-fA-F]{2}){8})', self.call('oem', 'console')[1])
        return bytes.fromhex(m.group(1).replace(' ', '')) if m else None

    def check_fire_os(self):
        """From U-Boot, before system_b is written: Fire OS starts from slot A, and system_a has what TECHO5
        needs from it. U-Boot's own current-slot variable is no use here: it always says a."""
        back = ('\n   Nothing was written to system_b. To start Fire OS again, run this with --restore.')
        # Only what the Echo says now counts: the record in the backup can be from before a Fire OS update.
        raw = self.record() or self.record()
        if raw is None:
            fail('U-Boot did not show which slot the Echo starts from. Run this again. If it stays like this, open '
                 'an issue.' + back)
        check_slot(slot_record(raw), back)
        self.need_run(FIND_SYSTEM_A, 'find system_a')
        self.need_run(SET_FIRMWARE, 'be set up')
        for name, command in zip(FIRE_OS_FILES, HAS_FILE):
            if not self.run(command):
                fail('system_a has no %s. TECHO5 reads it from Fire OS at every start and has no Wi-Fi without '
                     'it.%s' % (name, back))
        note('Fire OS is in slot A, with the files TECHO5 needs')

    def select_b(self):
        self.need_run(FIND_SYSTEM_B, 'find system_b')
        if not self.run(HAS_BOOT):
            fail('system_b does not read back as a TECHO5 system. Run this again to write it once more')
        for c in SELECT_B:
            self.need_run(c, 'save its settings')


# ------------------------------------------------------------------------------------------ the console

class LidarConsole(Console):
    """The Echo's USB console. Its kernel command line has no serial number to tell it by, so it is told by
    U-Boot's mark for this board, and there may be only one."""
    MARK = 'grep -q lidar.slot= /proc/cmdline'

    def __init__(self):
        super().__init__('', CONSOLE_TECHO5)

    def _guarded(self, command):
        return ('if %s; then export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin; ( %s ); fi'
                % (self.MARK, command))

    def _is_unit(self, port):
        try:
            out = console_exchange(port, self.MARK + ' && echo IS-THE-UNIT', 3)
        except ConsoleGone:
            return False
        except OSError as e:
            self._opened(port, e)
            return False
        self._opened(port)
        return bool(out) and 'IS-THE-UNIT' in out

    def find(self):
        ports = [port for port, _ in list_consoles(self.ids)]
        if IS_MACOS and len(ports) > 1:  # there they are not told apart by their USB IDs, so nothing is typed
            fail('more than one USB serial device is connected. Leave only the Echo, and run this again')
        found = [port for port in ports if self._is_unit(port)]
        if len(found) > 1:
            fail('two Echo Plus 2nd gens run TECHO5 on USB. Leave only one connected, and run this again')
        self.port = found[0] if found else None
        return self.port

    def waiting_hint(self):
        if self.blocked:
            return ('The Echo\'s USB console is there but cannot be opened (%s). Close other programs that use it. On\n'
                    '   Linux, check the udev rules from docs/install-lidar.md, step 2.' % self.blocked)
        if not list_consoles(self.ids):
            return 'The Echo\'s USB console has not appeared. Check the three USB wires.'
        return ''


def check_console_access():
    """check_serial_access, but not for ModemManager alone where the guide's udev rule keeps it off the console."""
    rules = ''
    for folder in ('/etc/udev/rules.d', '/usr/lib/udev/rules.d'):
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
            try:
                with open(os.path.join(folder, name), encoding='utf-8', errors='replace') as f:
                    rules += f.read() + '\n'
            except OSError:
                pass
    ruled = re.search(r'^(?!\s*#)(?=.*"1d6b")(?=.*"0104").*ID_MM_DEVICE_IGNORE', rules, re.M)
    if not ruled or any('ModemManager' not in p for p in serial_access_problems()):
        check_serial_access()


def running(console, seconds=150):
    """Waits a while for a TECHO5 that is already on the Echo to answer on the console."""
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        if LIDAR.release in (console.run('cat /etc/techo5-release', 10) or ''):
            return True
        time.sleep(3)
    return False


def wait_answer(console, command, want, seconds, what, every=3):
    """Waits until a console command's answer holds want, and returns that answer."""
    start = said = time.monotonic()
    while time.monotonic() - start < seconds:
        out = console.run(command, 10)
        if out and want in out:
            return out
        if time.monotonic() - said >= 30:
            said = time.monotonic()
            note('still waiting for %s (%d s)' % (what, said - start))
        time.sleep(every)
    fail('timed out waiting for %s\n   %s\n   Run this again once the Echo is up: what is installed stays.'
         % (what, console.waiting_hint()))


def set_up(a, console, name, pub, conf):
    """Wi-Fi, the name, the Home Assistant key and the SSH key, then a restart to see that they stay."""
    rel = wait_answer(console, 'cat /etc/techo5-release', LIDAR.release, 300, 'TECHO5 to start')
    note('it runs: ' + rel.strip().splitlines()[-1])
    wait_answer(console, 'test -e /run/techo5/ready && echo READY', 'READY', 180, 'the end of its start')
    chip = re.search(r'\b[0-9a-f]{32}\b', console.run('cat /sys/block/mmcblk*/device/cid', 10) or '')
    chip = chip.group(0) if chip else ''
    if known_echo(a.work, 'chip', chip) is False:
        fail('the Echo on USB is not the one %s is for. Nothing on it was changed. Use one --work folder for each '
             'Echo' % a.work)
    remember_echo(a.work, 'chip', chip)
    ib.run_ok(console, "grep -q ' /data ' /proc/mounts", 10, 'finding its settings folder', board=LIDAR)
    if 'yes' not in (console.run('test -e /sys/class/net/wlan0 && echo yes', 10) or ''):
        fail('TECHO5 runs, but its Wi-Fi hardware did not start. dmesg on the USB console says why')

    keep = os.path.join(a.work, 'techo5-assistant.key')
    on_unit = (console.run('cat %s/psk 2>/dev/null; echo' % STATE, 10) or '').strip()
    if a.key_file:
        with open(a.key_file) as f:
            key = f.read().strip()
    elif os.path.exists(keep):
        with open(keep) as f:
            key = f.read().strip()  # an earlier install of this Echo: Home Assistant sees the same device
    else:
        key = on_unit
    if not valid_api_key(key):
        key = new_api_key()
    private(keep, key + '\n')
    ib.run_ok(console, 'umask 077; mkdir -p %s && chmod 700 %s && printf %%s %s > %s/psk && printf %%s %s > %s/name '
              '&& chmod 600 %s/psk %s/name && sync'
              % (STATE, STATE, shlex.quote(key), STATE, shlex.quote(name), STATE, STATE, STATE), 15,
              'writing the key and name', secrets=(key,), board=LIDAR)
    if pub:
        ib.run_ok(console, ib.ssh_key_command(pub), 15, 'writing the SSH key', board=LIDAR)

    note('joining Wi-Fi')
    out = console.run('wifi-set --hex %s %s' % (conf['ssid'], conf['psk']), 90) or ''
    ip = ib.address(out)
    for _ in range(2):
        if ip:
            break
        time.sleep(5)
        ip = ib.address(console.run('techo5-net', 90))
    if not ip:
        fail('the Echo did not get an address on Wi-Fi. TECHO5 is installed. Check the network\'s name and '
             'passphrase, and run this again: it goes straight to this step')

    note('restarting the Echo once, to see that everything stays')
    # Each start has its own boot_id: without that, an answer from before the restart would count.
    boot = re.search(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',
                     wait_answer(console, 'cat /proc/sys/kernel/random/boot_id', '-', 30, 'an answer')).group(0)
    console.run('sync; reboot', 5)
    time.sleep(15)
    wait_answer(console, 'test -e /run/techo5/ready && ! grep -q %s /proc/sys/kernel/random/boot_id && echo READY'
                % boot, 'READY', 300, 'TECHO5 to start again')
    # The daemon has to keep running: the same process twice, half a minute apart.
    for _ in range(4):
        first = (console.run('pidof echod', 10) or '').strip()
        time.sleep(30)
        if first and first == (console.run('pidof echod', 10) or '').strip():
            break
    else:
        fail('TECHO5 starts, but its daemon does not stay up. /data/techo5-linux/echod.log on the Echo says why')
    ib.say_done(console, keep, name, 'Echo')


# ------------------------------------------------------------------------------------------ the runs

def state_path(work):
    return os.path.join(work, 'state.json')


def load_state(work):
    try:
        with open(state_path(work)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(work, state):
    private(state_path(work), json.dumps(state))


def get_images(a):
    """The U-Boot and system images, checked: the release's, or the files given."""
    # Whole paths: fastboot would take a name that begins with - as one of its switches.
    uboot, system = (p and os.path.abspath(os.path.expanduser(p)) for p in (a.uboot, a.system))
    if not (uboot and system):
        rel = Release(REPO, a.release, a.work)
        note('TECHO5 %s' % rel.version)
        uboot = uboot or rel.asset(UBOOT_ASSET % rel.version)
        system = system or rel.asset(SYSTEM_ASSET % rel.version)
    for path, given in ((uboot, a.uboot), (system, a.system)):
        if not os.path.isfile(path):
            fail('there is no file %s' % path)
        if given:
            note('%s is your own file: sha256 %s' % (os.path.basename(path), hash_file(path)))
    if system.endswith('.gz'):
        out = os.path.join(a.work, 'system.ext4')
        try:
            with gzip.open(system, 'rb') as src, open(out + '.new', 'wb') as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
        except (OSError, EOFError, zlib.error) as e:
            if os.path.exists(out + '.new'):
                os.remove(out + '.new')
            fail('%s does not unpack: %s' % (system, e))
        os.replace(out + '.new', out)
        system = out
    check_uboot_image(uboot)
    check_system_image(system)
    return uboot, system


def get_wifi(a):
    """wifi.conf's values, asked for before the Echo is touched."""
    text = a.wifi_copied
    if not text:
        if not a.wifi:
            if not interactive():
                fail('--wifi is needed: the name of the Wi-Fi network')
            a.wifi = ask('Name of your Wi-Fi network')
        if a.wifi_passphrase_file:
            try:
                with open(os.path.expanduser(a.wifi_passphrase_file), encoding='utf-8-sig') as f:
                    text = wifi_conf(a.wifi, f.read().rstrip('\r\n'))
            except OSError as e:
                fail('--wifi-passphrase-file: %s' % e)
        else:
            text = ask_wifi(a.wifi)
    return dict(line.split('=', 1) for line in text.strip().splitlines())


def restore(a, unit):
    step('back to Fire OS')
    if a.boot_a:
        import_backup(a.work, a.boot_a)
    path = load_backup(a.work)
    if not path:
        fail('there is no copy of this Echo\'s boot_a in %s. Give --work with the folder you installed from, or '
             '--boot-a with your copy' % a.work)
    note('Going back worked on the one Echo it was tried on. It writes boot_a, the one part of Fire OS the install changed.')
    confirm(a.force, ['This Echo will start Fire OS again. TECHO5 stays in system_b until Fire OS writes over it.'],
            'RESTORE')
    unit.wait('kaeru', KAERU_HOW)
    unit.check_same(sure=bool(a.boot_a))
    save_state(a.work, {})
    unit.flash('boot_a', path, hash_file(path))
    if unit.call('reboot')[0]:
        step('done: boot_a is Fire OS\'s again. Unplug the power and plug it back in, with no button held')
    else:
        step('done: boot_a is Fire OS\'s again, and the Echo is restarting')
    print('   Keep it off Wi-Fi if you want to install TECHO5 again: an update would go into slot B, and could\n'
          '   undo the unlock.')


def install(a, unit):
    name = ask_name(a.name, 'Echo Plus')
    if ib.CONTROL.search(name):
        fail('the name cannot hold control characters')
    pub = ib.read_pubkey(a.ssh_key) if a.ssh_key else None
    if pub:
        ib.check_ssh_key_fits(pub, LIDAR)
    take_wifi_from(a)
    conf = get_wifi(a)
    check_console_access()

    step('1. TECHO5\'s files')
    uboot, system = get_images(a)
    sums = {'uboot': hash_file(uboot), 'system': hash_file(system)}
    step('2. the way back to Fire OS')
    make_backup(a, unit)
    state, console = load_state(a.work), LidarConsole()
    if {k: state.get(k) for k in sums} == sums:
        note('this version is on the Echo already. Waiting up to two and a half minutes for it to answer over USB. If the Echo is\n'
             '   off or in fastboot, unplug its power and plug it back in, with no button held')
        if running(console):
            note('it runs; going on with its settings. Nothing is erased')
            step('5. Wi-Fi and Home Assistant')
            return set_up(a, console, name, pub, conf)
        note('it does not answer')
    erase = ['TECHO5 is on this Echo already. Writing it again ERASES its settings: Wi-Fi, name, alarms and all else.',
             'To keep them, stop here. Updates come through Home Assistant.']
    ask_erase = ('ERASE', 'Run this in a terminal to answer it.')
    asked = bool(state.get('system'))
    if asked:
        must_ask(erase, *ask_erase)
    else:
        confirm(a.force, ['This writes boot_a and system_b on the Echo. What is in system_b now is erased: Fire OS\'s',
                          'spare copy, or the settings of an earlier TECHO5. Fire OS itself stays in system_a.'],
                'INSTALL')
    step('3. U-Boot')
    # Always through Kaeru, also when U-Boot is there already: only Kaeru can say which Echo this is.
    unit.wait('kaeru', KAERU_HOW)
    unit.check_same(sure=bool(a.boot_a))
    if state.get('uboot') == sums['uboot']:
        note('U-Boot is on boot_a from an earlier run')
    else:
        state.pop('uboot', None)
        save_state(a.work, state)
        unit.flash('boot_a', uboot, sums['uboot'])
        state['uboot'] = sums['uboot']
        save_state(a.work, state)
    if unit.call('reboot')[0]:
        note('the Echo did not restart by itself')
    time.sleep(5)
    step('4. TECHO5')
    if asked:
        note('waiting for U-Boot\'s fastboot. The Echo would start TECHO5 now, so it needs a button')
    else:
        note('waiting for U-Boot\'s fastboot. With no system to start, it comes up by itself in about half a minute')
    unit.wait('uboot', UBOOT_HOW + '\n   If it starts Fire OS even so, it runs from slot B, and this installer '
              'cannot do it: run it with --restore.', hint_after=0 if asked else 60)
    unit.check_fire_os()
    # A TECHO5 this folder knows nothing of. One that an earlier run was still writing holds no settings.
    unit.need_run(FIND_SYSTEM_B, 'find system_b')
    if not asked and not state.get('writing') and unit.run(HAS_BOOT):
        must_ask(erase, *ask_erase)
    state.pop('system', None)
    state['writing'] = True
    save_state(a.work, state)
    unit.flash('system_b', system, sums['system'])
    unit.select_b()
    save_state(a.work, sums)
    if unit.call('reboot')[0]:
        note('the Echo did not restart by itself: unplug its power and plug it back in, with no button held')
    step('5. Wi-Fi and Home Assistant')
    set_up(a, console, name, pub, conf)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--unlock-kit', metavar='FOLDER', help='the unpacked echo-plus-2-bootchain-v%s folder you unlocked '
                    'the Echo with; its reader copies boot_a before anything is written' % KIT_VERSION)
    ap.add_argument('--boot-a', metavar='FILE', help="a whole copy of this Echo's own boot_a made earlier, instead")
    ap.add_argument('--wifi', metavar='NAME', help="the Wi-Fi network's name; its passphrase is asked for")
    ap.add_argument('--wifi-passphrase-file', metavar='FILE', help='read the passphrase from this file instead of asking')
    ap.add_argument('--wifi-from', metavar='ADDRESS', help=WIFI_FROM_HELP)
    ap.add_argument('--name', help='the name Home Assistant shows (default: asked, "Echo Plus")')
    ap.add_argument('--key-file', help="a Home Assistant key to use (32 bytes of base64); default: this Echo's earlier "
                    'one, else a new one')
    ap.add_argument('--ssh-key', help='an SSH public key allowed in as root')
    ap.add_argument('--release', default='latest', help='a release tag (dot-vX.Y.Z), or latest')
    ap.add_argument('--uboot', metavar='FILE', help='your own U-Boot image, instead of the release\'s')
    ap.add_argument('--system', metavar='FILE', help='your own system image (.ext4 or .ext4.gz), instead of the release\'s')
    ap.add_argument('--work', default=os.path.join(repo_root(), 'lidar-work'),
                    help='where the backup, the key and the downloads go (default: lidar-work); one folder for each Echo')
    ap.add_argument('--fastboot', default='fastboot', help='the fastboot program, if it is not on the PATH')
    ap.add_argument('--force', action='store_true', help='do not ask before writing')
    what = ap.add_mutually_exclusive_group()
    what.add_argument('--dry-run', action='store_true', help='get and check the files; touch no Echo')
    what.add_argument('--backup-only', action='store_true', help='make the copy of boot_a and stop')
    what.add_argument('--restore', action='store_true', help='write boot_a back: the way to Fire OS')
    ap.add_argument('--brom-read', metavar='FOLDER', help=argparse.SUPPRESS)
    a = ap.parse_args()
    a.work = os.path.abspath(os.path.expanduser(a.work))
    if a.brom_read:
        return brom_read(a.brom_read, a.work, a.fastboot)
    a.fastboot = os.path.expanduser(a.fastboot)
    if a.unlock_kit:
        a.unlock_kit = check_kit(a.unlock_kit)
    if a.key_file:
        a.key_file = os.path.expanduser(a.key_file)
        try:
            with open(a.key_file) as f:
                good = valid_api_key(f.read().strip())
        except OSError as e:
            fail('--key-file: %s' % e)
        if not good:
            fail('%s is not 32 bytes of base64' % a.key_file)
    os.makedirs(a.work, mode=0o700, exist_ok=True)
    platform_tools = ('get Android platform-tools from https://developer.android.com/tools/releases/platform-tools, '
                      'or give its place with --fastboot')
    if a.backup_only:
        if a.unlock_kit:
            need(a.fastboot, platform_tools)
        make_backup(a, Unit(a.fastboot, a.work) if a.unlock_kit else None)
        return
    if a.dry_run:
        step('dry run: TECHO5\'s files')
        get_images(a)
        if a.boot_a:
            import_backup(a.work, a.boot_a)
        note('the copy of boot_a is good' if load_backup(a.work) else 'there is no copy of boot_a yet')
        step('dry run done; no Echo was touched')
        return
    need(a.fastboot, platform_tools)
    unit = Unit(a.fastboot, a.work)
    if a.restore:
        restore(a, unit)
    else:
        install(a, unit)


if __name__ == '__main__':
    run_main(main)
