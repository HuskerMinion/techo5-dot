#!/usr/bin/env python3
"""Take an Echo Dot 4th gen (brownie, B7W64E) to TECHO5 Linux in slot B, keeping stock Fire OS in slot A.

    python3 tools/install-brownie.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \\
        --rootfs build/techo5-brownie-rootfs.tar.gz --dry-run
    python3 tools/install-brownie.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \\
        --rootfs build/techo5-brownie-rootfs.tar.gz --wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub

The Echo Dot 4th gen has no unlock of its own: this rides the Echo 4th gen's (laser) route in Gamer92000's
firebreak. Its preloader opens MediaTek's legacy USB download (0e8d:2000) for about a second at power-on and
RAM-boots a U-Boot FIT that verifies under the LK's own key; the stock U-Boot with its fastboot gates
patched and re-sealed through laser-os-builder's archive trick (CVE-2026-46728) gives a fastboot that
writes. Nothing of Fire OS needs rooting. Read docs/install-brownie.md first: it says how to reach the
board's USB pads, and the one that kills it (TM91, 12 V).

What it does, stopping at the first thing not right:
  1. fetches the 8349 OTA from FTVDB (hash pinned) and takes boot, uboot, the LK and system out of it;
     the loaders, the boot image and the payload are built from these, so no unit's own copy is needed
     and nothing of Amazon's is redistributed: everything is built on this computer
  2. builds the two loaders (access: RAM only; techo5b: slot B's U-Boot, which boots the boot image's
     ramdisk), each checked against its pinned hash; slot B's boot image (tools/linux/
     build-brownie-image.py) and the rescue payload for system_b, whose wpa_supplicant is --rootfs's (the
     release's carries the patched one); misc's boot-control block for slot B
  3. waits for the preloader window (power the Dot on when asked), uploads the access loader into RAM,
     checks the unit's identity and partition sizes, and writes boot_b, system_b, uboot_b and, last,
     misc. Slot A, the LK, the TEE and userdata are never written
  4. has the Dot power-cycled into the TECHO5 rescue and, over its USB console: Wi-Fi (the passphrase
     never leaves this computer), the Home Assistant key and name, an SSH key; then pushes the root
     filesystem (--rootfs, build-dot-rootfs.py --board brownie's) into the store on userdata and reboots
     into it, waiting for a healthy boot
  5. with --techo5-only, runs techo5-only on the Dot: slot A gets TECHO5's boot image and loader too
     (copied on the unit, from slot B), and Fire OS's system (system_a) is wiped to become the store's
     second root filesystem slot. --keep-vendor-wake copies Amazon's wake engine before the wipe
     (also offered at an interactive install). Fire OS is gone after it; back it up first if it may be wanted

--dry-run does 1 and 2 and touches no unit. --select-a writes only misc's slot A block (the way back to
Fire OS). Linux; Python 3, mksquashfs, cpio and fastboot, run with firebreak's virtual environment (it
re-runs itself under <firebreak>/.venv/bin/python).
"""
import argparse
import hashlib
import html.parser
import importlib.util
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from techo5lib import WIFI_FROM_HELP, take_wifi_from  # noqa: E402
from techo5lib import (CONSOLE_TECHO5, Console, Fail, ask_keep_vendor_wake, ask_name,  # noqa: E402
                       ask_wifi, check_console_line, check_serial_access, check_ssh_identity,
                       convert_techo5_only, fail, interactive, new_api_key, note, repo_root,
                       run_main, step, valid_api_key, write_private)

# --- What everything is built from: brownie's Fire OS 6.5.7.5 (NS6575/8349) OTA.
OTA_NAME = 'update-kindle-brownie_mt8512_nand-NS6575_user_8349_0013323246980.bin'
OTA_PAGE = ('https://ftvdb.com/echo/firmware/com.amazon.brownie.android.os/'
            '799f78eebae48b3002cc92299861a88d-13323246980-fire-os-6-5-7-5-ns6575-8349-2026-10-27/')
OTA_SHA256 = '8e928cc7f1897642e2031078fd2ddb02d32b4799f6eb88a58d539360dacd59f5'
# The OTA's images. LK, TEE and U-Boot are byte-identical in every brownie build from 6562 to 8888
# (firebreak's brownie-partitions.csv), so the loaders serve a unit on any of them.
STOCK = {
    'uboot.img': 'f36461be638c384170bf4f3bca6989d785a73d2ff1ea77a4098254366b262c78',
    'brhgptlk_0.img': 'fd05eafbef4e4ac4',  # prefix of its sha256, as firebreak's table gives it
    'boot.img': '32d150fe98eccdfbab264aea94c7c8963c9f0aa1b351dcb55aa6c951c273b69a',
    'system.img': 'cf05be36d67b920fea1652bfc243445965607d52cd1b6a8a136fc450aa0174f5',
}
# The unit's MT7663 driver and firmware and the HiFi DSP's firmware, from the OTA's system image
# (build-brownie-image.py's WIFI_MODULES, WIFI_FIRMWARE and DSP_FIRMWARE).
SYSTEM_FILES = {
    'modules': ['wlan_mt76x3_sdio_prealloc', 'mac80211', 'wlan_mt76x3_sdio', 'btmtksdio'],
    'firmware': ['WIFI_RAM_CODE_MT7663.bin', 'mt7663_patch_e2_hdr.bin', 'EEPROM_MT7663.bin',
                 'TxPwrLimit_MT76x3.dat', 'wifi.cfg', 'bt.cfg', 'dsp_firmware.bin'],
}

