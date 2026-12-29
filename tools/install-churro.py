#!/usr/bin/env python3
"""Take an Echo Pop 1st gen (churro, C2H4R9) from stock Fire OS to TECHO5 Linux 6.18 in slot B.

    python3 tools/install-churro.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \\
        --echo64 ../echo64 --boot-fit boot-churro-techo5.fit --ro-fit boot-churro-flash.fit \\
        --rootfs techo5-churro-rootfs-v1.0.110.tar.gz --dry-run

    python3 tools/install-churro.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \\
        --echo64 ../echo64 --boot-fit boot-churro-techo5.fit --ro-fit boot-churro-flash.fit \\
        --rootfs techo5-churro-rootfs-v1.0.110.tar.gz --wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub

The Echo Pop runs mainline Linux 6.18 on MT8519 (arm64) without rooting Fire OS first and without
adopting any vendor kernel modules or firmware from the unit. At power-on, MediaTek's BL2 opens its
USB download window (0e8d:2000) before reading UBI; the installer uploads a RAM-only U-Boot loader
(re-sealed through laser-os-builder's archive node and armed with echo64's EL3-to-EL2 handoff stub),
boots a read-only Linux 6.18 verification kernel in RAM first to back up mtd0..mtd6 and the 13
bootloader/firmware/identity UBI volumes, writes slot B (boot_b, tee2, uboot_b, and misc last),
verifies every written byte and every untouched slot-A partition from a fresh read-only RAM boot
before the first flash boot, and finally formats userdata and system_b as UBIFS from the rescue to
populate both TECHO5 A/B root filesystem slots.

Before anything is uploaded or written, the installer reads what the unit reports (fastboot getvar, or
adb and root on Fire OS) and picks a path: (a) a Pop whose own fastboot is unlocked is backed up,
written and verified through that fastboot; (b) a rooted Fire OS is backed up, written and verified over
adb; (c) any other Pop takes the USB route above, and if the upload ends in the unit's own fastboot
instead of TECHO5's loader, that fastboot is read again: unlocked goes on as (a), locked is (d) and
stops with nothing written. --dry-run prints the state and the path and stops. Paths (a) and (b) have
not been run on a unit yet; they write only on the factory boot chain with a stock uboot_a and slot A
selected and running, and stop after the backup on the newer boot chain. On (c) the newer boot chain
needs --flash-boot, which starts the read-only kernel from slot B instead of from memory. su and `adb root` are tried
only with --adb-root.

Slot A's boot chain (mtd0..mtd6, uboot_a, tee1, boot_a, system_a, scp_a, mcupm_a) is never written.
Read docs/install-churro.md first for the USB pad pinout under the rubber foot.
"""
import argparse
import base64
import contextlib
import gzip
import hashlib
import importlib
import importlib.util
import io
import lzma
import os
import pathlib
import re
import secrets
import shlex
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import techo5lib  # noqa: E402
from techo5lib import WIFI_FROM_HELP, take_wifi_from  # noqa: E402
from techo5lib import (ask_name, ask_wifi, check_serial_access, check_ssh_identity,  # noqa: E402
                       confirm, interactive, new_api_key, repo_root, run_main, valid_api_key,
                       wifi_conf, write_private)


def mask_home(text):
    """The user's home folder shown as ~ in everything this installer prints, so a log or a message that
    is posted does not carry the local user name."""
    home = os.path.expanduser('~')
    text = '' if text is None else str(text)
    if home and home not in ('/', '~') and len(home) > 1:
        text = text.replace(home.rstrip('/'), '~')
    return text


def note(what):
    techo5lib.note(mask_home(what))


def step(what):
    techo5lib.step(mask_home(what))


def fail(message):
    techo5lib.fail(mask_home(message))

PRODUCT = 'churro'
COMPATIBLE = 'amazon,churro'
CONSOLE_POP = ('0525', 'a4a7')
FASTBOOT_USB = ('1949', '0690')

UBOOT_SLOT_SIZE = 1032192
UBOOT_LOAD_VMA = 0x44E00000
LEB_SIZE = 258048
BOOT_LIMIT = 13676544
UBOOT_ANTI_ROLLBACK = 2
PKCS1_SHA256_DER = bytes.fromhex('3031300d060960864801650304020105000420')
T5CONF_HDR = 128
T5CONF_MAX = LEB_SIZE - T5CONF_HDR
DEFAULT_HOSTNAME = 'churro'
HOSTNAME_RE = re.compile(r'^[a-z0-9][a-z0-9-]{0,31}$')

# Fire OS 6.5.7.5 (NS6575/8349) OTA: uboot and brhgptlk_0 are byte-identical across Fire OS 6562..8888
# (firebreak's churro-partitions.csv). Factory launch units (2023 NS6559, U-Boot 2019.04-g566fab8 and
# the older BL2) take the 8349 RAM access loader (anti-rollback version 2) through the BL2 window for the
# read-only backup, after which slot B's loader is built from the unit's own backed-up uboot_a.img.
# Units Fire OS has updated (6562..8888, U-Boot 2019.04-g0a0a16d, the newer BL2 with fdt_check_range) run it
# too (techo5-dot#141, seen by its marker, MARKED_BUILDS), but its boot settings do not take there and
# starting a kernel from it resets the Pop. So without --flash-boot the installer stops then, with nothing
# written ('newer-chain', RamLoader.load(detect=True)). With it, slot B is made to start the read-only kernel
# from flash (stage_ro_kernel_in_slot_b), which the newer BL2 does on the units tried (techo5-dot#143).
# Paths (a) and (b) never write to the newer boot chain (slot_b_loader_for_unlocked).
# UBOOT_BUILDS['8349'] has no pinned loader hashes.
OTA_NAME = 'update-kindle-churro-NS6575_user_8349_0013323246980.bin'
OTA_URL = ('https://d1s31zyz7dcc2d.cloudfront.net/2026/10/27/'
           '80efe80e-8e0b-4378-9d68-9fe17ff61f68/' + OTA_NAME)
OTA_MAX_BYTES = 512 << 20
STOCK_8349 = {
    'uboot.img': '1d521557b10e7dec02e15938f43ecb1531569c58c6239b823aa48f6ad9565f96',
    'brhgptlk_0.img': '1d45fbff1bc1f6df07a79c07da237f2f7609c252f4d26d1811932d15c27d93b9',
}

UBOOT_BUILDS = {
    '2023': {
        'payload_len': 976784,
        'payload_sha256': '8f0ae2eb427adc66996eb7f70b6dc4e52c3e906f385e8fe195e33a09761e299a',
        'unlock_old': 'fd7bbfa9a0070090',
        'access_sha256': '95d5f39b4733c9668f178dc7ed81b22f841ece482163731502411506a0e669a3',
        'techo5b_sha256': 'dde96da0ef9a9bb59147a1ecfd15536922f3e1d458601b9aa76f7877090df1e8',
    },
    '8349': {
        'payload_len': 982128,
        'payload_sha256': '049031e1284c5d3a3b6a8df7c6e5a3e2428263004116ad0e8ac58f59cdfdc313',
        'unlock_old': 'fd7bbfa9a00700b0',
        'access_sha256': None,
        'techo5b_sha256': None,
    },
}
FACTORY_UBOOT_VERSION = 'U-Boot 2019.04-g566fab8'
# Present only in the newer BL2 (Fire OS 6562..8888), absent from the factory 2023 BL2.
NEWER_BL2_MARK = b'fdt_check_range'
UNLOCK_OFF = 0x14960
UNLOCK_NEW = '20008052c0035fd6'
EL3_OFF = 0x16E54
EL3_OLD = '06c03ed5'
FDT_HELP_HEAD = b'addr [-c]  <addr> [<length>]   - Set the [control] fdt location'
FDT_HELP_TAIL = b'ethernet0.'
FDT_HELP_LEN = 1834
FDT_STUB_OFF = 0x260
FDT_STUB_LEN = 260
FDT_RAM_NOTE = b'fdt: help omitted in Pop stage1 RAM build\x00'

ENV_BOOT_RD_OLD = b'boot_rd_img=ubi read ${loadaddr} ${boot_partition} ${bootimage_size};iminfo ${loadaddr}\x00'
ENV_REC_RD_OLD = b'recovery_rd_img=ubi read ${loadaddr} ${recovery_partition} ${recoveryimage_size};iminfo ${loadaddr}\x00'
ENV_MTK_BOOT_OLD = b'mtk_boot=run boot_rd_img;bootm ${loadaddr}#${loadcfg};reset\x00'

ENV_RAM_S1 = b's1=setenv fastboot.bootimage_size ${bootimage_size};setenv fastboot.boot_part ${boot_partition}'
ENV_RAM_BOOT = b'mtk_boot=run s1;fastboot usb 0;fastboot usb 0'
ENV_2CNF_B = b'b=ubi read ${loadaddr} boot_b;bootm ${loadaddr};setenv fastboot.t5 2cnf'
ENV_2CNF_BOOT = b'mtk_boot=run b;fastboot usb 0'

VOLMAX = {
    'uboot_a': 1032192, 'uboot_b': 1032192,
    'tee1': 774144, 'tee2': 774144,
    'misc': 258048,
    'boot_a': 13676544, 'boot_b': 13676544,
    'scp_a': 1290240, 'scp_b': 1290240,
    'mcupm_a': 516096, 'mcupm_b': 516096,
    'idme_nand': 258048, 'persist': 1032192,
    'system_b': 131088384,
}
WRITABLE = frozenset({'boot_b', 'tee2', 'uboot_b', 'misc'})
RAWNAMES = ('mlk1', 'mlk2', 'mlk3', 'mlk4',
            'brhgptlk_0', 'brhgptlk_1', 'brhgptlk_2', 'brhgptlk_3',
            'reserve_0', 'reserve_1', 'reserve_2', 'ubi0')
SPECIAL = ('unlock', 'otucert', 'otucode', 'format_ubi')

# Alternating raw MTD layout from mt8519-amazon-common.dtsi (mtd0..mtd6; mtd7 is ubi0).
RAW_MTD_PARTITIONS = (
    ('mtd0', 'brhgptlk_0', 0x40000),
    ('mtd1', 'reserve_0', 0xC0000),
    ('mtd2', 'brhgptlk_1', 0x40000),
    ('mtd3', 'reserve_1', 0xC0000),
    ('mtd4', 'brhgptlk_2', 0x40000),
    ('mtd5', 'reserve_2', 0xC0000),
    ('mtd6', 'brhgptlk_3', 0x40000),
)
BACKUP_UBI_VOLUMES = (
    'uboot_a', 'uboot_b', 'tee1', 'tee2', 'misc',
    'boot_a', 'boot_b', 'scp_a', 'scp_b', 'mcupm_a', 'mcupm_b',
    'idme_nand', 'persist',
)
PROTECTED_BACKUP_ITEMS = frozenset(
    {name for _, name, _ in RAW_MTD_PARTITIONS} | {'uboot_a', 'tee1', 'boot_a', 'scp_a', 'mcupm_a'}
)
VOL_ALLOWED_SIZES = {
    'persist': (1032192, 5160960),
}
BACKUP_EXPECTED_SIZES = dict(
    [(name + '.img', sz) for _, name, sz in RAW_MTD_PARTITIONS]
    + [(v + '.img', VOLMAX[v]) for v in BACKUP_UBI_VOLUMES]
)
BACKUP_ALLOWED_SIZES = {k: (v,) for k, v in BACKUP_EXPECTED_SIZES.items()}
BACKUP_ALLOWED_SIZES['persist.img'] = VOL_ALLOWED_SIZES['persist']

MISC_MAGIC = 0x42424100
MISC_RECORD_B = bytes.fromhex('00414242018e8f00')
MISC_RECORD_A_DEFAULT = bytes.fromhex('00414242018f3e00')

STATE = '/data/misc/echolocal'
STORE = '/data/techo5-store/techo5'
LINUX_DIR = '/data/techo5-linux'

CONTROL = re.compile(r'[\x00-\x1f\x7f]')
SERIAL_RE = re.compile(r'^[A-Za-z0-9_-]{4,64}$')
PUBKEY = re.compile(
    r'^(ssh-(?:ed25519|rsa)|ecdsa-sha2-nistp\d+) [A-Za-z0-9+/]+={0,3}(?: [^\x00-\x1f\x7f]*)?$'
)
HOSTKEY = re.compile(r'^ssh-ed25519 [A-Za-z0-9+/]+={0,3}$')
IP_RE = re.compile(r'^\d{1,3}(?:\.\d{1,3}){3}$')
FASTBOOT_34_RE = re.compile(r'\bversion 34\.0\.\d+(?:[^0-9]|$)')

# Under CONFIG_CMDLINE_FORCE=y, /proc/cmdline has no androidboot.serialno; U-Boot's ft_board_setup
# populates /proc/device-tree/idme/serial/value (plus serial-number and chosen/bootargs).
UNIT_SERIAL_SH = r'''
t5_serial() {
	_p="${T5_PROC:-/proc}"
	_s=$(tr -d '\000\r\n ' < "$_p/device-tree/idme/serial/value" 2>/dev/null || true)
	[ -n "$_s" ] || _s=$(tr -d '\000\r\n ' < "$_p/device-tree/serial-number" 2>/dev/null || true)
	[ -n "$_s" ] || _s=$(tr '\000 ' '\n\n' < "$_p/device-tree/chosen/bootargs" 2>/dev/null | sed -n 's/^androidboot\.serialno=//p' | head -n 1)
	printf '%s\n' "$_s"
}
'''


def sha(data):
    return hashlib.sha256(data).hexdigest()


def sha_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def unit_tag_of(serial):
    """Non-reversible 12-hex per-unit directory tag so local paths never expose the unit serial."""
    return sha(('techo5-churro:' + serial).encode('ascii'))[:12]


def mask_serial(text, serial):
    if not text or not serial:
        return text or ''
    return text.replace(serial, '<serial>').replace(serial.lower(), '<serial>').replace(serial.upper(), '<serial>')


def hide(text, *secrets_list):
    out = text or ''
    for s in secrets_list:
        if s:
            out = out.replace(s, '<hidden>')
    return out


@contextlib.contextmanager
def uninterrupted():
    """Defer Ctrl-C across an individual flash command so a UBI volume write is never cut in half."""
    pending = []

    def handler(sig, frame):
        pending.append((sig, frame))

    previous = signal.signal(signal.SIGINT, handler)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous)
    if pending:
        if callable(previous):
            previous(*pending[-1])
        elif previous == signal.SIG_DFL:
            raise KeyboardInterrupt()


def load_os_builder(checkout):
    """Import laser_os (or cannoli_os, which exposes the same Fit/images/signature/ota modules)."""
    root = os.path.abspath(checkout)
    if root not in sys.path:
        sys.path.insert(0, root)
    for pkg in ('laser_os', 'cannoli_os'):
        if os.path.isdir(os.path.join(root, pkg)):
            return (
                importlib.import_module(pkg + '.fit'),
                importlib.import_module(pkg + '.images'),
                importlib.import_module(pkg + '.signature'),
                importlib.import_module(pkg + '.ota'),
            )
    fail('no laser_os or cannoli_os package found in %s' % checkout)