# --- The loaders: the stock U-Boot FIT with a few patched bytes, re-sealed (laser-os-builder's
# images.shadow) so the LK's key-dev still verifies it. Offsets are into the FIT's kernel-1 payload
# (load address 0x44e00000). Both ran on the first unit (2026-12-04): access in RAM, techo5b in uboot_b.
KEY_FIT = 0x37D58  # the FIT holding /signature/key-dev inside brhgptlk_0
LOADERS = {
    # RAM only: the fastboot restriction check (0x44e4491c) answers "not restricted", and the flash
    # branch's production-lock refusal (0x44e3ed64) is jumped over. The twins of laser's access loader.
    'access': ([(0x4491C, 'fd7bbea9fd030091', '00008052c0035fd6'),
                (0x3ED64, 'c0000034', '06000014')],
               '24a1320d362c978ff252eaf50d5b3c318eae60484b1c1836fc4759b62daf11ea'),
    # uboot_b: boot the -recovery configuration (the one with the ramdisk) with root=/dev/ram0, as
    # U-Boot does in boot mode 8, on every boot: the two `b.ne` on `boot mode == 8` become `nop`.
    'techo5b': ([(0x4127C, 'e1030054', '1f2003d5'),
                 (0x18384, '81000054', '1f2003d5')],
                '34fa7cfedffe053d87a39ebef860b12610ba68bd750ec42619f65bbe9ab9a13a'),
}

# --- The unit, as its RAM loader reports it (partition-size:<name>, 2026-12-04).
PRODUCT = 'brownie'
PARTITIONS = {'boot_b': 0xC1C000, 'uboot_b': 0xF8000, 'system_b': 0x7728000, 'misc': 0x3E000,
              'boot_a': 0xC1C000, 'uboot_a': 0xF8000, 'system_a': 0x7728000}
WRITABLE = {'boot_b', 'uboot_b', 'system_b', 'misc'}
MISC_SIZE = 0x3E000
MISC_MAGIC = 0x42424100
STATE = '/data/misc/echolocal'


class Board:
    """What the RAM loader and the rescue steps check and say of the unit: its product name and partition
    sizes as the loader reports them, the volumes the loader may write, the rescue's release name, and
    what the messages call it. install-laser.py gives the Echo 4th gen's."""

    def __init__(self, product, partitions, writable, release, title, short):
        self.product, self.partitions, self.writable = product, partitions, writable
        self.release, self.title, self.short = release, title, short


BROWNIE = Board(PRODUCT, PARTITIONS, WRITABLE, 'techo5-brownie', 'Echo Dot 4th gen', 'Dot')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def sha_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def need_sha(path, want):
    got = sha_file(path)
    if not got.startswith(want):
        fail('%s is not the expected image (sha256 %s, want %s)' % (path, got, want))


def fetch_ota(work):
    """The OTA, from FTVDB's record (the link resolved off its page), kept once its hash is right."""
    path = os.path.join(work, OTA_NAME)
    if os.path.exists(path) and sha_file(path) == OTA_SHA256:
        return path
    note('fetching the 8349 OTA (%s)' % OTA_NAME)

    class Links(html.parser.HTMLParser):
        def __init__(self):
            super().__init__()
            self.urls = set()

        def handle_starttag(self, tag, attrs):
            href = dict(attrs).get('href') or ''
            if tag == 'a' and href.startswith('https://') and href.rsplit('/', 1)[-1] == OTA_NAME:
                self.urls.add(href)

    agent = {'User-Agent': 'techo5-install-brownie'}
    tmp = path + '.part'
    try:
        with urllib.request.urlopen(urllib.request.Request(OTA_PAGE, headers=agent), timeout=60) as page:
            links = Links()
            links.feed(page.read(2 << 20).decode('utf-8', 'replace'))
        if len(links.urls) != 1:
            fail('FTVDB did not link exactly one %s; download it by hand into %s' % (OTA_NAME, work))
        req = urllib.request.Request(links.urls.pop(), headers=agent)
        with urllib.request.urlopen(req, timeout=120) as src, open(tmp, 'wb') as out:
            shutil.copyfileobj(src, out, 1 << 20)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        fail('fetching the OTA failed (%s); run again, or download %s by hand into %s' % (e, OTA_NAME, work))
    if sha_file(tmp) != OTA_SHA256:
        os.remove(tmp)
        fail('the OTA did not download whole (wrong sha256); run again')
    os.replace(tmp, path)
    return path


def extract(ota, img):
    """boot, uboot, brhgptlk_0 and system out of the OTA's payload.bin (laser_os.ota), each checked."""
    from laser_os import ota as laser_ota
    os.makedirs(img, exist_ok=True)
    have = all(os.path.exists(os.path.join(img, n)) and sha_file(os.path.join(img, n)).startswith(w)
               for n, w in STOCK.items())
    if have:
        return
    with zipfile.ZipFile(ota) as archive:
        laser_ota.extract_payload(archive=archive, wanted=('boot', 'uboot', 'brhgptlk_0', 'system'),
                                  work=__import__('pathlib').Path(img))
    for name, want in STOCK.items():
        need_sha(os.path.join(img, name), want)