def load_push():
    spec = importlib.util.spec_from_file_location(
        'push_churro_rootfs', os.path.join(HERE, 'linux', 'push-churro-rootfs.py')
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check_fastboot_version(exe='fastboot'):
    try:
        r = subprocess.run([exe, '--version'], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as e:
        fail('cannot run %s --version (%s)' % (exe, e))
    ver = ((r.stdout or '') + (r.stderr or '')).strip()
    if r.returncode != 0 or not FASTBOOT_34_RE.search(ver):
        fail('fastboot must be Android platform-tools 34.0.x (got %r): its pre-flash getvar sequence '
             'is the one verified against the Pop U-Boot' % (ver.splitlines()[0] if ver else 'no output'))
    return ver.splitlines()[0]


def check_avb_absent(data, label):
    if len(data) >= 64 and data[-64:-60] == b'AVBf':
        fail('%s carries an AVB footer (AVBf): fastboot would relocate it and alter the image' % label)


def check_flash_volume(vol, size):
    if not vol or not re.fullmatch(r'[a-z0-9_]+', vol):
        fail('refusing malformed volume name %r' % (vol,))
    for raw in RAWNAMES:
        if vol == raw or raw.startswith(vol) or vol.startswith(raw):
            fail('refusing volume %r: matches or prefixes raw MTD/BL2 partition %r' % (vol, raw))
    if vol in SPECIAL:
        fail('refusing special fastboot target %r' % vol)
    if vol not in WRITABLE:
        fail('refusing to write non-allowlisted volume %r (allowed: %s)' % (vol, ', '.join(sorted(WRITABLE))))
    if vol not in VOLMAX or not (0 < size <= VOLMAX[vol]):
        fail('%s (%d bytes) exceeds volume %s limit (%d bytes)' % (vol, size, vol, VOLMAX.get(vol, 0)))


def parse_cpio_names(blob):
    """Decompress an xz/gzip/raw newc initramfs image and return its set of normalized entry paths."""
    if blob.startswith(b'\xfd7zXZ\x00'):
        raw = lzma.decompress(blob)
    elif blob.startswith(b'\x1f\x8b'):
        raw = gzip.decompress(blob)
    else:
        raw = blob
    names = set()
    pos = 0
    while pos + 110 <= len(raw):
        magic = raw[pos:pos + 6]
        if magic not in (b'070701', b'070702'):
            fail('ramdisk-1 is not a newc cpio archive')
        try:
            filesize = int(raw[pos + 54:pos + 62], 16)
            namesize = int(raw[pos + 94:pos + 102], 16)
        except ValueError:
            fail('malformed newc cpio header in ramdisk-1')
        nstart = pos + 110
        nend = nstart + namesize
        if nend > len(raw):
            fail('truncated cpio filename in ramdisk-1')
        entry = raw[nstart:nend].rstrip(b'\0').decode('utf-8', 'replace').lstrip('./')
        pos = (nend + 3) & ~3
        if pos + filesize > len(raw):
            fail('truncated cpio payload in ramdisk-1')
        if entry == 'TRAILER!!!':
            break
        if entry:
            names.add(entry)
        pos = (pos + filesize + 3) & ~3
    return names


def check_kernel_fit(fit_mod, path, want_ro, flag_name):
    """Offline check of --ro-fit or --boot-fit: size, FIT magic, AVB absence, component hashes,
    amazon,churro compatible, MTD partition read-only flags, and initramfs cpio contents."""
    if not os.path.isfile(path) or os.path.islink(path):
        fail('%s: %s must be an existing regular file' % (flag_name, path))
    raw = pathlib.Path(path).read_bytes()
    if len(raw) < 40 or raw[:4] != b'\xd0\x0d\xfe\xed':
        fail('%s: %s is not a FIT image' % (flag_name, path))
    if len(raw) > BOOT_LIMIT:
        fail('%s: %s (%d bytes) exceeds boot_b limit (%d bytes)' % (flag_name, path, len(raw), BOOT_LIMIT))
    check_avb_absent(raw, path)
    try:
        top = fit_mod.Fit(raw)
    except Exception as e:
        fail('%s: malformed FIT (%s)' % (flag_name, e))
    checked_imgs = 0
    for node in list(top.nodes):
        if node.count('/') == 2 and node.startswith('/images/'):
            if (node, 'data') not in top.props or (node + '/hash-1', 'value') not in top.props:
                fail('%s: %s lacks data or hash-1/value' % (flag_name, node))
            algo = top.prop(node + '/hash-1', 'algo').rstrip(b'\0')
            if algo != b'sha256':
                fail('%s: %s hash-1 uses %r, expected sha256' % (flag_name, node, algo))
            data = top.prop(node, 'data')
            if hashlib.sha256(data).digest() != top.prop(node + '/hash-1', 'value'):
                fail('%s: %s SHA-256 does not match its FIT hash-1' % (flag_name, node))
            checked_imgs += 1
    if checked_imgs == 0 or ('/images/fdt-1', 'data') not in top.props:
        fail('%s: FIT has no /images/fdt-1' % flag_name)
    if ('/images/ramdisk-1', 'data') not in top.props:
        fail('%s: FIT has no /images/ramdisk-1' % flag_name)
    try:
        dtb = fit_mod.Fit(top.prop('/images/fdt-1', 'data'))
    except Exception as e:
        fail('%s: malformed fdt-1 DTB (%s)' % (flag_name, e))
    if ('/', 'compatible') not in dtb.props:
        fail('%s: fdt-1 DTB lacks root compatible' % flag_name)
    compat = [s.decode('ascii', 'replace') for s in dtb.prop('/', 'compatible').split(b'\0') if s]
    if COMPATIBLE not in compat:
        fail('%s: fdt-1 compatible is %r, expected %s' % (flag_name, compat, COMPATIBLE))
    labels = {}
    for (node, prop) in dtb.props:
        if prop == 'label' and '/partitions/' in node:
            lbl = dtb.prop(node, 'label').rstrip(b'\0').decode('ascii', 'replace')
            labels[lbl] = (node, 'read-only') in dtb.props
    want_parts = {name for _, name, _ in RAW_MTD_PARTITIONS} | {'ubi0'}
    if set(labels) != want_parts:
        fail('%s: fdt-1 MTD partitions are %s, expected %s' % (flag_name, sorted(labels), sorted(want_parts)))
    for _, raw_name, _ in RAW_MTD_PARTITIONS:
        if not labels[raw_name]:
            fail('%s: raw partition %s is not marked read-only in fdt-1' % (flag_name, raw_name))

    cpio_entries = parse_cpio_names(top.prop('/images/ramdisk-1', 'data'))
    if want_ro:
        if not labels['ubi0']:
            fail('%s: ubi0 is writable in %s (pass boot-churro-flash.fit)' % (flag_name, path))
        if 'sbin/t5-ubiattach' not in cpio_entries or 'bin/bench-net' not in cpio_entries:
            fail('%s: ramdisk lacks sbin/t5-ubiattach or bin/bench-net (pass boot-churro-flash.fit, not plain boot-churro.fit)'
                 % flag_name)
        if 'sbin/slotctl' in cpio_entries:
            fail('%s: ramdisk is a slot-boot FIT, not the read-only verification FIT' % flag_name)
    else:
        if labels['ubi0']:
            fail('%s: ubi0 is read-only in %s (pass boot-churro-techo5.fit)' % (flag_name, path))
        for req in ('sbin/t5-ubiattach', 'sbin/slotctl', 'init.rescue'):
            if req not in cpio_entries:
                fail('%s: ramdisk lacks %s (pass boot-churro-techo5.fit, not a bench or RAM-only FIT)'
                     % (flag_name, req))
    return len(raw), sha(raw)


def find_el3_handoff_source(echo64_dir):
    for rel in (os.path.join('scripts', 'uboot-el3-handoff.S'), 'uboot-el3-handoff.S'):
        cand = os.path.join(os.path.abspath(echo64_dir), rel)
        if os.path.isfile(cand) and not os.path.islink(cand):
            return cand
    fail('no scripts/uboot-el3-handoff.S in %s (pass a b0bs0n/echo64 checkout to --echo64)' % echo64_dir)


def assemble_el3_stub(echo64_dir, as_exe='aarch64-linux-gnu-as', objcopy_exe='aarch64-linux-gnu-objcopy'):
    """Assemble echo64's GPL-2.0 scripts/uboot-el3-handoff.S at build time without embedding its bytes."""
    src = find_el3_handoff_source(echo64_dir)
    with tempfile.TemporaryDirectory(prefix='churro-el3-') as d:
        obj = os.path.join(d, 'el3.o')
        out = os.path.join(d, 'el3.bin')
        r1 = subprocess.run([as_exe, '-o', obj, src], capture_output=True, text=True)
        if r1.returncode != 0:
            fail('assembling %s failed: %s' % (src, (r1.stderr or r1.stdout).strip()))
        r2 = subprocess.run([objcopy_exe, '-O', 'binary', '-j', '.text', obj, out], capture_output=True, text=True)
        if r2.returncode != 0:
            fail('objcopy on %s failed: %s' % (src, (r2.stderr or r2.stdout).strip()))
        stub = pathlib.Path(out).read_bytes()
    if len(stub) != FDT_STUB_LEN or stub[-4:] != bytes.fromhex('e0039fd6'):
        fail('assembled EL3 handoff stub has unexpected size (%d, want %d) or lacks trailing eret'
             % (len(stub), FDT_STUB_LEN))
    return stub


def build_ubiwipe(out_path, cc_exe='aarch64-linux-gnu-gcc'):
    src = os.path.join(HERE, 'linux', 'churro-ubiwipe.c')
    if not os.path.isfile(src):
        fail('missing %s' % src)
    tmp = out_path + '.tmp'
    r = subprocess.run([cc_exe, '-static', '-O2', '-Wall', '-Wextra', '-Werror', '-o', tmp, src],
                       capture_output=True, text=True)
    if r.returncode != 0:
        fail('compiling churro-ubiwipe failed: %s' % (r.stderr or r.stdout).strip())
    os.replace(tmp, out_path)
    return out_path


def find_uboot_fireos_key(uboot_payload):
    """Extract Amazon U-Boot's compiled-in key-fireos-production (2048-bit modulus, exponent)
    via its R_AARCH64_RELATIVE (.rela.dyn) table so stock boot_a / boot_b FITs can be verified."""
    needle = b'key-fireos-production\x00'
    if uboot_payload.count(needle) != 1:
        fail('expected unique key-fireos-production entry in stock U-Boot payload')
    kfp_vma = UBOOT_LOAD_VMA + uboot_payload.index(needle)
    matches = []
    for off in range(0, len(uboot_payload) - 72, 8):
        ro, ri, ra = struct.unpack_from('<3Q', uboot_payload, off)
        if ri != 0x403 or ra != kfp_vma:
            continue
        mod_off = exp_off = None
        for off2 in range(off, min(off + 240, len(uboot_payload) - 24), 24):
            ro2, ri2, ra2 = struct.unpack_from('<3Q', uboot_payload, off2)
            if ri2 == 0x403 and ro2 == ro + 40:
                mod_off = ra2 - UBOOT_LOAD_VMA
            elif ri2 == 0x403 and ro2 == ro + 64:
                exp_off = ra2 - UBOOT_LOAD_VMA
        if (mod_off is not None and exp_off is not None
                and 0 <= mod_off <= len(uboot_payload) - 256
                and 0 <= exp_off <= len(uboot_payload) - 8):
            mod = int.from_bytes(uboot_payload[mod_off:mod_off + 256], 'big')
            exp = int.from_bytes(uboot_payload[exp_off:exp_off + 8], 'big')
            if mod.bit_length() == 2048 and (mod & 1) == 1 and exp >= 3:
                matches.append((mod, exp))
    if len(matches) != 1:
        fail('expected unique key-fireos-production RSA-2048 key in stock U-Boot payload, found %d'
             % len(matches))
    return matches[0]


def extract_t5conf_host_pubkey(img):
    """Extract the OpenSSH host public key line from a verified T5CONF01 tee2 image, if present."""
    check_t5conf(img)
    nl = img.find(b'\n', 0, T5CONF_HDR)
    plen = int(img[:nl].split(b' ')[1])
    payload = img[T5CONF_HDR:T5CONF_HDR + plen]
    with tarfile.open(fileobj=io.BytesIO(payload), mode='r:') as tf:
        for ti in tf.getmembers():
            if ti.name == 'dropbear_ed25519_host_key':
                return dropbear_pubkey_line(tf.extractfile(ti).read())
    return None


def find_key_fit(fit_mod, bl2_bytes):
    """Locate the embedded FDT holding /signature/key-fit inside brhgptlk_0.img."""
    pos = 0
    found = []
    while True:
        idx = bl2_bytes.find(b'\xd0\x0d\xfe\xed', pos)
        if idx < 0:
            break
        try:
            cand = fit_mod.Fit(bl2_bytes[idx:])
            if ('/signature/key-fit', 'rsa,modulus') in cand.props and ('/signature/key-fit', 'rsa,exponent') in cand.props:
                found.append(cand)
        except Exception:
            pass
        pos = idx + 4
    if len(found) != 1:
        fail('expected exactly one /signature/key-fit FDT in brhgptlk_0, found %d' % len(found))
    return found[0]


def fetch_ota(work, given_ota=None, force_redownload=False):
    if given_ota:
        path = os.path.abspath(os.path.expanduser(given_ota))
        if not os.path.isfile(path):
            fail('--ota: no %s' % path)
        return path
    path = os.path.join(work, OTA_NAME)
    if os.path.isfile(path) and not force_redownload:
        return path
    note('fetching the 8349 OTA (%s)' % OTA_NAME)
    tmp = path + '.part'
    req = urllib.request.Request(OTA_URL, headers={'User-Agent': 'techo5-install-churro'})
    try:
        with urllib.request.urlopen(req, timeout=120) as src, open(tmp, 'wb') as out:
            total = 0
            while True:
                chunk = src.read(1 << 20)
                if not chunk:
                    break
                total += len(chunk)
                if total > OTA_MAX_BYTES:
                    raise OSError('download exceeded %d MiB safety limit' % (OTA_MAX_BYTES >> 20))
                out.write(chunk)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        if os.path.exists(tmp):
            os.remove(tmp)
        fail('fetching %s failed (%s); download it by hand and pass --ota' % (OTA_NAME, e))
    os.replace(tmp, path)
    return path


def extract_8349(ota_mod, work, img_dir, given_ota=None):
    """Extract uboot.img and brhgptlk_0.img from the 8349 OTA, verifying both pinned SHA-256 digests."""
    os.makedirs(img_dir, exist_ok=True)
    have = all(
        os.path.isfile(os.path.join(img_dir, name)) and sha_file(os.path.join(img_dir, name)) == want
        for name, want in STOCK_8349.items()
    )
    if have:
        return
    for attempt in (1, 2):
        ota_path = fetch_ota(work, given_ota, force_redownload=(attempt == 2))
        with tempfile.TemporaryDirectory(prefix='churro-ota-', dir=img_dir) as tmp:
            try:
                with zipfile.ZipFile(ota_path) as archive:
                    ota_mod.extract_payload(archive=archive, wanted=('uboot', 'brhgptlk_0'), work=pathlib.Path(tmp))
            except Exception as e:
                if attempt == 1 and not given_ota:
                    note('cached %s could not be extracted (%s); downloading it again' % (OTA_NAME, e))
                    continue
                fail('extracting uboot and brhgptlk_0 from %s failed (%s)' % (ota_path, e))
            bad = False
            for name, want in STOCK_8349.items():
                cand = os.path.join(tmp, name)
                if not os.path.isfile(cand) or sha_file(cand) != want:
                    bad = True
                    if attempt == 2 or given_ota:
                        got = sha_file(cand) if os.path.isfile(cand) else 'missing'
                        fail('%s from %s has sha256 %s, want %s' % (name, ota_path, got, want))
            if bad:
                note('cached %s failed inner checksum; downloading it again' % OTA_NAME)
                continue
            for name in STOCK_8349:
                os.replace(os.path.join(tmp, name), os.path.join(img_dir, name))
            return


def _b_insn(frm, to):
    if (to - frm) % 4 != 0:
        fail('unaligned AArch64 branch target 0x%x -> 0x%x' % (frm, to))
    imm = (to - frm) >> 2
    if not (-(1 << 25) <= imm < (1 << 25)):
        fail('AArch64 branch out of range 0x%x -> 0x%x' % (frm, to))
    return struct.pack('<I', 0x14000000 | (imm & 0x3FFFFFF))


def _pad_env(entry, slot_len):
    if b'$' in entry.replace(b'${', b''):
        fail('bare $variable is not expanded by Pop U-Boot simple parser: %r' % entry)
    if entry.rstrip(b' ').endswith(b';'):
        fail('trailing semicolon in U-Boot environment entry: %r' % entry)
    if len(entry) > slot_len - 1:
        fail('environment entry %r (%d bytes) exceeds %d-byte slot' % (entry, len(entry), slot_len))
    return entry + b' ' * (slot_len - 1 - len(entry)) + b'\x00'


def _replace_unique_nul_framed(buf, old_entry, new_entry, label):
    needle = b'\x00' + old_entry
    if buf.count(needle) != 1:
        fail('%s: expected unique environment entry %r in U-Boot payload, found %d'
             % (label, old_entry[:24], buf.count(needle)))
    off = buf.index(needle) + 1
    padded = _pad_env(new_entry, len(old_entry))
    buf[off:off + len(old_entry)] = padded


# The RAM access loader for these builds answers version-bootloader with a TECHO5 marker of the same
# length as its stock version (U-Boot 2019.04-g<hex> becomes U-Boot 2019.04-t<f...>), so the installer
# knows when it is the one running: the stock 8349 U-Boot answers the same version as an unmarked copy.
MARKED_BUILDS = frozenset({'8349'})


def loader_marker(version):
    m = re.fullmatch(r'U-Boot 2019\.04-g([0-9a-f]+)', version)
    if not m:
        fail('unexpected U-Boot version string %r to mark' % (version,))
    return 'U-Boot 2019.04-t' + 'f' * len(m.group(1))


def mark_loader_version(acc, build_id):
    """Replace every copy of the loader's version string with its same-length marker, in place, and check
    that no other byte changed."""
    before = bytes(acc)
    version = loader_version_of(before)
    old, new = version.encode('ascii'), loader_marker(version).encode('ascii')
    if len(old) != len(new):
        fail('U-Boot %s version marker length mismatch' % build_id)
    spans = []
    pos = before.find(old)
    while pos >= 0:
        spans.append((pos, pos + len(old)))
        acc[pos:pos + len(old)] = new
        pos = before.find(old, pos + len(old))
    if not spans:
        fail('U-Boot %s version string not found to mark' % build_id)
    after = bytes(acc)
    if len(after) != len(before) or any(
            before[i] != after[i] and not any(a <= i < b for a, b in spans) for i in range(len(before))):
        fail('U-Boot %s version marker changed bytes outside the version string' % build_id)
    if loader_version_of(after) != new.decode('ascii'):
        fail('U-Boot %s marked loader does not report its marker' % build_id)


def loader_version_of(payload):
    matches = re.findall(rb'\x00(U-Boot 2019\.04-[gt][0-9a-f]+)\x00', bytes(payload))
    uniq = sorted(set(m.decode('ascii') for m in matches))
    if len(uniq) != 1:
        fail('could not identify unique U-Boot version string in loader payload (found %r)' % (uniq,))
    return uniq[0]


def identify_stock_uboot(fit_mod, sig_mod, uboot_raw, bl2_raw):
    """Parse a stock uboot.img or uboot_a.img volume dump, refuse shadowed FITs, verify RSA-PSS
    signature under BL2's key-fit and anti-rollback version 2, and match the known 2023/8349 builds."""
    if len(uboot_raw) < 40 or uboot_raw[:4] != b'\xd0\x0d\xfe\xed':
        fail('stock U-Boot does not start with FIT magic')
    key = find_key_fit(fit_mod, bl2_raw)
    try:
        total = struct.unpack('>I', uboot_raw[4:8])[0]
        if total < 40 or total > len(uboot_raw):
            fail('stock U-Boot FIT totalsize %d out of range' % total)
        stock = fit_mod.Fit(uboot_raw[:total])
    except Exception as e:
        fail('cannot parse stock U-Boot FIT (%s)' % e)
    if '/images/archive' in stock.nodes or '/images/archive/kernel-1' in stock.nodes:
        fail('U-Boot FIT already carries an archive shadow node (not a stock U-Boot)')
    if ('/configurations/conf-1', 'anti-rollback-version') in stock.props:
        ar = struct.unpack('>I', stock.prop('/configurations/conf-1', 'anti-rollback-version'))[0]
        if ar != UBOOT_ANTI_ROLLBACK:
            fail('U-Boot anti-rollback-version is %d, expected %d' % (ar, UBOOT_ANTI_ROLLBACK))
    if not sig_mod.verify_pss(stock, key):
        fail('stock U-Boot does not verify under BL2 key-fit')
    payload = stock.prop(sig_mod.IMAGE, 'data')
    psha = sha(payload)
    for build_id, spec in UBOOT_BUILDS.items():
        if len(payload) == spec['payload_len'] and psha == spec['payload_sha256']:
            return build_id, spec, stock, key, payload
    fail('unsupported Pop U-Boot payload (len %d, sha256 %s); refusing to patch unknown bootloader'
         % (len(payload), psha))


def build_loaders_from_bytes(fit_mod, img_mod, sig_mod, uboot_raw, bl2_raw, el3_stub):
    """Build both 'access' (RAM fastboot + EL3->EL2 handoff) and 'techo5b' (slot B 2c-nofallback)
    from a verified stock Pop U-Boot + BL2 pair. Returns (build_id, version_str, access_bytes, techo5b_bytes)."""
    build_id, spec, stock, key, orig_payload = identify_stock_uboot(fit_mod, sig_mod, uboot_raw, bl2_raw)
    unlock_old = bytes.fromhex(spec['unlock_old'])
    unlock_new = bytes.fromhex(UNLOCK_NEW)
    if orig_payload[UNLOCK_OFF:UNLOCK_OFF + len(unlock_old)] != unlock_old:
        fail('U-Boot %s unlock preimage mismatch at +0x%x' % (build_id, UNLOCK_OFF))

    def seal(patched_payload, kind, pinned_sha):
        built = img_mod.shadow(stock, key, bytes(patched_payload))
        final = fit_mod.Fit(built)
        if (final.signed_stream(sig_mod.SIG) != stock.signed_stream(sig_mod.SIG)
                or not sig_mod.verify_pss(final, key)
                or final.prop(sig_mod.IMAGE + '/hash-1', 'value') != hashlib.sha256(bytes(patched_payload)).digest()):
            fail('%s (%s): re-sealed loader failed verification' % (kind, build_id))
        if ('/configurations/conf-1', 'anti-rollback-version') in final.props:
            ar = struct.unpack('>I', final.prop('/configurations/conf-1', 'anti-rollback-version'))[0]
            if ar != UBOOT_ANTI_ROLLBACK:
                fail('%s (%s): anti-rollback-version %d != %d' % (kind, build_id, ar, UBOOT_ANTI_ROLLBACK))
        if final.total > UBOOT_SLOT_SIZE:
            fail('%s (%s): FIT totalsize %d exceeds %d' % (kind, build_id, final.total, UBOOT_SLOT_SIZE))
        image = built[:final.total] + b'\xff' * (UBOOT_SLOT_SIZE - final.total)
        check_avb_absent(image, '%s-%s' % (kind, build_id))
        if pinned_sha and sha(image) != pinned_sha:
            fail('%s (%s) sha256 %s did not match hardware-pinned %s'
                 % (kind, build_id, sha(image), pinned_sha))
        return image

    # 1. access (RAM-only: P1 unlock + fdt_help_text EL3->EL2 stub + s1/fastboot env).
    acc = bytearray(orig_payload)
    acc[UNLOCK_OFF:UNLOCK_OFF + len(unlock_new)] = unlock_new
    if acc[EL3_OFF:EL3_OFF + 4] != bytes.fromhex(EL3_OLD):
        fail('U-Boot %s EL3 branch site mismatch at +0x%x' % (build_id, EL3_OFF))
    if acc.count(FDT_HELP_HEAD) != 1:
        fail('U-Boot %s fdt help text cave not unique' % build_id)
    cave_off = acc.index(FDT_HELP_HEAD)
    if (cave_off + FDT_STUB_OFF) % 4 != 0:
        fail('U-Boot %s fdt help cave at +0x%x is not 4-byte aligned' % (build_id, cave_off))
    cave_old = bytes(acc[cave_off:cave_off + FDT_HELP_LEN])
    if not cave_old.endswith(FDT_HELP_TAIL) or acc[cave_off + FDT_HELP_LEN] != 0:
        fail('U-Boot %s fdt help cave length/tail mismatch at +0x%x' % (build_id, cave_off))
    if len(el3_stub) != FDT_STUB_LEN:
        fail('EL3 handoff stub must be %d bytes' % FDT_STUB_LEN)
    cave = bytearray(FDT_HELP_LEN)
    cave[:len(FDT_RAM_NOTE)] = FDT_RAM_NOTE
    cave[FDT_STUB_OFF:FDT_STUB_OFF + len(el3_stub)] = el3_stub
    acc[cave_off:cave_off + FDT_HELP_LEN] = cave
    acc[EL3_OFF:EL3_OFF + 4] = _b_insn(EL3_OFF, cave_off + FDT_STUB_OFF)
    _replace_unique_nul_framed(acc, ENV_MTK_BOOT_OLD, ENV_RAM_BOOT, 'access mtk_boot')
    _replace_unique_nul_framed(acc, ENV_REC_RD_OLD, ENV_RAM_S1, 'access recovery_rd_img')
    if build_id in MARKED_BUILDS:
        mark_loader_version(acc, build_id)
    access_img = seal(acc, 'access', spec['access_sha256'])

    # 2. techo5b (flash uboot_b 2c-nofallback: P1 unlock + boot boot_b or stop in fastboot; NO EL3 stub).
    t5b = bytearray(orig_payload)
    t5b[UNLOCK_OFF:UNLOCK_OFF + len(unlock_new)] = unlock_new
    _replace_unique_nul_framed(t5b, ENV_BOOT_RD_OLD, ENV_2CNF_B, 'techo5b boot_rd_img')
    _replace_unique_nul_framed(t5b, ENV_MTK_BOOT_OLD, ENV_2CNF_BOOT, 'techo5b mtk_boot')
    techo5b_img = seal(t5b, 'techo5b', spec['techo5b_sha256'])

    return build_id, loader_version_of(acc), access_img, techo5b_img


def misc_record_selects_b(rec_hex):
    """Whether an 8-byte misc +0x360 record (hex) makes BL2 pick slot B."""
    if not re.fullmatch(r'[0-9a-f]{16}', rec_hex or ''):
        return False
    rec = bytes.fromhex(rec_hex)
    if struct.unpack_from('<I', rec, 0)[0] != MISC_MAGIC:
        return False
    return (rec[6] & 15) > (rec[5] & 15) and bool(rec[6] & 0x80)


def misc_record_selects_a(rec_hex):
    """Whether an 8-byte misc +0x360 record (hex) makes BL2 pick slot A."""
    if not re.fullmatch(r'[0-9a-f]{16}', rec_hex or ''):
        return False
    rec = bytes.fromhex(rec_hex)
    if struct.unpack_from('<I', rec, 0)[0] != MISC_MAGIC:
        return False
    return (rec[5] & 15) > (rec[6] & 15) and bool(rec[5] & 0x80)


def refuse_unsupported_chain(bdir):
    """Run right after the backup on paths (a) and (b), before anything that writes, in every mode: the
    backed-up BL2 copies must be the factory boot chain TECHO5 has been run on. Returns brhgptlk_0's
    bytes. No BL2 copy may carry the newer BL2's fdt_check_range; brhgptlk_0 and brhgptlk_1 must be the
    same; brhgptlk_2/3 must be the same or erased."""
    bl2s = {}
    for _, name, _ in RAW_MTD_PARTITIONS:
        if name.startswith('brhgptlk_'):
            bl2s[name] = pathlib.Path(os.path.join(bdir, name + '.img')).read_bytes()
    if any(NEWER_BL2_MARK in raw for raw in bl2s.values()):
        fail('this Pop has the newer boot chain, and going on through its own fastboot or a rooted Fire OS has '
             'not been tried there. Nothing was written (backup kept); %s' % DOCS_HINT)
    bl2 = bl2s['brhgptlk_0']
    if bl2s['brhgptlk_1'] != bl2:
        fail('the two BL2 copies (brhgptlk_0, brhgptlk_1) differ, so which BL2 runs is not known; nothing '
             'was written (backup kept)')
    for extra in ('brhgptlk_2', 'brhgptlk_3'):
        if bl2s[extra] != bl2 and bl2s[extra] != b'\xff' * len(bl2s[extra]):
            fail('%s is neither erased nor the same BL2 as brhgptlk_0; nothing was written (backup kept)'
                 % extra)
    return bl2


def slot_b_loader_for_unlocked(fit_mod, img_mod, sig_mod, bdir, el3_stub, live_misc_rec, running_slot):
    """The techo5b image for uboot_b on a unit reached through its own unlocked fastboot (path a) or a
    rooted Fire OS (path b), from the unit's verified backup, or a stop after the backup with nothing
    written. Returns (source volume, build id, techo5b bytes).

    techo5b is the unit's own stock U-Boot re-sealed as a shadowed FIT, the image path (c) writes. BL2
    must take it from flash, or slot B does not start, and on a newer BL2 the USB window may give no way
    back. Paths (a) and (b) have not been run on a unit yet, so they write only where every check below
    holds, and refuse otherwise:
    - no BL2 copy (brhgptlk_0..3) carries the newer BL2's fdt_check_range, the two populated copies
      (brhgptlk_0, brhgptlk_1) are identical, and brhgptlk_2/3 are either the same or erased; the newer
      boot chain is not written to at all, whatever its uboot_a holds;
    - uboot_a is the stock factory 2023 U-Boot (signed, anti-rollback 2), so slot A stays bootable;
    - misc selects slot A and the running system reports slot A, so slot B is not the one in use.
      (U-Boot's current-slot follows misc, so on path (a) this repeats the misc check; what keeps slot A
      bootable is the stock factory uboot_a above.)"""
    bl2 = refuse_unsupported_chain(bdir)
    ua = pathlib.Path(os.path.join(bdir, 'uboot_a.img')).read_bytes()
    try:
        build_id = identify_stock_uboot(fit_mod, sig_mod, ua, bl2)[0]
    except techo5lib.Fail as e:
        fail('uboot_a in the backup is not a stock Pop U-Boot (%s), so slot A is not known to boot if '
             'slot B does not; nothing was written (backup kept)' % e)
    if build_id != '2023':
        fail('uboot_a is U-Boot build %s, not the factory 2023 build that TECHO5\'s slot-B loader has '
             'been run from; nothing was written (backup kept)' % build_id)
    if not misc_record_selects_a(live_misc_rec):
        fail('misc does not select slot A (%s): slot B may be the one this Pop starts, and the installer '
             'does not overwrite it from here; nothing was written (backup kept). Use the USB route '
             '(%s)' % (live_misc_rec, DOCS_HINT))
    if running_slot not in ('a', '_a'):
        fail('the running system does not report slot A (%r); nothing was written (backup kept)'
             % (running_slot,))
    _, _, _, techo5b = build_loaders_from_bytes(fit_mod, img_mod, sig_mod, ua, bl2, el3_stub)
    return 'uboot_a', build_id, techo5b


def make_dropbear_ed25519_host_key(seed=None):
    """Generate an 83-byte Dropbear Ed25519 private host key and its OpenSSH 'ssh-ed25519 <b64>' public key."""
    if seed is None:
        seed = secrets.token_bytes(32)
    if len(seed) != 32:
        fail('Ed25519 seed must be 32 bytes')
    h = bytearray(hashlib.sha512(seed).digest()[:32])
    h[0] &= 248
    h[31] &= 127
    h[31] |= 64
    scalar = int.from_bytes(h, 'little')
    px, py, pz, _ = techo5lib._point_mul(scalar, techo5lib._G)
    inv_z = pow(pz, techo5lib._P - 2, techo5lib._P)
    x = (px * inv_z) % techo5lib._P
    y = (py * inv_z) % techo5lib._P
    pub = (y | ((x & 1) << 255)).to_bytes(32, 'little')
    priv_blob = struct.pack('>I', 11) + b'ssh-ed25519' + struct.pack('>I', 64) + seed + pub
    ssh_wire = struct.pack('>I', 11) + b'ssh-ed25519' + struct.pack('>I', 32) + pub
    pub_line = 'ssh-ed25519 ' + base64.b64encode(ssh_wire).decode('ascii')
    return priv_blob, pub_line


def dropbear_pubkey_line(priv_blob):
    if len(priv_blob) != 83 or priv_blob[:19] != b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00@':
        fail('invalid Dropbear Ed25519 host key blob')
    pub = priv_blob[51:83]
    ssh_wire = struct.pack('>I', 11) + b'ssh-ed25519' + struct.pack('>I', 32) + pub
    return 'ssh-ed25519 ' + base64.b64encode(ssh_wire).decode('ascii')


def wpa_network_block(wifi_conf_text):
    """Turn techo5lib.wifi_conf's ssid=<hex>\\npsk=<hex> into a WPA2-PSK wpa_supplicant block."""
    kv = dict(line.split('=', 1) for line in wifi_conf_text.strip().splitlines() if '=' in line)
    ssid_hex = kv.get('ssid', '')
    psk_hex = kv.get('psk', '')
    if not re.fullmatch(r'(?:[0-9a-f]{2}){1,32}', ssid_hex) or not re.fullmatch(r'[0-9a-f]{64}', psk_hex):
        fail('malformed derived Wi-Fi configuration')
    return 'network={\n\tscan_ssid=1\n\tkey_mgmt=WPA-PSK\n\tssid=%s\n\tpsk=%s\n}\n' % (ssid_hex, psk_hex)


def norm_hostname(value):
    text = value.decode('ascii', 'strict') if isinstance(value, (bytes, bytearray)) else str(value)
    if text.endswith('\n'):
        text = text[:-1]
    if not HOSTNAME_RE.fullmatch(text):
        fail('hostname must match [a-z0-9][a-z0-9-]{0,31} (got %r)' % (text,))
    return (text + '\n').encode('ascii')


def build_t5conf(wpa_conf_text, authorized_keys_text, host_key_bytes, hostname=DEFAULT_HOSTNAME):
    """Build and self-check the 1-LEB (258,048 B) T5CONF01 config image for tee2."""
    if '\r' in wpa_conf_text or 'network={' not in wpa_conf_text:
        fail('wpa.conf must contain a LF-only network={ ... } block')
    if re.search(r'^\s*key_mgmt=.*SAE', wpa_conf_text, re.M):
        fail('wpa.conf requests SAE (WPA3): the rescue supplicant supports WPA2-PSK only')
    if not re.search(r'^\s*ssid=', wpa_conf_text, re.M) or not re.search(r'^\s*psk=', wpa_conf_text, re.M):
        fail('wpa.conf lacks ssid= or psk=')
    if '\r' in authorized_keys_text or 'PRIVATE KEY' in authorized_keys_text:
        fail('authorized_keys is malformed or contains a private key')
    key_lines = [l.strip() for l in authorized_keys_text.splitlines() if l.strip() and not l.startswith('#')]
    if not key_lines or not all(PUBKEY.fullmatch(l) for l in key_lines):
        fail('authorized_keys must contain valid SSH public key lines (ed25519, rsa, or ecdsa)')
    dropbear_pubkey_line(host_key_bytes)
    members = [
        ('authorized_keys', ('\n'.join(key_lines) + '\n').encode('ascii')),
        ('dropbear_ed25519_host_key', bytes(host_key_bytes)),
        ('hostname', norm_hostname(hostname)),
        ('wpa.conf', wpa_conf_text.encode('utf-8')),
    ]
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w', format=tarfile.USTAR_FORMAT) as tf:
        for mname, mdata in sorted(members):
            ti = tarfile.TarInfo(mname)
            ti.size = len(mdata)
            ti.mode = 0o600
            ti.mtime = 0
            ti.uid = 0
            ti.gid = 0
            ti.uname = ''
            ti.gname = ''
            tf.addfile(ti, io.BytesIO(mdata))
    payload = buf.getvalue()
    if not (0 < len(payload) <= T5CONF_MAX):
        fail('T5CONF01 payload size %d out of range' % len(payload))
    psha = sha(payload)
    hdr = ('T5CONF01 %d %s\n' % (len(payload), psha)).encode('ascii')
    if len(hdr) > T5CONF_HDR:
        fail('T5CONF01 header overflow')
    img = hdr + b'\0' * (T5CONF_HDR - len(hdr)) + payload
    img += b'\xff' * (LEB_SIZE - len(img))
    check_t5conf(img)
    return img


def check_t5conf(img):
    """Verify a 258,048-byte T5CONF01 image under the exact rules t5-flash enforces."""
    if len(img) != LEB_SIZE:
        fail('T5CONF01 image is %d bytes, expected %d' % (len(img), LEB_SIZE))
    check_avb_absent(img, 'T5CONF01')
    nl = img.find(b'\n', 0, T5CONF_HDR)
    if nl < 0:
        fail('T5CONF01 header lacks newline')
    fields = img[:nl].split(b' ')
    if (len(fields) != 3 or fields[0] != b'T5CONF01' or not fields[1].isdigit()
            or fields[1].startswith(b'0') or not re.fullmatch(rb'[0-9a-f]{64}', fields[2])):
        fail('T5CONF01 bad header')
    if any(img[nl + 1:T5CONF_HDR]):
        fail('T5CONF01 header padding is not NUL')
    plen = int(fields[1])
    if plen > T5CONF_MAX:
        fail('T5CONF01 payload length out of range')
    payload = img[T5CONF_HDR:T5CONF_HDR + plen]
    if sha(payload).encode('ascii') != fields[2]:
        fail('T5CONF01 payload SHA-256 mismatch')
    if img[T5CONF_HDR + plen:] != b'\xff' * (LEB_SIZE - T5CONF_HDR - plen):
        fail('T5CONF01 tail is not 0xFF')
    allowed = {'authorized_keys', 'dropbear_ed25519_host_key', 'hostname', 'wpa.conf'}
    seen = set()
    with tarfile.open(fileobj=io.BytesIO(payload), mode='r:') as tf:
        for ti in tf.getmembers():
            if not ti.isreg() or ti.name not in allowed or ti.name in seen:
                fail('T5CONF01 unexpected tar member %r' % (ti.name,))
            seen.add(ti.name)
            if ti.name == 'hostname':
                hb = tf.extractfile(ti).read()
                if norm_hostname(hb) != hb:
                    fail('T5CONF01 hostname is not normalized')
    if not {'authorized_keys', 'wpa.conf'}.issubset(seen):
        fail('T5CONF01 lacks required authorized_keys or wpa.conf')
    return seen


def ensure_private_dir(folder):
    os.makedirs(folder, mode=0o700, exist_ok=True)
    st_dir = os.lstat(folder)
    if stat.S_ISLNK(st_dir.st_mode) or not stat.S_ISDIR(st_dir.st_mode):
        fail('%s is not a plain directory' % folder)
    os.chmod(folder, 0o700)
    return folder


def write_private_exclusive(folder, filename, data):
    """Write secret bytes to folder/filename with mode 0700/0600 and O_NOFOLLOW."""
    ensure_private_dir(folder)
    path = os.path.join(folder, filename)
    if os.path.lexists(path):
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            fail('refusing symlink at %s' % path)
        os.remove(path)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(path, flags, 0o600)
    try:
        if hasattr(os, 'fchmod'):
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(data if isinstance(data, (bytes, bytearray)) else data.encode('utf-8'))
    except Exception:
        if os.path.exists(path):
            os.remove(path)
        raise
    return path


def unit_private_dir(work, serial):
    """Per-unit mode-0700 folder keyed by unit_tag_of(serial), isolating host and HA keys across units."""
    ensure_private_dir(work)
    priv_root = ensure_private_dir(os.path.join(work, 'private'))
    return ensure_private_dir(os.path.join(priv_root, unit_tag_of(serial)))


def build_misc_image(slot, stock_misc=None):
    """Build misc (258,048 B) for slot 'b' or 'a', preserving stock_misc bytes outside +0x365..+0x366."""
    if slot not in ('a', 'b'):
        fail('unknown slot %r' % (slot,))
    if stock_misc is not None:
        if len(stock_misc) != LEB_SIZE:
            fail('backed-up misc.img is %d bytes, expected %d' % (len(stock_misc), LEB_SIZE))
        if struct.unpack_from('<I', stock_misc, 0x360)[0] != MISC_MAGIC or stock_misc[0x364] != 1:
            fail('backed-up misc.img has unexpected A/B header at +0x360 (%s)'
                 % stock_misc[0x360:0x368].hex())
        img = bytearray(stock_misc)
        if slot == 'b':
            img[0x360:0x368] = MISC_RECORD_B
        else:
            if (img[0x365] & 15) <= (img[0x366] & 15) or not (img[0x365] & 0x80):
                img[0x360:0x368] = MISC_RECORD_A_DEFAULT
    else:
        img = bytearray(b'\x00' * 0x400 + b'\xff' * (LEB_SIZE - 0x400))
        img[0x360:0x368] = MISC_RECORD_B if slot == 'b' else MISC_RECORD_A_DEFAULT
    a_prio, b_prio = img[0x365] & 15, img[0x366] & 15
    a_ok, b_ok = bool(img[0x365] & 0x80), bool(img[0x366] & 0x80)
    if slot == 'b' and not (b_prio > a_prio and b_ok and a_ok):
        fail('misc slot B record %s would not select slot B safely' % img[0x360:0x368].hex())
    if slot == 'a' and not (a_prio > b_prio and a_ok):
        fail('misc slot A record %s would not select slot A safely' % img[0x360:0x368].hex())
    check_avb_absent(img, 'misc_' + slot)
    return bytes(img)


def find_pop_fastboot_usb():
    """On Linux, verify sysfs has at most one 1949:0690 device and return its USB serial list."""
    usb_root = '/sys/bus/usb/devices'
    if not os.path.isdir(usb_root):
        return None
    serials = []
    for entry in sorted(os.listdir(usb_root)):
        d = os.path.join(usb_root, entry)
        try:
            with open(os.path.join(d, 'idVendor')) as fv, open(os.path.join(d, 'idProduct')) as fp:
                vid, pid = fv.read().strip().lower(), fp.read().strip().lower()
        except OSError:
            continue
        if (vid, pid) == FASTBOOT_USB:
            try:
                with open(os.path.join(d, 'serial')) as fs:
                    s = fs.read().strip()
            except OSError:
                s = ''
            serials.append(s)
    return serials


@contextlib.contextmanager
def private_snapshot(path_or_bytes, label):
    """Copy an image into a mode-0600 temporary file, verify no AVB footer, and yield (path, size, sha256)."""
    data = pathlib.Path(path_or_bytes).read_bytes() if isinstance(path_or_bytes, (str, pathlib.Path)) else bytes(path_or_bytes)
    if not data:
        fail('%s is empty' % label)
    check_avb_absent(data, label)
    digest = sha(data)
    fd, snap = tempfile.mkstemp(prefix='churro-snap-', suffix='.img')
    try:
        if hasattr(os, 'fchmod'):
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
        yield snap, len(data), digest
    finally:
        if os.path.exists(snap):
            os.remove(snap)


class RamLoader:
    """The Pop's RAM-loaded access U-Boot over fastboot: enforces Pop volume/getvar safety rules."""

    retry_hint = 'power-cycle into the BL2 listener first'
    allow_no_bis = False

    def __init__(self, fastboot_exe='fastboot', expected_serial=None):
        self.exe = fastboot_exe
        self.serial = None
        self.expected_serial = expected_serial
        self.expected_version = None
        self.last_facts = {}

    def _run_fb(self, args, timeout):
        target = ['-s', self.serial] if self.serial else []
        try:
            r = subprocess.run([self.exe] + target + list(args), capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            fail('fastboot %s timed out after %d seconds; power-cycle the Pop and start over'
                 % (' '.join(args[:2]), timeout))
        return r.returncode, ((r.stdout or '') + (r.stderr or '')).strip()

    def getvar_raw(self, name):
        if name.startswith('partition-size:'):
            fail('refusing direct getvar %s on Pop U-Boot' % name)
        return self._run_fb(['getvar', name], timeout=30)

    def var(self, name):
        rc, text = self.getvar_raw(name)
        if rc != 0 or 'FAILED' in text:
            fail('fastboot getvar %s failed: %s' % (name, mask_serial(text, self.serial)[-300:]))
        for line in text.splitlines():
            if line.startswith(name + ': '):
                return line[len(name) + 2:].strip()
        fail('no %s in fastboot answer' % name)

    def verify_session(self, expected_version):
        """Confirm sole 1949:0690 device, pinned serial, product churro, expected U-Boot version,
        absence of flash-U-Boot marker t5, and presence of RAM-access marker bootimage_size."""
        if not expected_version:
            fail('RamLoader session has no expected bootloader version')
        self._pin_device()
        self.expected_version = expected_version

        got_ver = self.var('version-bootloader')
        if got_ver != expected_version:
            fail('version-bootloader is %r, expected %r' % (got_ver, expected_version))
        got_prod = self.var('product')
        if got_prod != PRODUCT:
            fail('not an Echo Pop (product %r, expected %s)' % (got_prod, PRODUCT))
        _, t5_out = self.getvar_raw('t5')
        if "FAILED (remote: 'Variable not implemented')" not in t5_out:
            fail('getvar t5 answered (%s): unit is in flash U-Boot B, not the RAM access loader'
                 % mask_serial(t5_out, self.serial)[-200:])
        if self.allow_no_bis and got_ver.startswith('U-Boot 2019.04-t'):
            _, bis_out = self.getvar_raw('bootimage_size')
            bis = parse_getvar(bis_out, 'bootimage_size') or '0'
        else:
            bis = self.var('bootimage_size')
        try:
            bis_val = int(bis, 16)
        except ValueError:
            bis_val = 0
        if bis_val <= 0 and not (self.allow_no_bis and got_ver.startswith('U-Boot 2019.04-t')):
            fail('getvar bootimage_size returned %r: RAM access loader environment s1 did not run' % bis)

    def _pin_device(self):
        """Confirm the sole 1949:0690 device and pin its serial across phases."""
        sysfs_serials = find_pop_fastboot_usb()
        if sysfs_serials is not None:
            if len(sysfs_serials) != 1:
                fail('expected exactly one %s:%s USB device, found %d'
                     % (FASTBOOT_USB[0], FASTBOOT_USB[1], len(sysfs_serials)))
            if not sysfs_serials[0] or not SERIAL_RE.fullmatch(sysfs_serials[0]):
                fail('fastboot USB device reported an invalid serial')
        rc, listing = self._run_fb(['devices'], timeout=20)
        if rc != 0:
            fail('fastboot devices failed')
        devs = [line.split()[0] for line in listing.splitlines() if line.strip()]
        if len(devs) != 1:
            fail('expected exactly one fastboot device, found %d; unplug any other Android/Echo device first'
                 % len(devs))
        ser = devs[0]
        if not SERIAL_RE.fullmatch(ser):
            fail('fastboot reported malformed serial')
        if sysfs_serials is not None and ser != sysfs_serials[0]:
            fail('fastboot device does not match the Pop on USB (%s:%s)' % FASTBOOT_USB)
        if self.expected_serial and ser != self.expected_serial:
            fail('fastboot USB unit changed across phases; refusing to continue')
        self.serial = ser
        self.expected_serial = ser

    def peek(self):
        """What the sole churro-side fastboot device reports, read-only: {getvar name: value or None}.
        Pins the serial like verify_session; refuses a second device or another unit."""
        self._pin_device()
        self.last_facts = read_fastboot_facts(self.getvar_raw)
        return self.last_facts

    def window(self, access_bytes):
        """Upload a RAM loader through BL2's USB window and wait for a fastboot device. Writes nothing."""
        from firebreak import laser
        from firebreak.ui import FatalError

        check_fastboot_version(self.exe)
        if laser.fastboot_devices().strip():
            fail('another fastboot device is already attached; unplug it or power-cycle the Pop first')
        if interactive():
            input("   Disconnect the Pop's power, wait 5 seconds, then press Enter: ")
        note('listening for MT8519 BL2 (0e8d:2000); plug the Pop in now (no buttons)')
        try:
            laser.through_window(access_bytes, fresh=True, seconds=180)
        except FatalError as e:
            fail('BL2 did not take the RAM access loader: ' + e.message)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not laser.fastboot_devices().strip():
            time.sleep(0.3)
        if not laser.fastboot_devices().strip():
            fail('RAM access loader fastboot did not appear in 30 seconds; nothing was written')

    def load(self, access_bytes, expected_version, detect=False):
        """Window upload, then the RAM access loader's session checks. With detect, a fastboot that is
        not the access loader (a newer BL2 ends in the unit's own U-Boot) is classified and its state
        returned instead of failing, so the caller can stop (locked) or go on through it (unlocked)."""
        self.window(access_bytes)
        if detect and not self._looks_like_access_loader():
            state = classify_fastboot(self.peek())
            if self.last_facts.get('version-bootloader') == expected_version:
                if self.allow_no_bis:
                    self.verify_session(expected_version)
                    return 'access-loader'
                # TECHO5's own RAM loader is running (it answers with its marker), but its environment s1 did
                # not set the boot variables: the newer boot chain. fastboot boot is never tried there.
                set_outcome('newer-chain')
                fail("TECHO5's RAM loader is running on this Pop's U-Boot (it answers %s), but its boot settings "
                     "did not take, as on the newer boot chain: Fire OS has updated this Pop. Starting a kernel "
                     "from the loader would reset it, so the installer stops before trying. Nothing was written "
                     "and nothing was booted; after a power cycle the Pop starts Fire OS. For a Pop like this, "
                     "add --flash-boot to a full install, --backup-only or --select-a; read what it does first; %s" % (expected_version, DOCS_HINT))
            if state != 'access-loader':
                return state
        self.verify_session(expected_version)
        note('RAM access loader ready (%s, product %s)' % (expected_version, PRODUCT))
        return 'access-loader'

    def _looks_like_access_loader(self):
        """The proven route's own two markers, read first so a benign odd reply to a variable that
        decides nothing on path (c) cannot stop it: t5 not implemented and bootimage_size above 0. The
        full session check (verify_session) follows either way."""
        self._pin_device()
        _, t5 = self.getvar_raw('t5')
        _, bis = self.getvar_raw('bootimage_size')
        try:
            bis_val = int(parse_getvar(bis, 'bootimage_size') or '0', 16)
        except ValueError:
            bis_val = 0
        return NOT_IMPLEMENTED in (t5 or '') and bis_val > 0

    def flash(self, vol, image_source):
        with private_snapshot(image_source, vol) as (snap, size, digest):
            check_flash_volume(vol, size)
            self.verify_session(self.expected_version)
            self._check_write(vol)
            _, hs = self.getvar_raw('has-slot:' + vol)
            hs_lines = [l.strip() for l in hs.splitlines()]
            if ('has-slot:%s: no' % vol) not in hs_lines and "FAILED (remote: 'Variable not implemented')" not in hs:
                fail('unexpected has-slot:%s reply (%s); stopping before write'
                     % (vol, mask_serial(hs, self.serial)[-200:]))
            mds_raw = self.var('max-download-size')
            try:
                mds = int(mds_raw, 0) if mds_raw.lower().startswith('0x') else int(mds_raw, 10)
            except ValueError:
                try:
                    mds = int(mds_raw, 16)
                except ValueError:
                    mds = 0
            if mds < size:
                fail('max-download-size (%r) is smaller than %s (%d bytes)' % (mds_raw, vol, size))
            note('writing %s (%d bytes, sha256 %s)' % (vol, size, digest[:16]))
            with uninterrupted():
                rc, text = self._run_fb(['flash', vol, snap], timeout=300)
            clean = mask_serial(text, self.serial)
            if rc != 0 or 'FAILED' in text or ('OKAY' not in text and 'Finished' not in text):
                fail('fastboot flash %s failed (exit %d: %s); do NOT retry in this session — %s'
                     % (vol, rc, clean[-300:], self.retry_hint))
            return size, digest

    def _check_write(self, vol):
        """Called on the facts of the session check made inside flash, just before the write. The RAM
        access loader has nothing more to check here."""

    def boot_ram_fit(self, fit_path):
        with private_snapshot(fit_path, 'RAM kernel FIT') as (snap, size, digest):
            if size > BOOT_LIMIT:
                fail('RAM kernel FIT (%d bytes) exceeds %d bytes' % (size, BOOT_LIMIT))
            self.verify_session(self.expected_version)
            note('RAM-booting read-only verification kernel (%d bytes, sha256 %s)' % (size, digest[:16]))
            rc, text = self._run_fb(['boot', snap], timeout=120)
            clean = mask_serial(text, self.serial)
            if rc != 0 or 'FAILED' in text:
                fail('fastboot boot failed (exit %d: %s)' % (rc, clean[-300:]))

    def reboot(self):
        """Restart the unit with `fastboot reboot`. The USB device disappears, so an answer that
        fails or times out is not an error: the unit is already gone when the loader resets."""
        with contextlib.suppress(Exception):
            self._run_fb(['reboot'], timeout=60)


def stage_ro_kernel_in_slot_b(loader, ro_fit, slot_b_uboot):
    """Write the read-only FIT, a no-fallback U-Boot, and the slot-B misc record, then reboot.

    `fastboot boot` of an unsigned FIT resets g0a0a16d units after 5.0 s, so slot B is made
    bootable instead: BL2 loads uboot_b, which runs `ubi read boot_b; bootm`. Slot A is not touched.
    Refuses to stage unless the unit reports current-slot as 'a' or '_a'. Returns {vol: (size, sha256)}."""
    cur_slot = loader.var('current-slot')
    if cur_slot not in ('a', '_a'):
        fail("refusing to stage slot B: current-slot is %r, expected 'a' or '_a' (nothing was written)" % cur_slot)
    staged_meta = {}
    for vol, src in (('boot_b', ro_fit), ('uboot_b', slot_b_uboot), ('misc', build_misc_image('b'))):
        staged_meta[vol] = loader.flash(vol, src)
        _STAGED[0] = True  # not before the first write: flash() checks first and may refuse
    loader.reboot()
    return staged_meta


FACT_VARS = ('product', 'version-bootloader', 'secure', 'unlock_status', 'unlocked', 'fastboot_locked',
             't5', 'bootimage_size', 'current-slot')
TRUE_WORDS = ('true', 'yes', '1')
# The one answer read as 'this bootloader has no such variable'; any other FAILED reply is not.
NOT_IMPLEMENTED = "FAILED (remote: 'Variable not implemented')"
# Read for display and for checks that refuse on None; an unclear answer is None, not a stop.
SOFT_FACT_VARS = frozenset({'secure', 'current-slot'})
FALSE_WORDS = ('false', 'no', '0')

# State -> path. a: the unit's own unlocked fastboot; b: rooted Fire OS over adb; c: today's USB route
# (BL2 window + RAM access loader); d: locked, not the factory boot chain: stop, nothing written.
STATE_PATH = {
    'unlocked': 'a',
    'rooted': 'b',
    'access-loader': 'c',
    'locked-factory': 'c',
    'fireos': 'c',
    'none': 'c',
    'locked': 'd',
    'techo5-uboot': 'stop',
    'own-loader': 'stop',
    'not-churro': 'stop',
    'ambiguous': 'stop',
}
PATH_TEXT = {
    'a': "path (a): back up and write slot B through this Pop's own unlocked fastboot",
    'b': 'path (b): back up and write slot B from the rooted Fire OS over adb',
    'c': "path (c): the USB route (BL2 window and TECHO5's RAM access loader), as for factory 2023 units",
    'd': 'path (d): stop; nothing is written',
    'stop': 'stop; nothing is written',
}
STATE_TEXT = {
    'unlocked': "fastboot of the Pop's own U-Boot, reporting unlocked",
    'rooted': 'Fire OS on adb with root',
    'access-loader': "TECHO5's RAM access loader already in fastboot (power-cycle the Pop before running)",
    'locked-factory': "Amazon's locked fastboot on the factory 2023 U-Boot",
    'fireos': 'Fire OS on adb without root',
    'none': 'no Pop on fastboot or adb (the USB route decides after the upload)',
    'locked': "Amazon's locked fastboot on a U-Boot other than the factory 2023 one",
    'techo5-uboot': "TECHO5's own slot-B U-Boot in fastboot (boot_b did not start)",
    'own-loader': "TECHO5's RAM loader, still running from an earlier try",
    'not-churro': 'a fastboot or adb device that is not an Echo Pop (churro)',
    'ambiguous': 'a fastboot whose lock answers disagree with each other',
}
DOCS_HINT = 'see "Which units" in docs/install-churro.md'
# The exact commands messages and the guide suggest (each is checked to parse in the tests). --check-pop
# needs nothing else; add --adb-root when root on the Pop comes from su, and --backups when the backups
# are not in the default folder.
CHECK_POP_CMD = 'python3 tools/install-churro.py --check-pop'
CHECK_POP_HOWTO = ('`%s` (add --adb-root if root on the Pop comes from su, and --backups <folder> if your '
                   'backups are not in the default folder)' % CHECK_POP_CMD)
DRY_RUN_CMD = ('python3 tools/install-churro.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder '
               '--echo64 ../echo64 --dry-run')
SHARE_HINT = ("when posting, post only the '== unit state' block, the 'chosen:' line and the 'result:' line")

# The one line of a run's outcome meant to be posted: fixed text from this table, never a path, serial or
# token. Any outcome not here prints the 'other' line.
RESULTS = {
    'locked': "stop: Amazon's locked fastboot on a U-Boot other than the factory 2023 one (path d); nothing written",
    'locked-factory': "stop: TECHO5's RAM loader did not take over on the factory U-Boot; nothing written",
    'techo5-uboot': "stop: the Pop is in TECHO5's own slot-B U-Boot; nothing written",
    'own-loader': "stop: TECHO5's RAM loader is still running from an earlier try; this run wrote nothing",
    'ambiguous': 'stop: the fastboot lock answers disagree; nothing written',
    'not-churro': 'stop: the device is not an Echo Pop; nothing written',
    'newer-chain': 'stop: Fire OS has updated this Pop (newer boot chain), so it needs --flash-boot; nothing written',
    'macronix-flash': 'stop: this Pop has a Macronix flash chip, which is not supported yet; nothing written',
    'macronix-flash-staged': ('stop: this Pop has a Macronix flash chip, which is not supported yet; slot B was '
                              'written by --flash-boot'),
    'untested-a': "stop: path (a) (the Pop's own fastboot) is not yet tested on a real unit; nothing written",
    'untested-b': 'stop: path (b) (rooted Fire OS) is not yet tested on a real unit; nothing written',
    'dry-run-a': "dry run finished; path (a) (the Pop's own fastboot) would be taken, behind --untested-route",
    'dry-run-b': 'dry run finished; path (b) (rooted Fire OS) would be taken, behind --untested-route',
    'dry-run-c': 'dry run finished; path (c) (the USB route) would be taken',
    'backup-done': 'backup finished; nothing was written to flash',
    'backup-done-staged': 'backup finished (boot_b and uboot_b were staged; misc is back on slot A)',
    'finished': 'finished',
    'other': 'other error (not shareable; ask on the issue)',
}
_OUTCOME = [None]
# True from the first finished --flash-boot write to slot B until misc is back on slot A: a run that stops in between
# must say how to start Fire OS again (main).
_STAGED = [False]
STAGED_HINT = ('slot B was written, so the Pop may not start Fire OS by itself. To start Fire OS again, run the '
               'installer with --select-a --flash-boot')


def set_outcome(key):
    if key not in RESULTS:
        key = 'other'
    _OUTCOME[0] = key


def parse_getvar(text, name):
    """The value of one `fastboot getvar` answer, or None when the bootloader answered that it has none
    (FAILED (remote: ...), for example 'Variable not implemented')."""
    if not text or 'FAILED' in text:
        return None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('(bootloader) '):
            line = line[len('(bootloader) '):]
        if line.startswith(name + ':'):
            val = line[len(name) + 1:].strip()
            return val or None
    return None


def read_fastboot_facts(getvar_raw):
    """Read-only getvars that tell the Pop's boot states apart, {name: value or None}. None only when the
    bootloader itself answered that it has no such variable; a getvar that fails any other way (no
    answer, fastboot error, a reply without the variable) stops the run rather than being read as
    'not reported'."""
    facts = {}
    for name in FACT_VARS:
        rc, text = getvar_raw(name)
        text = text or ''
        if NOT_IMPLEMENTED in text:
            facts[name] = None
            continue
        val = parse_getvar(text, name)
        if rc != 0 or val is None:
            if name in SOFT_FACT_VARS:
                # Shown, never relied on: anything that needs it (path a's slot check) treats None as no.
                facts[name] = None
                continue
            fail('fastboot getvar %s gave no clear answer (exit %s); stopping with nothing written' % (name, rc))
        facts[name] = val
    return facts


def _lock_words(facts):
    """(says unlocked, says locked, unclear) from unlock_status, unlocked and fastboot_locked."""
    yes = no = unclear = False
    for key in ('unlock_status', 'unlocked'):
        v = (facts.get(key) or '').lower()
        if not v:
            continue
        if v in TRUE_WORDS:
            yes = True
        elif v in FALSE_WORDS:
            no = True
        else:
            unclear = True
    fl = (facts.get('fastboot_locked') or '').lower()
    if fl in TRUE_WORDS:
        no = True
    elif fl and fl not in FALSE_WORDS:
        unclear = True
    return yes, no, unclear


def classify_fastboot(facts):
    """The unit's state from what its fastboot reports (see STATE_PATH). Unlocked needs an affirmative
    answer and no answer saying otherwise; answers that disagree are 'ambiguous' and stop the run."""
    if facts.get('product') != PRODUCT:
        return 'not-churro'
    if facts.get('t5') is not None:
        return 'techo5-uboot'
    try:
        bis = int(facts.get('bootimage_size') or '0', 16)
    except ValueError:
        bis = 0
    if bis > 0:
        return 'access-loader'
    # Its version is this installer's own marker (loader_marker), whatever it says about the lock.
    if re.fullmatch(r'U-Boot 2019\.04-tf+', facts.get('version-bootloader') or ''):
        return 'own-loader'
    yes, no, unclear = _lock_words(facts)
    if yes and (no or unclear):
        return 'ambiguous'
    if yes:
        return 'unlocked'
    if facts.get('version-bootloader') == FACTORY_UBOOT_VERSION:
        return 'locked-factory'
    return 'locked'


def detection(state, serial=None, facts=None, root=None, props=None):
    return {'state': state, 'path': STATE_PATH[state], 'serial': serial, 'facts': dict(facts or {}),
            'root': root, 'props': dict(props or {})}


# What the unit-state block may show (it is meant to be posted): only these getvars and properties, each
# only when its value has the expected form, never a serial, address, name or anything else per unit.
DISPLAY_FACTS = {
    'product': r'[a-z0-9_-]{1,32}',
    'version-bootloader': r'U-Boot 2019\.04-[gt][0-9a-f]{4,16}',
    'secure': r'yes|no',
    'unlock_status': r'true|false|yes|no|0|1',
    'unlocked': r'true|false|yes|no|0|1',
    'fastboot_locked': r'true|false|yes|no|0|1',
    'bootimage_size': r'(0x)?[0-9a-fA-F]{1,10}',
    'current-slot': r'_?[ab]',
}
DISPLAY_PROPS = {
    'ro.product.device': r'[a-z0-9_-]{1,32}',
    'ro.build.version.number': r'[0-9]{1,24}',
    'ro.boot.slot_suffix': r'_[ab]',
}


def shown_value(value, pattern):
    if value is None or value == '':
        return 'not reported'
    return value if re.fullmatch(pattern, value) else 'answered (not shown)'


def show_detection(det):
    """The unit-state block, meant to be posted: an allowlist of getvars and properties only, so the serial
    (kept internally for the identity checks) and other per-unit values never appear."""
    step('unit state: %s' % STATE_TEXT[det['state']])
    for k in FACT_VARS:
        if k not in det['facts']:
            continue
        if k in DISPLAY_FACTS:
            note('getvar %-18s %s' % (k, shown_value(det['facts'][k], DISPLAY_FACTS[k])))
        else:
            note('getvar %-18s %s' % (k, 'not reported' if det['facts'][k] is None else 'answered (not shown)'))
    for k in sorted(det['props']):
        if k in DISPLAY_PROPS:
            note('%-28s %s' % (k, shown_value(det['props'][k], DISPLAY_PROPS[k])))
    if det['root']:
        note('root on adb: %s' % ('adbd runs as root' if det['root'] == 'adbd' else 'su'))
    note('chosen: ' + PATH_TEXT[det['path']])


def refuse_state(det):
    """Stop, with nothing written, for path (d) and the states no path takes."""
    facts = det['facts']
    st = det['state']
    set_outcome(st)
    if st == 'locked':
        fail("this Pop's fastboot is Amazon's own and locked (version-bootloader %r, secure %r, unlock_status "
             "%r), and it is not the factory 2023 boot chain the USB route works on. Nothing was written; the "
             "Pop boots Fire OS as before. TECHO5 goes on from a Pop that is already unlocked or rooted; for "
             "unlocking, see the XDA Echo threads and firebreak; %s"
             % (facts.get('version-bootloader'), facts.get('secure'), facts.get('unlock_status'), DOCS_HINT))
    if st == 'locked-factory':
        fail("TECHO5's RAM access loader did not take over: the fastboot that answered is Amazon's locked one "
             'on the factory U-Boot. Nothing was written. Power-cycle the Pop and run again, checking the '
             'D+/D- contact and a direct USB port; %s' % DOCS_HINT)
    if st == 'techo5-uboot':
        fail("this Pop is stopped in TECHO5's own slot-B U-Boot (boot_b did not start). Nothing was written. "
             'The installer does not write through that fastboot. On the factory boot chain (the only one '
             'TECHO5 installs on) BL2\'s USB window opens at every power-on before U-Boot: power-cycle the '
             'Pop with nothing on fastboot or adb and run the installer with --update-kernel, --select-a or '
             '--restore; %s' % DOCS_HINT)
    if st == 'own-loader':
        fail("TECHO5's RAM loader is still running on this Pop from an earlier try. This run wrote nothing. Unplug "
             "the Pop's power, wait 5 seconds and leave it unplugged. Then run the installer again and plug the "
             'power in only when it asks; %s' % DOCS_HINT)
    if st == 'ambiguous':
        fail("this Pop's fastboot gives lock answers that disagree (unlock_status %r, unlocked %r, "
             'fastboot_locked %r), so it is not taken as unlocked. Nothing was written'
             % (facts.get('unlock_status'), facts.get('unlocked'), facts.get('fastboot_locked')))
    if st == 'not-churro':
        fail('the device on fastboot or adb is not an Echo Pop (product %r); unplug other Android/Echo '
             'devices. Nothing was written' % (facts.get('product') or det['props'].get('ro.product.device'),))
    fail('no install path for state %r; nothing was written' % st)


class AdbRoot:
    """A rooted Fire OS over adb: every script runs under `sh -e` and must end with a marker (adb shell's
    exit status cannot be trusted), as root through adbd or su."""

    END = 'T5-END'

    def __init__(self, serial, exe='adb', mode='adbd'):
        if mode not in ('adbd', 'su'):
            fail('unknown root mode %r' % (mode,))
        self.serial, self.exe, self.mode = serial, exe, mode

    def _adb(self, args, timeout, detached=False, stdout=subprocess.PIPE):
        try:
            return subprocess.run([self.exe, '-s', self.serial] + list(args), stdout=stdout,
                                  stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, timeout=timeout,
                                  start_new_session=detached)
        except subprocess.TimeoutExpired:
            fail('adb %s timed out after %d seconds' % (args[0], timeout))

    def as_root(self, command):
        return command if self.mode == 'adbd' else 'su -c ' + shlex.quote(command)

    def run(self, script, what='adb command', timeout=180, detached=False):
        wrapped = self.as_root('sh -e -c %s && echo %s' % (shlex.quote(script), self.END))
        r = self._adb(['shell', wrapped], timeout, detached=detached)
        out = (r.stdout or b'').decode('utf-8', 'replace').replace('\r\n', '\n').rstrip()
        if not out.endswith(self.END):
            err = (r.stderr or b'').decode('utf-8', 'replace')
            fail('%s failed on the Pop (%s)' % (what, mask_serial((out + '\n' + err).strip(), self.serial)[-300:]))
        return out[:-len(self.END)]

    def run_plain(self, script, what='adb command', timeout=60):
        """As adb's own shell user, without su: for the staging folder an `adb push` (which runs as that
        user) has to be able to enter."""
        r = self._adb(['shell', 'sh -e -c %s && echo %s' % (shlex.quote(script), self.END)], timeout)
        out = (r.stdout or b'').decode('utf-8', 'replace').replace('\r\n', '\n').rstrip()
        if not out.endswith(self.END):
            fail('%s failed on the Pop (%s)' % (what, mask_serial(out.strip(), self.serial)[-300:]))
        return out[:-len(self.END)]

    def exec_out_to_file(self, command, path, timeout=300):
        with open(path, 'wb') as f:
            r = self._adb(['exec-out', self.as_root(command)], timeout, stdout=f)
        return r.returncode

    def push(self, local, remote, timeout=300):
        r = self._adb(['push', local, remote], timeout)
        if r.returncode != 0:
            # adb names the unit (-s <serial>) in its own errors: masked as in run() and run_plain()
            fail('adb push to %s failed: %s' % (remote, mask_serial((r.stderr or b'').decode('utf-8', 'replace').strip(),
                                                                    self.serial)[-200:]))


def _adb_out(exe, args, timeout=20):
    try:
        r = subprocess.run([exe] + list(args), capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.decode('utf-8', 'replace').replace('\r\n', '\n').strip() if r.returncode == 0 else None


FIREOS_PROPS = ('ro.product.device', 'ro.build.version.number', 'ro.boot.slot_suffix', 'ro.serialno')


def probe_adb(exe='adb', allow_root_change=False):
    """A Pop on adb: (state, serial, root mode, props) with state in rooted, fireos, not-churro or none.
    Without allow_root_change (--adb-root) this only reads: getprop and the shell's own id; su is not run
    and adbd is not restarted. With it, su and then `adb root` are tried, which changes the unit's adb
    state but writes no flash."""
    listing = _adb_out(exe, ['devices'])
    if listing is None:
        return 'none', None, None, {}
    units = [line.split() for line in listing.splitlines()[1:] if len(line.split()) >= 2]
    ready = [u[0] for u in units if u[1] == 'device']
    if not ready:
        if units:
            note('adb lists %d device(s) not ready (%s); a Pop on Fire OS without an accepted adb key is '
                 'left to the USB route' % (len(units), ', '.join(sorted({u[1] for u in units}))))
        return 'none', None, None, {}
    pops = []
    for ser in ready:
        if _adb_out(exe, ['-s', ser, 'shell', 'getprop ro.product.device']) == PRODUCT:
            pops.append(ser)
    if not pops:
        return 'not-churro', None, None, {'ro.product.device': 'not churro'}
    if len(pops) > 1:
        fail('more than one Echo Pop is on adb; unplug the others. Nothing was written')
    ser = pops[0]
    if not SERIAL_RE.fullmatch(ser):
        fail('adb reported a malformed serial')
    props = {p: _adb_out(exe, ['-s', ser, 'shell', 'getprop ' + p]) for p in FIREOS_PROPS}
    mode = None
    if _adb_out(exe, ['-s', ser, 'shell', 'id -u']) == '0':
        mode = 'adbd'
    elif allow_root_change:
        if _adb_out(exe, ['-s', ser, 'shell', "su -c 'id -u'"]) == '0':
            mode = 'su'
        else:
            _adb_out(exe, ['-s', ser, 'root'])
            _adb_out(exe, ['-s', ser, 'wait-for-device'], timeout=30)
            if _adb_out(exe, ['-s', ser, 'shell', 'id -u']) == '0':
                mode = 'adbd'
    else:
        note('the Pop on adb has no root shell; if it is rooted with su, or adbd can restart as root, run '
             'again with --adb-root to let the installer try them')
    return ('rooted' if mode else 'fireos'), ser, mode, props


def refuse_if_fireos_install_left(adb_exe, serial):
    """Before the USB route on a Pop that is running Fire OS without a root shell here: if a path (b) install
    left its claim or a write marker (seen as adb's own user, read only), a write may be running, and the
    USB route would ask for the power to be pulled. That happens when root is not found again, for example
    without --adb-root. If the check cannot be made, the run stops too."""
    out = _adb_out(adb_exe, ['-s', serial, 'shell',
                             'echo "BOOT $(cat /proc/sys/kernel/random/boot_id 2>/dev/null)"; '
                             'for f in %s %s; do [ -e "$f" ] && echo "SEEN $f $(cat "$f" 2>/dev/null | head -n 1)"; '
                             'done; echo CHECKED'
                             % (CLAIM_DIR, ' '.join(d + '/PENDING' for d in FIREOS_STAGES))])
    if out is None or 'CHECKED' not in out:
        fail('this Pop runs Fire OS, and the installer could not check it for an earlier install\'s claim or '
             'unfinished write before the USB route, which asks for its power to be pulled. Nothing was done. If '
             'you installed it from Fire OS before, leave the Pop powered and check it with %s; %s'
             % (CHECK_POP_HOWTO, DOCS_HINT))
    boot = ''.join(l[5:].strip() for l in out.splitlines() if l.startswith('BOOT '))
    seen = []
    for line in out.splitlines():
        if not line.startswith('SEEN '):
            continue
        parts = line.split()
        path, rec = parts[1], parts[2:]
        # A PENDING recorded under another boot ID has no writer (su mode's folder survives restarts).
        if path.endswith('/PENDING') and len(rec) >= 2 and other_boot(rec[1], boot):
            note('%s was left by an install before the Pop last restarted; no write of it can be running, '
                 'and the file is safe to delete' % path)
            continue
        seen.append(path)
    if seen:
        fail('this Pop runs Fire OS and shows an earlier install from Fire OS (%s): a write may still be running, '
             'so the USB route, which asks for the power to be pulled, is not taken. Nothing was done. Leave the '
             'Pop powered and check it with %s: it only reads and reports what the unit shows; %s'
             % (', '.join(seen), CHECK_POP_HOWTO, DOCS_HINT))


# --check-pop's exit status: a verified state, the default advice, the Pop could not be read at all, or
# a slot-A state seen under a stale claim, which allows a power-cycle only after the numbered steps.
CHECK_EXIT_VERIFIED, CHECK_EXIT_DEFAULT, CHECK_EXIT_NOT_READ, CHECK_EXIT_AFTER_STEPS = 0, 3, 4, 5
AFTER_STEPS = 'after-steps'
NO_CHECK_ADVICE = ('Leave the Pop powered and do not restart it; ask for help in the TECHO5 issues with this '
                   '--check-pop output')


def typed_confirm(word):
    """A word typed by a person at the terminal; never answered by --force or a missing terminal."""
    if not interactive():
        return False
    return input('   Type %s to go on: ' % word).strip() == word


UNTESTED_ROUTE_TEXT = {
    'a': "path (a), through the Pop's own unlocked fastboot",
    'b': 'path (b), from a rooted Fire OS',
}


def untested_route_gate(a, path):
    """Paths (a) and (b) write slot B by routes that have not been run on a real unit yet, so their writes
    are behind --untested-route. A dry run and --backup-only (which write nothing to flash) go on and say
    so; any other run stops here with nothing written, unless the flag is given, and then it warns."""
    what = UNTESTED_ROUTE_TEXT[path]
    if a.dry_run or a.backup_only:
        note('note: writing through %s has not been tested on a real unit yet; an install that way needs '
             '--untested-route' % what)
        return
    if not a.untested_route:
        set_outcome('untested-' + path)
        fail('this Pop was detected for %s, which has not been tested on a real unit yet, so the installer does '
             'not write through it. Nothing was written. Instead: if this is a factory 2023 Pop, unplug it, run the '
             'same command with nothing on fastboot or adb and plug it in when asked (the USB route, path c); '
             'otherwise report on the techo5-dot issue with the output of %s (a Pop on Fire OS) or of `%s` (%s). '
             'To write through this route anyway, add --untested-route; %s'
             % (what, CHECK_POP_HOWTO, DRY_RUN_CMD, SHARE_HINT, DOCS_HINT))
    note('WARNING: --untested-route: writing through %s, which has not been tested on a real unit yet. Every '
         'check still runs, and the installer stops on the first one that fails.' % what)
    # Typed even with --force: --force answers ERASE for a person who is not there, never this.
    if not typed_confirm('UNTESTED'):
        fail('--untested-route needs UNTESTED typed at the terminal, also with --force; nothing was written')


def run_check_pop(a):
    """--check-pop: what the Pop shows, over adb only and with read commands only (getprop, id, and the
    POP_STATE_SH reads, through su only with --adb-root). It never uploads, writes, restarts adb or takes the
    USB route: when there is no Pop to read on adb, or no root shell to read it with, it says so and stops."""
    step('checking the Pop over adb (reads only)')
    listing = _adb_out(a.adb, ['devices'])
    if listing is None:
        fail('adb did not answer, so nothing could be checked. ' + NO_CHECK_ADVICE)
    units = [line.split() for line in listing.splitlines()[1:] if len(line.split()) >= 2]
    ready = [u[0] for u in units if u[1] == 'device']
    if not ready:
        fail('no device is ready on adb (%s), so nothing could be checked. %s'
             % (', '.join('%s' % u[1] for u in units) or 'none listed', NO_CHECK_ADVICE))
    pops = [ser for ser in ready if _adb_out(a.adb, ['-s', ser, 'shell', 'getprop ro.product.device']) == PRODUCT]
    if len(pops) != 1:
        fail('%s Echo Pops are ready on adb, so nothing was checked; leave only the one to check plugged in. %s'
             % (len(pops), NO_CHECK_ADVICE))
    ser = pops[0]
    if not SERIAL_RE.fullmatch(ser):
        fail('adb reported a malformed serial. ' + NO_CHECK_ADVICE)
    if _adb_out(a.adb, ['-s', ser, 'shell', 'id -u']) == '0':
        mode = 'adbd'
    elif a.adb_root and _adb_out(a.adb, ['-s', ser, 'shell', "su -c 'id -u'"]) == '0':
        mode = 'su'
    else:
        fail('the Pop on adb gives no root shell, which the check needs to read misc and the UBI state (if root '
             'comes from su, add --adb-root). Nothing could be checked. ' + NO_CHECK_ADVICE)
    side = FireOsSide(AdbRoot(ser, a.adb, mode), ser)
    side.backup_dir = os.path.join(a.backups, ser)
    facts = side.pop_state()
    # Shareable: no serial, no local path, no claim or marker tokens, no boot IDs.
    note('%-10s %s' % ('boot ID', 'read' if facts['boot'] else 'unknown'))
    note('%-10s %s' % ('writer', 'unknown' if facts['running'] is None else
                       ('ubiupdatevol running' if facts['running'] else 'none running')))
    for k in ('marked', 'corrupted'):
        note('%-10s %s' % (k, 'unknown' if facts[k] is None else (', '.join(facts[k]) or 'none')))
    if facts['claim'] is None:
        note('%-10s unknown' % 'claim')
    else:
        for c in facts['claim'] or [None]:
            if c is None:
                note('%-10s none' % 'claim')
                continue
            when = 'earlier boot' if len(c) >= 2 and other_boot(c[1], facts['boot']) else 'this boot'
            age = ''
            try:
                age = ', heartbeat %d s old' % int(facts['uptime'] - float(c[2]))
            except (IndexError, TypeError, ValueError):
                age = ', heartbeat not readable'
            note('%-10s held (%s%s)' % ('claim', when, age))
    if facts['pending'] is None:
        note('%-10s unknown' % 'PENDING')
    for p in facts['pending'] or []:
        when = 'earlier boot' if len(p) >= 3 and other_boot(p[2], facts['boot']) else 'this boot or unknown'
        note('%-10s in %s (%s)' % ('PENDING', p[0], when))
    note('%-10s %s' % ('misc', 'read whole' if facts['misc_sha'] else 'not read whole'))
    if facts['misc_head'] is not None and len(facts['misc_head']) >= 0x368:
        note('%-10s %s' % ('misc slot', facts['misc_head'][0x360:0x368].hex()))
    for p in facts.get('pending') or []:
        if len(p) >= 3 and other_boot(p[2], facts.get('boot')):
            note('%s/PENDING was left before the Pop last restarted: no write of it can be running, and the file '
                 'is safe to delete' % p[0])
    verified, text = advise(facts, known_misc_images(side.backup_dir))
    step(text)
    return verified


def probe_unit(fastboot_exe='fastboot', adb_exe='adb', allow_root_change=False):
    """Read-only detection before anything is uploaded or written: a Pop already on fastboot is read
    with getvar; otherwise a Pop on adb is checked for root; otherwise the USB route decides later."""
    if shutil.which(fastboot_exe):
        listing = _adb_out(fastboot_exe, ['devices'], timeout=20)
        if listing:
            rl = RamLoader(fastboot_exe)
            try:
                facts = rl.peek()
            except techo5lib.Fail as e:
                fail('%s. If this Pop is sitting in its own (Amazon) fastboot, unplug its power, run the '
                     'installer again with nothing on fastboot, and plug it in when asked: that is the USB '
                     'route (path c); %s' % (e, DOCS_HINT))
            return detection(classify_fastboot(facts), serial=rl.serial, facts=facts)
    if shutil.which(adb_exe):
        state, ser, mode, props = probe_adb(adb_exe, allow_root_change)
        if state == 'rooted' and props.get('ro.serialno') != ser:
            fail('adb serial and ro.serialno differ on the Pop; refusing to guess which unit this is')
        return detection(state, serial=ser, root=mode, props=props)
    return detection('none')


class UnitFastboot(RamLoader):
    """Path (a): the unit's own unlocked U-Boot fastboot, with the same volume and getvar rules as the
    RAM access loader. Every session check requires it still to report unlocked, the same unit and the
    same version-bootloader."""

    retry_hint = 'power-cycle the Pop back into its own fastboot first'
    # Set for a full install's write sessions: every flash first needs the U-Boot to report slot A.
    # current-slot comes from misc, so it is not independent evidence of what booted; it keeps a session
    # whose misc already selects B from writing slot B, and the boot safety itself rests on the stock
    # factory uboot_a that slot_b_loader_for_unlocked requires.
    require_slot_a = False

    def _check_write(self, vol):
        """On the facts of the session check flash itself just made (not an earlier one): with
        require_slot_a, current-slot must be a. boot_ram_fit does not call this, so the read-back after
        misc selects B is not refused."""
        if self.require_slot_a:
            slot = self.last_facts.get('current-slot')
            if slot not in ('a', '_a'):
                fail('fastboot reports current-slot %r, not a, before writing %s; nothing more was written'
                     % (slot, vol))

    def verify_session(self, expected_version):
        """Every session and every flash/boot: the one Pop, the serial pinned since detection, still
        unlocked (consistent answers), and the version-bootloader detected at the start."""
        if not expected_version:
            fail('no expected version-bootloader for this session; stopping')
        self._pin_device()
        facts = read_fastboot_facts(self.getvar_raw)
        self.last_facts = facts
        state = classify_fastboot(facts)
        if state != 'unlocked':
            fail("fastboot is not the Pop's own unlocked U-Boot (%s); stopping" % STATE_TEXT[state])
        ver = facts.get('version-bootloader')
        if ver != expected_version:
            fail('version-bootloader is %r, expected %r' % (ver, expected_version))
        self.expected_version = ver

    def reach(self, expected_version, access_bytes=None, seconds=180):
        """A second session. With access_bytes the unit came the first time through the BL2 window
        (a newer BL2 ends in its own U-Boot): the same upload brings it back. Otherwise the owner
        brings the Pop into its fastboot the way their unlock does."""
        if access_bytes is not None:
            self.window(access_bytes)
        else:
            if interactive():
                input('   Power-cycle the Pop and bring it back into its own fastboot, then press Enter: ')
            else:
                note('waiting for the Pop to come back into its own fastboot')
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                rc, listing = self._run_fb(['devices'], timeout=20)
                if rc == 0 and listing.strip():
                    break
                time.sleep(1)
            else:
                fail('the Pop did not come back into fastboot in %d seconds; nothing more was written' % seconds)
        self.verify_session(expected_version)
        note("Pop's own unlocked fastboot ready (%s)" % self.expected_version)


def pop_console_run(serial, command, wait=10):
    """Run command on the sole Pop USB CDC-ACM console (0525:a4a7) in a SINGLE serial open/close,
    verifying the unit's serial via /proc/device-tree/idme/serial/value (under CONFIG_CMDLINE_FORCE=y
    and 4-CPU ttyGS0 single-open constraints)."""
    if not SERIAL_RE.fullmatch(serial):
        fail('invalid expected serial')
    sim = os.environ.get('TECHO5_CONSOLE_SIM')
    if sim:
        r = subprocess.run([sys.executable, sim, serial, command], capture_output=True, text=True)
        return r.stdout.rstrip('\n') if r.returncode == 0 else None
    ports = techo5lib.list_consoles(CONSOLE_POP)
    if not ports:
        return None
    if len(ports) > 1:
        fail('more than one Pop USB console (%s:%s) is attached; unplug the other unit' % CONSOLE_POP)
    port = ports[0][0]
    guarded = (
        UNIT_SERIAL_SH +
        '_got=$(t5_serial); '
        'if [ "$_got" = %s ]; then '
        'export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin; ( %s ); '
        'elif [ -n "$_got" ]; then echo __T5_WRONG_UNIT__; '
        'else echo __T5_NO_SERIAL__; fi'
        % (shlex.quote(serial), command)
    )
    try:
        out = techo5lib.console_exchange(port, guarded, wait)
    except (techo5lib.ConsoleGone, OSError):
        return None
    if out is None:
        return None
    if '__T5_WRONG_UNIT__' in out.splitlines():
        fail('USB console on %s belongs to a different Echo unit; stopping' % port)
    if '__T5_NO_SERIAL__' in out.splitlines():
        fail('USB console on %s did not report a device-tree serial; stopping' % port)
    return out


def read_pubkey(path):
    try:
        with open(os.path.expanduser(path)) as f:
            pub = f.read().strip()
    except OSError as e:
        fail('--ssh-key: %s' % e)
    if '\n' in pub or '\r' in pub or not PUBKEY.fullmatch(pub):
        fail('%s must hold one SSH public key line (ssh-ed25519, ssh-rsa, or ecdsa-sha2-nistp*)' % path)
    return pub


def parse_ip(text):
    ips = [line.strip() for line in (text or '').splitlines() if IP_RE.fullmatch(line.strip())]
    return ips[-1] if ips else None


def ssh_base_cmd(host, identity, known_hosts, connect_timeout=10):
    return [
        'ssh', '-o', 'BatchMode=yes',
        '-o', 'ConnectTimeout=%d' % connect_timeout,
        '-o', 'ServerAliveInterval=5',
        '-o', 'ServerAliveCountMax=3',
        '-o', 'IdentitiesOnly=yes',
        '-i', identity,
        '-o', 'UserKnownHostsFile="%s"' % known_hosts,
        '-o', 'StrictHostKeyChecking=yes',
        'root@' + host,
    ]


def write_known_hosts(priv_dir, host, host_pub_line):
    if not HOSTKEY.fullmatch(host_pub_line.strip()):
        fail('invalid Ed25519 host public key %r' % (host_pub_line,))
    return write_private_exclusive(priv_dir, 'known_hosts', '%s %s\n' % (host, host_pub_line.strip()))


def ssh_run(host, identity, known_hosts, script, stdin_bytes=None, timeout=180, what='SSH command', secrets_list=()):
    cmd = ssh_base_cmd(host, identity, known_hosts) + ['sh -e']
    inp = script.encode('utf-8') if stdin_bytes is None else stdin_bytes
    if stdin_bytes is not None:
        cmd = ssh_base_cmd(host, identity, known_hosts) + ['sh -e -c ' + shlex.quote(script)]
    try:
        r = subprocess.run(cmd, input=inp, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        fail('%s timed out after %d seconds' % (what, timeout))
    out = (r.stdout or b'').decode('utf-8', 'replace')
    err = (r.stderr or b'').decode('utf-8', 'replace')
    if r.returncode != 0:
        fail('%s failed (exit %d: %s)' % (what, r.returncode, hide((out + '\n' + err).strip(), *secrets_list)[-300:]))
    return out


def verify_ssh_unit_serial(host, identity, known_hosts, expected_serial):
    out = ssh_run(
        host, identity, known_hosts,
        UNIT_SERIAL_SH + 't5_serial\n',
        timeout=20, what='verifying Pop serial over SSH',
    ).strip()
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    got = lines[-1] if lines else ''
    if got != expected_serial:
        fail('SSH host %s did not report the expected unit serial; stopping' % host)


RO_STOP_T5FLASH_SH = r'''
PROC="${T5_PROC:-/proc}"
sleep 0.4
if grep -q 'no usable config' "${T5_FLASH_LOG:-/run/t5-flash.log}" 2>/dev/null; then
	bench-net stop >/dev/null 2>&1 || true
	rm -rf /run/t5conf /run/bench
else
for c in "$PROC"/[0-9]*/comm; do
	[ -f "$c" ] || continue
	case "$(cat "$c" 2>/dev/null || true)" in
		t5-flash|bench-net)
			p="${c%/comm}"
			kill -9 "${p##*/}" 2>/dev/null || true
			;;
	esac
done
i=0
while [ "$i" -lt 20 ]; do
	alive=0
	for c in "$PROC"/[0-9]*/comm; do
		[ -f "$c" ] || continue
		case "$(cat "$c" 2>/dev/null || true)" in
			t5-flash|bench-net) alive=1 ;;
		esac
	done
	[ "$alive" = 0 ] && break
	sleep 0.1
	i=$((i + 1))
done
if [ -c /dev/watchdog ]; then
	printf V > /dev/watchdog 2>/dev/null || true
fi
bench-net stop >/dev/null 2>&1 || true
rm -rf /run/t5conf /run/bench
fi
'''

RO_PRECHECK_SH = r'''
set -eu
SYS="${T5_SYS:-/sys}"
cnt=0
for m in "$SYS"/class/mtd/mtd[0-9]*; do
	[ -e "$m" ] || continue
	case "${m##*/}" in mtd*[!0-9]*) continue ;; esac
	cnt=$((cnt + 1))
done
[ "$cnt" = 8 ] || { echo "expected 8 MTD partitions, found $cnt" >&2; exit 1; }
for i in 0 1 2 3 4 5 6 7; do
	m="$SYS/class/mtd/mtd$i"
	[ -d "$m" ] || { echo "missing mtd$i" >&2; exit 1; }
	f=$(cat "$m/flags" 2>/dev/null) || { echo "unreadable mtd$i flags" >&2; exit 1; }
	case "$f" in
		0x*[!0-9a-fA-F]*|0x) echo "bad hex flags $f on mtd$i" >&2; exit 1 ;;
		0x*) ;;
		0) ;;
		[1-9]*) case "$f" in *[!0-9]*) echo "bad dec flags $f on mtd$i" >&2; exit 1 ;; esac ;;
		*) echo "non-numeric flags $f on mtd$i" >&2; exit 1 ;;
	esac
	[ $(( f & 0x400 )) -eq 0 ] || { echo "mtd$i is writable ($f): refusing non-RO kernel" >&2; exit 1; }
	ef=$(cat "$m/ecc_failures" 2>/dev/null) || { echo "unreadable mtd$i ecc_failures" >&2; exit 1; }
	[ "$ef" = 0 ] || { echo "mtd$i ecc_failures=$ef" >&2; exit 1; }
done
[ "$(cat "$SYS/class/mtd/mtd7/name")" = ubi0 ] || { echo "mtd7 is not ubi0" >&2; exit 1; }
if [ "$(cat "$SYS/class/ubi/ubi0/ro_mode" 2>/dev/null || true)" != 1 ]; then
	"${T5_UBIATTACH:-/sbin/t5-ubiattach}" >/dev/null
fi
[ "$(cat "$SYS/class/ubi/ubi0/ro_mode" 2>/dev/null)" = 1 ] || { echo "ubi0 not in ro_mode" >&2; exit 1; }
'''


def start_ro_bench_ssh(serial, priv_dir, wpa_block, pubkey, host_priv, host_pub):
    """Stop t5-flash + magic-close /dev/watchdog, verify RO MTD/UBI, and start RAM-only bench-net
    with the ephemeral host key over the 1-CPU RO USB serial console."""
    note('waiting for read-only Linux 6.18 console on USB (%s:%s)' % CONSOLE_POP)
    deadline = time.monotonic() + 120
    uname = None
    while time.monotonic() < deadline:
        uname = pop_console_run(serial, 'uname -s -r', 8)
        if uname and 'Linux 6.18' in uname:
            break
        time.sleep(2)
    if not uname or 'Linux 6.18' not in uname:
        fail('read-only Linux 6.18 kernel did not answer on USB (%s:%s)' % CONSOLE_POP)

    wpa_b64 = base64.b64encode(wpa_block.encode('utf-8')).decode('ascii')
    pub_b64 = base64.b64encode((pubkey + '\n').encode('ascii')).decode('ascii')
    hk_b64 = base64.b64encode(host_priv).decode('ascii')
    setup_script = (
        'set -eu\n' +
        RO_STOP_T5FLASH_SH + '\n' +
        RO_PRECHECK_SH + '\n' +
        'umask 077\n'
        'mkdir -p /run/bench /run/t5conf && chmod 700 /run/bench /run/t5conf\n'
        'printf %s ' + shlex.quote(wpa_b64) + ' | base64 -d > /run/bench/wpa.conf\n'
        'printf %s ' + shlex.quote(pub_b64) + ' | base64 -d > /run/bench/authorized_keys\n'
        'printf %s ' + shlex.quote(hk_b64) + ' | base64 -d > /run/t5conf/dropbear_ed25519_host_key\n'
        'chmod 600 /run/bench/wpa.conf /run/bench/authorized_keys /run/t5conf/dropbear_ed25519_host_key\n'
        'bench-net >/run/bench/start.out 2>&1\n'
        "ip -4 addr show dev wlan0 | sed -n 's/^ *inet \\([0-9.]*\\).*/\\1/p' | head -n 1\n"
    )
    setup_b64 = base64.b64encode(setup_script.encode('utf-8')).decode('ascii')
    setup_sha = sha(setup_script.encode('utf-8'))
    pop_console_run(serial, 'mkdir -p /run/bench && chmod 700 /run/bench && : > /run/bench/setup.b64', 10)
    for i in range(0, len(setup_b64), 800):
        chunk = setup_b64[i:i + 800]
        pop_console_run(serial, 'printf %%s %s >> /run/bench/setup.b64' % shlex.quote(chunk), 10)
    out = pop_console_run(
        serial,
        'base64 -d /run/bench/setup.b64 > /run/bench/setup.sh && '
        '[ "$(sha256sum /run/bench/setup.sh | cut -d" " -f1)" = %s ] && '
        'sh /run/bench/setup.sh' % shlex.quote(setup_sha),
        110,
    )
    ip = parse_ip(out)
    if not ip:
        fail('read-only kernel did not pass MTD/UBI gate or obtain a Wi-Fi IPv4 lease (%s)'
             % hide((out or 'no answer').strip(), wpa_b64, hk_b64)[-200:])
    known = write_known_hosts(priv_dir, ip, host_pub)
    return ip, known


def parse_sha256sums(path):
    sums = {}
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) != 2 or not re.fullmatch(r'[0-9a-f]{64}', parts[0]):
                fail('malformed SHA256SUMS line in %s' % path)
            sums[parts[1].lstrip('*')] = parts[0]
    return sums


def backup_complete(bdir):
    sums_path = os.path.join(bdir, 'SHA256SUMS')
    if not os.path.isfile(sums_path) or os.path.islink(sums_path):
        return None
    sums = parse_sha256sums(sums_path)
    if not set(BACKUP_EXPECTED_SIZES).issubset(sums):
        return None
    for fname, want_sz in BACKUP_EXPECTED_SIZES.items():
        fpath = os.path.join(bdir, fname)
        if (not os.path.isfile(fpath) or os.path.islink(fpath)
                or os.path.getsize(fpath) not in BACKUP_ALLOWED_SIZES[fname] or sha_file(fpath) != sums[fname]):
            return None
    return sums


def _check_fit_volume_tail(raw, total, label):
    """Amazon OTA/factory FIT images pad with 0x00 to a 4 KiB block boundary, followed by 0xFF UBI tail."""
    check_avb_absent(raw, label)
    tail = raw[total:].lstrip(b'\x00')
    if tail != b'\xff' * len(tail):
        fail('%s has unexpected non-zero/non-0xFF bytes after FIT totalsize' % label)


def _parse_unshadowed_volume_fit(fit_mod, raw, expected_vol_size, label):
    if len(raw) != expected_vol_size:
        fail('%s is %d bytes, expected %d' % (label, len(raw), expected_vol_size))
    if raw[:4] != b'\xd0\x0d\xfe\xed':
        fail('%s is not a FIT image' % label)
    total = struct.unpack('>I', raw[4:8])[0]
    if total < 40 or total > len(raw):
        fail('%s FIT totalsize %d out of range' % (label, total))
    _check_fit_volume_tail(raw, total, label)
    try:
        fit_obj = fit_mod.Fit(raw[:total])
    except Exception as e:
        fail('cannot parse %s FIT (%s)' % (label, e))
    if any(n == '/images/archive' or n.startswith('/images/archive/') for n in fit_obj.nodes):
        fail('%s carries an archive shadow node (not a stock image)' % label)
    checked = 0
    for (node, prop_name) in sorted(fit_obj.props):
        if (node.startswith('/images/') and prop_name == 'algo'
                and (node.endswith('/hash-1') or node.endswith('/hash_1'))):
            parent = node.rsplit('/', 1)[0]
            if (parent, 'data') not in fit_obj.props:
                fail('%s hash node %s has no parent data' % (label, node))
            if fit_obj.prop(node, 'algo') != b'sha256\x00':
                fail('%s %s is not sha256' % (label, node))
            if hashlib.sha256(fit_obj.prop(parent, 'data')).digest() != fit_obj.prop(node, 'value'):
                fail('%s %s digest mismatch' % (label, parent))
            checked += 1
    if checked == 0:
        fail('%s FIT has no sha256-verified /images/* payload nodes' % label)
    return fit_obj


def _verify_pss_on_path(sig_mod, fit_obj, key_fdt, sig_path):
    if (sig_path, 'value') not in fit_obj.props:
        return False
    sig = fit_obj.prop(sig_path, 'value')
    mod = int.from_bytes(key_fdt.prop('/signature/key-fit', 'rsa,modulus'), 'big')
    exp = int.from_bytes(key_fdt.prop('/signature/key-fit', 'rsa,exponent'), 'big')
    klen = (mod.bit_length() + 7) // 8
    if len(sig) != klen:
        return False
    sig_int = int.from_bytes(sig, 'big')
    if sig_int >= mod:
        return False
    em = pow(sig_int, exp, mod).to_bytes(klen, 'big')
    if em[-1] != 0xBC:
        return False
    h = em[-33:-1]
    masked = em[:-33]
    mgf1_fn = getattr(sig_mod, 'mgf1', None) or getattr(sig_mod, '_mgf1')
    db = bytearray(a ^ b for a, b in zip(masked, mgf1_fn(h, len(masked))))
    db[0] &= 0x7F
    if 1 not in db:
        return False
    sep = db.index(1)
    if any(db[:sep]):
        return False
    digest = hashlib.sha256(fit_obj.signed_stream(sig_path)).digest()
    return hashlib.sha256(b'\0' * 8 + digest + bytes(db[sep + 1:])).digest() == h


def _verify_pkcs1_v15_sha256(fit_obj, mod, exp, sig_path='/configurations/conf-1/signature-1'):
    if (sig_path, 'value') not in fit_obj.props:
        return False
    sig = fit_obj.prop(sig_path, 'value')
    klen = (mod.bit_length() + 7) // 8
    if len(sig) != klen:
        return False
    sig_int = int.from_bytes(sig, 'big')
    if sig_int >= mod:
        return False
    em = pow(sig_int, exp, mod).to_bytes(klen, 'big')
    digest = hashlib.sha256(fit_obj.signed_stream(sig_path)).digest()
    suffix = b'\x00' + PKCS1_SHA256_DER + digest
    pad_len = klen - 2 - len(suffix)
    if pad_len < 8:
        return False
    return em == (b'\x00\x01' + (b'\xff' * pad_len) + suffix)


def verify_stock_restore_set(fit_mod, sig_mod, bdir, serial):
    """Prove <backups>/<serial>/ holds a complete, cryptographically verified stock backup
    before --restore (and before any --wipe-userdata erase)."""
    masked_bdir = mask_serial(bdir, serial)
    if os.path.lexists(os.path.join(bdir, 'STAGED')):
        fail('backup in %s was taken with --flash-boot (STAGED slot B, not stock); refusing --restore' % masked_bdir)
    sums = backup_complete(bdir)
    if sums is None:
        fail('--restore requires a complete preexisting stock backup in %s' % masked_bdir)

    bl2_raw = pathlib.Path(os.path.join(bdir, 'brhgptlk_0.img')).read_bytes()
    uboot_a_raw = pathlib.Path(os.path.join(bdir, 'uboot_a.img')).read_bytes()
    uboot_b_raw = pathlib.Path(os.path.join(bdir, 'uboot_b.img')).read_bytes()
    _, _, stock_a, bl2_key, uboot_a_payload = identify_stock_uboot(fit_mod, sig_mod, uboot_a_raw, bl2_raw)
    _, _, stock_b, _, _ = identify_stock_uboot(fit_mod, sig_mod, uboot_b_raw, bl2_raw)
    if len(uboot_a_raw) != UBOOT_SLOT_SIZE or len(uboot_b_raw) != UBOOT_SLOT_SIZE:
        fail('backed-up uboot_a/uboot_b size mismatch in %s; refusing --restore' % masked_bdir)
    _check_fit_volume_tail(uboot_a_raw, stock_a.total, 'backed-up uboot_a.img')
    _check_fit_volume_tail(uboot_b_raw, stock_b.total, 'backed-up uboot_b.img')
    fireos_mod, fireos_exp = find_uboot_fireos_key(uboot_a_payload)

    for tee_name in ('tee1.img', 'tee2.img'):
        tee_raw = pathlib.Path(os.path.join(bdir, tee_name)).read_bytes()
        if tee_raw.startswith(b'T5CONF01') or tee_raw[:4] != b'\xd0\x0d\xfe\xed':
            fail('backed-up %s in %s is not a stock signed FIT; refusing --restore'
                 % (tee_name, masked_bdir))
        tee_fit = _parse_unshadowed_volume_fit(fit_mod, tee_raw, VOLMAX['tee2'], 'backed-up ' + tee_name)
        if not any(_verify_pss_on_path(sig_mod, tee_fit, bl2_key, sp)
                   for sp in ('/configurations/conf_1/signature_1', '/configurations/conf-1/signature-1')):
            fail('backed-up %s in %s failed BL2 key-fit RSA-PSS signature check; refusing --restore'
                 % (tee_name, masked_bdir))

    misc_raw = pathlib.Path(os.path.join(bdir, 'misc.img')).read_bytes()
    if (len(misc_raw) != LEB_SIZE
            or struct.unpack_from('<I', misc_raw, 0x360)[0] != MISC_MAGIC
            or (misc_raw[0x365] & 15) <= (misc_raw[0x366] & 15)
            or not (misc_raw[0x365] & 0x80)):
        fail('backed-up misc.img in %s does not select stock slot A; refusing --restore' % masked_bdir)

    boot_a_raw = pathlib.Path(os.path.join(bdir, 'boot_a.img')).read_bytes()
    boot_a_fit = _parse_unshadowed_volume_fit(fit_mod, boot_a_raw, VOLMAX['boot_a'], 'backed-up boot_a.img')
    if not _verify_pkcs1_v15_sha256(boot_a_fit, fireos_mod, fireos_exp):
        fail('backed-up boot_a.img in %s failed Fire OS RSA-2048 signature verification; refusing --restore'
             % masked_bdir)

    boot_b_raw = pathlib.Path(os.path.join(bdir, 'boot_b.img')).read_bytes()
    if boot_b_raw != b'\xff' * VOLMAX['boot_b']:
        if boot_b_raw[:4] != b'\xd0\x0d\xfe\xed':
            fail('backed-up boot_b.img in %s is neither erased 0xFF nor a stock signed FIT; refusing --restore'
                 % masked_bdir)
        boot_b_fit = _parse_unshadowed_volume_fit(fit_mod, boot_b_raw, VOLMAX['boot_b'], 'backed-up boot_b.img')
        if not _verify_pkcs1_v15_sha256(boot_b_fit, fireos_mod, fireos_exp):
            fail('backed-up boot_b.img in %s is not signed by Fire OS (possible TECHO5 kernel from an '
                 'interrupted install); refusing --restore' % masked_bdir)
    return sums


def pull_ro_device_file(host, identity, known_hosts, dev_expr, expected_size, dest_path, label):
    """Stream an exact byte-counted raw MTD or UBI volume over host-key-pinned SSH into a new 0600 file."""
    if os.path.lexists(dest_path):
        fail('refusing to overwrite existing backup file %s' % os.path.basename(dest_path))
    remote_sum = one_sha(ssh_run(
        host, identity, known_hosts,
        'd=%s\n[ -e "$d" ] || exit 1\nsha256sum "$d" | cut -d" " -f1\n' % dev_expr,
        timeout=120, what='hashing %s on Pop' % label,
    ), label)

    tmp = dest_path + '.part'
    if os.path.lexists(tmp):
        os.remove(tmp)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(tmp, flags, 0o600)
    cmd = ssh_base_cmd(host, identity, known_hosts) + ['cat ' + dev_expr]
    try:
        with os.fdopen(fd, 'wb') as out:
            r = subprocess.run(cmd, stdout=out, stderr=subprocess.PIPE, timeout=240)
        if r.returncode != 0:
            fail('pulling %s failed: %s' % (label, (r.stderr or b'').decode('utf-8', 'replace').strip()[-200:]))
        got_size = os.path.getsize(tmp)
        if got_size != expected_size:
            fail('short or oversized read on %s (%d bytes, expected %d)' % (label, got_size, expected_size))
        local_sum = sha_file(tmp)
        if local_sum != remote_sum:
            fail('checksum mismatch pulling %s (local %s != remote %s)' % (label, local_sum, remote_sum))
        os.replace(tmp, dest_path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return local_sum


class _SshSide:
    """Backup reads from the read-only RAM kernel over host-key-pinned SSH (paths a and c)."""

    def __init__(self, host, identity, known_hosts, serial):
        self.host, self.identity, self.known_hosts, self.serial = host, identity, known_hosts, serial

    def verify_serial(self):
        verify_ssh_unit_serial(self.host, self.identity, self.known_hosts, self.serial)

    def run(self, script, what, timeout):
        return ssh_run(self.host, self.identity, self.known_hosts, script, timeout=timeout, what=what)

    def precheck(self, what):
        ssh_run(self.host, self.identity, self.known_hosts, RO_PRECHECK_SH, timeout=30, what=what)

    def mtd_dev(self, mtd):
        return '/dev/' + mtd

    def misc_record_script(self, dev):
        return ('dd if=%s bs=864 skip=1 count=1 2>/dev/null | head -c 8 | hexdump -v -e \'8/1 "%%02x"\'\n'
                % shlex.quote(dev))

    def pull(self, dev, size, dest, label):
        return pull_ro_device_file(self.host, self.identity, self.known_hosts, shlex.quote(dev), size, dest, label)


SLOT_B_VOLUMES = frozenset({'boot_b', 'tee2', 'uboot_b', 'scp_b', 'mcupm_b'})


def mid_update_hint(name):
    """What to do about a UBI volume that cannot be read, typically one left in the middle of an update."""
    base = ('Nothing was written; slot A (Fire OS) still boots as long as misc selects it. A UBI volume left in '
            'the middle of an update (upd_marker 1 under /sys/class/ubi/ubi0) reads back nothing. ')
    if name in SLOT_B_VOLUMES:
        return base + ('%s belongs to slot B only: from a root shell on Fire OS, `ubiupdatevol --truncate '
                       '/dev/ubi0_<N>` (N from /sys/class/ubi/ubi0/ubi0_*/name) empties it and clears the marker; '
                       'then run the installer again' % name)
    return base + ('%s is not a slot-B volume: do not write it by hand; keep the Pop on slot A and ask for help '
                   'in the TECHO5 issues with the output of %s' % (name, CHECK_POP_HOWTO))


def one_sha(out, label):
    """The last 64-hex line of a `sha256sum ... | cut` answer, or a plain stop naming the volume."""
    lines = [l.strip() for l in (out or '').strip().splitlines() if l.strip()]
    if not lines or not re.fullmatch(r'[0-9a-f]{64}', lines[-1]):
        fail('could not read %s on the unit to hash it. %s' % (label, mid_update_hint(label)))
    return lines[-1]


def misc_boot_command(misc):
    """The Android bootloader message Fire OS may have left at the start of misc (command, recovery
    arguments), or None when it carries none."""
    cmd = misc[0:32].split(b'\0', 1)[0].strip(b'\xff')
    if not cmd:
        return None
    rec = misc[64:832].split(b'\0', 1)[0].strip(b'\xff')
    return '%s%s' % (cmd.decode('ascii', 'replace'),
                     (' (recovery arguments: %s)' % rec.decode('ascii', 'replace').replace('\n', ' ')) if rec else '')


def note_kept_boot_command(misc):
    cmd = misc_boot_command(misc)
    if cmd:
        note('misc keeps a boot command Fire OS left there: %s. The installer keeps the unit\'s misc as it is '
             'apart from the slot record, so when Fire OS next starts (after --select-a or --restore) it may '
             'boot into recovery and act on it' % cmd)


def misc_drift_outside_record(backed_up_path, current_path, bdir, serial, allow=False):
    """misc is rebuilt from the backed-up misc.img with only its +0x360 boot record changed. If the
    unit's misc now differs from that backup anywhere else, rewriting it would put old bytes back over
    the current ones. Without allow the run stops; with allow (what main and path (b) pass, in every
    mode) it goes on and misc is rebuilt from the fresh current copy instead, so the bytes outside the
    record are the unit's own as they are now. Returns whether it drifted."""
    old = pathlib.Path(backed_up_path).read_bytes()
    cur = pathlib.Path(current_path).read_bytes()
    if len(old) != len(cur) or old[:0x360] != cur[:0x360] or old[0x368:] != cur[0x368:]:
        if allow:
            note('misc changed outside its boot record since the backup (Fire OS writes there, for example '
                 'before a recovery reboot); misc is rebuilt from the current copy (%s), checked against the '
                 'unit, with only the boot record changed' % os.path.basename(current_path))
            return True
        fail('misc on the unit changed outside its boot record since %s/misc.img was taken (the current '
             'copy is kept beside it as %s); stopping before any write rather than writing old bytes back'
             % (mask_serial(bdir, serial), os.path.basename(current_path)))
    return False


FLASH_MAKER_SH = r'''
klog=$("${T5_DMESG:-dmesg}") || { echo "dmesg failed" >&2; exit 1; }
printf '%s\n' "$klog" | sed -n 's/.*spi-nand [^ ]*: \([A-Za-z]*\) SPI NAND was found.*/\1/p' | head -n 1
'''


def check_flash_maker(side):
    """Stop an install on a Pop with Macronix flash, before any write (with --flash-boot, slot B has already
    been staged by then): a kernel without patch 0028 loses writes to the second plane of Macronix's two-plane
    chips, and no kernel of ours has run on one."""
    maker = side.run(FLASH_MAKER_SH, 'reading the flash chip maker', 20).strip()
    if maker.lower() == 'macronix' and _STAGED[0]:
        set_outcome('macronix-flash-staged')
        fail('this Pop has a Macronix flash chip. TECHO5 has not been tested on one, and writes to it may be '
             'lost. TECHO5 was not installed, but --flash-boot has already written boot_b, uboot_b and misc. '
             'Run the installer with --select-a --flash-boot to start Fire OS again. Please say so on the '
             'techo5-dot issue')
    if maker.lower() == 'macronix':
        set_outcome('macronix-flash')
        fail('this Pop has a Macronix flash chip. TECHO5 has not been tested on one, and writes to it may be '
             'lost. Nothing was written. Please say so on the techo5-dot issue')
    if maker:
        note('flash chip: %s' % maker)
    else:
        note('WARNING: the kernel did not say who made the flash chip. TECHO5 is tested on Toshiba only')


def back_up_unit_ro(host, identity, known_hosts, serial, backups_root, require_existing_stock=False,
                    allow_misc_drift=False, current_misc_out=None, staged_meta=None):
    """Mandatory read-only backup of mtd0..mtd6 and 13 Pop UBI volumes into <backups>/<serial>/ (0700).
    Never overwrites partial/existing originals; refuses pre-write drift on protected slot-A/raw partitions."""
    return back_up_unit(_SshSide(host, identity, known_hosts, serial), serial, backups_root,
                        require_existing_stock, allow_misc_drift, current_misc_out, staged_meta=staged_meta)


def back_up_unit(side, serial, backups_root, require_existing_stock=False, allow_misc_drift=False,
                 current_misc_out=None, staged_meta=None):
    """The backup itself, the same for the read-only RAM kernel (SSH) and a rooted Fire OS (adb).
    When misc differs from an existing backup, a fresh copy of it is always taken for the comparison,
    and its path is appended to current_misc_out (when given) if misc drifted outside its record."""
    side.verify_serial()
    side.precheck('RO pre-backup check')

    ensure_private_dir(backups_root)
    bdir = os.path.join(backups_root, serial)
    existing = backup_complete(bdir) if os.path.isdir(bdir) else None

    if existing is None:
        if require_existing_stock:
            fail('--restore requires a complete preexisting stock backup in %s; refusing to create a backup '
                 'from an already-modified unit' % mask_serial(bdir, serial))
        if os.path.lexists(bdir) and (not os.path.isdir(bdir) or os.listdir(bdir)):
            fail('backup folder %s already exists but is incomplete or failed SHA256SUMS verification; '
                 'move it aside rather than overwriting partial originals' % mask_serial(bdir, serial))
        ensure_private_dir(bdir)

    vol_listing = side.run(
        'for d in /sys/class/ubi/ubi0/ubi0_*; do '
        '[ -d "$d" ] || continue; '
        'n=$(cat "$d/name"); e=$(cat "$d/reserved_ebs"); l=$(cat "$d/usable_eb_size"); '
        'echo "${d##*/} $n $((e * l))"; '
        'done\n',
        'listing UBI volumes', 20,
    )
    ubi_devs = {}
    for line in vol_listing.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[2].isdigit():
            ubi_devs[parts[1]] = ('/dev/' + parts[0], int(parts[2]))
    for vname in BACKUP_UBI_VOLUMES:
        if vname not in ubi_devs:
            fail('expected UBI volume %s missing on unit' % vname)
        if vname in VOL_ALLOWED_SIZES:
            if ubi_devs[vname][1] not in VOL_ALLOWED_SIZES[vname]:
                fail('UBI volume %s size is %d, expected one of %s' % (vname, ubi_devs[vname][1], VOL_ALLOWED_SIZES[vname]))
        elif vname in VOLMAX and ubi_devs[vname][1] != VOLMAX[vname]:
            fail('UBI volume %s size is %d, expected %d' % (vname, ubi_devs[vname][1], VOLMAX[vname]))

    mtd_listing = side.run(
        'for i in 0 1 2 3 4 5 6; do '
        'echo "mtd$i $(cat /sys/class/mtd/mtd$i/name) $(cat /sys/class/mtd/mtd$i/size)"; '
        'done\n',
        'listing raw MTD partitions', 20,
    )
    mtd_got = [tuple(l.split()) for l in mtd_listing.splitlines() if l.strip()]
    mtd_want = [(m, n, str(sz)) for m, n, sz in RAW_MTD_PARTITIONS]
    if mtd_got != mtd_want:
        fail('unexpected mtd0..mtd6 layout: got %r, expected %r' % (mtd_got, mtd_want))

    live_misc_rec = side.run(side.misc_record_script(ubi_devs['misc'][0]),
                             'reading current misc boot record', 20).strip()
    if not re.fullmatch(r'[0-9a-f]{16}', live_misc_rec):
        fail('unreadable current misc boot record %r' % (live_misc_rec,))

    stamp = time.strftime('%Y%m%d-%H%M%S', time.gmtime())
    items = [(side.mtd_dev(m), n, sz) for m, n, sz in RAW_MTD_PARTITIONS]
    items += [(ubi_devs[v][0], v, ubi_devs[v][1]) for v in BACKUP_UBI_VOLUMES]

    if existing is not None:
        note('verified existing backup in %s; checking current flash against it' % mask_serial(bdir, serial))
        drifted_protected = []
        for dev, name, sz in items:
            fname = name + '.img'
            cur_sha = one_sha(side.run(
                'sha256sum %s | cut -d" " -f1\n' % shlex.quote(dev), 'checking ' + name, 120,
            ), name)
            if cur_sha != existing[fname]:
                tag = 'drift-' + stamp if name in PROTECTED_BACKUP_ITEMS else stamp
                if name == 'misc':
                    # Never an older copy left beside the backup: a fresh one, under a name of its own.
                    beside = os.path.join(bdir, 'misc-%s-%s.img' % (stamp, secrets.token_hex(4)))
                    side.pull(dev, sz, beside, name)
                    if misc_drift_outside_record(os.path.join(bdir, fname), beside, bdir, serial,
                                                 allow=allow_misc_drift) and current_misc_out is not None:
                        current_misc_out.append(beside)
                    continue
                beside = os.path.join(bdir, '%s-%s.img' % (name, tag))
                if not os.path.lexists(beside):
                    side.pull(dev, sz, beside, name)
                if name in PROTECTED_BACKUP_ITEMS:
                    drifted_protected.append(name)
        side.precheck('RO post-backup ECC check')
        if drifted_protected:
            fail('protected partition(s) %s on the unit differ from %s/SHA256SUMS; stopping before any write'
                 % (', '.join(drifted_protected), mask_serial(bdir, serial)))
        return bdir, existing, live_misc_rec

    sums = {}
    for dev, name, sz in items:
        fname = name + '.img'
        dest = os.path.join(bdir, fname)
        note('backing up %-10s (%d bytes)' % (name, sz))
        sums[fname] = side.pull(dev, sz, dest, name)

    side.precheck('RO post-backup ECC check')
    if staged_meta is not None:
        for vol, (vsize, vsha) in staged_meta.items():
            bfile = os.path.join(bdir, vol + '.img')
            if not os.path.isfile(bfile) or os.path.getsize(bfile) < vsize:
                fail('backed-up %s.img is missing or shorter than staged %s (%d bytes)'
                     % (vol, vol, vsize))
            with open(bfile, 'rb') as bf:
                got_sha = sha(bf.read(vsize))
            if got_sha != vsha:
                fail('backed-up %s.img (%s) does not match staged %s (%s)'
                     % (vol, got_sha[:16], vol, vsha[:16]))
        write_private_exclusive(
            bdir, 'STAGED',
            b'boot_b, uboot_b, and misc are staged --flash-boot images, not stock slot B\n',
        )
    sums_lines = ''.join('%s  %s\n' % (sums[k], k) for k in sorted(sums))
    write_private_exclusive(bdir, 'SHA256SUMS', sums_lines)
    note('backup complete and verified (%d images; excludes userdata and system_b)' % len(sums))
    return bdir, sums, live_misc_rec


VOL_FUNCS_SH = r'''
SYS="${T5_SYS:-/sys}"
DEV="${T5_DEV:-/dev}"
volnode() {
	for d in "$SYS"/class/ubi/ubi0/ubi0_*; do
		[ -d "$d" ] || continue
		if [ "$(cat "$d/name" 2>/dev/null)" = "$1" ]; then
			echo "${d##*/}"
			return 0
		fi
	done
	return 1
}
vol_check() {
	n=$(volnode "$1") || { echo "missing UBI volume $1" >&2; exit 1; }
	leb=$(cat "$SYS/class/ubi/ubi0/$n/usable_eb_size")
	tot=$(( $(cat "$SYS/class/ubi/ubi0/$n/reserved_ebs") * leb ))
	[ "$2" -le "$tot" ] || { echo "$1 size $2 > $tot" >&2; exit 1; }
	got=$(dd if="$DEV/$n" bs="$leb" 2>/dev/null | wc -c | tr -d ' ')
	[ "$got" = "$tot" ] || { echo "$1 short read ($got of $tot)" >&2; exit 1; }
	h=$(dd if="$DEV/$n" bs="$leb" 2>/dev/null | head -c "$2" | sha256sum | cut -d' ' -f1)
	[ "$h" = "$3" ] || { echo "$1 sha256 $h != $3" >&2; exit 1; }
	tail_want=$(( tot - $2 ))
	if [ "$tail_want" -gt 0 ]; then
		ff_got=$(dd if="$DEV/$n" bs="$leb" 2>/dev/null | tail -c +$(( $2 + 1 )) | tr -cd '\377' | wc -c | tr -d ' ')
		non_ff=$(dd if="$DEV/$n" bs="$leb" 2>/dev/null | tail -c +$(( $2 + 1 )) | tr -d '\377' | wc -c | tr -d ' ')
		[ "$ff_got" = "$tail_want" ] && [ "$non_ff" = 0 ] || {
			echo "$1 non-0xFF tail ($ff_got/$tail_want FF, $non_ff non-FF)" >&2
			exit 1
		}
	fi
	echo "OK $1 ($2 bytes, tail $tail_want FF)"
}
'''

UBI_FLAGS_SH = r'''
for v in "$SYS"/class/ubi/ubi0/ubi0_*; do
	[ -d "$v" ] || continue
	[ "$(cat "$v/upd_marker")" = 0 ] || { echo "$(cat "$v/name") upd_marker set" >&2; exit 1; }
	[ "$(cat "$v/corrupted")" = 0 ] || { echo "$(cat "$v/name") corrupted set" >&2; exit 1; }
done
'''

DMESG_UBI_SH = r'''
klog=$("${T5_DMESG:-dmesg}") || { echo "dmesg failed" >&2; exit 1; }
[ -n "$klog" ] || { echo "dmesg empty" >&2; exit 1; }
if printf '%s\n' "$klog" | grep -v -i -E 'corrupted PEBs: 0$' |
	grep -i -E 'ubi[0-9]* error|bad crc|bad magic|error -74|ecc error|layout volume|corrupt|bad (ec|vid) header|uncorrectable|crc error' >/dev/null; then
	echo "dmesg reported UBI/ECC error lines" >&2
	exit 1
fi
'''

RO_VERIFY_SH = 'set -eu\n' + RO_PRECHECK_SH + VOL_FUNCS_SH + UBI_FLAGS_SH + DMESG_UBI_SH

# The flash-booted TECHO5 rescue attaches UBI read-write and its slot-A MTD partitions are writable, so
# only the partition layout and the ECC counters are gated there, and t5-ubiattach's intentional EROFS/EBUSY
# self-test lines are filtered from dmesg. Every byte still has to read back with the same length, prefix
# SHA-256, and 0xFF tail.
FLASH_PRECHECK_SH = r'''set -eu
SYS="${T5_SYS:-/sys}"
cnt=0
for m in "$SYS"/class/mtd/mtd[0-9]*; do
	[ -e "$m" ] || continue
	case "${m##*/}" in mtd*[!0-9]*) continue ;; esac
	cnt=$((cnt + 1))
done
[ "$cnt" = 8 ] || { echo "expected 8 MTD partitions, found $cnt" >&2; exit 1; }
for i in 0 1 2 3 4 5 6 7; do
	[ -d "$SYS/class/mtd/mtd$i" ] || { echo "missing mtd$i" >&2; exit 1; }
	ef=$(cat "$SYS/class/mtd/mtd$i/ecc_failures" 2>/dev/null) || { echo "unreadable mtd$i ecc_failures" >&2; exit 1; }
	[ "$ef" = 0 ] || { echo "mtd$i ecc_failures=$ef" >&2; exit 1; }
done
[ "$(cat "$SYS/class/mtd/mtd7/name")" = ubi0 ] || { echo "mtd7 is not ubi0" >&2; exit 1; }
'''

FLASH_VERIFY_SH = (
    'set -eu\n' + FLASH_PRECHECK_SH + VOL_FUNCS_SH + UBI_FLAGS_SH +
    DMESG_UBI_SH.replace(
        "grep -v -i -E 'corrupted PEBs: 0$' |",
        "grep -v -i -E 'corrupted PEBs: 0$|cannot open device 0, volume [0-9]+, error -(30|16)$' |",
    )
)

# Fire OS (path b): the raw partitions and UBI are not read-only there, so only ECC and the layout are
# checked before a backup; nothing in Fire OS is trusted beyond reading bytes and hashing them.
FIREOS_PRECHECK_SH = r'''
set -eu
SYS="${T5_SYS:-/sys}"
for i in 0 1 2 3 4 5 6 7; do
	m="$SYS/class/mtd/mtd$i"
	[ -d "$m" ] || { echo "missing mtd$i" >&2; exit 1; }
	ef=$(cat "$m/ecc_failures" 2>/dev/null) || { echo "unreadable mtd$i ecc_failures" >&2; exit 1; }
	[ "$ef" = 0 ] || { echo "mtd$i ecc_failures=$ef" >&2; exit 1; }
done
[ "$(cat "$SYS/class/mtd/mtd7/name" 2>/dev/null)" = ubi0 ] || { echo "mtd7 is not ubi0" >&2; exit 1; }
[ "$(cat "$SYS/class/ubi/ubi0/mtd_num" 2>/dev/null)" = 7 ] || { echo "ubi0 is not attached to mtd7" >&2; exit 1; }
''' + UBI_FLAGS_SH
# Fire OS services that can write slot B or misc during an install, stopped by exact name. Amazon's
# own OTA client on the Pop has not been read from a unit's init files yet; it is added here once it is.
FIREOS_UPDATE_SERVICES = ('update_engine', 'update_verifier')
INIT_SVC_STATES = frozenset({'', 'running', 'stopped', 'stopping', 'restarting'})
FIREOS_READ_TOOLS = ('cat', 'cut', 'dd', 'head', 'mkdir', 'od', 'sha256sum', 'tail', 'tr', 'wc')
FIREOS_WRITE_TOOLS = ('ubiupdatevol', 'nohup', 'setsid', 'chmod', 'mkdir', 'mv', 'rm', 'getprop', 'setprop')


def verify_written_ro(host, identity, known_hosts, serial, backup_sums, misc_record_hex, expected_volumes):
    """In the read-only RAM kernel, verify mtd0..mtd6, uboot_a, tee1 against backup_sums, misc +0x360,
    and full-volume byte count + prefix SHA-256 + 0xFF tail on every written volume."""
    verify_ssh_unit_serial(host, identity, known_hosts, serial)
    if not re.fullmatch(r'[0-9a-f]{16}', misc_record_hex):
        fail('invalid misc record hex %r' % (misc_record_hex,))

    lines = [RO_VERIFY_SH]
    for mtd, name, _ in RAW_MTD_PARTITIONS:
        want = backup_sums[name + '.img']
        lines.append('[ "$(sha256sum "$DEV/%s" | cut -d" " -f1)" = %s ] || { echo "%s changed" >&2; exit 1; }'
                     % (mtd, shlex.quote(want), name))
    for untouched in ('uboot_a', 'tee1'):
        want = backup_sums[untouched + '.img']
        lines.append('vol_check %s %d %s' % (untouched, VOLMAX[untouched], shlex.quote(want)))
    lines.append('mn=$(volnode misc) && mr=$(dd if="$DEV/$mn" bs=864 skip=1 count=1 2>/dev/null | '
                 'head -c 8 | hexdump -v -e \'8/1 "%02x"\')')
    lines.append('[ "$mr" = %s ] || { echo "misc +0x360 is $mr, want %s" >&2; exit 1; }'
                 % (shlex.quote(misc_record_hex), misc_record_hex))
    for vol, (vsize, vsha) in sorted(expected_volumes.items()):
        if not re.fullmatch(r'[a-z0-9_]+', vol) or not re.fullmatch(r'[0-9a-f]{64}', vsha):
            fail('invalid volume verification entry %r' % (vol,))
        lines.append('vol_check %s %d %s' % (vol, int(vsize), shlex.quote(vsha)))
    lines.append(RO_PRECHECK_SH)
    lines.append('echo W3-RO-VERIFY-PASS')
    out = ssh_run(host, identity, known_hosts, '\n'.join(lines) + '\n', timeout=240, what='RO flash verification')
    if 'W3-RO-VERIFY-PASS' not in out:
        fail('RO flash verification did not reach pass marker')
    for line in out.splitlines():
        if line.startswith('OK '):
            note('verified ' + line[3:])


# The write claim, shared by both root modes (path b): root's, in memory, gone after a reboot.
CLAIM_DIR = '/dev/techo5-churro.claim'
# The staging folders of the two root modes: adbd as root (memory) and su (adb's own user's, on /data).
FIREOS_STAGES = ('/dev/techo5-churro', '/data/local/tmp/techo5-churro')
# Proof that no write can be running: no ubiupdatevol process and no UBI volume marked mid-update.
WRITER_PROOF_SH = r'''
P="${T5_PROC:-/proc}"
SYS="${T5_SYS:-/sys}"
busy=""
seen=0
for d in "$P"/[0-9]*; do
	[ -d "$d" ] || continue
	seen=$((seen + 1))
	if n=$(cat "$d/comm" 2>/dev/null); then
		[ "$n" = ubiupdatevol ] && busy="ubiupdatevol running"
	elif [ -d "$d" ]; then
		busy="$busy process scan incomplete (${d##*/})"
	fi
done
[ "$seen" -gt 0 ] || busy="$busy process scan saw no processes"
for v in "$SYS"/class/ubi/ubi0/ubi0_*; do
	[ -d "$v" ] || continue
	m=$(cat "$v/upd_marker") || { echo "unreadable $v/upd_marker"; exit 0; }
	[ "$m" = 0 ] || busy="$busy ${v##*/} upd_marker $m"
done
if [ -n "$busy" ]; then echo "$busy"; else echo IDLE; fi
'''


# Everything the advice is built from, read in one go and read only: the boot ID, a ubiupdatevol process,
# UBI volumes marked mid-update or corrupted, the claim and its boot ID, PENDING in either root mode's
# staging folder, and misc (its whole SHA-256 and its first 1 KiB). Each scan ends with an OK line, so a
# scan that did not run is told apart from one that found nothing.
POP_STATE_SH = VOL_FUNCS_SH + r'''
P="${T5_PROC:-/proc}"
echo "BOOT $(cat "$P/sys/kernel/random/boot_id")"
echo "UPTIME $(cut -d' ' -f1 "$P/uptime")"
ls "$P" >/dev/null && {
	scan_ok=1
	seen=0
	for d in "$P"/[0-9]*; do
		[ -d "$d" ] || continue
		seen=$((seen + 1))
		if n=$(cat "$d/comm" 2>/dev/null); then
			[ "$n" = ubiupdatevol ] && echo RUNNING
		elif [ -d "$d" ]; then
			# Still there but unreadable: the scan cannot say no writer runs. Gone: it ended, fine.
			scan_ok=0
		fi
	done
	# A scan that saw no process at all (not even this shell) proves nothing.
	[ "$scan_ok" = 1 ] && [ "$seen" -gt 0 ] && echo PROCSCAN_OK
}
ubi_ok=1
for v in "$SYS"/class/ubi/ubi0/ubi0_*; do
	[ -d "$v" ] || continue
	n=$(cat "$v/name") || ubi_ok=0
	m=$(cat "$v/upd_marker") || ubi_ok=0
	c=$(cat "$v/corrupted") || ubi_ok=0
	[ "$m" = 0 ] || echo "MARKED $n"
	[ "$c" = 0 ] || echo "CORRUPTED $n"
done
[ "$ubi_ok" = 1 ] && echo UBISCAN_OK
if [ -e %(claim)s ]; then echo "CLAIM $(cat %(claim)s/owner 2>/dev/null)"; else echo NOCLAIM; fi
for d in %(stages)s; do
	[ -e "$d/PENDING" ] && echo "PENDING $d $(cat "$d/PENDING" 2>/dev/null)"
done
echo STAGESCAN_OK
mn=$(volnode misc) && {
	h=$(sha256sum "$DEV/$mn" | cut -d' ' -f1)
	[ -n "$h" ] && echo "MISCSHA $h"
	echo "HEAD $(dd if="$DEV/$mn" bs=1024 count=1 2>/dev/null | od -An -v -tx1 | tr -d ' \n')"
}
true
'''


BOOT_ID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')


def other_boot(recorded, current):
    """True only when both boot IDs are complete, well-formed and different: then what was recorded under
    `recorded` belongs to an earlier boot. Unknown or malformed counts as this boot."""
    return (bool(recorded) and bool(current) and bool(BOOT_ID_RE.match(recorded))
            and bool(BOOT_ID_RE.match(current)) and recorded != current)


def parse_pop_state(text):
    """POP_STATE_SH's answer as facts. A scan that did not report OK leaves its facts None (unknown)."""
    f = {'boot': None, 'uptime': None, 'running': None, 'marked': None, 'corrupted': None, 'claim': None,
         'pending': None, 'misc_sha': None, 'misc_head': None}
    lines = (text or '').splitlines()
    kv = {}
    for line in lines:
        k, _, v = line.partition(' ')
        kv.setdefault(k, []).append(v.strip())
    if kv.get('BOOT') and BOOT_ID_RE.match(kv['BOOT'][0]):
        f['boot'] = kv['BOOT'][0]
    if kv.get('UPTIME'):
        try:
            f['uptime'] = float(kv['UPTIME'][0])
        except ValueError:
            pass
    if 'PROCSCAN_OK' in kv:
        f['running'] = 'RUNNING' in kv
    if 'UBISCAN_OK' in kv:
        f['marked'] = kv.get('MARKED', [])
        f['corrupted'] = kv.get('CORRUPTED', [])
    if 'NOCLAIM' in kv:
        f['claim'] = []
    elif 'CLAIM' in kv:
        f['claim'] = [kv['CLAIM'][0].split()]
    if 'STAGESCAN_OK' in kv:
        f['pending'] = [v.split() for v in kv.get('PENDING', [])]
    if kv.get('MISCSHA') and re.fullmatch(r'[0-9a-f]{64}', kv['MISCSHA'][0]):
        f['misc_sha'] = kv['MISCSHA'][0]
    if kv.get('HEAD'):
        try:
            f['misc_head'] = bytes.fromhex(kv['HEAD'][0])
        except ValueError:
            pass
    return f


def known_misc_images(bdir):
    """SHA-256 of the whole-misc images this installer can account for, from misc copies kept in the
    unit's backup folder (each checked against the unit when it was pulled): the copy itself, and the
    slot-A and slot-B images build_misc_image makes from it. {'a': set, 'b': set}."""
    known = {'a': set(), 'b': set()}
    # Shareable wording: no serial and no local path (the output may be posted to the TECHO5 issues).
    missing = 'no backup found for <serial> under <backups dir> (--backups), so misc cannot be verified'
    unreadable = 'the backup folder for <serial> under <backups dir> could not be read, so misc cannot be verified'
    try:
        if not bdir or not os.path.isdir(bdir):
            known['missing'] = missing
            return known
        names = sorted(os.listdir(bdir))
    except OSError:
        known['missing'] = unreadable
        return known
    for name in names:
        if not (name == 'misc.img' or (name.startswith('misc-') and name.endswith('.img'))):
            continue
        path = os.path.join(bdir, name)
        if os.path.islink(path) or not os.path.isfile(path):
            continue
        try:
            raw = pathlib.Path(path).read_bytes()
        except OSError:
            # A copy that cannot be read accounts for nothing, and the check says the backup was unreadable.
            known['missing'] = unreadable
            continue
        if len(raw) != LEB_SIZE:
            continue
        for slot in ('a', 'b'):
            try:
                img = build_misc_image(slot, raw)
            except techo5lib.Fail:
                continue
            known[slot].add(sha(img))
        if misc_record_selects_a(raw[0x360:0x368].hex()):
            known['a'].add(sha(raw))
        # Slot B is only ever an image build_misc_image makes: a kept copy that already selects B is not.
    if not known['a'] and not known['b'] and not known.get('missing'):
        known['missing'] = missing
    if known.get('missing') == unreadable:
        known['a'], known['b'] = set(), set()
    return known


def advise(f, known):
    """The one place recovery advice is decided. It fails closed: every state gets the default (leave the
    Pop powered, do not restart, run --check-pop, ask for help) unless all of these are known to hold: a
    scan of processes finds no ubiupdatevol; no PENDING from this boot in either staging folder; no claim
    other than one from an earlier boot; no UBI volume marked mid-update or corrupted; misc read whole and
    its SHA-256 one this installer can account for; no boot command in misc. Then exactly two states may
    say more: misc selects slot A (power-cycling starts Fire OS), or misc is exactly the slot-B image the
    installer builds from a kept misc copy, with MISC_RECORD_B (the next start tries slot B; what slot B holds
    is not checked here). Returns (verified, text)."""
    found = []
    ok = True
    if f.get('boot') is None:
        ok = False
        found.append('boot ID not read')
    if f.get('running') is not False:
        ok = False
        found.append('a ubiupdatevol process is running' if f.get('running') else 'processes not checked')
    pend = f.get('pending')
    if pend is None:
        ok = False
        found.append('staging folders not checked')
    else:
        for p in pend:
            rec_boot = p[2] if len(p) >= 3 else None
            # Only a marker recorded under another, well-formed boot ID is known to have no writer.
            if not other_boot(rec_boot, f.get('boot')):
                ok = False
                found.append('PENDING in %s from this boot (or of unknown boot)' % p[0])
    claim = f.get('claim')
    stopped_holder = False
    if claim is None:
        ok = False
        found.append('claim not checked')
    else:
        for c in claim:
            if len(c) >= 2 and other_boot(c[1], f.get('boot')):
                continue
            beat = None
            if len(c) >= 3:
                try:
                    beat = float(c[2])
                except ValueError:
                    beat = None
            up = f.get('uptime')
            if beat is not None and up is not None and up - beat > STALE_HEARTBEAT_S:
                # Advice only: the holder has not refreshed it for over 15 minutes of Pop uptime.
                stopped_holder = True
                found.append('an install holds the claim, but its heartbeat is %d s old' % int(up - beat))
            else:
                ok = False
                found.append('an install holds the claim on the unit (%s)'
                             % ('heartbeat %d s old' % int(up - beat) if beat is not None and up is not None
                                else 'heartbeat not readable'))
    if known.get('missing'):
        ok = False
        found.append(known['missing'])
    for key, what in (('marked', 'marked mid-update'), ('corrupted', 'marked corrupted')):
        vols = f.get(key)
        if vols is None:
            ok = False
            found.append('UBI volumes not checked')
        elif vols:
            ok = False
            found.append('%s %s' % (', '.join(vols), what))
    head, msha = f.get('misc_head'), f.get('misc_sha')
    rec = None
    if head is None or len(head) < 0x368 or msha is None:
        ok = False
        found.append('misc not read whole')
    else:
        rec = head[0x360:0x368].hex()
        if misc_boot_command(head):
            ok = False
            # Shareable: that a command is there, never the command or its arguments.
            found.append('Fire OS left a boot command in misc')
        if msha not in known.get('a', set()) | known.get('b', set()):
            ok = False
            found.append('misc (record %s) is not an image this installer can account for' % rec)
    if ok and misc_record_selects_a(rec) and msha in known['a']:
        if stopped_holder:
            # This result was read while the holder might still come back, so it never allows a power-cycle by
            # itself: only a fresh check, made after every installer was stopped, can.
            return AFTER_STEPS, ('An install still holds the claim but has not refreshed it for over %d minutes; nothing is '
                          'writing, no volume is marked, and misc reads back whole as a known slot-A image (%s). Do '
                          'not power-cycle on the strength of this result. In this order: 1. Stop the installer on '
                          'every computer that may be running it, including one that is asleep or paused (close it). '
                          '2. Run %s again. 3. Power-cycle the Pop only if that new check, made after step 1, gives this same '
                          'result (exit status 5) or the plain slot-A result (exit status 0); it starts slot A (Fire '
                          'OS) and clears the claim. If any installer '
                          'ran or resumed during or after that check, discard it and start again from step 1 (a '
                          'resumed installer refreshes the claim, and the check then gives the default).'
                          % (STALE_HEARTBEAT_S // 60, rec, CHECK_POP_HOWTO))
        return True, ('Nothing is writing or holding the unit, no volume is marked, and misc reads back whole as a '
                      'known slot-A image (%s): power-cycling the Pop starts slot A (Fire OS).' % rec)
    if stopped_holder:
        ok = False
    if ok and rec == MISC_RECORD_B.hex() and msha in known['b']:
        # misc is checked; what slot B holds is not, so this says where the next start goes, not that it works.
        return True, ('Nothing is writing or holding the unit, no volume is marked, and misc reads back whole as '
                      'the slot-B image this installer writes (%s): the next start of the Pop tries slot B. This '
                      'check does not verify what slot B holds; if TECHO5 does not come up, the USB route (path c) '
                      'reaches the Pop at power-on and --select-a selects slot A again.' % rec)
    if ok:
        found.append('misc record %s with that image is not one of the two states that can be advised' % rec)
    return False, ('Leave the Pop powered and do not restart it. Check it with %s; it only reads. Ask for help '
                   'in the TECHO5 issues with that output. Found: %s.'
                   % (CHECK_POP_HOWTO, '; '.join(found) or 'nothing unusual'))


# A claim holder refreshes its heartbeat before a command once this long (seconds of host time) has passed
# since the last refresh. It is opportunistic: a holder that runs no command (stopped, asleep, waiting
# outside the unit) does not refresh, which is what lets the heartbeat go stale.
HEARTBEAT_S = 30
# A claim whose heartbeat is older than this (seconds of Pop uptime) counts as its holder having stopped,
# for the advice only: nothing ever takes, deletes or overrides a claim because of it.
STALE_HEARTBEAT_S = 900


class StillWriting(techo5lib.Fail):
    """A detached write that has not finished: its message must not suggest a rerun."""


class FireOsSide:
    """Path (b): backup reads and slot-B writes from a rooted Fire OS over adb. Every answer that decides
    something ends with AdbRoot's marker; every byte pulled is checked by length and SHA-256 against the
    unit's own hash; every volume written is read back in full before the next one; and misc, the one
    write that selects slot B, is written only after the unit is checked again against the backup."""

    poll_s = 1.0

    def __init__(self, root, serial):
        self.root, self.serial = root, serial
        self.nodes = {}
        # adbd as root pushes as root, into memory; with su, adb push runs as adb's own shell user, so the
        # folder is that user's (made without su) and root reads from it.
        self.stage = '/dev/techo5-churro' if root.mode == 'adbd' else '/data/local/tmp/techo5-churro'
        self.pending = None
        self.claim_dir = CLAIM_DIR
        # Both root modes' staging folders: a write started from either may be the one running.
        self.all_stages = list(FIREOS_STAGES)
        self.token = secrets.token_hex(8)
        self.claimed = False
        self.claim_tried = False
        self._last_beat = 0.0
        self._bid = ''
        # Set only once this run has checked a misc image against the unit; the only image a message names.
        self.misc_source = None
        self.backup_dir = None

    def verify_serial(self):
        got = self.root.run('getprop ro.serialno', 'reading the unit serial', 20).strip()
        if got != self.serial:
            fail('the Pop on adb did not report the expected unit serial; stopping')

    def running_slot(self):
        return self.root.run('getprop ro.boot.slot_suffix', 'reading the running slot', 20).strip()

    def check_ready(self, writing):
        """Fire OS checks before any backup: a churro, running slot A, the same unit serial in the device
        tree that TECHO5's rescue will check, and the tools the backup (and, when writing, the writes)
        use. Nothing is written by any of them."""
        tools = FIREOS_READ_TOOLS + (FIREOS_WRITE_TOOLS if writing else ())
        out = self.root.run(
            UNIT_SERIAL_SH +
            'echo "DEV=$(getprop ro.product.device)"; echo "SLOT=$(getprop ro.boot.slot_suffix)"; '
            'echo "DTSER=$(t5_serial)"; '
            'for t in %s; do command -v "$t" >/dev/null 2>&1 || echo "MISSING=$t"; done' % ' '.join(tools),
            'checking Fire OS', 30)
        kv = [line.split('=', 1) for line in out.splitlines() if '=' in line]
        info = dict(kv)
        missing = [v for k, v in kv if k == 'MISSING']
        if info.get('DEV') != PRODUCT:
            fail('the unit on adb is not an Echo Pop (ro.product.device %r); nothing was written' % info.get('DEV'))
        if info.get('SLOT') != '_a':
            fail('Fire OS is running from slot %r, not _a: the installer writes slot B only from slot A; '
                 'nothing was written' % info.get('SLOT'))
        if missing:
            fail('Fire OS on this Pop lacks %s, which the %s needs; nothing was written'
                 % (', '.join(missing), 'backup and slot-B writes' if writing else 'backup'))
        if info.get('DTSER', '').strip() != self.serial:
            msg = ('the serial in the device tree (what TECHO5\'s rescue checks) is not the adb serial, so the '
                   'backup folder and the rescue would not match')
            if writing:
                fail(msg + '; nothing was written')
            note('note: ' + msg)
        nodes = self.run(
            'for i in 0 1 2 3 4 5 6; do for d in /dev/mtd$i /dev/mtd/mtd$i; do '
            '[ -c "$d" ] && { echo "mtd$i $d"; break; }; done; done\n',
            'finding raw MTD device nodes', 20)
        for line in nodes.splitlines():
            parts = line.split()
            if len(parts) == 2 and re.fullmatch(r'mtd[0-6]', parts[0]) and re.fullmatch(r'/dev/[a-z0-9/]+', parts[1]):
                self.nodes[parts[0]] = parts[1]
        if sorted(self.nodes) != ['mtd%d' % i for i in range(7)]:
            fail('Fire OS does not show all of mtd0..mtd6 as device nodes (%s); nothing was written'
                 % (', '.join(sorted(self.nodes)) or 'none'))

    def service_state(self, name):
        """init's state of one service, read exactly ('' when Fire OS has no such service). An answer
        that is not one of init's states stops the run rather than being read as 'not running'."""
        state = self.run('getprop init.svc.%s' % name, 'reading service %s' % name, 20).strip()
        if state not in INIT_SVC_STATES:
            fail('Fire OS gave an unclear state %r for service %s; nothing was written' % (state, name))
        return state

    def stop_updaters(self, tries=10):
        """Stop the Fire OS services named in FIREOS_UPDATE_SERVICES (exact names, nothing matched by
        pattern) so Fire OS cannot write slot B or misc while TECHO5 does, and prove each is stopped or
        absent, or stop the run."""
        for name in FIREOS_UPDATE_SERVICES:
            state = self.service_state(name)
            if state in ('', 'stopped'):
                continue
            note('stopping Fire OS service %s for the install (was %s)' % (name, state))
            self.run('setprop ctl.stop %s' % name, 'stopping ' + name, 20)
            for _ in range(tries):
                time.sleep(self.poll_s)
                state = self.service_state(name)
                if state == 'stopped':
                    break
            else:
                fail('Fire OS service %s is still %s; nothing more was written' % (name, state))

    def run(self, script, what, timeout):
        if self.claimed and time.monotonic() - self._last_beat >= HEARTBEAT_S:
            self.beat()
        return self.root.run(script, what, timeout)

    def beat(self):
        """Refresh the claim's heartbeat (its token, boot ID and the Pop's uptime), only while it is still
        this run's. Called before a command once HEARTBEAT_S have passed since the last refresh (including the
        polls while waiting on a writer), so it is refreshed only while the holder is running commands. The
        heartbeat is read only by the advice; nothing takes or deletes a claim by it."""
        self._last_beat = time.monotonic()
        lock = self.claim_dir
        try:
            self.root.run('if [ "$(cut -d" " -f1 %s/owner 2>/dev/null)" = %s ]; then '
                          'echo "%s %s $(cut -d" " -f1 "${T5_PROC:-/proc}/uptime")" > %s/owner.new && '
                          'mv %s/owner.new %s/owner; fi'
                          % (lock, self.token, self.token, self._bid, lock, lock, lock),
                          'refreshing the claim', 20)
        except techo5lib.Fail as e:
            note('warning: the claim heartbeat was not refreshed (%s)' % e)

    def precheck(self, what):
        try:
            self.root.run(FIREOS_PRECHECK_SH, what, 30)
        except techo5lib.Fail as e:
            m = re.search(r'([A-Za-z0-9_]+) upd_marker set', str(e))
            if m:
                fail('%s: %s is marked as in the middle of an update. %s' % (what, m.group(1), mid_update_hint(m.group(1))))
            raise

    def mtd_dev(self, mtd):
        if mtd not in self.nodes:
            fail('no device node for %s' % mtd)
        return self.nodes[mtd]

    def misc_record_script(self, dev):
        return ("dd if=%s bs=864 skip=1 count=1 2>/dev/null | head -c 8 | od -An -v -tx1 | tr -d ' \\n'\n"
                % shlex.quote(dev))

    def pull(self, dev, size, dest, label):
        """Stream an exact byte-counted raw MTD or UBI volume over adb exec-out into a new 0600 file."""
        if os.path.lexists(dest):
            fail('refusing to overwrite existing backup file %s' % os.path.basename(dest))
        remote_sum = one_sha(self.run('sha256sum %s | cut -d" " -f1\n' % shlex.quote(dev),
                                      'hashing %s on Pop' % label, 120), label)
        tmp = dest + '.part'
        if os.path.lexists(tmp):
            os.remove(tmp)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        os.close(fd)
        try:
            if self.root.exec_out_to_file('cat ' + shlex.quote(dev), tmp, timeout=300) != 0:
                fail('pulling %s over adb failed' % label)
            got_size = os.path.getsize(tmp)
            if got_size != size:
                fail('short or oversized read on %s (%d bytes, expected %d)' % (label, got_size, size))
            local_sum = sha_file(tmp)
            if local_sum != remote_sum:
                fail('checksum mismatch pulling %s (local %s != remote %s)' % (label, local_sum, remote_sum))
            os.replace(tmp, dest)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        return local_sum

    def ubi_node(self, vol):
        out = self.run(VOL_FUNCS_SH + 'n=$(volnode %s) || exit 1\necho "$n"\n' % vol, 'finding UBI volume ' + vol, 20)
        node = out.strip().splitlines()[-1].strip() if out.strip() else ''
        if not re.fullmatch(r'ubi0_\d+', node):
            fail('no UBI volume %s on the Pop' % vol)
        return '/dev/' + node

    def pop_state(self):
        """parse_pop_state of POP_STATE_SH on this unit; any read failure leaves the facts unknown."""
        try:
            out = self.run(POP_STATE_SH % {'claim': self.claim_dir, 'stages': ' '.join(self.all_stages)},
                           'reading the state of the unit', 60)
        except techo5lib.Fail:
            out = ''
        return parse_pop_state(out)

    def state_advice(self):
        """advise() on what the unit shows now, with the misc images the backup folder accounts for."""
        return advise(self.pop_state(), known_misc_images(self.backup_dir))[1]

    def _pending_hint(self):
        return self.state_advice()

    def boot_id(self):
        bid = self.run('cat "${T5_PROC:-/proc}/sys/kernel/random/boot_id"', 'reading the boot ID', 20).strip()
        if not BOOT_ID_RE.match(bid):
            fail('could not read the unit\'s boot ID; nothing was written')
        return bid

    def _writer_idle(self):
        return self.run(WRITER_PROOF_SH, 'checking for a running write', 30).strip()

    def _held_hint(self):
        return self.state_advice()

    def claim(self):
        """The one claim on the unit, shared by both root modes: an atomic mkdir of CLAIM_DIR (root's, in
        memory under /dev, so a restart clears it) holding this run's token and the unit's boot ID. Taken
        before the backup and held through the backup, every write, its status and the final check; only
        this run releases it (release), never while a write may still be running. Another run's claim
        always stops this run: no run sets one aside. Every stage change, start, cleanup and release first
        reads the claim back (check_claim)."""
        if self.claimed:
            self.check_claim('claiming the unit')
            return
        lock, bid = self.claim_dir, self.boot_id()
        self._bid = bid
        mine = '%s %s' % (self.token, bid)
        self.claim_tried = True
        out = self.run(
            'if mkdir %s 2>/dev/null; then echo "%s $(cut -d" " -f1 "${T5_PROC:-/proc}/uptime")" > %s/owner '
            '&& echo CLAIMED; else echo "HELD $(cat %s/owner 2>/dev/null)"; fi' % (lock, mine, lock, lock),
            'claiming the unit', 20).strip().splitlines()[-1:]
        if out != ['CLAIMED']:
            held = out[0].split()[1:] if out else []
            when = (' (taken before the Pop last restarted)' if len(held) >= 2 and other_boot(held[1], bid) else '')
            fail('another install holds the claim on this Pop (%s%s); this run wrote nothing. %s'
                 % (lock, when, self._held_hint()))
        self.claimed = True
        self._last_beat = time.monotonic()
        self.check_claim('claiming the unit')

    def check_claim(self, what):
        """Read the claim back: it must still hold this run's token, or the run stops before what it was
        about to do."""
        if not self.claimed:
            fail('%s without the claim on the unit; stopping' % what)
        got = self.run('cut -d" " -f1 %s/owner 2>/dev/null || true' % self.claim_dir,
                       'reading the claim back', 20).strip()
        if got != self.token:
            fail('this run no longer holds the claim on the unit (%s) before %s; it stops here. %s'
                 % (self.claim_dir, what, self._pending_hint()))

    def release(self):
        """Give the claim back, only if it holds this run's token and no write of this run may be running.
        Also tried after a claim whose answer was lost, so a claim this run made is never left behind."""
        if not (self.claimed or self.claim_tried) or self.pending:
            return
        try:
            self.run('if [ "$(cut -d" " -f1 %s/owner 2>/dev/null)" = %s ]; then rm -rf %s; fi'
                     % (self.claim_dir, self.token, self.claim_dir), 'releasing the claim', 20)
            self.claimed = False
        except techo5lib.Fail as e:
            note('warning: the claim %s was not released (%s). %s' % (self.claim_dir, e, self.state_advice()))

    def _stage_dir(self):
        """A fresh staging folder, made only under this run's claim, and refused while a write started
        earlier may not have published its status (PENDING present even if empty, or a status left as a
        temporary file)."""
        self.check_claim('preparing the staging folder')
        if self.pending:
            fail('the write of %s may still be running; nothing more is written. %s'
                 % (self.pending, self._pending_hint()))
        left = self.run('for f in %s/PENDING %s/*.rc.tmp; do [ -e "$f" ] && echo "LEFT ${f##*/}"; done; '
                        'echo "REC $(cat %s/PENDING 2>/dev/null)"; echo "PID $(cat %s/PENDING.pid 2>/dev/null)"'
                        % (self.stage, self.stage, self.stage, self.stage), 'checking for an unfinished write', 20)
        kv = {}
        for line in left.splitlines():
            k, _, v = line.partition(' ')
            kv.setdefault(k, []).append(v.strip())
        if kv.get('LEFT'):
            what = ', '.join(kv['LEFT'])
            rec = (kv.get('REC') or [''])[0].split()
            pid = (kv.get('PID') or [''])[0]
            if len(rec) >= 2 and other_boot(rec[1], self.boot_id()):
                note('an earlier write in %s left %s before the Pop last restarted (another boot ID): it cannot '
                     'be running; starting afresh' % (self.stage, what))
            else:
                busy = ''
                if re.fullmatch(r'\d+', pid) and self.run('[ -d "${T5_PROC:-/proc}/%s" ] && echo ALIVE || true' % pid,
                                                           'checking the earlier writer', 20).strip() == 'ALIVE':
                    busy = 'its writer (process %s) is still there' % pid
                proof = self._writer_idle()
                if busy or proof != 'IDLE':
                    fail('an earlier write in %s has not published its status (%s) and may still be running (%s); '
                         'nothing was written. %s' % (self.stage, what, busy or proof, self._pending_hint()))
                note('an earlier write in %s left %s, its writer is gone, no ubiupdatevol runs and no volume is '
                     'marked mid-update: starting afresh' % (self.stage, what))
        script = 'rm -rf %s && mkdir -p %s && chmod 700 %s' % (self.stage, self.stage, self.stage)
        if self.root.mode == 'su':
            self.root.run_plain(script, 'preparing a staging folder', 20)
        else:
            self.run(script, 'preparing a staging folder', 20)

    def _remove_stage(self):
        try:
            self.check_claim('removing the staging folder')
            if self.root.mode == 'su':
                self.root.run('rm -rf %s' % self.stage, 'removing the staging folder', 30)
            else:
                self.run('rm -rf %s' % self.stage, 'removing the staging folder', 30)
        except techo5lib.Fail as e:
            note('warning: the staging folder %s was not removed (%s)' % (self.stage, e))

    def _ubiupdatevol(self, vol, node, remote, timeout=300):
        """ubiupdatevol run apart from the adb session (nohup setsid, in the background) so a USB drop or
        an adb restart cannot cut the write in half. A PENDING marker is written before the start and
        removed by the writer itself after it leaves its exit status in <vol>.rc. If the answer to the
        start is lost, the write is taken as possibly started: it is polled, never started again."""
        rc_file = '%s/%s.rc' % (self.stage, vol)
        marker = '%s/PENDING' % self.stage
        # PENDING goes only once the status is published (mv done); a failed publish leaves it.
        # The writer removes PENDING only if it still carries this run's token, so it can never clear a
        # marker another run wrote in the same staging path.
        inner = ('ubiupdatevol %s %s > %s.out 2>&1; echo $? > %s.tmp && mv %s.tmp %s && '
                 'if [ "$(cut -d" " -f3 %s 2>/dev/null)" = %s ]; then rm -f %s %s.pid; fi'
                 % (node, remote, rc_file, rc_file, rc_file, rc_file, marker, self.token, marker, marker))
        bid = self.boot_id()
        self.check_claim('starting ubiupdatevol ' + vol)
        self.pending = vol
        try:
            self.run('rm -f %s\necho %s %s %s > %s\nnohup setsid sh -c %s </dev/null >/dev/null 2>&1 &\n'
                     'echo $! > %s.pid\n'
                     % (rc_file, vol, bid, self.token, marker, shlex.quote(inner), marker),
                     'starting ubiupdatevol ' + vol, 30)
        except techo5lib.Fail as e:
            note('the answer to starting ubiupdatevol %s was lost (%s); waiting on it as though it started'
                 % (vol, e))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            time.sleep(self.poll_s)
            try:
                got = self.run('if [ -e %s ]; then echo "RC=$(cat %s)"; fi' % (rc_file, rc_file),
                               'waiting for ubiupdatevol ' + vol, 30).strip()
            except techo5lib.Fail:
                continue
            if got.startswith('RC='):
                # Published: the writer has finished (its status file exists, even if empty).
                self.pending = None
                if got != 'RC=0':
                    fail('ubiupdatevol %s exited %r' % (vol, got[3:]))
                return
        raise StillWriting(
            'ubiupdatevol %s did not finish in %d seconds and may still be writing. Do NOT restart or unplug '
            'the Pop. %s' % (vol, int(timeout), self._pending_hint()))

    def write_volume(self, vol, image_source):
        """Stage the image (mode 0600 in a 0700 folder), check its hash on the unit, write it with
        ubiupdatevol apart from the adb session, and read the whole volume back (prefix SHA-256, 0xFF
        tail). On any failure, the message says what was and was not written."""
        with private_snapshot(image_source, vol) as (snap, size, digest):
            check_flash_volume(vol, size)
            self.verify_serial()
            node = self.ubi_node(vol)
            remote = '%s/%s.img' % (self.stage, vol)
            self._stage_dir()
            try:
                self.root.push(snap, remote)
                chmod = 'chmod 600 %s' % remote
                if self.root.mode == 'su':
                    self.root.run_plain(chmod, 'protecting the staged image', 20)
                else:
                    self.run(chmod, 'protecting the staged image', 20)
                staged = self.run('sha256sum %s | cut -d" " -f1' % remote, 'hashing staged ' + vol, 60).strip()
                if staged.splitlines()[-1:] != [digest]:
                    fail('the %s image staged on the Pop differs from the one built here; %s was not written'
                         % (vol, vol))
                note('writing %s (%d bytes, sha256 %s)' % (vol, size, digest[:16]))
                try:
                    with uninterrupted():
                        self._ubiupdatevol(vol, node, remote)
                    out = self.run(VOL_FUNCS_SH + 'vol_check %s %d %s\n' % (vol, size, digest),
                                   'reading back ' + vol, 240)
                    if ('OK %s (' % vol) not in out:
                        fail('%s did not read back as written' % vol)
                except StillWriting:
                    raise
                except techo5lib.Fail as e:
                    if vol == 'misc':
                        if self.misc_source:
                            fail('%s. misc may be half written: do NOT restart or unplug the Pop. The misc this run '
                                 'checked on the unit before writing is %s; ask for help in the TECHO5 issues, with the '
                                 'output of %s (not this log), before writing it back by hand (adb push it to %s, '
                                 'then ubiupdatevol %s with it)' % (e, self.misc_source, CHECK_POP_HOWTO, self.stage, node))
                        fail('%s. misc may be half written: do NOT restart or unplug the Pop. %s'
                             % (e, self.state_advice()))
                    fail('%s. misc was not written, so the Pop still starts slot A (Fire OS); run the installer '
                         'again (its backup is kept)' % e)
                note('verified ' + out.strip().splitlines()[-1][3:])
            finally:
                if self.pending:
                    note('the staging folder %s is kept: it holds the status of the unfinished write' % self.stage)
                else:
                    self._remove_stage()
            return size, digest


def _fireos_check_script(side, backup_sums, misc_record_hex, expected_volumes):
    if not re.fullmatch(r'[0-9a-f]{16}', misc_record_hex):
        fail('invalid misc record hex %r' % (misc_record_hex,))
    lines = ['set -eu', FIREOS_PRECHECK_SH, VOL_FUNCS_SH]
    for mtd, name, _ in RAW_MTD_PARTITIONS:
        lines.append('[ "$(sha256sum %s | cut -d" " -f1)" = %s ] || { echo "%s changed" >&2; exit 1; }'
                     % (shlex.quote(side.mtd_dev(mtd)), shlex.quote(backup_sums[name + '.img']), name))
    for untouched in ('uboot_a', 'tee1'):
        lines.append('vol_check %s %d %s' % (untouched, VOLMAX[untouched], shlex.quote(backup_sums[untouched + '.img'])))
    lines.append('mn=$(volnode misc) && mr=$(dd if="$DEV/$mn" bs=864 skip=1 count=1 2>/dev/null | '
                 "head -c 8 | od -An -v -tx1 | tr -d ' \\n')")
    lines.append('[ "$mr" = %s ] || { echo "misc +0x360 is $mr, want %s" >&2; exit 1; }'
                 % (shlex.quote(misc_record_hex), misc_record_hex))
    for vol, (vsize, vsha) in sorted(expected_volumes.items()):
        if not re.fullmatch(r'[a-z0-9_]+', vol) or not re.fullmatch(r'[0-9a-f]{64}', vsha):
            fail('invalid volume verification entry %r' % (vol,))
        lines.append('vol_check %s %d %s' % (vol, int(vsize), shlex.quote(vsha)))
    # ECC counters, the UBI parent and the UBI flags again, after every read above.
    lines.append(FIREOS_PRECHECK_SH)
    lines.append('echo FIREOS-VERIFY-PASS')
    return '\n'.join(lines) + '\n'


def verify_written_fireos(side, backup_sums, misc_record_hex, expected_volumes, what='Fire OS flash verification'):
    """From Fire OS: ECC and UBI flags before and after, mtd0..mtd6, uboot_a and tee1 unchanged against
    the backup, the misc +0x360 record, and every written volume whole (prefix SHA-256, 0xFF tail).
    Used before misc is written (misc still the backed-up record) and after (the slot-B record)."""
    side.verify_serial()
    out = side.run(_fireos_check_script(side, backup_sums, misc_record_hex, expected_volumes), what, 300)
    if 'FIREOS-VERIFY-PASS' not in out:
        fail('%s did not reach pass marker' % what)
    for line in out.splitlines():
        if line.startswith('OK '):
            note('verified ' + line[3:])


def verify_written_flash(host, identity, known_hosts, serial, backup_sums, misc_record_hex, expected_volumes):
    """Verify the written slot-B volumes from the flash-booted TECHO5 rescue over host-key-pinned SSH:
    mtd0..mtd6, uboot_a, and tee1 still match the backup, misc +0x360 selects slot B, and every written
    volume reads back full length with the same prefix SHA-256 and an all-0xFF tail."""
    verify_ssh_unit_serial(host, identity, known_hosts, serial)
    if not re.fullmatch(r'[0-9a-f]{16}', misc_record_hex):
        fail('invalid misc record hex %r' % (misc_record_hex,))

    lines = [FLASH_VERIFY_SH]
    for mtd, name, _ in RAW_MTD_PARTITIONS:
        want = backup_sums[name + '.img']
        lines.append('[ "$(sha256sum "$DEV/%s" | cut -d" " -f1)" = %s ] || { echo "%s changed" >&2; exit 1; }'
                     % (mtd, shlex.quote(want), name))
    for untouched in ('uboot_a', 'tee1'):
        want = backup_sums[untouched + '.img']
        lines.append('vol_check %s %d %s' % (untouched, VOLMAX[untouched], shlex.quote(want)))
    lines.append('mn=$(volnode misc) && mr=$(dd if="$DEV/$mn" bs=864 skip=1 count=1 2>/dev/null | '
                 'head -c 8 | hexdump -v -e \'8/1 "%02x"\')')
    lines.append('[ "$mr" = %s ] || { echo "misc +0x360 is $mr, want %s" >&2; exit 1; }'
                 % (shlex.quote(misc_record_hex), misc_record_hex))
    for vol, (vsize, vsha) in sorted(expected_volumes.items()):
        if not re.fullmatch(r'[a-z0-9_]+', vol) or not re.fullmatch(r'[0-9a-f]{64}', vsha):
            fail('invalid volume verification entry %r' % (vol,))
        lines.append('vol_check %s %d %s' % (vol, int(vsize), shlex.quote(vsha)))
    lines.append(FLASH_PRECHECK_SH)
    lines.append('echo W3-FLASH-VERIFY-PASS')
    out = ssh_run(host, identity, known_hosts, '\n'.join(lines) + '\n', timeout=240,
                  what='flash readback verification')
    if 'W3-FLASH-VERIFY-PASS' not in out:
        fail('flash readback verification did not reach pass marker')
    for line in out.splitlines():
        if line.startswith('OK '):
            note('verified ' + line[3:])


def reboot_remote_fire_and_forget(host, identity, known_hosts):
    """Trigger `sync; reboot -f` over SSH with short keepalives: PSCI resets immediately without TCP FIN."""
    cmd = [
        'ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
        '-o', 'ServerAliveInterval=2', '-o', 'ServerAliveCountMax=2',
        '-o', 'IdentitiesOnly=yes', '-i', identity,
        '-o', 'UserKnownHostsFile="%s"' % known_hosts, '-o', 'StrictHostKeyChecking=yes',
        'root@' + host, 'sync; reboot -f',
    ]
    with contextlib.suppress(subprocess.TimeoutExpired):
        subprocess.run(cmd, capture_output=True, timeout=12)


def wait_flash_rescue_ssh(serial, priv_dir, identity, host_pub, explicit_host=None, fallback_ip=None):
    """Wait for flash boot_b rescue (t5-flash) over SSH with tee2's pinned Ed25519 host key.
    If the Pop booted an already-installed production slot (reinstall), switches it into rescue once."""
    note('waiting for TECHO5 flash rescue over Wi-Fi/SSH')
    start = time.monotonic()
    deadline = start + 240
    console_asked = False
    slot_restarted = False
    candidate_ip = explicit_host or fallback_ip

    probe_sh = (
        UNIT_SERIAL_SH +
        'echo "SER=$(t5_serial)"\n'
        'echo "SLOT=$(cat /run/techo5/slot 2>/dev/null || true)"\n'
    )
    console_query = (
        'if [ -s /run/techo5/slot ]; then '
        'slotctl rescue && sync && echo T5-REBOOTING-TO-RESCUE && '
        '{ (sleep 1; reboot -f) </dev/null >/dev/null 2>&1 & }; '
        'else '
        'for i in $(seq 1 25); do '
        "a=$(ip -4 addr show dev wlan0 2>/dev/null | sed -n 's/^ *inet \\([0-9.]*\\).*/\\1/p' | head -n 1); "
        '[ -n "$a" ] && { echo "$a"; break; }; sleep 2; done; '
        'fi'
    )

    while time.monotonic() < deadline:
        elapsed = time.monotonic() - start
        need_console = (not console_asked) and (
            (not explicit_host and elapsed >= 12) or (explicit_host and elapsed >= 35)
        )
        ports = techo5lib.list_consoles(CONSOLE_POP) if need_console else []
        console_ready = bool(os.environ.get('TECHO5_CONSOLE_SIM')) or any(
            os.access(p, os.R_OK | os.W_OK) for p, _ in ports
        )
        if need_console and console_ready:
            console_asked = True
            ans = pop_console_run(serial, console_query, 60) or ''
            if 'T5-REBOOTING-TO-RESCUE' in ans:
                note('Pop booted an installed slot; restarting into rescue')
                slot_restarted = True
                time.sleep(15)
                start = time.monotonic()
                console_asked = False
                continue
            discovered = parse_ip(ans)
            if discovered:
                candidate_ip = discovered

        if candidate_ip:
            known = write_known_hosts(priv_dir, candidate_ip, host_pub)
            probe = subprocess.run(
                ssh_base_cmd(candidate_ip, identity, known, connect_timeout=5)
                + ['sh -c ' + shlex.quote(probe_sh)],
                capture_output=True, text=True, timeout=15,
            )
            if probe.returncode == 0:
                kv = dict(line.split('=', 1) for line in probe.stdout.splitlines() if '=' in line)
                if kv.get('SER', '').strip() == serial:
                    slot = kv.get('SLOT', '').strip()
                    if slot:
                        if slot_restarted:
                            fail('Pop remained in slot %s after slotctl rescue' % slot)
                        note('Pop answered SSH in slot %s; restarting into rescue' % slot)
                        slot_restarted = True
                        with contextlib.suppress(subprocess.TimeoutExpired):
                            subprocess.run(
                                ssh_base_cmd(candidate_ip, identity, known, connect_timeout=5)
                                + ['slotctl rescue && sync && reboot -f'],
                                capture_output=True, timeout=12,
                            )
                        time.sleep(15)
                        start = time.monotonic()
                        console_asked = False
                        continue
                    return candidate_ip, known
        time.sleep(3)
    fail('the Pop did not answer over SSH in flash rescue (keep USB connected or pass --host <ip>)')


_UNMOUNT_COMMON_SH = r'''
PROC="${T5_PROC:-/proc}"
SYS="${T5_SYS:-/sys}"
UMOUNT="${T5_UMOUNT:-umount}"
read_mounts() {
	[ -r "$PROC/mounts" ] || { echo "unreadable $PROC/mounts" >&2; return 1; }
	_m=$(cat "$PROC/mounts") || { echo "cannot read $PROC/mounts" >&2; return 1; }
	[ -n "$_m" ] || { echo "empty $PROC/mounts" >&2; return 1; }
	printf '%s\n' "$_m"
}
vol_dev() {
	_found=""
	for _d in "$SYS"/class/ubi/ubi0/ubi0_* "$SYS"/class/ubi/ubi0_*; do
		[ -d "$_d" ] || continue
		if [ "$(cat "$_d/name" 2>/dev/null || true)" = "$1" ]; then
			_n="${_d##*/}"
			if [ -n "$_found" ] && [ "$_found" != "$_n" ]; then
				echo "ambiguous UBI device for $1" >&2
				return 1
			fi
			_found="$_n"
		fi
	done
	[ -n "$_found" ] || { echo "missing UBI volume $1 in $SYS" >&2; return 1; }
	printf '%s\n' "$_found"
}
'''

UNMOUNT_SYSTEM_B_SH = _UNMOUNT_COMMON_SH + r'''
mnts0=$(read_mounts) || exit 1
sb_dev=$(vol_dev system_b) || exit 1
"$UMOUNT" /data/techo5-store/techo5/slots/b 2>/dev/null || true
"$UMOUNT" /store/techo5/slots/b 2>/dev/null || true
printf '%s\n' "$mnts0" | while read -r _src _mp _rest; do
	case "$_src" in
		ubi0:system_b|"/dev/$sb_dev"|"$sb_dev") "$UMOUNT" "$_mp" 2>/dev/null || true ;;
	esac
done
mnts_after=$(read_mounts) || exit 1
printf '%s\n' "$mnts_after" | {
	while read -r _src _mp _rest; do
		[ -n "$_src" ] || continue
		case "$_src" in
			ubi0:system_b|"/dev/$sb_dev"|"$sb_dev")
				echo "system_b remains mounted ($_src on $_mp)" >&2
				exit 1
				;;
		esac
		case "$_mp" in
			/data/techo5-store/techo5/slots/b|/data/techo5-store/techo5/slots/b/*|/store/techo5/slots/b|/store/techo5/slots/b/*)
				echo "slot b mount point remains active ($_mp)" >&2
				exit 1
				;;
		esac
	done
} || exit 1
'''

UNMOUNT_FOR_WIPE_SH = _UNMOUNT_COMMON_SH + r'''
mnts0=$(read_mounts) || exit 1
ud_dev=$(vol_dev userdata) || exit 1
sb_dev=$(vol_dev system_b) || exit 1
"$UMOUNT" /data/techo5-store/techo5/slots/b 2>/dev/null || true
"$UMOUNT" /store/techo5/slots/b 2>/dev/null || true
"$UMOUNT" /store 2>/dev/null || true
"$UMOUNT" /data 2>/dev/null || true
for _pass in 1 2; do
	_cur=$(read_mounts) || exit 1
	printf '%s\n' "$_cur" | while read -r _src _mp _rest; do
		case "$_src" in
			ubi0:system_b|"/dev/$sb_dev"|"$sb_dev"|ubi0:userdata|"/dev/$ud_dev"|"$ud_dev")
				"$UMOUNT" "$_mp" 2>/dev/null || true
				;;
		esac
	done
done
mnts_after=$(read_mounts) || exit 1
printf '%s\n' "$mnts_after" | {
	while read -r _src _mp _rest; do
		[ -n "$_src" ] || continue
		case "$_src" in
			ubi0:system_b|"/dev/$sb_dev"|"$sb_dev"|ubi0:userdata|"/dev/$ud_dev"|"$ud_dev")
				echo "UBI volume remains mounted ($_src on $_mp)" >&2
				exit 1
				;;
		esac
		case "$_mp" in
			/data|/data/*|/store|/store/*)
				echo "userdata/store mount point remains active ($_mp)" >&2
				exit 1
				;;
		esac
	done
} || exit 1
'''


def wipe_userdata_and_system_b_over_ssh(host, identity, known_hosts, serial, ubiwipe_bin):
    """Upload churro-ubiwipe, prove userdata and system_b (and aliases) are unmounted,
    and synchronously unmap+erase every LEB of userdata and system_b."""
    verify_ssh_unit_serial(host, identity, known_hosts, serial)
    wipe_sha = sha_file(ubiwipe_bin)
    wipe_bytes = pathlib.Path(ubiwipe_bin).read_bytes()
    ssh_run(
        host, identity, known_hosts,
        'cat > /tmp/churro-ubiwipe && chmod 700 /tmp/churro-ubiwipe && '
        '[ "$(sha256sum /tmp/churro-ubiwipe | cut -d" " -f1)" = %s ]\n' % shlex.quote(wipe_sha),
        stdin_bytes=wipe_bytes, timeout=60, what='uploading churro-ubiwipe',
    )
    ssh_run(
        host, identity, known_hosts,
        UNMOUNT_FOR_WIPE_SH + '\n'
        '/tmp/churro-ubiwipe unmap userdata confirm=userdata\n'
        '/tmp/churro-ubiwipe unmap system_b confirm=system_b\n'
        'sync\n',
        timeout=240, what='unmapping userdata and system_b',
    )


def provision_rescue_and_slots(a, serial, priv_dir, host, known_hosts, ubiwipe_bin, wpa_block, pubkey, host_priv, name):
    """From flash boot_b rescue over host-key-pinned SSH: inspect userdata mount state safely,
    prepare UBIFS on userdata & system_b, seed HA key/name & Wi-Fi/SSH files, and push both A/B slots."""
    verify_ssh_unit_serial(host, a.identity, known_hosts, serial)

    probe_data_out = ssh_run(
        host, a.identity, known_hosts,
        '[ -r /proc/mounts ] && [ -n "$(cat /proc/mounts)" ]\n'
        'mounted=0\n'
        'if grep -q " /data ubifs " /proc/mounts; then\n'
        '  mounted=rw\n'
        'else\n'
        '  mkdir -p /data\n'
        '  if mount -t ubifs -o ro ubi0:userdata /data 2>/dev/null; then mounted=ro; fi\n'
        'fi\n'
        'store=no\n'
        'psk=""\n'
        'if [ "$mounted" != 0 ]; then\n'
        '  [ -e %s/.techo5-store ] && store=yes\n'
        '  psk=$(cat %s/psk 2>/dev/null || true)\n'
        'fi\n'
        'echo "MOUNTED=$mounted"\n'
        'echo "STORE=$store"\n'
        'echo "PSK=$psk"\n'
        'echo "PROBE_OK=1"\n' % (STORE, STATE),
        timeout=30, what='inspecting userdata state in rescue',
    )
    info = dict(line.split('=', 1) for line in probe_data_out.splitlines() if '=' in line)
    mounted_mode = info.get('MOUNTED', '').strip()
    store_val = info.get('STORE', '').strip()
    probe_ok = info.get('PROBE_OK', '').strip()
    existing_psk = info.get('PSK', '').strip()
    if (probe_ok != '1'
            or mounted_mode not in ('0', 'ro', 'rw')
            or store_val not in ('yes', 'no')
            or (mounted_mode == '0' and store_val != 'no')):
        fail('incomplete or malformed userdata probe in rescue; stopping before any write')
    has_store = (store_val == 'yes')

    if mounted_mode == '0' and not a.wipe_userdata:
        fail('userdata could not be mounted in rescue, so the installer cannot verify whether an existing '
             'TECHO5 store is present; pass --wipe-userdata to authorize erasing userdata and system_b')

    wipe_userdata = a.wipe_userdata or (mounted_mode != '0' and not has_store)
    if wipe_userdata:
        note('unmapping userdata and system_b LEBs for clean A/B UBIFS volumes')
        wipe_userdata_and_system_b_over_ssh(host, a.identity, known_hosts, serial, ubiwipe_bin)
        note('restarting rescue so init-churro formats fresh UBIFS on userdata')
        reboot_remote_fire_and_forget(host, a.identity, known_hosts)
        time.sleep(12)
        host, known_hosts = wait_flash_rescue_ssh(
            serial, priv_dir, a.identity, dropbear_pubkey_line(host_priv),
            explicit_host=a.host, fallback_ip=host,
        )
    else:
        note('preserving existing userdata store; ensuring system_b is ready for slot b')
        wipe_sha = sha_file(ubiwipe_bin)
        wipe_bytes = pathlib.Path(ubiwipe_bin).read_bytes()
        ssh_run(
            host, a.identity, known_hosts,
            'cat > /tmp/churro-ubiwipe && chmod 700 /tmp/churro-ubiwipe && '
            '[ "$(sha256sum /tmp/churro-ubiwipe | cut -d" " -f1)" = %s ]\n' % shlex.quote(wipe_sha),
            stdin_bytes=wipe_bytes, timeout=60, what='uploading churro-ubiwipe',
        )
        ssh_run(
            host, a.identity, known_hosts,
            'if ! grep -q " /data ubifs rw," /proc/mounts; then\n'
            '  mount -o remount,rw /data 2>/dev/null || {{ umount /data 2>/dev/null || true; mount -t ubifs -o noatime ubi0:userdata /data; }}\n'
            'fi\n'
            'mkdir -p {store}/slots/b\n'
            '{unmount_sb}\n'
            'if mount -t ubifs -o noatime ubi0:system_b {store}/slots/b 2>/dev/null; then\n'
            '  {unmount_sb}\n'
            'else\n'
            '  {unmount_sb}\n'
            '  /tmp/churro-ubiwipe unmap system_b confirm=system_b\n'
            'fi\n'.format(store=STORE, unmount_sb=UNMOUNT_SYSTEM_B_SH),
            timeout=180, what='preparing system_b',
        )

    ssh_run(
        host, a.identity, known_hosts,
        'grep -q " /data ubifs " /proc/mounts\n',
        timeout=15, what='verifying userdata UBIFS mount',
    )

    if a.key_file and os.path.exists(a.key_file):
        with open(a.key_file) as kf:
            ha_key = kf.read().strip()
        note('Home Assistant key from %s' % a.key_file)
    elif not wipe_userdata and valid_api_key(existing_psk):
        ha_key = existing_psk
        note('keeping existing Home Assistant key so Home Assistant sees the same device')
    else:
        ha_key = new_api_key()
    keep = a.key_file or os.path.join(priv_dir, 'assistant.key')
    write_private(keep, ha_key + '\n')

    wpa_full = 'ctrl_interface=/run/wpa\nupdate_config=0\n' + wpa_block
    wpa_b64 = base64.b64encode(wpa_full.encode('utf-8')).decode('ascii')
    hk_b64 = base64.b64encode(host_priv).decode('ascii')
    q_pub = shlex.quote(pubkey)
    seed_script = (
        'umask 077\n'
        'mkdir -p {state}/ssh {linux}/dropbear\n'
        'chmod 700 {state} {state}/ssh {linux} {linux}/dropbear\n'
        'printf %s {key} > {state}/psk\n'
        'printf %s {name} > {state}/name\n'
        'chmod 600 {state}/psk {state}/name\n'
        'printf %s {wpa_b64} | base64 -d > {linux}/wpa_supplicant.conf\n'
        'printf %s {hk_b64} | base64 -d > {linux}/dropbear/dropbear_ed25519_host_key\n'
        'chmod 600 {linux}/wpa_supplicant.conf {linux}/dropbear/dropbear_ed25519_host_key\n'
        'for f in {state}/ssh/authorized_keys {linux}/authorized_keys; do\n'
        '  grep -qxF -- {pub} "$f" 2>/dev/null || echo {pub} >> "$f"\n'
        '  chmod 600 "$f"\n'
        'done\n'
        'sync\n'
    ).format(
        state=STATE, linux=LINUX_DIR,
        key=shlex.quote(ha_key), name=shlex.quote(name),
        wpa_b64=shlex.quote(wpa_b64), hk_b64=shlex.quote(hk_b64),
        pub=q_pub,
    )
    ssh_run(host, a.identity, known_hosts, seed_script, timeout=30,
            what='writing Home Assistant key, name, and network config',
            secrets_list=(ha_key, wpa_b64, hk_b64))

    pusher = os.path.join(HERE, 'linux', 'push-churro-rootfs.py')
    note('installing root filesystem into slot a (userdata)')
    r1 = subprocess.run([
        sys.executable, pusher, '--only', '--slot-volumes',
        '--host', host, '-i', a.identity, '--known-hosts', known_hosts, a.rootfs,
    ])
    if r1.returncode != 0:
        fail('pushing root filesystem to slot a failed; rescue is still reachable at %s' % host)

    ssh_run(
        host, a.identity, known_hosts,
        'mkdir -p %s/slots/b\n'
        'umount %s/slots/b 2>/dev/null || true\n'
        'mount -t ubifs -o noatime ubi0:system_b %s/slots/b\n'
        'grep -q " %s/slots/b ubifs " /proc/mounts\n'
        'echo good > %s/slots/a.state\n'
        'sync\n' % (STORE, STORE, STORE, STORE, STORE),
        timeout=90, what='mounting system_b for slot b',
    )
    note('installing root filesystem into slot b (system_b)')
    r2 = subprocess.run([
        sys.executable, pusher,
        '--host', host, '-i', a.identity, '--known-hosts', known_hosts, a.rootfs,
    ])
    if r2.returncode != 0:
        fail('pushing root filesystem to slot b failed; rescue is still reachable at %s' % host)

    ssh_run(
        host, a.identity, known_hosts,
        'sync\numount %s/slots/b 2>/dev/null || true\nsync\n' % STORE,
        timeout=30, what='syncing A/B root filesystem slots',
    )
    note('rebooting into TECHO5 slot b (slot a committed as fallback)')
    reboot_remote_fire_and_forget(host, a.identity, known_hosts)
    return host, keep


# The installed system's IPv4 address; nothing when it has none, or in the rescue, which names no slot.
CONSOLE_ADDRESS_SH = "[ -s /run/techo5/slot ] && ip -4 addr show dev wlan0 2>/dev/null | sed -n 's/^ *inet \\([0-9.]*\\).*/\\1/p' | head -n 1"


def wait_healthy_production(serial, host, expected_release, keep_key, timeout_s=330):
    """Wait for echod's ESPHome API (TCP 6053) to stay up past boot.sh's 90-second commit window,
    then require positive single-open USB console proof that slot b committed good on expected_release.
    Returns the address it answered on. host is the rescue's; the installed system can have another one (a
    boot image from before the rescue used the Pop's own Wi-Fi address, or a new lease), and another Pop can
    answer on the old one (techo5-dot#197), so no address is tried before this unit has said its own over
    its console. It is asked again when it stops answering there."""
    time.sleep(15)
    deadline = time.monotonic() + timeout_s
    first_up = None
    asked, said = None, False
    while time.monotonic() < deadline:
        if first_up is None and (asked is None or time.monotonic() - asked >= 20):
            asked = time.monotonic()
            now = parse_ip(pop_console_run(serial, CONSOLE_ADDRESS_SH, 10) or '')
            if now:
                said = True
                if now != host:
                    note('the Pop has another address now: %s' % now)
                    host = now
        if not said:
            time.sleep(5)
            continue
        try:
            with socket.create_connection((host, 6053), timeout=3):
                if first_up is None:
                    first_up = time.monotonic()
                    note('echod is up on %s:6053; waiting 105 seconds for slot commit' % host)
                elif time.monotonic() - first_up >= 105:
                    verdict = pop_console_run(
                        serial,
                        'echo "SLOT=$(cat /run/techo5/slot 2>/dev/null)" && '
                        'echo "BSTATE=$(cat /store/techo5/slots/b.state 2>/dev/null)" && '
                        'echo "TRIES=$(cat /store/techo5/tries 2>/dev/null)" && '
                        'echo "REL=$(head -n 1 /etc/techo5-release 2>/dev/null)"',
                        12,
                    )
                    if not verdict:
                        fail('echod stayed up on %s:6053 (key in %s), but USB console (%s:%s) did not '
                             'answer to confirm slot b commit; verify `slotctl status` on the unit'
                             % (host, keep_key, CONSOLE_POP[0], CONSOLE_POP[1]))
                    kv = dict(line.split('=', 1) for line in verdict.splitlines() if '=' in line)
                    if (kv.get('SLOT', '').strip() == 'b'
                            and kv.get('BSTATE', '').strip() == 'good'
                            and kv.get('TRIES', '').strip() == '0 healthy'
                            and kv.get('REL', '').strip() == expected_release):
                        return host
                    fail('Pop booted slot=%r state=%r tries=%r release=%r (expected slot b, good, '
                         '0 healthy, %r)'
                         % (kv.get('SLOT'), kv.get('BSTATE'), kv.get('TRIES'), kv.get('REL'), expected_release))
        except OSError:
            first_up = None
        time.sleep(5)
    if not said:
        fail('the Pop did not say a network address over its USB console (%s:%s), so TECHO5 on it was not '
             'confirmed (key saved in %s); check the cable and the Wi-Fi, then `slotctl status` on the unit'
             % (CONSOLE_POP[0], CONSOLE_POP[1], keep_key))
    fail('TECHO5 did not stay up on %s:6053 through the 105-second commit window (key saved in %s)'
         % (host, keep_key))


def parse_args(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    ap.add_argument('--firebreak',
                    help="Gamer92000's firebreak checkout (uv synced)")
    ap.add_argument('--laser-os-builder',
                    help="Gamer92000's laser-os-builder (or cannoli-os-builder) checkout")
    ap.add_argument('--echo64',
                    help="b0bs0n's echo64 checkout (provides scripts/uboot-el3-handoff.S)")
    ap.add_argument('--ota', help='local path to %s (default: fetched into --work)' % OTA_NAME)
    ap.add_argument('--boot-fit', help='TECHO5 slot-B kernel FIT (boot-churro-techo5.fit)')
    ap.add_argument('--ro-fit', help='read-only Linux 6.18 verification FIT (boot-churro-flash.fit)')
    ap.add_argument('--rootfs', help='build-dot-rootfs.py --board churro tarball')
    ap.add_argument('--work', default=os.path.join(repo_root(), 'churro-work'),
                    help='private work folder (mode 0700) for OTA and built loaders')
    ap.add_argument('--backups', default=techo5lib.default_dir('TECHO5_BACKUPS', 'backups'),
                    help='folder where per-unit flash backups (<backups>/<serial>/) are kept')
    ap.add_argument('--name', help='device name in Home Assistant (default: asked, "Echo Pop")')
    ap.add_argument('--wifi', help='WPA2-PSK Wi-Fi SSID (needed whenever the read-only or rescue kernel runs)')
    ap.add_argument('--wifi-from', metavar='ADDRESS', help=WIFI_FROM_HELP)
    ap.add_argument('--wifi-passphrase-file',
                    help='file holding the Wi-Fi passphrase (default: asked at the terminal)')
    ap.add_argument('--key-file',
                    help='Home Assistant 32-byte base64 API key file (default: keep unit key, else generate)')
    ap.add_argument('--ssh-key', help='SSH public key allowed into rescue and initial setup')
    ap.add_argument('--identity', help='SSH private key for backup/verification/push (default: --ssh-key minus .pub)')
    ap.add_argument('--host', help='optional IPv4 address hint for flash rescue')
    ap.add_argument('--wipe-userdata', action='store_true',
                    help='unmap userdata and system_b (also scrubs /data secrets before --restore)')
    ap.add_argument('--force', action='store_true',
                    help='skip interactive confirmation in non-interactive runs')
    ap.add_argument('--flash-boot', action='store_true',
                    help='boot the read-only kernel from slot B instead of `fastboot boot`; needed on units '
                         'where an unsigned RAM FIT resets the SoC after 5 s, such as those with stock '
                         'U-Boot 2019.04-g0a0a16d (full install, --backup-only, and --select-a)')

    ap.add_argument('--adb', default='adb', help='adb to look for a rooted Fire OS with (path b)')
    ap.add_argument('--untested-route', action='store_true',
                    help="allow writing through path (a) (the Pop's own fastboot) or path (b) (rooted Fire OS); "
                         'neither has been tested on a real unit yet')
    ap.add_argument('--adb-root', action='store_true',
                    help="let the installer try su, then `adb root`, when the Pop's adb shell is not root "
                         '(changes adb on the unit, writes no flash; never during --dry-run)')

    modes = ap.add_mutually_exclusive_group()
    modes.add_argument('--check-pop', action='store_true',
                       help='over adb only, read what the Pop shows (a running or unfinished write, the claim, '
                            'misc) and what to do; reads only, never the USB route')
    modes.add_argument('--dry-run', action='store_true',
                       help='build and verify all offline artifacts, touch no unit')
    modes.add_argument('--backup-only', action='store_true',
                       help='RAM-boot --ro-fit and take a verified backup only; write nothing to flash')
    modes.add_argument('--update-kernel', action='store_true',
                       help='write and RO-verify --boot-fit into boot_b only, keeping slots and /data')
    modes.add_argument('--select-a', action='store_true',
                       help='write and RO-verify misc for slot A so the Pop boots stock Fire OS')
    modes.add_argument('--restore', action='store_true',
                       help='restore misc (slot A first), tee2, boot_b, and uboot_b from <backups>/<serial>/')
    return ap.parse_args(argv)


def main(argv=None):
    """run(), then the one shareable 'result:' line for the outcome, also when it fails (--check-pop has its
    own shareable output and no result line)."""
    _OUTCOME[0] = None
    _STAGED[0] = False
    argv_list = list(argv) if argv is not None else sys.argv[1:]
    if '--check-pop' in argv_list:
        return run(argv)
    try:
        run(argv)
    except BaseException as e:
        if _STAGED[0] and '--select-a --flash-boot' not in str(e):
            note(STAGED_HINT)
        if isinstance(e, (KeyboardInterrupt, SystemExit)):
            raise
        key = (_OUTCOME[0] or 'other') if isinstance(e, techo5lib.Fail) else 'other'
        print('result: ' + RESULTS[key], flush=True)
        raise
    print('result: ' + RESULTS[_OUTCOME[0] or 'finished'], flush=True)


def run(argv=None):
    a = parse_args(argv)
    a.work = os.path.abspath(a.work)
    a.backups = os.path.abspath(a.backups)
    if a.check_pop:
        # Before anything else: no firebreak, no fastboot, no detection that could lead to the USB route.
        try:
            verified = run_check_pop(a)
        except techo5lib.Fail as e:
            print('error: %s' % e, file=sys.stderr, flush=True)
            sys.exit(CHECK_EXIT_NOT_READ)
        except (KeyboardInterrupt, SystemExit):
            raise
        except Exception as e:
            # Its text may hold a path or serial: shareable output names only the kind of error.
            print('error: --check-pop stopped on an unexpected %s; nothing was written. %s'
                  % (type(e).__name__, NO_CHECK_ADVICE), file=sys.stderr, flush=True)
            sys.exit(CHECK_EXIT_NOT_READ)
        if verified == AFTER_STEPS:
            sys.exit(CHECK_EXIT_AFTER_STEPS)
        sys.exit(CHECK_EXIT_VERIFIED if verified else CHECK_EXIT_DEFAULT)
    for flag, val in (('--firebreak', a.firebreak), ('--laser-os-builder', a.laser_os_builder),
                      ('--echo64', a.echo64)):
        if not val:
            fail('%s is required (except with --check-pop)' % flag)
    fb_root = os.path.abspath(a.firebreak)

    if not os.environ.get('TECHO5_CHURRO_NO_REEXEC'):
        venv = os.path.join(fb_root, '.venv')
        py = os.path.join(venv, 'bin', 'python')
        if os.path.realpath(sys.prefix) != os.path.realpath(venv):
            if os.environ.get('TECHO5_CHURRO_REEXEC') or not os.path.exists(py):
                fail("run with firebreak's virtual environment (%s); run `uv sync` in %s first"
                     % (py, a.firebreak))
            os.environ['TECHO5_CHURRO_REEXEC'] = '1'
            forwarded = list(argv) if argv is not None else sys.argv[1:]
            os.execv(py, [py, os.path.abspath(__file__)] + forwarded)

    if fb_root not in sys.path:
        sys.path.insert(0, fb_root)
    fit_mod, img_mod, sig_mod, ota_mod = load_os_builder(a.laser_os_builder)
    try:
        import firebreak  # noqa: F401
    except ImportError as e:
        fail('firebreak could not be loaded (%s)' % e)

    is_install = not (a.dry_run or a.backup_only or a.update_kernel or a.select_a or a.restore)
    if a.flash_boot and not (is_install or a.backup_only or a.select_a):
        fail('--flash-boot is only valid with a full install, --backup-only, or --select-a')
    if a.wipe_userdata and not (is_install or a.restore):
        fail('--wipe-userdata is only valid with a full install or --restore')

    expected_release = None
    if a.rootfs:
        push_mod = load_push()
        err = push_mod.board_error(a.rootfs) if os.path.isfile(a.rootfs) else 'no ' + a.rootfs
        if err:
            fail('--rootfs: ' + err)
        expected_release = push_mod.rootfs_release(a.rootfs)
    if a.ro_fit:
        check_kernel_fit(fit_mod, a.ro_fit, want_ro=True, flag_name='--ro-fit')
    if a.boot_fit:
        check_kernel_fit(fit_mod, a.boot_fit, want_ro=False, flag_name='--boot-fit')
    if a.host and not IP_RE.fullmatch(a.host):
        fail('--host must be an IPv4 address')

    step('0. what the Pop reports (read-only; nothing is uploaded or written)')
    det = probe_unit('fastboot', a.adb, allow_root_change=a.adb_root and not a.dry_run)
    show_detection(det)
    path = det['path']
    if path in ('d', 'stop'):
        refuse_state(det)
    if path == 'b' and not (is_install or a.backup_only or a.dry_run):
        fail('from a rooted Fire OS (path b) the installer does a full install or --backup-only; '
             '--update-kernel, --select-a and --restore run once TECHO5 is in slot B. Nothing was written')
    if path == 'c' and det['state'] == 'fireos' and not a.dry_run:
        refuse_if_fireos_install_left(a.adb, det['serial'])
    if path == 'a' and not det['facts'].get('version-bootloader'):
        fail('the unlocked fastboot did not report version-bootloader; nothing was written')
    if path in ('a', 'b'):
        untested_route_gate(a, path)
    if a.flash_boot and path != 'c':
        fail('--flash-boot is only valid on path (c) (the USB route)')

    need_exes = ['aarch64-linux-gnu-as', 'aarch64-linux-gnu-objcopy', 'aarch64-linux-gnu-gcc']
    if not a.dry_run:
        need_exes += ['ssh', a.adb if path == 'b' else 'fastboot']
    for exe in need_exes:
        if not shutil.which(exe):
            fail('%s is not installed' % exe)
    if not a.dry_run and path != 'b':
        check_fastboot_version('fastboot')

    select_a_flash = a.select_a and a.flash_boot
    if not a.dry_run and not a.ro_fit and path != 'b' and not select_a_flash:
        fail('--ro-fit is required whenever a unit is touched through fastboot (mandatory read-only backup '
             'and verification)')
    if (is_install or a.update_kernel) and not a.boot_fit:
        fail('--boot-fit is required for installation and --update-kernel')
    if is_install and not a.rootfs:
        fail('--rootfs is required for installation (build-dot-rootfs.py --board churro)')

    pubkey = name = wpa_block = None
    if not a.dry_run and not select_a_flash:
        take_wifi_from(a)
        if not a.wifi:
            fail('--wifi or --wifi-from is required: backup and read-only flash verification stream over RAM-only Wi-Fi SSH')
        if not a.ssh_key:
            fail('--ssh-key is required')
        pubkey = read_pubkey(a.ssh_key)
        a.identity = os.path.expanduser(
            a.identity or (a.ssh_key[:-4] if a.ssh_key.endswith('.pub') else '')
        )
        if not a.identity or not os.path.isfile(a.identity):
            fail('SSH private key not found; pass --identity')
        check_ssh_identity(a.identity, pubkey)
        if a.wifi_copied:
            wpa_block = wpa_network_block(a.wifi_copied)
        elif a.wifi_passphrase_file:
            with open(os.path.expanduser(a.wifi_passphrase_file)) as pf:
                pw = pf.read().rstrip('\r\n')
            wpa_block = wpa_network_block(wifi_conf(a.wifi, pw))
        else:
            wpa_block = wpa_network_block(ask_wifi(a.wifi))
        if is_install:
            if a.key_file and os.path.exists(a.key_file):
                with open(a.key_file) as kf:
                    if not valid_api_key(kf.read().strip()):
                        fail('%s is not 32 bytes of base64' % a.key_file)
            name = ask_name(a.name, 'Echo Pop')
            if CONTROL.search(name):
                fail('the name cannot hold control characters')
        check_serial_access()
        if is_install:
            install_lines = [
                'Installing TECHO5 writes slot B (boot_b, tee2, uboot_b, misc) and erases',
                'userdata and system_b to format clean A/B UBIFS root filesystem slots.',
                'Slot A Fire OS (mtd0..mtd6, uboot_a, tee1, boot_a, system_a) is left untouched.',
                'Chosen: ' + PATH_TEXT[path] + '.',
                'The pre-write backup covers mtd0..mtd6 and the 13 bootloader/firmware/identity',
                'UBI volumes; it does NOT back up userdata or system_b.',
            ]
            if a.flash_boot:
                install_lines += [
                    '--flash-boot stages the read-only kernel, uboot_b, and the slot-B misc record',
                    'before the backup, so the backup records those staged images, not stock',
                    'Fire OS slot B; slot A stays stock, and --select-a --flash-boot starts Fire OS again.',
                ]
            confirm(a.force, install_lines, word='ERASE')
        elif a.restore:
            restore_lines = [
                'Restoring writes misc (slot A first), tee2, boot_b, and uboot_b from <backups>/<serial>/.',
            ]
            if a.wipe_userdata:
                restore_lines.append('With --wipe-userdata, userdata and system_b are also unmapped and erased first.')
            else:
                restore_lines.append('userdata and system_b are NOT erased unless --wipe-userdata is also passed '
                                     '(TECHO5 Wi-Fi/SSH/Home Assistant files on userdata remain until wiped).')
            confirm(a.force, restore_lines, word='RESTORE')
        elif a.backup_only and a.flash_boot:
            confirm(
                a.force,
                [
                    '--backup-only --flash-boot stages the read-only kernel in slot B (boot_b, uboot_b,',
                    'and slot-B misc) before taking the backup, then returns misc to slot A at the end.',
                    'Slot A Fire OS (mtd0..mtd6, uboot_a, tee1, boot_a, system_a) is left untouched.',
                ],
                word='STAGE',
            )
    elif select_a_flash and not a.dry_run:
        confirm(
            a.force,
            [
                '--select-a --flash-boot writes slot-A misc via the RAM access loader so the next',
                'power-on boots stock Fire OS. Slot A itself is untouched; boot_b and uboot_b remain',
                'in slot B.',
            ],
            word='SELECT_A',
        )

    ensure_private_dir(a.work)
    img_dir = os.path.join(a.work, 'img')
    out_dir = os.path.join(a.work, 'out')
    os.makedirs(out_dir, mode=0o700, exist_ok=True)

    step('1. offline tools, 8349 OTA bootloader, and loader verification')
    el3_stub = assemble_el3_stub(a.echo64)
    ubiwipe_bin = build_ubiwipe(os.path.join(out_dir, 'churro-ubiwipe'))
    extract_8349(ota_mod, a.work, img_dir, a.ota)
    ub8349 = pathlib.Path(os.path.join(img_dir, 'uboot.img')).read_bytes()
    bl2_8349 = pathlib.Path(os.path.join(img_dir, 'brhgptlk_0.img')).read_bytes()
    _, ver_8349, access_8349, techo5b_8349 = build_loaders_from_bytes(
        fit_mod, img_mod, sig_mod, ub8349, bl2_8349, el3_stub
    )
    pathlib.Path(os.path.join(out_dir, 'access-8349.img')).write_bytes(access_8349)
    pathlib.Path(os.path.join(out_dir, 'techo5b-8349.img')).write_bytes(techo5b_8349)
    note('access-8349    %s (%s)' % (sha(access_8349)[:16], ver_8349))
    note('techo5b-8349   %s' % sha(techo5b_8349)[:16])
    note('churro-ubiwipe %s' % sha_file(ubiwipe_bin)[:16])

    if a.dry_run:
        step('dry run complete; no unit touched (%s)' % PATH_TEXT[path])
        set_outcome('dry-run-' + path)
        return

    if path == 'b':
        install_from_fireos(a, det, fit_mod, img_mod, sig_mod, el3_stub, wpa_block, pubkey, name,
                            ubiwipe_bin, expected_release)
        return

    ro_host_priv, ro_host_pub = make_dropbear_ed25519_host_key()

    step('2. read-only boot and mandatory flash backup check')
    window_access = None
    if path == 'c':
        # Only a serial fastboot itself reported is pinned: adb's spelling of it may differ.
        loader = RamLoader('fastboot', expected_serial=det['serial'] if det['facts'] else None)
        loader.allow_no_bis = a.flash_boot
        got = loader.load(access_8349, ver_8349, detect=True)
        if got != 'access-loader':
            det = detection(got, serial=loader.serial, facts=loader.last_facts)
            show_detection(det)
            if det['path'] != 'a':
                refuse_state(det)
            untested_route_gate(a, 'a')
            if not a.backup_only:
                confirm(a.force, [
                    "The USB upload ended in this Pop's own fastboot, which reports unlocked (%s)."
                    % det['facts'].get('version-bootloader'),
                    'The installer goes on through it (path a): the same backup, writes and read-back.',
                ], word='UNLOCKED')
            path = 'a'
            window_access = access_8349
            loader = UnitFastboot('fastboot', expected_serial=loader.serial)
            loader.verify_session(det['facts'].get('version-bootloader'))
    else:
        loader = UnitFastboot('fastboot', expected_serial=det['serial'])
        loader.verify_session(det['facts']['version-bootloader'])
        note("Pop's own unlocked fastboot (%s)" % loader.expected_version)
    serial = loader.serial
    if select_a_flash:
        if path != 'c':
            fail('--flash-boot is only valid on path (c) (the USB route); nothing was written')
        bdir_opt = os.path.join(a.backups, serial)
        misc_img = None
        sums_opt = backup_complete(bdir_opt) if os.path.isdir(bdir_opt) else None
        if sums_opt is not None:
            misc_path = os.path.join(bdir_opt, 'misc.img')
            try:
                if os.path.isfile(misc_path) and not os.path.islink(misc_path):
                    raw_misc = pathlib.Path(misc_path).read_bytes()
                    if sha(raw_misc) == sums_opt.get('misc.img'):
                        misc_img = build_misc_image('a', raw_misc)
            except (OSError, techo5lib.Fail) as e:
                note('verified backup misc.img could not be reused (%s); using built slot-A misc' % mask_serial(str(e), serial))
                misc_img = None
        if misc_img is None:
            misc_img = build_misc_image('a')
        loader.flash('misc', misc_img)
        loader.reboot()
        step('slot A selected: power-cycle the Pop if needed and it boots stock Fire OS')
        set_outcome('finished')
        return

    priv_dir = unit_private_dir(a.work, serial)
    if a.restore:
        verify_stock_restore_set(fit_mod, sig_mod, os.path.join(a.backups, serial), serial)

    bdir_pre = os.path.join(a.backups, serial)
    staged_meta = None
    if a.flash_boot:
        if path != 'c':
            fail('--flash-boot is only valid on path (c) (the USB route); did not stage')
        if os.path.lexists(bdir_pre):
            if not os.path.isdir(bdir_pre) or os.listdir(bdir_pre):
                if backup_complete(bdir_pre) is None:
                    fail('backup folder %s already exists but is incomplete or failed SHA256SUMS verification; '
                         'move it aside rather than overwriting partial originals (nothing was written)'
                         % mask_serial(bdir_pre, serial))
        note('staging the read-only kernel in slot B; slot A is not touched')
        staged_meta = stage_ro_kernel_in_slot_b(loader, a.ro_fit, techo5b_8349)
        note('slot B boots the read-only kernel from flash; waiting for it on USB (%s:%s)' % CONSOLE_POP)
    else:
        loader.boot_ram_fit(a.ro_fit)
    current_misc = []
    try:
        ro_ip, ro_known = start_ro_bench_ssh(serial, priv_dir, wpa_block, pubkey, ro_host_priv, ro_host_pub)
        bdir, backup_sums, live_misc_rec = back_up_unit_ro(
            ro_ip, a.identity, ro_known, serial, a.backups, require_existing_stock=a.restore,
            allow_misc_drift=True, current_misc_out=current_misc, staged_meta=staged_meta,
        )
    except techo5lib.Fail as e:
        if a.flash_boot:
            fail('%s (slot B was staged; run --select-a --flash-boot to return misc to slot A)' % e)
        raise

    if a.backup_only:
        if a.flash_boot:
            step('2b. returning misc to slot A so the Pop boots Fire OS again')
            ret_loader = RamLoader('fastboot', expected_serial=serial)
            ret_loader.allow_no_bis = True
            ret_loader.load(access_8349, ver_8349)
            ret_loader.flash('misc', build_misc_image('a'))
            _STAGED[0] = False
            ret_loader.reboot()
            step('backup complete in %s (boot_b and uboot_b were staged; misc is back on slot A for Fire OS)'
                 % mask_serial(bdir, serial))
            set_outcome('backup-done-staged')
        else:
            step('backup complete in %s; nothing was written to flash' % mask_serial(bdir, serial))
            set_outcome('backup-done')
        return
    if path != 'c':
        # Every mode, before anything that writes or wipes: only the factory boot chain.
        refuse_unsupported_chain(bdir)
    if not (a.restore or a.select_a or a.update_kernel):
        check_flash_maker(_SshSide(ro_ip, a.identity, ro_known, serial))

    if a.restore and a.wipe_userdata:
        if live_misc_rec != MISC_RECORD_B.hex():
            fail('--restore --wipe-userdata requires the Pop to currently select TECHO5 slot B in misc '
                 '(got %s) so flash rescue can unmap userdata and system_b' % live_misc_rec)
        hk_path = os.path.join(priv_dir, 'dropbear_ed25519_host_key')
        restore_host_pub = None
        if os.path.isfile(hk_path) and not os.path.islink(hk_path):
            restore_host_pub = dropbear_pubkey_line(pathlib.Path(hk_path).read_bytes())
        else:
            for cand in sorted(os.listdir(bdir), reverse=True):
                cpath = os.path.join(bdir, cand)
                if (cand.startswith('tee2-') and cand.endswith('.img')
                        and os.path.isfile(cpath) and not os.path.islink(cpath)):
                    raw_t2 = pathlib.Path(cpath).read_bytes()
                    if raw_t2.startswith(b'T5CONF01 ') and len(raw_t2) >= LEB_SIZE:
                        restore_host_pub = extract_t5conf_host_pubkey(raw_t2[:LEB_SIZE])
                        if restore_host_pub:
                            break
        if not restore_host_pub:
            fail('no saved rescue host key in %s or backed-up tee2 T5CONF01 snapshot for --restore --wipe-userdata'
                 % priv_dir)
        step('2b. unmapping userdata and system_b in flash rescue before restoring slot B')
        if interactive():
            input("   Power-cycle the Pop now so slot B boots into TECHO5, then press Enter: ")
        else:
            note('power-cycle the Pop now so slot B boots for userdata/system_b wipe')
        wipe_ip, wipe_known = wait_flash_rescue_ssh(
            serial, priv_dir, a.identity, restore_host_pub, explicit_host=a.host, fallback_ip=ro_ip
        )
        wipe_userdata_and_system_b_over_ssh(wipe_ip, a.identity, wipe_known, serial, ubiwipe_bin)
        note('userdata and system_b unmapped and erased')

    unit_misc = pathlib.Path(current_misc[-1] if current_misc else os.path.join(bdir, 'misc.img')).read_bytes()
    note_kept_boot_command(unit_misc)
    if path == 'c':
        unit_uboot_a = pathlib.Path(os.path.join(bdir, 'uboot_a.img')).read_bytes()
        unit_bl2 = pathlib.Path(os.path.join(bdir, 'brhgptlk_0.img')).read_bytes()
        unit_build, unit_ver, unit_access, unit_techo5b = build_loaders_from_bytes(
            fit_mod, img_mod, sig_mod, unit_uboot_a, unit_bl2, el3_stub
        )
        if a.flash_boot:
            # This run already wrote slot B through the 8349 access loader, and the Pop started from the 8349
            # techo5b. A Pop can need --flash-boot with a factory 2023 uboot_a (techo5-dot#216): the access
            # loader built from that does not run its settings there, and without its marker it can't be told
            # from Amazon's own U-Boot. So both loaders stay the ones this Pop has just run.
            unit_ver, unit_access, unit_techo5b = ver_8349, access_8349, techo5b_8349
            note("unit's stock uboot_a is build %s; going on with the 8349 loaders that started slot B: "
                 "access (%s) and techo5b (%s)" % (unit_build, sha(unit_access)[:16], sha(unit_techo5b)[:16]))
        else:
            note("unit's stock uboot_a is build %s (%s); built matched access (%s) and techo5b (%s)"
                 % (unit_build, unit_ver, sha(unit_access)[:16], sha(unit_techo5b)[:16]))

    t5conf_path = None
    host_priv = host_pub = None
    if a.select_a:
        misc_a = build_misc_image('a', unit_misc)
        misc_rec = misc_a[0x360:0x368].hex()
        flash_plan = [('misc', misc_a)]
    elif a.restore:
        misc_stock = build_misc_image('a', unit_misc)
        misc_rec = misc_stock[0x360:0x368].hex()
        flash_plan = [
            ('misc', misc_stock),
            ('tee2', os.path.join(bdir, 'tee2.img')),
            ('boot_b', os.path.join(bdir, 'boot_b.img')),
            ('uboot_b', os.path.join(bdir, 'uboot_b.img')),
        ]
    elif a.update_kernel:
        if live_misc_rec != MISC_RECORD_B.hex():
            fail('current unit misc record is %s, not TECHO5 slot B (%s); run a full install instead of --update-kernel'
                 % (live_misc_rec, MISC_RECORD_B.hex()))
        misc_rec = MISC_RECORD_B.hex()
        flash_plan = [('boot_b', a.boot_fit)]
    else:
        hk_path = os.path.join(priv_dir, 'dropbear_ed25519_host_key')
        if os.path.isfile(hk_path) and not os.path.islink(hk_path):
            host_priv = pathlib.Path(hk_path).read_bytes()
            host_pub = dropbear_pubkey_line(host_priv)
        else:
            host_priv, host_pub = make_dropbear_ed25519_host_key()
            write_private_exclusive(priv_dir, 'dropbear_ed25519_host_key', host_priv)
        if path != 'c':
            src_vol, src_build, unit_techo5b = slot_b_loader_for_unlocked(
                fit_mod, img_mod, sig_mod, bdir, el3_stub, live_misc_rec, loader.last_facts.get('current-slot'))
            note('slot B loader built from the backed-up %s (build %s): techo5b %s'
                 % (src_vol, src_build, sha(unit_techo5b)[:16]))
        t5conf_img = build_t5conf(wpa_block, pubkey + '\n', host_priv, DEFAULT_HOSTNAME)
        t5conf_path = write_private_exclusive(priv_dir, 'tee2-t5conf.img', t5conf_img)
        misc_b = build_misc_image('b', unit_misc)
        misc_rec = misc_b[0x360:0x368].hex()
        if a.flash_boot:
            # Staging left misc selecting slot B; flip misc back to slot A before rewriting
            # slot B so power loss mid-write leaves the Pop booting untouched stock slot A.
            misc_a = build_misc_image('a', unit_misc)
            flash_plan = [
                ('misc', misc_a),
                ('boot_b', a.boot_fit),
                ('tee2', t5conf_path),
                ('uboot_b', unit_techo5b),
                ('misc', misc_b),
            ]
        else:
            flash_plan = [
                ('boot_b', a.boot_fit),
                ('tee2', t5conf_path),
                ('uboot_b', unit_techo5b),
                ('misc', misc_b),
            ]

    rescue_ip = rescue_known = None
    try:
        if path == 'c':
            step('3. flashing %s via %s RAM access loader' % (', '.join(v for v, _ in flash_plan),
                                                              'the same' if a.flash_boot else 'unit-matched'))
            flash_loader = RamLoader('fastboot', expected_serial=serial)
            flash_loader.allow_no_bis = a.flash_boot
            flash_loader.load(unit_access, unit_ver)
        else:
            step("3. flashing %s via the Pop's own unlocked fastboot" % ', '.join(v for v, _ in flash_plan))
            flash_loader = UnitFastboot('fastboot', expected_serial=serial)
            flash_loader.require_slot_a = is_install
            flash_loader.reach(loader.expected_version, window_access)
        # Path (a) install: slot B is selected (misc) only after the other three volumes were read back
        # from a read-only kernel, in a session of its own. Path (c) keeps its proven single session.
        misc_after = path != 'c' and is_install
        first = [(v, src) for v, src in flash_plan if not (misc_after and v == 'misc')]
        written_meta = {}
        for vol, src in first:
            written_meta[vol] = flash_loader.flash(vol, src)

        if a.flash_boot:
            step('4. first slot-B flash boot and readback verification in the TECHO5 rescue')
            flash_loader.reboot()
            rescue_ip, rescue_known = wait_flash_rescue_ssh(
                serial, priv_dir, a.identity, host_pub, explicit_host=a.host, fallback_ip=ro_ip
            )
            verify_written_flash(rescue_ip, a.identity, rescue_known, serial,
                                 backup_sums, misc_rec, written_meta)
        else:
            step('4. mandatory read-only flash readback verification (before first flash boot)')
            flash_loader.boot_ram_fit(a.ro_fit)
            ro_ip2, ro_known2 = start_ro_bench_ssh(serial, priv_dir, wpa_block, pubkey, ro_host_priv, ro_host_pub)
            first_check = dict(written_meta)
            if misc_after:
                # misc as it must still be before it is written: the unit's misc with the record read at the
                # backup, checked whole, as path (b) does.
                expected_misc = bytearray(unit_misc)
                expected_misc[0x360:0x368] = bytes.fromhex(live_misc_rec)
                first_check['misc'] = (VOLMAX['misc'], sha(bytes(expected_misc)))
            verify_written_ro(ro_ip2, a.identity, ro_known2, serial, backup_sums,
                              live_misc_rec if misc_after else misc_rec, first_check)
        if misc_after:
            step("4b. writing misc last through the Pop's own unlocked fastboot, then the same read-back")
            misc_loader = UnitFastboot('fastboot', expected_serial=serial)
            misc_loader.require_slot_a = True
            misc_loader.reach(loader.expected_version, window_access)
            written_meta['misc'] = misc_loader.flash('misc', dict(flash_plan)['misc'])
            misc_loader.boot_ram_fit(a.ro_fit)
            ro_ip2, ro_known2 = start_ro_bench_ssh(serial, priv_dir, wpa_block, pubkey, ro_host_priv, ro_host_pub)
            verify_written_ro(ro_ip2, a.identity, ro_known2, serial, backup_sums, misc_rec, written_meta)
    finally:
        if t5conf_path and os.path.exists(t5conf_path):
            os.remove(t5conf_path)

    if a.select_a:
        step('slot A verified: power-cycle the Pop and it boots stock Fire OS')
        set_outcome('finished')
        return
    if a.restore:
        if not a.wipe_userdata:
            note('note: userdata and system_b were not erased; use --restore --wipe-userdata before a unit leaves your possession')
        step('restore verified: power-cycle the Pop and it boots stock Fire OS with slot B restored')
        set_outcome('finished')
        return
    if a.update_kernel:
        step('boot_b kernel update verified: power-cycle the Pop to boot the updated TECHO5 kernel')
        set_outcome('finished')
        return

    step('5. flash rescue, A/B UBIFS volumes, and dual-slot root filesystem install')
    if rescue_ip is None:
        if interactive():
            input("   Readback verified. Power-cycle the Pop now to boot slot B behind BL31, then press Enter: ")
        else:
            note('power-cycle the Pop now so BL2 boots slot B (RAM boots carry no BL31 for PSCI reset)')
        fallback = ro_ip2
        rescue = None
    else:
        fallback = rescue_ip
        rescue = (rescue_ip, rescue_known)
    finish_install(a, serial, priv_dir, host_priv, host_pub, fallback, ubiwipe_bin, wpa_block, pubkey, name,
                   expected_release, rescue=rescue)


def finish_install(a, serial, priv_dir, host_priv, host_pub, fallback_ip, ubiwipe_bin, wpa_block, pubkey, name,
                   expected_release, rescue=None):
    """From the first flash boot of slot B: rescue over SSH, both root filesystem slots, healthy commit."""
    if rescue is None:
        rescue_ip, rescue_known = wait_flash_rescue_ssh(
            serial, priv_dir, a.identity, host_pub, explicit_host=a.host, fallback_ip=fallback_ip
        )
    else:
        rescue_ip, rescue_known = rescue
    final_ip, keep_key = provision_rescue_and_slots(
        a, serial, priv_dir, rescue_ip, rescue_known, ubiwipe_bin, wpa_block, pubkey, host_priv, name
    )
    final_ip = wait_healthy_production(serial, final_ip, expected_release, keep_key)
    step('done: healthy at %s (both slots a and b verified)' % final_ip)
    set_outcome('finished')
    print(mask_home('   Add it to Home Assistant: Settings > Devices & services > ESPHome, host %s, port 6053,\n'
          '   with the encryption key in %s. It is "%s" there.' % (final_ip, keep_key, name)))


def install_from_fireos(a, det, fit_mod, img_mod, sig_mod, el3_stub, wpa_block, pubkey, name, ubiwipe_bin,
                        expected_release):
    """Path (b): a rooted Fire OS. The same backup (mtd0..mtd6 and the 13 UBI volumes, SHA256SUMS, drift
    refusal), then boot_b, tee2, uboot_b and misc last with ubiupdatevol, each read back in full, then the
    same whole-flash check against the backup before the first power-cycle into slot B."""
    serial = det['serial']
    if not serial or not SERIAL_RE.fullmatch(serial) or det['root'] not in ('adbd', 'su'):
        fail('no rooted Pop on adb to work with; nothing was written')
    side = FireOsSide(AdbRoot(serial, a.adb, det['root']), serial)
    side.backup_dir = os.path.join(a.backups, serial)
    priv_dir = unit_private_dir(a.work, serial)

    step('2. mandatory flash backup from the rooted Fire OS (reads only)')
    side.verify_serial()
    side.check_ready(writing=not a.backup_only)
    # The claim is taken before the backup and held through the writes, their status and the final
    # check, so two installs never back up and write the same Pop at once.
    try:
        side.claim()
        current_misc = []
        bdir, backup_sums, live_misc_rec = back_up_unit(side, serial, a.backups, allow_misc_drift=True,
                                                        current_misc_out=current_misc)
        if a.backup_only:
            step('backup complete in %s; nothing was written to flash' % mask_serial(bdir, serial))
            set_outcome('backup-done')
            return
        refuse_unsupported_chain(bdir)

        misc_path = current_misc[-1] if current_misc else os.path.join(bdir, 'misc.img')
        side.misc_source = '<backups dir>/<serial>/' + os.path.basename(misc_path)
        unit_misc = pathlib.Path(misc_path).read_bytes()
        note_kept_boot_command(unit_misc)
        if not misc_record_selects_a(live_misc_rec):
            fail('misc does not select slot A (%s) although Fire OS runs from slot A; nothing was written'
                 % live_misc_rec)
        src_vol, src_build, techo5b = slot_b_loader_for_unlocked(fit_mod, img_mod, sig_mod, bdir, el3_stub,
                                                                 live_misc_rec, side.running_slot())
        note('slot B loader built from the backed-up %s (build %s): techo5b %s' % (src_vol, src_build, sha(techo5b)[:16]))

        hk_path = os.path.join(priv_dir, 'dropbear_ed25519_host_key')
        if os.path.isfile(hk_path) and not os.path.islink(hk_path):
            host_priv = pathlib.Path(hk_path).read_bytes()
            host_pub = dropbear_pubkey_line(host_priv)
        else:
            host_priv, host_pub = make_dropbear_ed25519_host_key()
            write_private_exclusive(priv_dir, 'dropbear_ed25519_host_key', host_priv)
        misc_b = build_misc_image('b', unit_misc)
        misc_rec = misc_b[0x360:0x368].hex()
        t5conf_path = write_private_exclusive(priv_dir, 'tee2-t5conf.img',
                                              build_t5conf(wpa_block, pubkey + '\n', host_priv, DEFAULT_HOSTNAME))
        flash_plan = [('boot_b', a.boot_fit), ('tee2', t5conf_path), ('uboot_b', techo5b)]
        try:
            if side.running_slot() != '_a':
                fail('Fire OS no longer reports slot _a; nothing was written')
            side.stop_updaters()
            step('3. writing %s from Fire OS, each read back before the next' % ', '.join(v for v, _ in flash_plan))
            written_meta = {}
            for vol, src in flash_plan:
                written_meta[vol] = side.write_volume(vol, src)

            step('3b. the unit against the backup again, then misc last')
            if side.running_slot() != '_a':
                fail('Fire OS no longer reports slot _a; misc was not written, so the Pop still starts slot A')
            side.stop_updaters()
            before = dict(written_meta)
            # The whole of misc as it should be now: the backup with the boot record read at the backup.
            expected_misc = bytearray(unit_misc)
            expected_misc[0x360:0x368] = bytes.fromhex(live_misc_rec)
            before['misc'] = (VOLMAX['misc'], sha(bytes(expected_misc)))
            verify_written_fireos(side, backup_sums, live_misc_rec, before, what='check before writing misc')
            written_meta['misc'] = side.write_volume('misc', misc_b)

            step('4. mandatory flash verification against the backup (before the first slot B boot)')
            verify_written_fireos(side, backup_sums, misc_rec, written_meta)
        finally:
            if os.path.exists(t5conf_path):
                os.remove(t5conf_path)
    finally:
        side.release()

    step('5. flash rescue, A/B UBIFS volumes, and dual-slot root filesystem install')
    if interactive():
        input('   Verified. Unplug the Pop\'s power now (do not restart Fire OS from software), plug it back in,\n'
              '   then press Enter: ')
    else:
        note("unplug the Pop's power and plug it back in now so BL2 boots slot B (not a Fire OS restart)")
    finish_install(a, serial, priv_dir, host_priv, host_pub, None, ubiwipe_bin, wpa_block, pubkey, name,
                   expected_release)


if __name__ == '__main__':
    run_main(main)