def unit_files(img, unit):
    """The unit folder build-brownie-image.py reads: boot.img and m0/ (modules/, firmware/) from system."""
    from firebreak import squashfs
    with open(os.path.join(img, 'system.img'), 'rb') as f:
        tree = squashfs.read(f.read())
    for kind, names in SYSTEM_FILES.items():
        d = os.path.join(unit, 'm0', kind)
        os.makedirs(d, exist_ok=True)
        for n in names:
            src = ('system/lib/modules/%s.ko' % n) if kind == 'modules' else ('system/vendor/firmware/%s' % n)
            with open(os.path.join(d, os.path.basename(src)), 'wb') as f:
                f.write(tree.at(src).content)
    shutil.copyfile(os.path.join(img, 'boot.img'), os.path.join(unit, 'boot.img'))


def build_loader(img, name):
    from laser_os.fit import Fit
    from laser_os.images import shadow
    from laser_os.signature import IMAGE, SIG, verify_pss
    patches, want = LOADERS[name]
    with open(os.path.join(img, 'uboot.img'), 'rb') as f:
        ub = f.read()
    with open(os.path.join(img, 'brhgptlk_0.img'), 'rb') as f:
        lk = f.read()
    if lk[KEY_FIT:KEY_FIT + 4] != b'\xd0\x0d\xfe\xed':
        fail('no key FIT at 0x%x in the LK' % KEY_FIT)
    stock, key = Fit(ub), Fit(lk[KEY_FIT:])
    for prop in ('rsa,modulus', 'rsa,exponent'):
        key.props[('/signature/key-fit', prop)] = key.props[('/signature/key-dev', prop)]
    if not verify_pss(stock, key):
        fail('the stock U-Boot does not verify under the LK key')
    data = bytearray(stock.prop(IMAGE, 'data'))
    for off, old, new in patches:
        o, n = bytes.fromhex(old), bytes.fromhex(new)
        if data[off:off + len(o)] != o:
            fail('%s: the bytes at +0x%x are not the expected ones' % (name, off))
        data[off:off + len(n)] = n
    built = shadow(stock, key, bytes(data))
    final = Fit(built)
    if (final.signed_stream(SIG) != stock.signed_stream(SIG) or not verify_pss(final, key)
            or final.prop(IMAGE + '/hash-1', 'value') != hashlib.sha256(bytes(data)).digest()):
        fail('%s: the re-sealed loader does not verify' % name)
    if sha(built) != want:
        fail('%s came out as %s, not the image that ran on hardware (%s)' % (name, sha(built), want))
    return built


def misc_image(slot):
    """misc's boot-control block for slot a or b: the higher priority nibble boots (U-Boot 0x44e0132c);
    0x365 is slot A, 0x366 slot B. laser.misc_image's bytes, cut to brownie's 0x3e000."""
    from firebreak import laser
    block = laser.misc_image(slot)
    if len(block) < 0x368:
        fail('firebreak\'s misc block is shorter than the boot-control block')
    image = bytearray(MISC_SIZE)
    image[:0x368] = block[:0x368]
    a, b = image[0x365] & 15, image[0x366] & 15
    wins = a > b if slot == 'a' else b > a
    if struct.unpack_from('<I', image, 0x360)[0] != MISC_MAGIC or not wins or len(image) != MISC_SIZE:
        fail('the boot-control block would not select slot %s' % slot)
    return bytes(image)


def rootfs_wpa_supplicant(rootfs, dest, board=None):
    """The root filesystem's /sbin/wpa_supplicant, written to dest. The release's carries the patched one
    (build-wpa-supplicant.sh's, as build-dot-rootfs.py --board brownie puts it in), so the rescue joins
    Wi-Fi with the same binary the installed system does, without one built on this computer."""
    with tarfile.open(rootfs, 'r:gz') as t:
        member = None
        for m in t:  # the last entry of a name is the one an unpack leaves
            if (m.name[2:] if m.name.startswith('./') else m.name) == 'sbin/wpa_supplicant':
                member = m
        if member is None or not member.isfile():
            fail('%s has no /sbin/wpa_supplicant to give the rescue; is it a TECHO5 %s root '
                 'filesystem? (or give --wpa-supplicant)' % (rootfs, board.title if board else 'Echo Dot 4'))
        data = t.extractfile(member).read()
    with open(dest, 'wb') as f:
        f.write(data)
    os.chmod(dest, 0o755)
    return dest


def payload_wpa_supplicant(a, out, board=None):
    """The wpa_supplicant the rescue payload gets: --wpa-supplicant's, else --rootfs's, else None, which
    leaves build-brownie-image.py's default (build/wpa_supplicant/wpa_supplicant, a dry run's case)."""
    if a.wpa_supplicant:
        if not os.path.isfile(a.wpa_supplicant):
            fail('--wpa-supplicant: no %s' % a.wpa_supplicant)
        note('wpa_supplicant for the rescue: %s' % a.wpa_supplicant)
        return os.path.abspath(a.wpa_supplicant)
    if a.rootfs:
        path = rootfs_wpa_supplicant(a.rootfs, os.path.join(out, 'wpa_supplicant'), board)
        note('wpa_supplicant for the rescue: the root filesystem\'s (%s)' % sha_file(path)[:16])
        return path
    return None


def build(a, work):
    img, unit, out = (os.path.join(work, d) for d in ('img', 'unit', 'out'))
    os.makedirs(out, exist_ok=True)
    step('1. the 8349 OTA and its images')
    extract(fetch_ota(work), img)
    images = {}
    if a.select_a:
        step('2. the access loader and misc\'s slot A block')
        images['access'] = os.path.join(out, 'access.img')
        with open(images['access'], 'wb') as f:
            f.write(build_loader(img, 'access'))
        images['misc_a'] = os.path.join(out, 'misc_a.img')
        with open(images['misc_a'], 'wb') as f:
            f.write(misc_image('a'))
        return images
    unit_files(img, unit)
    step('2. the loaders, slot B\'s boot image and payload, misc')
    for name in LOADERS:
        images[name] = os.path.join(out, name + '.img')
        with open(images[name], 'wb') as f:
            f.write(build_loader(img, name))
    builder = os.path.join(HERE, 'linux', 'build-brownie-image.py')
    images['boot_b'] = os.path.join(out, 'techo5-brownie-boot_b.img')
    images['payload'] = os.path.join(out, 'techo5-brownie-payload.sqfs')
    release = 'install-brownie'
    wpa = payload_wpa_supplicant(a, out)
    payload = ['--payload', images['payload']] + (['--wpa-supplicant', wpa] if wpa else [])
    for args in (['-o', images['boot_b']], payload):
        r = subprocess.run([sys.executable, builder, '--unit', unit, '--release', release] + args)
        if r.returncode:
            fail('build-brownie-image.py failed')
    for slot in 'ab':
        images['misc_' + slot] = os.path.join(out, 'misc_%s.img' % slot)
        with open(images['misc_' + slot], 'wb') as f:
            f.write(misc_image(slot))
    for k, p in sorted(images.items()):
        note('%-8s %s %s' % (k, sha_file(p)[:16], os.path.basename(p)))
    return images


class RamLoader:
    """The access loader in RAM, reached with fastboot: getvar and flash to slot B's volumes only."""

    def __init__(self, board=BROWNIE):
        self.serial = None
        self.board = board

    def fastboot(self, *args):
        if args[0] == 'flash' and args[1] not in self.board.writable:
            fail('refusing to write ' + args[1])
        if args[0] not in ('flash', 'getvar'):
            fail('refusing fastboot ' + args[0])
        target = ['-s', self.serial] if self.serial else []
        timeout = 300 if args[0] == 'flash' else 30
        try:
            r = subprocess.run(['fastboot'] + target + list(args), capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            fail('fastboot %s gave no answer in %d s; power-cycle the %s and run again'
                 % (' '.join(args[:2]), timeout, self.board.short))
        text = (r.stdout + r.stderr).strip()
        if args[0] == 'flash':
            # Platform-tools 34+ probe the super partition before a flash
            # (fetch:super:...). This loader has no super partition and answers
            # "unrecognized command", so fastboot logs a FAILED for the probe
            # and exits non-zero, yet still completes the write. Accept the
            # flash when it is confirmed and the only failure is that probe: a
            # FAILED line that names super and says "unrecognized command".
            # Any other refused command still stops the install.
            wrote = ("Writing '%s'" % args[1]) in text and 'Finished' in text
            other_fail = any('FAILED' in line and not ('super' in line and 'unrecognized command' in line)
                             for line in text.splitlines())
            if other_fail or not wrote:
                fail('fastboot %s: %s' % (' '.join(args), text[-300:]))
            return text
        if r.returncode or 'FAILED' in text:
            fail('fastboot %s: %s' % (' '.join(args), text[-300:]))
        return text

    def var(self, name):
        # fastboot prints "<name>: <value>"; a name can hold a colon itself (partition-size:boot_b).
        for line in self.fastboot('getvar', name).splitlines():
            if line.startswith(name + ': '):
                return line[len(name) + 2:].strip()
        fail('no ' + name + ' from the loader')

    def load(self, access):
        from firebreak import laser
        from firebreak.ui import FatalError
        with open(access, 'rb') as f:
            data = f.read()
        # Any other fastboot device on this computer could be taken for the Dot: none may be attached.
        if laser.fastboot_devices().strip():
            fail('another fastboot device is attached (%s); unplug it first'
                 % laser.fastboot_devices().strip().splitlines()[0])
        if interactive():
            input('   Disconnect the %s\'s power, wait 5 s, then press Enter: ' % self.board.short)
        note('listening; power the %s on now (no buttons)' % self.board.short)
        try:
            laser.through_window(data, fresh=True, seconds=180)
        except FatalError as e:
            fail('the access loader was not taken: ' + e.message)
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline and not laser.fastboot_devices().strip():
            time.sleep(0.3)
        lines = laser.fastboot_devices().strip().splitlines()
        if not lines:
            fail('no fastboot came up; power-cycle the %s and run again (nothing was written)' % self.board.short)
        if len(lines) != 1:
            fail('more than one fastboot device came up; unplug the others and run again (nothing was written)')
        self.serial = lines[0].split()[0]
        product = self.var('product')
        if product != self.board.product:
            fail('not an %s (product %s)' % (self.board.title, product))
        for part, size in self.board.partitions.items():
            if int(self.var('partition-size:' + part), 16) != size:
                fail('%s is not the size surveyed on %s; stopping before any write' % (part, self.board.product))
        note('loader in RAM: %s %s, partitions as surveyed' % (self.board.product, self.serial))

    def flash(self, part, path):
        note('writing %s (%d bytes)' % (part, os.path.getsize(path)))
        if 'OKAY' not in self.fastboot('flash', part, path):
            fail('no OKAY for ' + part)


CONTROL = re.compile(r'[\x00-\x1f\x7f]')
PUBKEY = re.compile(r'^(ssh-[a-z0-9-]+|ecdsa-sha2-[a-z0-9-]+|sk-[A-Za-z0-9@.-]+) [A-Za-z0-9+/]+={0,3}( [^\x00-\x1f\x7f]*)?$')
HOSTKEY = re.compile(r'^ssh-ed25519 [A-Za-z0-9+/]+={0,3}$')
IP = re.compile(r'^\d{1,3}(\.\d{1,3}){3}$')
ADDRESS = "ifconfig wlan0 2>/dev/null | sed -n 's/.*inet addr:\\([0-9.]*\\).*/\\1/p'"


def address(text):
    got = [l.strip() for l in (text or '').splitlines() if IP.match(l.strip())]
    return got[-1] if got else None


def say_done(console, keep, name, what='Dot'):
    """The last lines: where the unit is now, or that it has no address. Never the rescue's address, which was the
    unit's before its last restart and may be nobody's now (techo5-dot#196)."""
    for n in range(4):
        ip = address(console.run(ADDRESS, 10))
        if ip:
            step('done: healthy at %s' % ip)
            print('   Add it to Home Assistant: Settings > Devices & services > ESPHome, host %s, port 6053,\n'
                  '   with the encryption key in %s. It is "%s" there.' % (ip, keep, name))
            return
        if n < 3:
            time.sleep(10)
    step('done: installed and healthy, but the %s has no network address yet' % what)
    print('   It got no IPv4 address on your Wi-Fi after its last restart. Unplug it, wait a few seconds and plug it in\n'
          '   again. Home Assistant then finds it under Settings > Devices & services as "%s", with the encryption key\n'
          '   in %s. If it does not show up, look for it in your router\'s list of devices.' % (name, keep))


def read_pubkey(path):
    """The SSH public key, one line, checked before anything is written: it goes over the console."""
    try:
        with open(os.path.expanduser(path)) as f:
            pub = f.read().strip()
    except OSError as e:
        fail('--ssh-key: %s' % e)
    if not PUBKEY.match(pub):
        fail('%s does not look like one SSH public key' % path)
    return pub


def hide(text, *secrets):
    """text with each secret in it replaced, for anything printed from the console."""
    for s in secrets:
        if s:
            text = text.replace(s, '<hidden>')
    return text


def run_ok(console, command, wait, what, secrets=(), board=BROWNIE):
    """A console command whose effect matters: it must reach its end. Any secret in it is left out of
    what a failure prints, should the console have echoed the command back."""
    out = console.run(command + ' && echo TECHO5-OK', wait)
    if not out or 'TECHO5-OK' not in out:
        fail('%s failed on the %s (%s)' % (what, board.short, hide((out or 'no answer').strip(), *secrets)[-200:]))
    return out


def wait_rescue(console, board=BROWNIE):
    note('waiting for the TECHO5 rescue on USB (power-cycle the %s now)' % board.short)
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline and console.run('cat /etc/techo5-release', 10) is None:
        time.sleep(3)
    rel = console.run('cat /etc/techo5-release', 10)
    if not rel or board.release not in rel:
        fail('the %s did not answer on USB (%s)' % (board.short, console.waiting_hint() or 'no answer'))
    if 'rescue' not in rel:
        # A unit that already has a root filesystem booted it. The installer puts the new one in from the
        # rescue (push --only): ask the ramdisk for it, once, and reboot.
        note('the %s booted its installed slot (%s); restarting it into the rescue'
             % (board.short, rel.strip().splitlines()[-1]))
        console.run('slotctl rescue && sync && reboot', 10)
        time.sleep(20)
        deadline = time.monotonic() + 240
        rel = None
        while time.monotonic() < deadline:
            rel = console.run('cat /etc/techo5-release', 10)
            if rel and 'rescue' in rel:
                break
            time.sleep(3)
        if not rel or 'rescue' not in rel:
            fail('the %s did not come back in the rescue' % board.short)
    note('rescue up: ' + rel.strip().splitlines()[-1])
    # The console answers before the rescue's own Wi-Fi and lease are done; a second techo5-net beside
    # those loses its lease (2026-12-04). init-brownie marks the end of its start-up.
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        if 'READY' in (console.run('test -e /run/techo5/rescue-ready && echo READY', 10) or ''):
            break
        time.sleep(3)
    else:
        note('the rescue did not mark its start-up done in 3 min; going on')
    run_ok(console, "grep -q ' /data ' /proc/mounts", 10, 'userdata is not mounted in the rescue, so checking it',
           board=board)


def ssh_key_command(pub):
    """The console command that adds the SSH key to the rescue's and the root filesystem's lists."""
    q = shlex.quote(pub)
    return ('umask 077; mkdir -p %s/ssh /data/techo5-linux && for f in %s/ssh/authorized_keys '
            '/data/techo5-linux/authorized_keys; do grep -qxF -- %s $f 2>/dev/null || echo %s >> $f || exit 1; done; sync'
            % (STATE, STATE, q, q))


def check_ssh_key_fits(pub, board=BROWNIE):
    """Stops, before the unit is touched, on a key too long for one line of the rescue's console (an RSA
    key of 8192 bits, say): it would be lost at step 4, after slot B is written."""
    try:
        check_console_line(Console('G' * 16, CONSOLE_TECHO5)._guarded(ssh_key_command(pub)))
    except Fail:
        fail('--ssh-key: the key is %d characters, too long to send over the %s\'s USB console; use an '
             'ed25519 key (ssh-keygen -t ed25519) or an RSA key of 4096 bits or fewer' % (len(pub), board.short))


def wait_healthy(console, board=BROWNIE):
    """Reboot notes, then whether the root filesystem said it booted healthy within 5 minutes.

    boot.sh commits the slot once echod has kept one pid for 30 s, starting 60 s into its run, so the
    line comes 2 to 3 minutes after the reboot, well after the lights; a note about every 30 s says so."""
    note('rebooting the %s into the root filesystem now; nothing to do, no power cycle' % board.short)
    note('waiting for it to commit the slot: the daemon has to stay up about 90 s first, so this takes '
         '2 to 3 minutes and the lights come on well before it ends')
    start = time.monotonic()
    time.sleep(15)
    said = 0
    while time.monotonic() - start < 315:
        out = console.run('dmesg | grep -c "healthy; slot committed"', 10)
        if out and any(l.strip().isdigit() and int(l.strip()) > 0 for l in out.splitlines()):
            note('healthy after %d s' % (time.monotonic() - start))
            return True
        waited = int(time.monotonic() - start)
        if waited - said >= 30:
            note('still waiting (%d s)' % waited)
            said = waited
        time.sleep(10)
    return False


def rescue_setup(a, serial, console, pub, name, board=BROWNIE):
    """Over the rescue's USB console: the Home Assistant key and name, the SSH key, Wi-Fi and SSH. Returns
    the address, the key and a known_hosts file holding the rescue's host key."""
    wait_rescue(console, board)
    keep = a.key_file or os.path.join(a.work, 'techo5-%s-assistant.key' % serial)
    # psk is written with printf %s, so it has no newline at its end: the echo ends the line, or the console's
    # end marker would land on the key's line, the read time out, and a new key be made (dot#153)
    on_unit = (console.run('cat %s/psk 2>/dev/null; echo' % STATE, 10) or '').strip()
    if a.key_file and os.path.exists(a.key_file):
        with open(a.key_file) as f:
            key = f.read().strip()
        note('Home Assistant key from %s' % a.key_file)
    elif valid_api_key(on_unit):
        key = on_unit
        note('keeping the Home Assistant key the %s has: Home Assistant sees the same device' % board.short)
    else:
        key = new_api_key()
    write_private(keep, key + '\n')
    # umask covers new files only: a key or folder left by an earlier install is made private too.
    run_ok(console, 'umask 077; mkdir -p %s && chmod 700 %s && printf %%s %s > %s/psk && printf %%s %s > %s/name '
           '&& chmod 600 %s/psk %s/name && sync'
           % (STATE, STATE, shlex.quote(key), STATE, shlex.quote(name), STATE, STATE, STATE), 15,
           'writing the key and name', secrets=(key,), board=board)
    note('Home Assistant key kept in %s' % keep)
    run_ok(console, ssh_key_command(pub), 15, 'writing the SSH key', board=board)

    wifi_key = None
    if a.wifi:
        conf = dict(l.split('=', 1) for l in (getattr(a, 'wifi_copied', None) or ask_wifi(a.wifi)).strip().splitlines())
        wifi_key = conf['psk']
        first = console.run('wifi-set --hex %s %s' % (shlex.quote(conf['ssid']), shlex.quote(conf['psk'])), 90) or ''
        ip = address(first)
    else:
        # The rescue joined the network it has at start-up; use that address if it got one.
        first = ''
        ip = address(console.run(ADDRESS, 10))
        if not ip:
            first = console.run('techo5-net', 90) or ''
            ip = address(first)
    # A lease can fail to come right after the radio associates: ask again, then plainly.
    for _ in range(2):
        if ip:
            break
        time.sleep(5)
        ip = address(console.run('techo5-net', 90))
    if not ip:
        # The one udhcpc start outside techo5-net sends the Dot's name too (DHCP option 12): the
        # name written above as a DNS label, "techo5" if it is gone (techo5-net's t5_dhcp_name).
        hn = ("h=$(head -n 1 %s/name 2>/dev/null | LC_ALL=C tr 'A-Z' 'a-z' | LC_ALL=C sed 's/[^a-z0-9]/-/g; s/--*/-/g' "
              "| cut -c1-63 | LC_ALL=C sed 's/^-//; s/-$//'); "
              '[ -n "$h" ] || h=techo5; ' % STATE)
        cmd = (hn + 'killall udhcpc 2>/dev/null; sleep 1; [ -x /run/techo5/udhcpc.sh ] && '
               'udhcpc -i wlan0 -s /run/techo5/udhcpc.sh -n -q -t 8 -T 3 -x hostname:"$h" -F "$h" >/dev/null 2>&1; '
               + ADDRESS)
        ip = address(console.run(cmd, 45))
    if not ip:
        fail('the %s did not get an address on Wi-Fi (%s); give --wifi with the network\'s name'
             % (board.short, hide(first.strip(), wifi_key)[-200:]))

    # SSH: the keys just written go in place whether or not dropbear already runs, then its host key
    # comes back over USB, so the push checks it is talking to this unit.
    out = run_ok(console, 'd=/data/techo5-linux/dropbear; mkdir -p $d /root/.ssh && chmod 700 $d /root /root/.ssh && '
                 'cat %s/ssh/authorized_keys > /root/.ssh/authorized_keys && chmod 600 /root/.ssh/authorized_keys && '
                 '{ [ -s $d/dropbear_ed25519_host_key ] || dropbearkey -t ed25519 -f $d/dropbear_ed25519_host_key '
                 '>/dev/null 2>&1; } && { pidof dropbear >/dev/null || dropbear -s -p 22 -r $d/dropbear_ed25519_host_key; } && '
                 'dropbearkey -y -f $d/dropbear_ed25519_host_key | grep ^ssh-ed25519 | cut -d" " -f1,2' % STATE,
                 25, 'starting SSH', board=board)
    host = [l.strip() for l in out.splitlines() if HOSTKEY.match(l.strip())]
    if not host:
        fail('no SSH host key came back from the %s' % board.short)
    known = os.path.join(a.work, 'known_hosts-' + serial)
    with open(known, 'w') as f:
        f.write('%s %s\n' % (ip, host[-1]))
    return ip, key, known


def load_push():
    spec = importlib.util.spec_from_file_location('push_brownie_rootfs',
                                                  os.path.join(HERE, 'linux', 'push-brownie-rootfs.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--firebreak', required=True, help="a firebreak checkout (Gamer92000's, with the laser route), uv synced")
    ap.add_argument('--laser-os-builder', required=True, help="a laser-os-builder checkout (Gamer92000's)")
    ap.add_argument('--rootfs', help="build-dot-rootfs.py --board brownie's tarball (needed unless --dry-run or --select-a)")
    ap.add_argument('--wpa-supplicant', help="the patched wpa_supplicant for the rescue's Wi-Fi (default: the one "
                    "in --rootfs, else build/wpa_supplicant/wpa_supplicant from build-wpa-supplicant.sh)")
    ap.add_argument('--work', default=os.path.join(repo_root(), 'brownie-work'), help='where the OTA and the built images go')
    ap.add_argument('--name', help='the name Home Assistant shows (default: asked, "Echo Dot")')
    ap.add_argument('--wifi', help="the Wi-Fi network's name; its passphrase is asked for (default: the one the rescue already has)")
    ap.add_argument('--wifi-from', metavar='ADDRESS', help=WIFI_FROM_HELP)
    ap.add_argument('--key-file', help="a Home Assistant key to use (32 bytes of base64); default: the Dot's own, else a new one")
    ap.add_argument('--ssh-key', help='an SSH public key allowed in as root; its private key pushes the root filesystem')
    ap.add_argument('--identity', help='the private key for the push (default: --ssh-key without .pub)')
    ap.add_argument('--dry-run', action='store_true', help='build everything, touch no unit')
    ap.add_argument('--select-a', action='store_true', help="write misc's slot A block only: back to stock Fire OS")
    ap.add_argument('--techo5-only', action='store_true',
                    help='after the install, TECHO5 in both boot slots and Fire OS\'s system as a second root '
                         'filesystem slot (techo5-only on the unit): Fire OS is gone')
    ap.add_argument('--keep-vendor-wake', action='store_true',
                    help="with --techo5-only, keep Amazon's wake engine and Alexa models before erasing Fire OS "
                         "(about 30-65 MB of the store; asked at an interactive install)")
    a = ap.parse_args()
    a.work = os.path.abspath(a.work)
    # Always firebreak's own environment, so another firebreak installed elsewhere is never the one used.
    venv = os.path.join(os.path.abspath(a.firebreak), '.venv')
    py = os.path.join(venv, 'bin', 'python')
    if os.path.realpath(sys.prefix) != os.path.realpath(venv):
        if os.environ.get('TECHO5_BROWNIE_REEXEC') or not os.path.exists(py):
            fail('run with firebreak\'s environment (%s); `uv sync` in the firebreak checkout first' % py)
        os.environ['TECHO5_BROWNIE_REEXEC'] = '1'
        os.execv(py, [py, os.path.abspath(__file__)] + sys.argv[1:])
    sys.path.insert(0, os.path.abspath(a.laser_os_builder))
    try:
        import firebreak  # noqa: F401
        import laser_os  # noqa: F401
    except ImportError as e:
        fail('firebreak or laser-os-builder could not be loaded (%s)' % e)
    for exe in ('fastboot',) if a.select_a else ('mksquashfs', 'cpio', 'fastboot'):
        if not shutil.which(exe):
            fail('%s is not installed' % exe)
    # Everything the install needs from you is checked here, before the Dot is touched.
    if a.rootfs:
        err = load_push().board_error(a.rootfs) if os.path.isfile(a.rootfs) else 'no ' + a.rootfs
        if err:
            fail('--rootfs: ' + err)
    install = not (a.dry_run or a.select_a)
    if a.techo5_only and not install:
        fail('--techo5-only goes with an install, not with --dry-run or --select-a')
    if a.keep_vendor_wake and not a.techo5_only:
        fail('--keep-vendor-wake goes with --techo5-only')
    pub = name = None
    if install:
        if not a.rootfs:
            fail('--rootfs: build-dot-rootfs.py --board brownie\'s tarball is needed')
        if not a.ssh_key:
            fail('--ssh-key is needed: the root filesystem goes over SSH to the rescue')
        pub = read_pubkey(a.ssh_key)
        check_ssh_key_fits(pub)
        a.identity = os.path.expanduser(a.identity or (a.ssh_key[:-4] if a.ssh_key.endswith('.pub') else ''))
        if not a.identity or not os.path.isfile(a.identity):
            fail('the private key for the push was not found; give --identity')
        check_ssh_identity(a.identity, pub)
        take_wifi_from(a)
        if a.key_file and os.path.exists(a.key_file):
            with open(a.key_file) as f:
                if not valid_api_key(f.read().strip()):
                    fail('%s is not 32 bytes of base64' % a.key_file)
        name = ask_name(a.name, 'Echo Dot')
        if CONTROL.search(name):
            fail('the name cannot hold control characters')
        check_serial_access()
        if a.techo5_only and not a.keep_vendor_wake:
            a.keep_vendor_wake = ask_keep_vendor_wake()
    os.makedirs(a.work, exist_ok=True)
    images = build(a, a.work)
    if a.dry_run:
        step('dry run: built in %s; no unit touched' % a.work)
        return
    loader = RamLoader()
    step('3. slot B, through the preloader\'s USB window' if install else '3. misc, through the preloader\'s USB window')
    loader.load(images['access'])
    if a.select_a:
        loader.flash('misc', images['misc_a'])
        step('slot A selected: power-cycle the Dot and it boots stock Fire OS')
        return
    loader.flash('boot_b', images['boot_b'])
    loader.flash('system_b', images['payload'])
    loader.flash('uboot_b', images['techo5b'])
    loader.flash('misc', images['misc_b'])
    step('4. the rescue, the root filesystem, Home Assistant')
    console = Console(loader.serial, CONSOLE_TECHO5)
    ip, key, known = rescue_setup(a, loader.serial, console, pub, name)
    # --only: userdata (about 180 MB, Fire OS's files beside the store) holds one slot, not two.
    push = [sys.executable, os.path.join(HERE, 'linux', 'push-brownie-rootfs.py'), '--only', '--installer',
            '--host', ip, '-i', a.identity, '--known-hosts', known, a.rootfs]
    if subprocess.run(push).returncode:
        fail('pushing the root filesystem failed; the rescue is still up at %s' % ip)
    console.run('sync; reboot', 5)
    keep = a.key_file or os.path.join(a.work, 'techo5-%s-assistant.key' % loader.serial)
    if not wait_healthy(console):
        fail('the root filesystem did not report healthy in 5 minutes. The unit falls back to the rescue on '
             'its own; its USB console and /data/techo5-linux/*.log say why. The key is in %s.' % keep)
    if a.techo5_only:
        step('5. TECHO5 only: both boot slots, Fire OS\'s system as the second root filesystem slot')
        convert_techo5_only(console, a.keep_vendor_wake, 'docs/install-brownie.md')
        # Slot b is mounted on system_a from the next boot: reboot into that, and see it healthy again.
        console.run('sync; reboot', 5)
        note('rebooting so slot b is on system_a')
        time.sleep(15)
        deadline = time.monotonic() + 300
        healthy = False
        while time.monotonic() < deadline:
            out = console.run('dmesg | grep -c "healthy; slot committed"; grep -c " /data/techo5-store/techo5/slots/b " /proc/mounts', 10)
            nums = [int(l) for l in (out or '').split() if l.isdigit()]
            if len(nums) == 2 and nums[0] > 0:
                healthy = True
                break
            time.sleep(10)
        if not healthy or nums[1] == 0:
            fail('after techo5-only the Dot did not come back healthy with slot b on system_a; its USB console '
                 'and /data/techo5-linux/first-boot.log say why')
    say_done(console, keep, name)


if __name__ == '__main__':
    run_main(main)
