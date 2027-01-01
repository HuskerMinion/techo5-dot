#!/usr/bin/env python3
"""Take an Echo Dot 5th gen (cannoli), fresh from the box or already rooted, to TECHO5 Linux in one run.

    python3 tools/install-cannoli.py --serial <serial> --dry-run
    python3 tools/install-cannoli.py --serial <serial> --name Kitchen

The Dot 5 keeps Fire OS in slot A and boots slot B when Volume-Up is held at power-on, or the other way around
once tools/cannoli-boot-default.py has made TECHO5 the default (the installer reads which). firebreak's cannoli
route (`firebreak unlock --device cannoli`) downloads what it needs, upgrades an older unit to 8349 after
asking, roots Fire OS in slot A and puts TWRP in slot B; this installer then puts TECHO5's own boot image in
slot B, built here from the unit's own kernel, drivers and firmware (Amazon's, so never redistributed: every
image is built on the host from the unit it runs on).

What it does, stopping at the first thing not right:

  1. finds the unit and what it runs: stock Fire OS in setup mode, rooted Fire OS (slot A), TWRP (slot B)
     or the RAM fastboot, and its Fire OS build
  2. gates on the build: NS6575/8349 and NS65751/8888 go on (8888 carries 8349's TEE, SCP and MCUPM and
     never takes the upgrade; a stock 8888 unit stops before firebreak's unlock, which would put 8349 in slot
     A, and is rooted first with firebreak's own 8888 route); an older one takes the one-way 8349 upgrade through firebreak, asked for first,
     unless it already carries 8349's TEE, SCP and MCUPM (on a stock unit firebreak's unlock checks them);
     any other newer build stops. In TWRP the build is read from slot A's system_a (bin/ubiblock, --ubiblock)
  3. unlocks (and, on an older build, upgrades) a unit with `firebreak unlock --device cannoli` (`--firebreak`)
  4. backs up every UBI volume but cache and userdata, the four brhgptlk copies, and the Wi-Fi and
     Bluetooth drivers and firmware into backups/<serial>/m0/, each checked against a hash the unit
     computes itself; a rooted 8349 unit whose brhgptlk copies still hold the launch BL2 is asked before
     they are written (8349's image checked first)
  5. builds slot B's image from that backup (tools/linux/build-cannoli-image.py) and the Bluetooth
     payload (tools/linux/build-cannoli-bt-payload.py). The image needs cannoli_hwfixup.ko, which the
     root filesystem carries: it is checked against the unit's own kernel first (tools/cannoli_module.py,
     from the step 4 backup), and one that doesn't fit stops the run, as a real run without one does,
     before slot B is built, unless --no-hwfixup is passed, since slot B would have no sound or LED ring
  6. asks for the name, Wi-Fi and Home Assistant key as install-dot.py does
  7. writes any brhgptlk copies from TWRP, then boot_b from Fire OS, each read back, and unpacks the root
     filesystem and the Bluetooth payload onto userdata
  8. has the unit powered on into slot B (Volume-Up held about 10 s, or no button where TECHO5 is the default)
     and waits on its USB console for a healthy boot

--dry-run does 1, 2, 4, 5 and 6 and writes nothing to the unit (firebreak's command is printed, not run).
Linux, Windows and macOS; Python 3 and adb (fastboot to see the RAM fastboot). On Windows, run from native
Windows Python rather than WSL for step 3 (usbipd is too slow for the BL2 USB window); plug the USB cable
straight into a port on the computer rather than a hub.
"""
import argparse
import codecs
import contextlib
import hashlib
import importlib.util
import json
import os
import re
import signal
import subprocess
import sys
import tarfile
import time
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from techo5lib import WIFI_FROM_HELP, take_wifi_from  # noqa: E402
from techo5lib import (CONSOLE_TECHO5, Adb, Console, Fail, Fastboot, adb_devices, ask, ask_name, ask_wifi, check_gift, confirm,  # noqa: E402
                       default_dir, download_checked, fail, folder_name, hash_file, interactive, need, new_api_key, note,
                       repo_root, rootfs_wpa_supplicant, run_main, step, valid_api_key, write_private)
from techo5lib import wifi_conf as techo5_wifi_conf  # noqa: E402
import cannoli_module  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FIREBREAK_GUIDE = 'https://github.com/Gamer92000/firebreak/blob/main/docs/cannoli.md'
# firebreak's cannoli guide where it is kept now (Gamer92000/firebreak redirects there), at its section on
# Dots on build 8888: which builds its own unlock roots where they stand is that guide's to say.
FIREBREAK_8888_GUIDE = 'https://github.com/Gamer92000/gamer-firebreak/blob/main/docs/cannoli.md#a-dot-on-build-8888'


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# The Dot installer's wake words, mDNS lookup and slot unpacking, shared rather than copied.
dot = _load('install_dot', os.path.join(HERE, 'install-dot.py'))
# The board check on a root filesystem tarball, as push-cannoli-rootfs.py makes it.
push = _load('push_cannoli_rootfs', os.path.join(HERE, 'linux', 'push-cannoli-rootfs.py'))
# The slot-B image builder, and with it the table of Fire OS builds slot B is built for.
image_tool = _load('cannoli_image', os.path.join(HERE, 'linux', 'build-cannoli-image.py'))

# ---------------------------------------------------------------------------------------------- the build

# The Fire OS builds TECHO5's slot B is built for, each tied to its stock boot FIT (build-cannoli-image.py's
# FIRE_OS_BUILDS: name, long build number, version, boot FIT sha256). 8349 and 8888 carry the same BL2,
# U-Boot, TEE, SCP and MCUPM, and their kernels the same exported-symbol CRCs; slot B is made from the
# unit's own boot_a, so it runs the unit's own kernel. Which builds firebreak's unlock works on is
# firebreak's to say (its cannoli guide). ro.build.version.number is Amazon's long build number.
FIRE_OS_BUILDS = image_tool.FIRE_OS_BUILDS
ACCEPTED_NAMES = ' or '.join(v[0] for _, v in sorted(FIRE_OS_BUILDS.items()))
# The build an older unit is upgraded to: 8349, the oldest accepted. Only a build older than it takes the
# upgrade; 8888 never does here. The firebreak unlock this installer runs (FIREBREAK_PIN) also puts 8349's
# boot and system in slot A, whatever the unit ran, so a stock 8888 unit stops before it (main(), step 2):
# only a unit already rooted on 8888 another way (firebreak's own 8888 route) keeps 8888 and its kernel.
TARGET_BUILD = 8349
TARGET_NAME, TARGET_NUMBER = FIRE_OS_BUILDS[TARGET_BUILD][:2]
OTA_NAME = 'update-kindle-cannoli-NS6575_user_8349_0013323246980.bin'
OTA_MD5 = '0bf96b3cd8fca30fdd12f61208e44d76'
OTA_PAGE = ('https://ftvdb.com/echo/firmware/com.amazon.cannoli.android.os/'
            '0bf96b3cd8fca30fdd12f61208e44d76-13323246980-fire-os-6-5-7-5-ns6575-8349-2026-10-27/')
# Builds a unit can arrive on, older than 8349: each takes the one-way upgrade.
OLDER_BUILDS = {
    4936: '6.5.6.1',
    6562: '6.5.7.3',
    7577: '6.5.7.3',
    8138: '6574.1',
    8149: '6574.1',
    8338: '6.5.7.5',
    8344: '6.5.7.5',
}

# The protected volumes 8349 brings, as firebreak checks them (firebreak/cannoli.py PREREQUISITES): a
# unit whose heads hash to these carries 8349's TEE, SCP and MCUPM, whatever its build props say.
PREREQUISITES = {
    'mcupm_a': (122880, '37857df6481383e0a2a69d1e4e27935cb64f5b1df17fa5f74b77ab647c8dcaed'),
    'scp_a': (1028096, 'e241c5c3faa563efd48dd6a2361d4a1b04ecf9faecf4fc73d6ba5d0f505d20ba'),
    'tee1': (647168, 'b3be918bb0e3dd74e5e7b436809bfd83b9667e9ce58c0081e29aa8d78e7199d6'),
    'tee2': (647168, 'b3be918bb0e3dd74e5e7b436809bfd83b9667e9ce58c0081e29aa8d78e7199d6'),
}
# 8349's stock boot FIT, as the upgrade's OTA unpacks it.
STOCK_BOOT_SHA256 = FIRE_OS_BUILDS[TARGET_BUILD][3]

# The 8349 BL2. The image is 249856 bytes in a 262144-byte partition, and flash_image fills the rest of
# the last erase block with zeros, so a copy is compared over the image's length only.
BRHGPTLK_SHA256 = '86e7da8927151fd5fd93ca00e03eeee6fe487233a8f1336db0d2713c6f19b13f'
BRHGPTLK_LEN = 249856
BRHGPTLK = ['brhgptlk_%d' % n for n in range(4)]

# The Echo Dot 5th gen with clock (cheesecake, AEOCZ) is the same board family (cannoli-cheesecake.dtsi):
# its own 8349 images (firebreak/devices/cheesecake.py STOCK_HASHES; every cheesecake build from 6562 to
# 8888 ships the same TEE, SCP, MCUPM and BL2, so nothing there is one-way) and its own FIT. Slot B needs
# its display's three chips too, which U-Boot skips on a recovery boot as it does the ring: they are
# named to cannoli_hwfixup with the ring (a ring path in nodes= turns its probe off) and the codecs.
BOARD = 'cannoli'
CHEESECAKE = {
    'OTA_NAME': 'update-kindle-cheesecake-NS6575_user_8349_0013323246980.bin',
    'PREREQUISITES': {
        'mcupm_a': (122880, '5e64b982dcf3f9bcbcd85092d522866afb09271e8bf507afb18a396590852f46'),
        'scp_a': (1028096, '963103885f72eb6e3938f2726adb12aa54e0a085273d78268ce5e977c812937c'),
        'tee1': (647168, 'bbf5c171464eed2f8ed2639f4c562a3c6bf9151a70bf4cc83240baddb7e114a5'),
        'tee2': (647168, 'bbf5c171464eed2f8ed2639f4c562a3c6bf9151a70bf4cc83240baddb7e114a5'),
    },
    'FIRE_OS_BUILDS': image_tool.CHEESECAKE_BUILDS,
    'STOCK_BOOT_SHA256': image_tool.CHEESECAKE_BUILDS[8349][3],
    'BRHGPTLK_SHA256': '8185fe001317a7504d7afcdbf5ddb12b236c6eaec50a0d7717bd66c0b6320af6',
    'BRHGPTLK_LEN': 245760,
}
# U-Boot leaves these off on a slot-B boot, and cannoli_hwfixup.ko turns on the ones named to it. The amplifier
# and the converter are named with their alternatives: the module takes whichever answers. The ring and the
# display can't be: their chips share addresses across units, so the ones this unit has are read from Fire OS.
CHEESECAKE_SOUND = ('/soc/i2c@11007000/max98396@38|/soc/i2c@11007000/tas2764@3e,'
                    '/soc/i2c@11008000/tlv320adc5140@4c|/soc/i2c@11008000/ak5704@10')
LIGHTS_BUS = '/soc/i2c@10019100'
CHEESECAKE_RINGS = ('lp5036@31', 'is31fl3246@31', 'aw21036@36')
CHEESECAKE_DISPLAYS = (('aw21036@34', 'aw21036@35', 'aw21036@37'), ('lp5036@30', 'lp5036@32', 'lp5036@33'),
                       ('is31fl3246@30', 'is31fl3246@32', 'is31fl3246@33'))
FIREBREAK_CHEESECAKE_GUIDE = 'https://github.com/Gamer92000/firebreak/blob/main/docs/cheesecake.md'


def cheesecake_hwfixup(uevents):
    """cannoli_hwfixup's nodes= for a cheesecake, from the uevents of its i2c devices under Fire OS (the text
    of /sys/bus/i2c/devices/*/uevent): the light ring and the three display chips that have a driver. None
    when they are not one ring and one whole display of a kind known here."""
    lit = set()
    node = driver = None
    # A device's uevent has DRIVER before OF_FULLNAME (drivers/base/core.c), and a DEVTYPE or OF_NAME first.
    for line in uevents.splitlines() + ['==']:
        key, _, value = line.strip().partition('=')
        if line.startswith('=='):
            if node and driver and node.startswith(LIGHTS_BUS + '/'):
                lit.add(node[len(LIGHTS_BUS) + 1:])
            node = driver = None
        elif key == 'DRIVER':
            driver = value
        elif key == 'OF_FULLNAME':
            node = value
    rings = [r for r in CHEESECAKE_RINGS if r in lit]
    displays = [d for d in CHEESECAKE_DISPLAYS if lit.issuperset(d)]
    if len(rings) != 1 or len(displays) != 1:
        return None
    return 'nodes=' + ','.join([CHEESECAKE_SOUND] + ['%s/%s' % (LIGHTS_BUS, n) for n in (rings[0],) + displays[0]])


def read_cheesecake_hwfixup(adb):
    """cheesecake_hwfixup() of the unit on adb, in Fire OS; stops with what to do when it can't be read."""
    out = adb.sh('for u in /sys/bus/i2c/devices/*/uevent; do echo ==; cat "$u"; done')
    args = cheesecake_hwfixup(out)
    if not args:
        seen = sorted(set(re.findall(r'^OF_FULLNAME=%s/(\S+)' % re.escape(LIGHTS_BUS), out, re.M)))
        fail("this Dot's light ring and display chips can't be told from Fire OS (on their bus: %s), and without them "
             'both would stay dark. Nothing was written to it. Please open an issue in techo5-dot with this message; '
             '--hwfixup-args names them by hand.' % (', '.join(seen) or 'nothing'))
    note('light ring and display: %s' % ', '.join(re.findall(re.escape(LIGHTS_BUS) + r'/([^,]+)', args)))
    return args


def use_board(product):
    """Switches the pinned images to the board adb reports; cannoli's stay as they are."""
    global BOARD
    BOARD = product
    if product == 'cheesecake':
        globals().update(CHEESECAKE)


UPGRADE_PARTS = ('tee1.img', 'tee2.img', 'scp.img', 'mcupm.img', 'boot.img', 'uboot.img', 'system.img',
                 'brhgptlk_0.img')

# ---------------------------------------------------------------------------------------------- the unit

# Left out of the backup: cache and userdata are mounted and changing under Fire OS, and userdata is
# where everything this installer writes goes, beside Fire OS's own files.
SKIP_VOLUMES = ('cache', 'userdata')
# The unit's Wi-Fi and Bluetooth, as build-cannoli-image.py and build-cannoli-bt-payload.py take them,
# and the DSP's firmware the microphones will need.
MODULES = ('compat', 'cfg80211', 'mac80211', 'wlan_mt76x3_sdio_prealloc', 'wlan_mt76x3_sdio', 'btmtksdio')
FIRMWARE = ('WIFI_RAM_CODE_MT7663.bin', 'mt7663_patch_e2_hdr.bin', 'EEPROM_MT7663.bin', 'TxPwrLimit_MT76x3.dat',
            'wifi.cfg', 'regulatory.db', 'bt.cfg', 'dsp_cancheese.bin', 'hifi5dsp_load.bin')
FIRMWARE_DIRS = ('/vendor/firmware', '/system/vendor/firmware', '/system/etc/firmware')
MODULE_DIRS = ('/system/lib/modules', '/vendor/lib/modules')

# Where TECHO5 keeps its state on userdata, as on the other Dots.
STORE = '/data/techo5-store/techo5'
LINUX_DIR = '/data/techo5-linux'
STATE = '/data/misc/echolocal'
END = 'T5-END'
# Room left on userdata once the slot is in (the Bluetooth payload, the wake words, Fire OS's own), and
# the smallest part of the root filesystem worth pushing.
SPARE = 16 << 20
# boot_b's images go through memory: on a unit that already runs TECHO5 its store fills userdata, so
# /data/local/tmp has less room than an image (TWRP's is 13 MB). /dev is a tmpfs under Fire OS.
RAM_STAGE = '/dev/techo5-stage'
MIN_PART = 2 << 20
# A gift install's: the marker that starts first run, and a supplicant configuration with no network.
FIRSTRUN_MARKER = dot.FIRSTRUN_MARKER
EMPTY_WIFI_CONF = dot.EMPTY_WIFI_CONF

# After slot a is unpacked: what init-cannoli needs to boot it is there, and the store says to boot it
# (slotctl's layout: good, since it was checked here, and active). The count of slot boots that never
# became healthy starts again from zero, so a unit that gave up on an older slot tries this one.
SLOT_DONE = r'''umask 022
S=$1
WANT=$2
BB=$3
for f in sbin/init bin/busybox.static etc/techo5/boot.sh usr/local/bin/echod; do
	[ -e $S/slots/a/$f ] || { echo "slot a has no /$f"; exit 1; }
done
[ -L $S/slots/a/bin/sh ] || { echo "slot a has no /bin/sh link: its symlinks were not made"; exit 1; }
HAVE=$(($($BB find $S/slots/a | $BB wc -l) - 1))
[ "$HAVE" -ge "$WANT" ] || { echo "slot a has $HAVE of the tarball's $WANT paths"; exit 1; }
: > $S/.techo5-store
echo good > $S/slots/a.state
echo a > $S/active
echo "0 install" > $S/tries
rm -f $S/rescue
sync
echo "slot a: $(cat $S/slots/a/etc/techo5-release)"
'''


def build_of(props):
    """The Fire OS build a unit runs, as (build id, long number), from its build props; either is None
    when it cannot be read. The id is in the display id (NS6575/8349, NS65751/8888) or the version name; the
    long number is ro.build.version.number (13323246980 for 8349)."""
    build = None
    for key in ('ro.build.display.id', 'ro.build.version.name', 'ro.build.version.incremental', 'ro.build.fingerprint'):
        m = re.search(r'NS\d{4,5}[/_](?:user_)?(\d{4,5})\b', props.get(key, ''))
        if m:
            build = int(m.group(1))
            break
    if build is None:
        inc = props.get('ro.build.version.incremental', '').strip()
        if re.fullmatch(r'\d{4,5}', inc):
            build = int(inc)
    number = None
    m = re.fullmatch(r'0*(\d{8,})', props.get('ro.build.version.number', '').strip())
    if m:
        number = int(m.group(1))
    return build, number


def accepted(build, number):
    """The FIRE_OS_BUILDS key of the build a unit runs, or None when it is not one of them. The id decides
    when known; the long number otherwise."""
    if build is not None:
        return build if build in FIRE_OS_BUILDS else None
    if number is not None:
        for key, v in FIRE_OS_BUILDS.items():
            if v[1] == number:
                return key
    return None


def gate(build, number):
    """What the build means for the install: 'ok' (one of FIRE_OS_BUILDS: 8349 or 8888), 'upgrade' (older
    than 8349, takes the one-way 8349 upgrade), 'newer' (stop: newer than 8349 and not accepted, so 8888
    never upgrades) or 'unknown' (stop: nothing to go by). The id decides when known; the long number
    otherwise, compared with 8349's."""
    if accepted(build, number) is not None:
        return 'ok'
    if build is not None:
        return 'upgrade' if build < TARGET_BUILD else 'newer'
    if number is not None:
        return 'upgrade' if number < TARGET_NUMBER else 'newer'
    return 'unknown'


def build_text(build, number):
    if build is None and number is None:
        return 'an unknown build'
    if build is None:
        return 'build number %d' % number
    if build in FIRE_OS_BUILDS:
        return 'Fire OS %s (%s)' % (FIRE_OS_BUILDS[build][2], FIRE_OS_BUILDS[build][0])
    if build in OLDER_BUILDS:
        return 'Fire OS %s (%d)' % (OLDER_BUILDS[build], build)
    return 'build %d' % build


def classify(adb_state, props, uid, port_installed):
    """The unit's state, from what adb says. adb_state is get-state's answer ('' when adb does not see
    it), props its build props, uid the shell's after adb root, port_installed whether echo-dot-assist's
    port is on userdata. Fastboot is told apart by the caller (fastboot devices)."""
    if adb_state == 'recovery':
        return 'twrp'
    if adb_state != 'device':
        return 'none'
    if uid == '0':
        return 'rooted'
    if port_installed:
        # Rooted by firebreak, but this shell is not root: a bundle from before keyless adb.
        return 'rooted-keyed'
    return 'stock'


def parse_props(text):
    return dict(re.findall(r'^([\w.]+)=(.*)$', text, re.M))


def parse_ubi(text):
    """'ubi0_N name bytes' lines into [(N, name, bytes)]."""
    out = []
    for line in text.splitlines():
        m = re.fullmatch(r'ubi0_(\d+) (\S+) (\d+)', line.strip())
        if m:
            out.append((int(m.group(1)), m.group(2), int(m.group(3))))
    return sorted(out)


def parse_mtd(text):
    """/proc/mtd into {name: (N, size)}."""
    out = {}
    for line in text.splitlines():
        m = re.match(r'mtd(\d+): ([0-9a-f]+) [0-9a-f]+ "([^"]+)"', line.strip())
        if m:
            out[m.group(3)] = (int(m.group(1)), int(m.group(2), 16))
    return out


def fit_image(data):
    """A FIT cut out of a whole UBI volume, at its own length rounded up to 4 KiB (the bundle's images
    are exactly that, and so is what U-Boot's hash covers)."""
    if data[:4] != b'\xd0\x0d\xfe\xed':
        return None
    total = int.from_bytes(data[4:8], 'big')
    return data[:total + (-total % 4096)]


def is_techo5_fit(data):
    """Whether a slot-B FIT is one this installer built: its ramdisk is ours (init-cannoli's
    techo5-release line), not TWRP's."""
    import lzma
    img = _load('cannoli_image', os.path.join(HERE, 'linux', 'build-cannoli-image.py'))
    try:
        rd = img.Fdt(data).get('/images/ramdisk-1', 'data')
        return b'techo5-cannoli' in lzma.decompress(rd)
    except Exception:
        return False


class Unit:
    """The unit over adb, as root: every read that decides something ends with a marker the check
    requires (adb shell's exit status cannot be trusted, and it can cut a tail)."""

    def __init__(self, adb, stage):
        self.adb, self.stage = adb, stage
        self.bb = stage + '/busybox'

    def sh(self, command):
        return self.adb.sh(command)

    def checked(self, command, what):
        out = self.adb.sh('%s; echo %s' % (command, END))
        if not out.endswith(END):
            fail('no complete answer from the unit for %s (%r)' % (what, out[-200:]))
        return out[:-len(END)].strip()

    def props(self):
        keys = ('ro.product.device', 'ro.build.product', 'ro.build.display.id', 'ro.build.version.number',
                'ro.build.version.name', 'ro.build.version.incremental', 'ro.build.fingerprint', 'ro.boot.slot_suffix')
        return parse_props(self.checked('for p in %s; do echo "$p=$(getprop $p)"; done' % ' '.join(keys), 'its build props'))

    def setup_busybox(self, busybox):
        self.sh('mkdir -p %s' % self.stage)
        self.adb.push(busybox, self.bb)
        self.sh('chmod 755 %s' % self.bb)
        if self.sha256(self.bb) != hash_file(busybox):
            fail('the busybox pushed to the unit does not match %s' % busybox)

    def sha256(self, path, length=None):
        if length is None:
            out = self.checked('%s sha256sum %s' % (self.bb, path), 'the hash of ' + path)
        else:
            out = self.checked('%s head -c %d %s | %s sha256sum' % (self.bb, length, path, self.bb), 'the hash of ' + path)
        h = out.split()[0] if out else ''
        if not re.fullmatch(r'[0-9a-f]{64}', h):
            fail('no hash of %s from the unit (%r)' % (path, out))
        return h

    def volumes(self):
        return parse_ubi(self.checked('for d in /sys/class/ubi/ubi0_*; do [ -e $d/name ] && '
                                      'echo "${d##*/} $(cat $d/name) $(cat $d/data_bytes)"; done', 'its UBI volumes'))

    def mtd(self):
        return parse_mtd(self.checked('cat /proc/mtd', '/proc/mtd'))

    def mtd_node(self, n):
        node = self.checked('for d in /dev/mtd%d /dev/mtd/mtd%d; do [ -c $d ] && { echo $d; break; }; done' % (n, n), 'mtd%d' % n)
        if not node:
            fail('no device node for mtd%d on the unit' % n)
        return node

    def find_file(self, name, dirs):
        return self.checked('for d in %s; do [ -f $d/%s ] && { echo $d/%s; break; }; done' % (' '.join(dirs), name, name), name)


# ---------------------------------------------------------------------------------------------- backups

def read_manifest(path):
    rows = {}
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            for line in f:
                p = line.rstrip('\n').split('\t')
                if len(p) == 4 and p[0] != 'file':
                    rows[p[0]] = (p[1], int(p[2]), p[3])
    return rows


def write_manifest(path, rows):
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write('file\tname\tbytes\tsha256\n')
        for k in sorted(rows, key=lambda s: [int(x) if x.isdigit() else x for x in re.split(r'(\d+)', s)]):
            f.write('%s\t%s\t%d\t%s\n' % ((k,) + rows[k]))


def copy_checked(adb, command, out, want, size, what):
    """A raw read from the unit into out, kept only when its length and sha256 are the unit's."""
    tmp = out + '.partial'
    if adb.exec_out_to_file(command, tmp) != 0:
        fail('reading %s failed. %s' % (what, dot.CABLE))
    got_size, got = os.path.getsize(tmp), hash_file(tmp)
    if (size is not None and got_size != size) or got != want:
        os.remove(tmp)
        fail('the copy of %s does not match the unit (%d bytes, sha256 %s; the unit says %s bytes, %s). %s'
             % (what, got_size, got, size, want, dot.CABLE))
    os.replace(tmp, out)


def back_up(unit, m0, with_files):
    """Every UBI volume but cache and userdata as u_<N>.bin and the four brhgptlk copies as
    brhgptlk_<n>.bin, the m0/ layout, each checked against the unit's own sha256; and, from Fire OS
    (with_files), the drivers and firmware into modules/ and firmware/. A file already there and the
    same is kept; one that differs is kept too, and the new copy saved beside it with a time stamp.
    Returns {volume name: file}."""
    os.makedirs(m0, exist_ok=True)
    manifest = os.path.join(m0, 'ubi-sha256.txt')
    rows = read_manifest(manifest)
    by_name = {}

    def keep(key, name, size, want, command):
        out = os.path.join(m0, key + '.bin')
        if os.path.exists(out) and os.path.getsize(out) == size and hash_file(out) == want:
            note('%-10s %s already backed up' % (name, key + '.bin'))
            return out
        dest = out if not os.path.exists(out) else os.path.join(m0, '%s-%s.bin' % (key, time.strftime('%Y%m%d-%H%M%S')))
        copy_checked(unit.adb, command, dest, want, size, name)
        rows[os.path.basename(dest)[:-4]] = (name, size, want)
        write_manifest(manifest, rows)
        note('%-10s %d bytes, sha256 ok%s' % (name, size, '' if dest == out else ' (changed since %s; saved as %s)' % (key + '.bin', os.path.basename(dest))))
        return dest

    for n, name, size in unit.volumes():
        if name in SKIP_VOLUMES:
            continue
        dev = '/dev/ubi0_%d' % n
        by_name[name] = keep('u_%d' % n, name, size, unit.sha256(dev), 'cat ' + dev)
    mtd = unit.mtd()
    for name in BRHGPTLK:
        if name not in mtd:
            fail('the unit has no %s in /proc/mtd' % name)
        n, size = mtd[name]
        node = unit.mtd_node(n)
        by_name[name] = keep(name, name, size, unit.sha256(node), 'cat ' + node)
    if with_files:
        for sub, names, dirs, ext in (('modules', MODULES, MODULE_DIRS, '.ko'), ('firmware', FIRMWARE, FIRMWARE_DIRS, '')):
            os.makedirs(os.path.join(m0, sub), exist_ok=True)
            for base in names:
                src = unit.find_file(base + ext, dirs)
                if not src:
                    note('%s is not on the unit (%s)' % (base + ext, ', '.join(dirs)))
                    continue
                out = os.path.join(m0, sub, base + ext)
                want = unit.sha256(src)
                if os.path.exists(out) and hash_file(out) == want:
                    continue
                copy_checked(unit.adb, 'cat ' + src, out, want, None, src)
        note('drivers and firmware: %d modules, %d firmware files' % (
            len(os.listdir(os.path.join(m0, 'modules'))), len(os.listdir(os.path.join(m0, 'firmware')))))
    return by_name


# ---------------------------------------------------------------------------------------------- firebreak

# The firebreak the installer was tested with, when there is no checkout: no release on PyPI has the
# cannoli route yet, so it is the commit on Gamer92000/firebreak that roots an Echo Dot 5 with nothing to build.
FIREBREAK_PIN = 'git+https://github.com/Gamer92000/firebreak@ad77ecc2422252d28aae5b1b69c29e2545e1c325'


def firebreak_cache():
    """Where firebreak caches cannoli-made/ and cannoli-parts/ (firebreak/cache.py cache_dir)."""
    if os.name == 'nt':
        base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    else:
        base = os.environ.get('XDG_CACHE_HOME') or os.path.join(os.path.expanduser('~'), '.cache')
    return os.path.join(base, 'firebreak')


def firebreak_cmd(checkout, *args):
    """firebreak's command line: uv run in its checkout (the cannoli route), else uvx from the pinned commit."""
    if checkout:
        return ['uv', 'run', '--project', checkout, 'firebreak'] + list(args)
    return ['uvx', '--from', FIREBREAK_PIN, 'firebreak'] + list(args)


def on_wsl():
    try:
        with open('/proc/version') as f:
            return 'microsoft' in f.read().lower()
    except OSError:
        return False


def run_firebreak(a, args, dry_run, expect_fail=None, serial=None):
    """Runs firebreak on this terminal, its output shown as it goes. Returns (exit code, output), the output
    None where it cannot be kept. In a dry run the command is printed, not run.

    firebreak asks its own questions (type yes, unplug the power and press Enter) and refuses to write
    unless its input and output are both a terminal (D#610). A pipe for its output stopped every
    upgrade and unlock right after this installer's own question, with nothing written. So its input is
    this terminal, and its output is a pseudo-terminal whose every byte is passed on at once, prompts
    without a newline included, and kept to read its stop. Where there is no pseudo-terminal (Windows) or
    no terminal at all, firebreak gets this installer's own output, and nothing of it is kept."""
    cmd = firebreak_cmd(a.firebreak, *args)
    env = dict(os.environ, ANDROID_SERIAL=serial) if serial else None
    note('firebreak: ' + ('ANDROID_SERIAL=%s ' % serial if serial else '')
         + ' '.join('"%s"' % c if ' ' in c else c for c in cmd))
    if dry_run:
        return 0, ''
    if on_wsl() and args[0] == 'unlock':
        note("this runs in WSL, where firebreak's preloader catch has not worked: the BL2 USB window is "
             'shorter than usbipd passes it on. Run the installer from a Windows Python if it does not catch.')
    sys.stdout.flush()
    try:
        import pty
        usable = sys.stdin.isatty() and sys.stdout.isatty()
    except ImportError:
        usable = False
    if not usable:
        p, sigint = _start(cmd, a.firebreak or None, env=env)
        try:
            code, out = p.wait(), None
        finally:
            signal.signal(signal.SIGINT, sigint)
    else:
        code, out = _firebreak_on_pty(cmd, a.firebreak or None, pty, env=env)
    if code != 0:
        if expect_fail and out is not None and expect_fail in out:
            return code, out
        if expect_fail and out is None:
            # Its output went by uncaptured, so the expected stop cannot be told from another one here.
            fail('firebreak %s stopped (exit %d). If its output above ends with "%s", that is the expected '
                 'stop on launch firmware: firebreak put TWRP in slot B. Run the installer again with the unit in '
                 'TWRP (power on holding Volume-Up); it reads the volumes there and takes the one-way 8349 upgrade, '
                 'after asking. Otherwise its output says what stopped it. Nothing more was written by this installer.'
                 % (args[0], code, expect_fail))
        fail('firebreak %s stopped (exit %d); its output is above. Nothing more was written by this installer.'
             % (args[0], code))
    return code, out


def _start(cmd, cwd, **kw):
    """firebreak started, and Ctrl-C ignored here until it is done: it reaches firebreak, which stops in
    its own way, and nothing here is cut short by it, nor firebreak with it (a terminal closed under it, or
    a kill, mid-write). Returns the process and the handler to put back."""
    sigint = signal.signal(signal.SIGINT, signal.SIG_IGN)
    if os.name == 'posix':
        # An ignored SIGINT is inherited, and Python then keeps it ignored: firebreak gets the default.
        kw['preexec_fn'] = lambda: signal.signal(signal.SIGINT, signal.SIG_DFL)
    try:
        return subprocess.Popen(cmd, cwd=cwd, **kw), sigint
    except BaseException:
        signal.signal(signal.SIGINT, sigint)
        raise


class Prefixed:
    """firebreak's output as shown: each line after "   | ", a line redrawn after a carriage return (its
    countdown) too, and UTF-8 split between reads put back together."""

    def __init__(self):
        self.decoder = codecs.getincrementaldecoder('utf-8')('replace')
        self.start, self.cr = True, False

    def feed(self, data):
        out = []
        for ch in self.decoder.decode(data):
            if self.cr:
                self.cr = False
                if ch == '\n':
                    out.append('\n')
                    self.start = True
                    continue
                out.append('\r')
                self.start = True
            if ch == '\r':
                self.cr = True
                continue
            if self.start:
                out.append('   | ')
                self.start = False
            out.append(ch)
            if ch == '\n':
                self.start = True
        return ''.join(out)


def _firebreak_on_pty(cmd, cwd, pty, env=None):
    import select
    master, slave = pty.openpty()
    try:
        import fcntl
        import termios
        fcntl.ioctl(slave, termios.TIOCSWINSZ, fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, b'\0' * 8))
    except (ImportError, OSError):
        pass
    try:
        p, sigint = _start(cmd, cwd, stdout=slave, stderr=slave, env=env)
    except BaseException:
        os.close(master)
        raise
    finally:
        os.close(slave)
    kept, shown, done = [], Prefixed(), False
    try:
        while True:
            # Until firebreak exits, then what it left: a server it started (adb's) may hold the terminal
            # open after it.
            try:
                if not select.select([master], [], [], 0 if done else 0.2)[0]:
                    if done:
                        break
                    done = p.poll() is not None
                    continue
                chunk = os.read(master, 4096)
            except OSError:  # EIO: everything that had the terminal has closed it
                break
            if not chunk:
                break
            kept.append(chunk)
            sys.stdout.write(shown.feed(chunk))
            sys.stdout.flush()
    finally:
        try:
            # Whatever stopped the loop, firebreak keeps its terminal until it exits: a write to one
            # closed under it fails, mid-flash.
            while p.poll() is None:
                try:
                    if select.select([master], [], [], 0.2)[0]:
                        kept.append(os.read(master, 4096))
                except OSError:
                    time.sleep(0.2)
            p.wait()
        finally:
            os.close(master)
            signal.signal(signal.SIGINT, sigint)
    return p.returncode, b''.join(kept).decode('utf-8', 'replace').replace('\r\n', '\n')


def check_bundle(bundle, serial):
    """firebreak's per-unit bundle: built for this serial and for one of FIRE_OS_BUILDS."""
    path = os.path.join(bundle or '', 'bundle.json')
    if not bundle or not os.path.exists(path):
        fail('no firebreak bundle for %s%s. It comes from cannoli-os-builder and the TWRP builder on an x86-64 '
             'Linux host (WSL is fine), for this serial; docs/install-cannoli.md has the commands. Pass it with --bundle.'
             % (serial, ' at %s' % bundle if bundle else ''))
    with open(path) as f:
        m = json.load(f)
    names = [v[0] for v in FIRE_OS_BUILDS.values()]
    if m.get('product') != BOARD or m.get('serial') != serial or m.get('build') not in names:
        fail('%s is for %s %s on %s, not this cannoli %s on %s' % (path, m.get('product'), m.get('serial'), m.get('build'),
                                                                      serial, ACCEPTED_NAMES))
    if m.get('adb') != 'keyless':
        # firebreak refuses it before it writes anything, but only after the power prompts: said here first.
        fail('%s has no "adb": "keyless": it comes from a cannoli-os-builder before 74903ad, which baked the build '
             "host's adb key into slot A, and firebreak refuses it. Rebuild the bundle with cannoli-os-builder (no "
             '--adb-key, a fresh --output; docs/install-cannoli.md), then run this again. Nothing was written.' % path)
    return m


def check_ota_parts(parts):
    if not parts or not os.path.isdir(parts):
        fail('the 8349 upgrade needs the unpacked 8349 OTA (%s, MD5 %s, from %s), unpacked with payload_dump.py '
             'into a folder of %s; there is none at %s. Pass it with --ota-parts.'
             % (OTA_NAME, OTA_MD5, OTA_PAGE, ', '.join(UPGRADE_PARTS), parts))
    missing = [p for p in UPGRADE_PARTS if not os.path.exists(os.path.join(parts, p))]
    if missing:
        fail('%s lacks %s' % (parts, ', '.join(missing)))
    if hash_file(os.path.join(parts, 'boot.img')) != STOCK_BOOT_SHA256:
        fail('%s/boot.img is not 8349\'s boot image' % parts)
    check_bl2_image(os.path.join(parts, 'brhgptlk_0.img'))


def check_bl2_image(path):
    """8349's BL2 as the OTA unpacks it: there, and the right length and hash, before anyone is asked."""
    if not os.path.exists(path):
        fail("brhgptlk needs 8349's BL2 at %s, from the unpacked 8349 OTA (%s, MD5 %s, from %s, unpacked with "
             'payload_dump.py); there is none. Pass the folder with --ota-parts. Nothing was written.'
             % (path, OTA_NAME, OTA_MD5, OTA_PAGE))
    if os.path.getsize(path) != BRHGPTLK_LEN or hash_file(path) != BRHGPTLK_SHA256:
        fail("%s is not 8349's brhgptlk (sha256 %s expected). Nothing was written." % (path, BRHGPTLK_SHA256))


def check_boot_a(boot_a, build, number):
    """Slot A's boot FIT, cut from the boot_a backup: the stock FIT of the build the unit runs, which slot B
    is made from. Any other accepted build's FIT is refused too: slot B would boot a kernel that is not the
    one whose modules and firmware the backup took."""
    key = accepted(build, number)
    if key is None:
        fail('the Fire OS build of the unit (%s) is not %s; nothing was written' % (build_text(build, number), ACCEPTED_NAMES))
    name, want = FIRE_OS_BUILDS[key][0], FIRE_OS_BUILDS[key][3]
    got = hashlib.sha256(boot_a).hexdigest() if boot_a else None
    if got != want:
        other = [v[0] for k, v in FIRE_OS_BUILDS.items() if v[3] == got]
        fail("boot_a is not Fire OS %s's stock boot FIT, the build the unit runs%s. Slot B is made from it, so "
             "it must be that build's own. Nothing was written."
             % (name, " (it is %s's)" % other[0] if other else ''))


def check_cannoli(serial, props):
    for product in ('cannoli', 'cheesecake'):
        if product in (props.get('ro.product.device', ''), props.get('ro.build.product', '')):
            if BOARD != 'cannoli' and BOARD != product:
                fail('%s is now %r, not the %s it was; nothing more was written' % (serial, product, BOARD))
            use_board(product)
            return
    fail('%s is %r, not an Echo Dot 5th gen (cannoli or cheesecake); nothing more was written'
         % (serial, props.get('ro.product.device')))


def check_ota(path):
    if path:
        got = hash_file(path, 'md5')
        if got != OTA_MD5:
            fail('%s has MD5 %s, not 8349\'s %s' % (path, got, OTA_MD5))
        note('8349 OTA %s, MD5 ok' % os.path.basename(path))


def ask_upgrade(a):
    """The one-way 8349 upgrade's checks and question: in a dry run the question is only said."""
    check_ota(a.ota)
    print()
    lines = ['%s needs Fire OS %s first. `firebreak unlock --device cannoli` upgrades its volumes and four'
             % (a.serial, TARGET_NAME),
             'brhgptlk BL2 copies to 8349 from the pinned OTA before rooting slot A.',
             'This is ONE-WAY: the first 8349 TEE boot burns the anti-rollback eFuse, and the 2022 firmware',
             'can never come back (an Amazon OTA to 8349 does the same).']
    if a.dry_run:
        for line in lines:
            note(line)
    else:
        confirm(a.accept_efuse, lines, 'UPGRADE')


def cheesecake_first(serial, build):
    """Stops for an Echo Dot 5th gen with clock that isn't rooted on a build slot B is made for. firebreak's own
    cheesecake route does both, and nothing in it is one-way between the builds it lists, so cannoli's upgrade
    is never offered."""
    fail('%s is an Echo Dot 5th gen with clock on %s. This installer takes it once firebreak has rooted it on %s: '
         'run `uv run firebreak unlock --device cheesecake` from a firebreak checkout. A Dot already rooted on an '
         'older build gets stock 8888 back first. The guide has both: %s. Then run this again. Nothing was written.'
         % (serial, build, ACCEPTED_NAMES, FIREBREAK_CHEESECAKE_GUIDE))


def ask_8349(a):
    """Before firebreak's unlock on a unit whose build can't be read (adb unauthorized or offline): that
    unlock puts Fire OS 8349 in slot A whatever the unit runs, and an 8888 unit would be taken back to 8349,
    so it is accepted in so many words, `8349` typed or --accept-8349, not the generic yes. Anything else,
    end of input or nobody at the terminal stops with nothing written and firebreak not run. A dry run says
    it and asks nothing."""
    lines = ["The Fire OS build of %s can't be read before firebreak's unlock (its adb takes no key)." % a.serial,
             "firebreak's unlock, as this installer runs it, puts Fire OS %s in slot A whatever the unit runs." % TARGET_NAME,
             'A unit on NS65751/8888 would be taken back to 8349. To keep 8888, stop here and root it first with',
             "firebreak's own route (%s), then run this installer again." % FIREBREAK_8888_GUIDE,
             'This is for the Dot WITHOUT a clock. If yours shows the time on its front, stop here and root it with',
             '`firebreak unlock --device cheesecake` first (%s).' % FIREBREAK_CHEESECAKE_GUIDE]
    if a.dry_run:
        for line in lines:
            note(line)
        note('a run asks for 8349 to be typed here (or --accept-8349) before firebreak starts')
        return
    if a.accept_8349:
        for line in lines:
            note(line)
        note('--accept-8349: going on')
        return
    if not interactive():
        fail("%s's build can't be read, and firebreak's unlock puts Fire OS %s in slot A whatever the unit runs "
             "(an 8888 unit would be taken back to 8349; to keep 8888 root it with firebreak's own route, %s). "
             'Nobody is at the terminal to accept that: run it on a terminal and type 8349, or pass --accept-8349. '
             'Nothing was written and firebreak was not run.' % (a.serial, TARGET_NAME, FIREBREAK_8888_GUIDE))
    print()
    for line in lines:
        print('   ' + line)
    try:
        answer = input('   Type 8349 to have Fire OS 8349 put in slot A and go on: ')
    except EOFError:
        answer = ''
    if answer.strip() != '8349':
        fail('stopped: Fire OS 8349 was not accepted. Nothing was written and firebreak was not run.')


# Fire OS's build props, from slot A's system_a (SquashFS on UBI) in TWRP: a ubiblock device over the
# volume, its node made from sysfs (TWRP's /dev may not get one), mounted read-only, and everything taken
# away again. A ubiblock device that was already there is left.
SYSTEM_A_PROPS = (
    'had=$([ -e /sys/class/block/ubiblock0_{n} ] && echo yes); {exe} create /dev/ubi0_{n} >/dev/null 2>&1; i=0; '
    'while [ $i -lt 5 ] && [ ! -e /sys/class/block/ubiblock0_{n}/dev ]; do {bb} sleep 1; i=$((i + 1)); done; '
    'd=$({bb} cat /sys/class/block/ubiblock0_{n}/dev 2>/dev/null); {bb} rm -f {node}; '
    'if [ -n "$d" ] && {bb} mknod {node} b $(echo $d | {bb} cut -d: -f1) $(echo $d | {bb} cut -d: -f2) && '
    '{bb} mkdir -p {mnt} && {bb} mount -t squashfs -o ro {node} {mnt}; then '
    '{bb} grep -E "^ro\\.build\\.(display\\.id|version\\.number|version\\.name|version\\.incremental|fingerprint)=" '
    '{mnt}/system/build.prop; {bb} umount {mnt}; fi; {bb} rm -f {node}; {bb} rmdir {mnt} 2>/dev/null; '
    '[ -n "$had" ] || {exe} remove /dev/ubi0_{n} >/dev/null 2>&1')


def system_a_props(unit, ubiblock):
    """Slot A's Fire OS build props, read from TWRP; {} when they can't be read."""
    vols = {name: n for n, name, _ in unit.volumes()}
    if 'system_a' not in vols or not ubiblock or not os.path.exists(ubiblock):
        return {}
    exe = unit.stage + '/ubiblock'
    unit.adb.push(ubiblock, exe)
    unit.sh('chmod 755 %s' % exe)
    return parse_props(unit.checked(SYSTEM_A_PROPS.format(
        n=vols['system_a'], exe=exe, bb=unit.bb, node=unit.stage + '/system_a.blk', mnt=unit.stage + '/system_a'),
        "system_a's build props"))


# ---------------------------------------------------------------------------------------------- main

def wait_state(adb, states, seconds, what):
    end = time.time() + seconds
    said = time.time()
    while time.time() < end:
        if adb.state() in states:
            return adb.state()
        time.sleep(3)
        if time.time() - said >= 30:
            note('still waiting for %s' % what)
            said = time.time()
    fail('timed out after %d s waiting for %s' % (seconds, what))


def prompt(text):
    if not interactive():
        fail('nobody is at the terminal for this step: %s' % text)
    input('   %s, then press Enter: ' % text)


# BOOT is what a power-on with no button starts: 'fireos', as firebreak installs slot A's U-Boot, or
# 'techo5' once tools/cannoli-boot-default.py has turned the Volume-Up hook around (read_boot_default).
BOOT = {'default': 'fireos'}


def boot_default_tool():
    """tools/cannoli-boot-default.py as a module, for the hashes its uboot_a images are pinned to."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cannoli-boot-default.py')
    spec = importlib.util.spec_from_file_location('cannoli_boot_default', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read_boot_default(unit):
    """Which slot a power-on with no button starts, from uboot_a's hash: firebreak's root-a boots Fire OS,
    cannoli-boot-default.py's image boots TECHO5. Anything else is said and taken as firebreak's."""
    tool = boot_default_tool()
    vols = {name: n for n, name, _ in unit.volumes()}
    if 'uboot_a' not in vols:
        return BOOT['default']
    h = unit.sha256('/dev/ubi0_%d' % vols['uboot_a'], tool.IMAGE_SIZE)
    if h in [b.pins['techo5'] for b in tool.BOARDS]:
        BOOT['default'] = 'techo5'
        note('a power-on with no button boots TECHO5, one with Volume-Up held boots Fire OS (cannoli-boot-default.py)')
    else:
        BOOT['default'] = 'fireos'
        if h not in [b.root_a for b in tool.BOARDS]:
            note("uboot_a is neither firebreak's root-a nor cannoli-boot-default.py's image (sha256 %s); "
                 'taking it as booting Fire OS without a button' % h)
    return BOOT['default']


def slot_b_power_on():
    """How to power the unit on into slot B (TECHO5, or TWRP while slot B holds it)."""
    if BOOT['default'] == 'techo5':
        return "Unplug the Dot's power and plug it back in with no button held"
    return "Unplug the Dot's power, hold Volume-Up, plug it back in and keep holding about 10 s"


def slot_b_button():
    """The button a power-on into slot B takes, for a sentence."""
    return 'with no button' if BOOT['default'] == 'techo5' else 'with Volume-Up held'


def fireos_power_on():
    """How a power-on reaches Fire OS in slot A."""
    if BOOT['default'] == 'techo5':
        return 'a power-on with Volume-Up held (about 10 s) starts Fire OS from slot A'
    return 'a power-on without Volume-Up starts Fire OS from slot A, as before'


def to_twrp(adb):
    if adb.state() == 'recovery':
        return
    prompt('%s (TWRP, slot B)' % slot_b_power_on())
    wait_state(adb, ('recovery',), 120, 'TWRP on adb')


def to_fireos(adb):
    if adb.state() == 'device':
        return
    adb.reboot()
    note('rebooting into Fire OS (slot A)')
    # TWRP stays on adb for a moment after the reboot was asked for: wait for it to go first.
    gone = time.time() + 60
    while adb.state() == 'recovery' and time.time() < gone:
        time.sleep(2)
    if wait_state(adb, ('device', 'recovery'), 240, 'Fire OS on adb') == 'recovery':
        # A unit whose U-Boot boots slot B without a button comes back to TWRP from a plain reboot.
        BOOT['default'] = 'techo5'
        prompt("It came back in TWRP: this unit boots slot B without a button. Unplug the Dot's power, hold "
               'Volume-Up, plug it back in and keep holding about 10 s (Fire OS)')
        wait_state(adb, ('device',), 240, 'Fire OS on adb')
    adb.root()


def root_shell(adb):
    """adb as root on the unit: keyless root adb is firebreak's slot A, and TWRP's shell is root."""
    if adb.sh('id -u') != '0':
        adb.root()
    return adb.sh('id -u') == '0'


def prerequisites_8349(unit):
    vols = {name: n for n, name, _ in unit.volumes()}
    out = {}
    for name, (length, want) in PREREQUISITES.items():
        out[name] = name in vols and unit.sha256('/dev/ubi0_%d' % vols[name], length) == want
    return out


@contextlib.contextmanager
def uninterrupted(adb):
    """A write to the unit that a Ctrl-C must not cut short: a BL2 copy or boot_b half written leaves a
    unit that may not start. SIGINT is ignored here, as around firebreak, and adb inherits that (an
    ignored signal stays ignored across exec); adb reads no terminal (stdin from /dev/null), and on
    Windows runs in a process group of its own, out of the console's Ctrl-C. All put back after, however
    the write ended."""
    try:
        sigint = signal.signal(signal.SIGINT, signal.SIG_IGN)
    except ValueError:  # not the main thread, where no Ctrl-C is delivered anyway
        sigint = None
    stdin, spawn = getattr(adb, 'stdin', None), getattr(adb, 'spawn', {})
    adb.stdin = subprocess.DEVNULL
    adb.spawn = dict(spawn, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == 'nt' else spawn
    try:
        yield
    finally:
        adb.stdin, adb.spawn = stdin, spawn
        if sigint is not None:
            signal.signal(signal.SIGINT, sigint)


def flash_brhgptlk(unit, image, dry_run):
    """The four copies of the 8349 BL2, from TWRP: each is skipped when it already holds it, written with
    flash_image otherwise, and read back over the image's length."""
    have = {}
    for name in BRHGPTLK:
        have[name] = unit.checked('dump_image %s %s/bl2 >/dev/null 2>&1 && %s head -c %d %s/bl2 | %s sha256sum; rm -f %s/bl2'
                                  % (name, unit.stage, unit.bb, BRHGPTLK_LEN, unit.stage, unit.bb, unit.stage), name).split(' ')[0]
    todo = [n for n in BRHGPTLK if have[n] != BRHGPTLK_SHA256]
    if not todo:
        note('all four brhgptlk copies hold 8349\'s BL2')
        return
    note('brhgptlk to write: %s' % ', '.join(todo))
    if dry_run:
        return
    unit.adb.push(image, unit.stage + '/brhgptlk.img')
    if unit.sha256(unit.stage + '/brhgptlk.img') != BRHGPTLK_SHA256:
        fail('the brhgptlk image pushed to the unit differs; nothing written')
    note('writing the BL2 copies: Ctrl-C is ignored until they are written and read back')
    with uninterrupted(unit.adb):
        for name in todo:
            unit.sh('flash_image %s %s/brhgptlk.img' % (name, unit.stage))
            back = unit.checked('dump_image %s %s/bl2 >/dev/null 2>&1 && %s head -c %d %s/bl2 | %s sha256sum; rm -f %s/bl2'
                                % (name, unit.stage, unit.bb, BRHGPTLK_LEN, unit.stage, unit.bb, unit.stage), name).split(' ')[0]
            if back != BRHGPTLK_SHA256:
                fail('%s reads back %s, not 8349\'s BL2. Do not power the unit off; run the installer again from TWRP.' % (name, back))
            note('%s written and read back' % name)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 allow_abbrev=False)  # a cut-short --accept-8349 must not count as consent
    ap.add_argument('--serial', help="the unit's USB serial (adb devices, or fastboot devices with the action button held)")
    ap.add_argument('--unit', help="the unit's folder: bundle/, stock-8349-parts/, builds/ (default ../cannoli-<serial>)")
    ap.add_argument('--bundle', help="firebreak's bundle for this unit (default <unit>/bundle)")
    ap.add_argument('--firebreak', default=os.environ.get('FIREBREAK') or os.path.join(os.path.dirname(repo_root()), 'firebreak'),
                    help='a firebreak checkout with the cannoli route (default ../firebreak; uvx from a pinned commit when missing)')
    ap.add_argument('--ota-parts', help='the unpacked 8349 OTA, for a unit on an older build (default <unit>/stock-8349-parts)')
    ap.add_argument('--ota', help='the 8349 OTA itself (%s), to check its MD5' % OTA_NAME)
    ap.add_argument('--accept-efuse', action='store_true', help="answer the one-way 8349 upgrade's question with yes")
    ap.add_argument('--ubiblock', default=os.path.join(repo_root(), 'bin', 'ubiblock'),
                    help="cmd/ubiblock built for the unit, to read slot A's Fire OS build from TWRP (default bin/ubiblock)")
    ap.add_argument('--accept-8349', action='store_true',
                    help="where the unit's build can't be read before firebreak's unlock (adb unauthorized or "
                         "offline), accept that the unlock puts Fire OS 8349 in slot A whatever the unit runs "
                         "(an 8888 unit is taken back to 8349); the same as typing 8349 when asked")
    ap.add_argument('--accept-bl2', action='store_true',
                    help="answer the question before a rooted 8349 unit's brhgptlk copies are written with yes")
    ap.add_argument('--drop-slot-b', action='store_true',
                    help='answer the question before an earlier slot b is removed to make room with yes')
    ap.add_argument('--rootfs', help="build-dot-rootfs.py --board cannoli's tarball (default build/techo5-cannoli-rootfs.tar.gz)")
    ap.add_argument('--rescue-only', action='store_true', help='no root filesystem: slot B boots the rescue environment')
    ap.add_argument('--hwfixup', help="cannoli_hwfixup.ko (default: the root filesystem's, else build/cannoli-hwfixup/, "
                    'else <unit>/builds/); a real run stops without one, or with one that does not fit the unit\'s kernel')
    ap.add_argument('--no-hwfixup', action='store_true',
                    help='build slot B without cannoli_hwfixup.ko: it boots with no speaker, microphones, wake word '
                         'or LED ring (#132)')
    ap.add_argument('--hwfixup-args', default='',
                    help="the module's parameters at boot, e.g. ring=/soc/i2c@10019100/lp5036@31 (#780)")
    ap.add_argument('--wpa-supplicant',
                    help='patched wpa_supplicant for the rescue environment (default: /sbin/wpa_supplicant from '
                         'the root filesystem, else build/wpa_supplicant/wpa_supplicant)')
    ap.add_argument('--no-bluetooth', action='store_true', help='leave out the Bluetooth payload')
    ap.add_argument('--name', help='the name Home Assistant shows (asked for when missing)')
    ap.add_argument('--key-file', help='where the Home Assistant key is kept (default backups/<serial>/home-assistant.key)')
    ap.add_argument('--wifi', '--wifi-ssid', dest='wifi_ssid', help="a Wi-Fi network instead of the one Fire OS saved")
    ap.add_argument('--wifi-passphrase-file', help='a file holding the --wifi passphrase')
    ap.add_argument('--wifi-from', metavar='ADDRESS', help=WIFI_FROM_HELP)
    ap.add_argument('--ssh-key', help='an SSH public key allowed to log in as root')
    ap.add_argument('--wake-words', default='okay_nabu,hey_jarvis,hey_mycroft,alexa,' + ','.join(dot.EXTRA_MODELS))
    ap.add_argument('--for-someone-else', action='store_true',
                    help='a gift install: no Wi-Fi, name or key is asked for or written; the Dot starts its own setup '
                    '(Improv over Bluetooth) when it first boots slot B')
    ap.add_argument('--dry-run', action='store_true', help='checks, backups and builds; write nothing to the unit')
    ap.add_argument('--backups', default=default_dir('TECHO5_BACKUPS', 'backups'))
    ap.add_argument('--work', default=default_dir('TECHO5_WORK', 'build'))
    ap.add_argument('--inputs', default=os.environ.get('TECHO5_INPUTS') or os.path.join(repo_root(), 'inputs'))
    ap.add_argument('--adb', default='adb')
    ap.add_argument('--fastboot', default='fastboot')
    a = ap.parse_args()
    # --ssh-key is refused here too: the daemon's first run wipes the state directory's ssh/ the first time
    # it sees the marker, so a key written with it would be gone by the first SSH login.
    check_gift(a, **{'--name': a.name, '--wifi': a.wifi_ssid, '--wifi-from': a.wifi_from,
                     '--wifi-passphrase-file': a.wifi_passphrase_file, '--key-file': a.key_file, '--ssh-key': a.ssh_key})
    take_wifi_from(a, 'wifi_ssid')
    if a.for_someone_else and a.rescue_only:
        fail("--for-someone-else needs the root filesystem: the rescue environment has no setup of its own")
    need(a.adb, 'install the Android platform tools (adb)')
    if not os.path.isdir(a.firebreak or ''):
        a.firebreak = None
    ssh_key = None
    if a.ssh_key:
        if not os.path.isfile(os.path.expanduser(a.ssh_key)):
            fail('nothing at %s' % a.ssh_key)
        with open(os.path.expanduser(a.ssh_key)) as f:
            ssh_key = f.read().strip()
        if not ssh_key.startswith(('ssh-', 'ecdsa-', 'sk-')) or len(ssh_key.split()) < 2:
            fail('%s does not look like an SSH public key' % a.ssh_key)
    if a.name is not None:
        a.name = ask_name(a.name, '')
    busybox = os.path.join(a.inputs, 'busybox.static')
    if not os.path.exists(busybox):
        fail('no %s (tools/fetch-inputs.py in TECHO5): the unit\'s own shell has no sha256sum or head -c' % busybox)

    # ---------------------------------------------------------------------------------------- 1
    if not a.serial:
        units = [u for u in adb_devices(a.adb) if u[1] in ('device', 'recovery', 'unauthorized', 'offline')]
        if len(units) != 1:
            fail('pass --serial: %s' % ('no unit is on adb. A factory unit on the 2022 launch firmware may not show on '
                                        'adb at all: run `uv run firebreak unlock --device cannoli` in a firebreak '
                                        'checkout first (it needs no adb), or pass --serial <serial>. Nothing was written.'
                                        if not units else 'several are: ' + ', '.join(u[0] for u in units)))
        a.serial = units[0][0]
    a.unit = os.path.abspath(a.unit or os.path.join(os.path.dirname(repo_root()), 'cannoli-' + folder_name(a.serial)))
    # Said before anything touches the unit: without the module slot B comes up with no sound card and no ring.
    rootfs = None if a.rescue_only else os.path.abspath(a.rootfs or os.path.join(a.work, 'techo5-cannoli-rootfs.tar.gz'))
    hwfixup = find_hwfixup(a, repo_root(), rootfs)
    if a.wpa_supplicant and not os.path.isfile(a.wpa_supplicant):
        fail('no %s (--wpa-supplicant). Nothing was written.' % a.wpa_supplicant)
    bundle = a.bundle or os.path.join(a.unit, 'bundle')
    if a.bundle:
        check_bundle(a.bundle, a.serial)
    ota_parts = a.ota_parts or os.path.join(a.unit, 'stock-8349-parts')
    adb = Adb(a.serial, a.adb)
    step('device %s' % a.serial)
    adb_state = adb.state()
    # Stock Fire OS's adb is secure, and with no screen there is no accepting this computer's key: a stock
    # unit in setup mode lists as unauthorized (or offline, while it decides), and get-state says nothing.
    listed = dict((u[0], u[1]) for u in adb_devices(a.adb)).get(a.serial, '')
    locked = adb_state not in ('device', 'recovery') and listed in ('unauthorized', 'offline')
    if locked:
        note('adb lists it as %s: stock Fire OS, whose adb takes no key without a screen to accept it. Its build '
             'cannot be read over adb, so firebreak unlocks it first (its BL2 and fastboot path needs no adb) and the '
             'build is read from the rooted slot A afterwards.' % listed)
    elif adb_state not in ('device', 'recovery'):
        fb = Fastboot(a.serial, a.fastboot)
        if os.path.exists(a.fastboot) or __import__('shutil').which(a.fastboot):
            if fb.present():
                fail('%s is in the RAM fastboot (action button held at power-on). Its Fire OS build cannot be read '
                     'there. Unplug the power and plug it back in without a button, let it start (stock: orange '
                     'ring; rooted: blue), and run this again.' % a.serial)
        # A factory unit on the 2022 launch firmware may not list at all, not even unauthorized: only its
        # preloader (0e8d:2000) shows for a moment at power-on (D#610). firebreak's unlock needs no adb.
        unlock = firebreak_cmd(a.firebreak, 'unlock', '--device', BOARD)
        run = ("run firebreak's unlock yourself, which needs no adb:\n   ANDROID_SERIAL=%s %s\n"
               % (a.serial, ' '.join('"%s"' % c if ' ' in c else c for c in unlock)))
        fail('adb does not see %s (state %r). With D+, D- and GND soldered to USB (plugged into a port on the '
             'computer rather than a hub) and the 15 V adapter in, a rooted unit shows on adb, and most stock ones '
             'do. A factory unit on the 2022 launch firmware may not show at all, only its preloader (0e8d:2000) for '
             'a moment at power-on. For one of those, %sThat unlock puts Fire OS 8349 in slot A whatever the unit '
             'runs: a unit on NS65751/8888 that should keep it is rooted with firebreak\'s own route instead (%s). '
             'Once firebreak finishes rooting Fire OS in slot A, run this installer again. Otherwise, nothing on USB at all means the solder joints, a USB hub in between, '
             'or the preloader fallback (Volume-Up and action held for about 30 s). Nothing was written.'
             % (a.serial, adb_state, run, FIREBREAK_8888_GUIDE))
    twrp = adb_state == 'recovery'
    stage = '/tmp/techo5' if twrp else '/data/local/tmp/techo5'
    unit = Unit(adb, stage)
    if locked:
        props, state = {}, 'stock'
    else:
        if not twrp:
            root_shell(adb)
        uid = adb.sh('id -u')
        props = unit.props()
        check_cannoli(a.serial, props)
        port = adb.sh('[ -e /data/local/hassmic ] && echo yes') == 'yes'
        state = classify(adb_state, props, uid, port)
    if state == 'rooted-keyed':
        fail('%s runs an older rooted port whose adb is not keyless: run `uv run firebreak unlock --device %s` '
             'to put keyless root adb in slot A, then run this again.' % (a.serial, BOARD))
    note({'stock': 'stock Fire OS, not rooted (setup mode)', 'rooted': 'rooted Fire OS in slot A (firebreak)',
          'twrp': 'TWRP in slot B'}[state])

    # ---------------------------------------------------------------------------------------- 2
    if locked:
        # 'unread': gated after the unlock, from the rooted slot A.
        verdict = 'unread'
    elif state == 'twrp':
        unit.setup_busybox(busybox)
        pre = prerequisites_8349(unit)
        note('8349 TEE, SCP and MCUPM: %s' % ', '.join('%s %s' % (k, 'yes' if v else 'no') for k, v in sorted(pre.items())))
        if all(pre.values()):
            verdict = 'ok'
        else:
            # A TEE that isn't 8349's may be older, which the upgrade is for, or newer than any build here,
            # which the upgrade would take back (8888's is 8349's, so an 8888 unit passes above). TWRP's
            # getprop answers for TWRP, so the build is read from slot A's system_a, and the upgrade is
            # offered only for a build it names as older.
            build, number = build_of(system_a_props(unit, a.ubiblock))
            verdict = gate(build, number)
            note('system_a: %s' % build_text(build, number))
            if verdict == 'ok':
                fail('%s\'s system_a says %s but its protected volumes are not 8349\'s (%s); nothing was written'
                     % (a.serial, build_text(build, number), ', '.join(k for k, v in pre.items() if not v)))
            if verdict == 'unknown':
                fail('%s\'s TEE is not 8349\'s, and the Fire OS build in its system_a cannot be read (is %s cmd/ubiblock '
                     'built for the unit? building.md). The build may be older than %s, or newer, and the upgrade would '
                     'take a newer TEE back. Nothing was written.' % (a.serial, a.ubiblock, TARGET_NAME))
    else:
        build, number = build_of(props)
        verdict = gate(build, number)
        note('%s, slot %s' % (build_text(build, number), props.get('ro.boot.slot_suffix') or '?'))
        if BOARD == 'cheesecake' and (state == 'stock' or verdict == 'upgrade'):
            cheesecake_first(a.serial, build_text(build, number))
        if state == 'stock' and verdict == 'upgrade':
            # An older build may already carry 8349's TEE, SCP and MCUPM (6574.1/8149 and 8138 have), which
            # stock adb can't read. firebreak's unlock checks them: it roots such a unit with no upgrade.
            verdict = 'older'
        if state == 'stock' and accepted(build, number) not in (None, TARGET_BUILD):
            # The firebreak unlock this installer runs (FIREBREAK_PIN) writes 8349's boot image and a rooted
            # 8349 system into slot A whatever the unit runs. An 8888 unit stops here with nothing written; once
            # rooted where it stands by firebreak's own route, it comes back as a rooted unit and keeps 8888.
            fail('%s runs %s. The firebreak unlock this installer runs would put Fire OS %s in slot A, over this '
                 'build\'s boot image and system. To keep %s, root the unit first with firebreak\'s own route: its '
                 'cannoli guide (%s) says which builds that route roots and how. Then run this installer again; on '
                 'a rooted unit it runs no unlock and keeps the build slot A has. Nothing was written.'
                 % (a.serial, build_text(build, number), TARGET_NAME, FIRE_OS_BUILDS[accepted(build, number)][0],
                    FIREBREAK_8888_GUIDE))
        if state == 'rooted':
            unit.setup_busybox(busybox)
            pre = prerequisites_8349(unit)
            if verdict == 'ok' and not all(pre.values()):
                fail('%s says %s but its protected volumes are not 8349\'s (%s); nothing was written'
                     % (a.serial, build_text(build, number), ', '.join(k for k, v in pre.items() if not v)))
    if verdict == 'newer':
        fail('%s runs a Fire OS newer than %s that TECHO5 does not take: its slot B is built for %s only, '
             'whose kernels and stock boot FITs it knows. Nothing was written. For which builds firebreak\'s '
             'unlock works on, see its cannoli guide (%s). Keep the unit off Wi-Fi so it takes no further update.'
             % (a.serial, TARGET_NAME, ACCEPTED_NAMES, FIREBREAK_GUIDE))
    if verdict == 'unknown':
        fail('the Fire OS build of %s cannot be read (%s); nothing was written' % (a.serial, props))
    if verdict == 'upgrade':
        if BOARD == 'cheesecake':
            cheesecake_first(a.serial, build_text(build, number))
        ask_upgrade(a)
    if verdict == 'unread':
        ask_8349(a)

    # ---------------------------------------------------------------------------------------- 3
    if state == 'stock' or verdict == 'upgrade':
        step('unlock with firebreak')
        unlock = ['unlock', '--device', 'cannoli']
        run_firebreak(a, unlock, a.dry_run, serial=a.serial)
        if verdict == 'older' and a.dry_run:
            note('if firebreak finds a TEE older than 8349\'s, the one-way upgrade to %s follows, after asking'
                 % TARGET_NAME)
        if a.dry_run:
            print('\nDry run: checks done; the unit is not rooted yet, so its volumes cannot be read for the backup '
                  'and the build. Nothing was written.')
            return
    if state != 'rooted' or verdict == 'upgrade':
        if a.dry_run:
            print('\nDry run from TWRP: checks done. Boot Fire OS (slot A, no button) and run it again for the '
                  'backups and the build. Nothing was written.')
            return
        to_fireos(adb)
        unit = Unit(adb, '/data/local/tmp/techo5')
        if not root_shell(adb):
            fail('Fire OS came up without root adb: slot A is not firebreak\'s rooted Fire OS. Run '
                 '`firebreak unlock --device %s` (docs/install-cannoli.md), then this again.' % BOARD)
        unit.setup_busybox(busybox)
        props = unit.props()
        # The unit firebreak unlocked is read again: what adb shows now is what slot B is written for.
        check_cannoli(a.serial, props)
        if gate(*build_of(props)) != 'ok' or not all(prerequisites_8349(unit).values()):
            fail('%s still does not run %s; nothing more was written' % (a.serial, ACCEPTED_NAMES))
        state = 'rooted'
    if props.get('ro.boot.slot_suffix') not in ('_a', ''):
        fail('Fire OS runs from slot %r; slot B is written from slot A' % props.get('ro.boot.slot_suffix'))
    flash_brhgptlk_needed = None

    # ---------------------------------------------------------------------------------------- 4
    root = os.path.join(a.backups, folder_name(a.serial))
    m0 = os.path.join(root, 'm0')
    step('backups to %s' % m0)
    read_boot_default(unit)
    files = back_up(unit, m0, True)
    for name in ('boot_a', 'uboot_b', 'boot_b'):
        if name not in files:
            fail('the unit has no %s volume' % name)
    with open(files['boot_a'], 'rb') as f:
        check_boot_a(fit_image(f.read()), *build_of(props))
    need_hwfixup(a, hwfixup, m0)
    builds = os.path.join(root, 'builds')
    os.makedirs(builds, exist_ok=True)
    hwfixup = fitting_hwfixup(hwfixup, rootfs, builds, files['boot_a'], m0)
    bl2 = {}
    for name in BRHGPTLK:
        with open(files[name], 'rb') as f:
            bl2[name] = hashlib.sha256(f.read()[:BRHGPTLK_LEN]).hexdigest() == BRHGPTLK_SHA256
    # The way back to TWRP: the first boot_b backup that is not ours.
    twrp_copy = os.path.join(root, 'twrp-boot_b.img')
    with open(files['boot_b'], 'rb') as f:
        boot_b = fit_image(f.read())
    if not boot_b:
        fail('boot_b holds no FIT; nothing was written')
    if is_techo5_fit(boot_b):
        note('boot_b already holds a TECHO5 image')
        twrp_src = first_file(os.path.join(bundle, 'boot_b.img'),
                              os.path.join(firebreak_cache(), BOARD + '-made', 'boot_b.img'))
        if not os.path.exists(twrp_copy) and twrp_src:
            with open(twrp_src, 'rb') as f:
                write_bytes(twrp_copy, f.read())
    elif not os.path.exists(twrp_copy):
        write_bytes(twrp_copy, boot_b)
    if os.path.exists(twrp_copy):
        note('TWRP, the way back to slot B recovery: %s' % twrp_copy)
    else:
        note('no copy of TWRP to go back with (%s)' % os.path.join(firebreak_cache(), BOARD + '-made', 'boot_b.img'))
    techo5_in_b = is_techo5_fit(boot_b)
    bl2_image = (first_file(os.path.join(ota_parts, 'brhgptlk_0.img'),
                            os.path.join(firebreak_cache(), BOARD + '-parts', 'brhgptlk.img'),
                            os.path.join(firebreak_cache(), BOARD + '-parts', 'brhgptlk_0.img'))
                 or os.path.join(ota_parts, 'brhgptlk_0.img'))
    if not all(bl2.values()):
        flash_brhgptlk_needed = [n for n, ok in bl2.items() if not ok]
        # Everything the BL2 step needs is checked before the question: 8349's image, and TWRP to write it
        # from (a reinstall over TECHO5 puts the TWRP copy back in boot_b first).
        check_bl2_image(bl2_image)
        if techo5_in_b and not os.path.exists(twrp_copy):
            fail('brhgptlk is written from TWRP, but boot_b holds TECHO5 and there is no copy of TWRP (%s) to put '
                 'back first. Nothing was written.' % twrp_copy)
        lines = ['brhgptlk still holds the launch BL2 (%s): under Fire OS 8349 the ring stays dark.'
                 % ', '.join(flash_brhgptlk_needed),
                 "The install writes 8349's BL2 to them from TWRP before slot B is written, each read back.",
                 'A BL2 is the first thing the unit boots: a copy left bad by a power cut while it is written can',
                 'stop it starting.']
        if techo5_in_b:
            lines.append('boot_b holds TECHO5 now, so TWRP goes back into it first.')
        if a.dry_run:
            for line in lines:
                note(line)
        else:
            confirm(a.accept_bl2, lines, 'BL2')

    # ---------------------------------------------------------------------------------------- 5
    step("this unit's slot-B image")
    if rootfs:
        if not os.path.exists(rootfs):
            if not a.dry_run:
                fail('no root filesystem at %s; build it, pass --rootfs, or --rescue-only for the rescue environment' % rootfs)
            note('no root filesystem at %s yet (a real run needs it, or --rescue-only)' % rootfs)
            rootfs = None
        else:
            err = push.board_error(rootfs)
            if err:
                fail(err + '. Nothing was written.')
            note('root filesystem %s, %d bytes: %s' % (rootfs, os.path.getsize(rootfs), push.rootfs_release(rootfs)))
    wpa = rescue_wpa_supplicant(a, rootfs, builds)
    image = os.path.join(builds, 'techo5-cannoli-boot_b.img')
    cmd = [sys.executable, os.path.join(HERE, 'linux', 'build-cannoli-image.py'), '--unit', root, '--inputs', a.inputs,
           '--boot', files['boot_a'], '--uboot', files['uboot_b'], '-o', image, '--board', BOARD]
    if wpa:
        cmd += ['--wpa-supplicant', wpa]
    if hwfixup:
        cmd += ['--hwfixup', hwfixup]
        hwfixup_args = a.hwfixup_args or (read_cheesecake_hwfixup(adb) if BOARD == 'cheesecake' else '')
        if hwfixup_args:
            cmd += ['--hwfixup-args', hwfixup_args]
    else:
        # build-cannoli-image.py would take build/cannoli-hwfixup/ by itself: point it at nothing.
        cmd += ['--hwfixup', os.path.join(builds, 'no-hwfixup.ko')]
    run_tool(cmd, 'the slot-B image')
    with open(image, 'rb') as f:
        if not is_techo5_fit(f.read()):
            fail('%s is not a TECHO5 slot-B image' % image)
    bt = None
    if not a.no_bluetooth:
        bt = os.path.join(builds, 'techo5-cannoli-bt.tar.gz')
        need_bt = [os.path.join(repo_root(), 'build', 'cannoli-bt-modules', 'load-order'),
                   os.path.join(repo_root(), 'build', 'btbridge', 'btbridge'), os.path.join(a.inputs, 'apks-bt-dot')]
        missing = [p for p in need_bt if not os.path.exists(p)]
        if missing:
            note('no Bluetooth payload: %s missing (docs/building.md, Bluetooth); --no-bluetooth silences this'
                 % ', '.join(missing))
            bt = None
        else:
            run_tool([sys.executable, os.path.join(HERE, 'linux', 'build-cannoli-bt-payload.py'), '--unit', root,
                      '--inputs', a.inputs, '-o', bt], 'the Bluetooth payload')

    # ---------------------------------------------------------------------------------------- 6
    step('Wi-Fi and Home Assistant identity')
    wifi_conf, name, psk, shown, key_file = identity(a, adb, root)
    models = None
    have_models = int(adb.sh('ls %s/models/*.tflite 2>/dev/null | wc -l' % STATE) or 0)
    if have_models == 0:
        models = fetch_models(a.work, a.wake_words)
    else:
        note('%d wake word models already on the unit' % have_models)

    if a.dry_run:
        print('\nDry run: checks, backups and builds done; nothing written to %s.' % a.serial)
        print('  backup:          %s' % m0)
        print('  slot-B image:    %s' % image)
        print('  hwfixup:         %s' % (hwfixup or ('none (--no-hwfixup)' if a.no_hwfixup else
                                                   'none yet: a real run needs it (--rootfs with a release that has it)')))
        print('  Bluetooth:       %s' % (bt or 'none'))
        print('  root filesystem: %s' % (rootfs or 'none'))
        if flash_brhgptlk_needed:
            print('  brhgptlk:        %s would be written from TWRP' % ', '.join(flash_brhgptlk_needed))
        return

    # ---------------------------------------------------------------------------------------- 7
    # brhgptlk first, from TWRP, which is in slot B only until boot_b is written; then back to Fire OS.
    if flash_brhgptlk_needed:
        if techo5_in_b:
            step('TWRP back into boot_b, for the BL2')
            write_boot_b(unit, twrp_copy, twrp_copy)
        to_twrp(adb)
        unit = Unit(adb, '/tmp/techo5')
        unit.setup_busybox(busybox)
        step('brhgptlk, the 8349 BL2')
        flash_brhgptlk(unit, bl2_image, False)
        to_fireos(adb)
        unit = Unit(adb, '/data/local/tmp/techo5')
        if not root_shell(adb):
            fail('Fire OS came up without root adb after the BL2; slot B was not written. Run the installer again.')
        unit.setup_busybox(busybox)
        props = unit.props()
        check_cannoli(a.serial, props)
        if props.get('ro.boot.slot_suffix') not in ('_a', ''):
            fail('Fire OS runs from slot %r after the BL2; slot B is written from slot A' % props.get('ro.boot.slot_suffix'))
    stage = unit.stage

    step('boot_b, slot B')
    write_boot_b(unit, image, twrp_copy)

    step('userdata: root filesystem, Bluetooth, identity')
    adb.sh('umask 022; mkdir -p %s %s %s; chmod 700 /data/techo5-store %s %s %s'
           % (STORE, LINUX_DIR, STATE, STORE, LINUX_DIR, STATE))
    if rootfs:
        unpack_rootfs(unit, rootfs, a.work, stage, a.drop_slot_b)
    if bt:
        adb.push(bt, LINUX_DIR + '/bt.tar.gz')
        if unit.sha256(LINUX_DIR + '/bt.tar.gz') != hash_file(bt):
            fail('the Bluetooth payload on the unit differs from %s' % bt)
        note('Bluetooth payload on userdata')
    tmp = os.path.join(a.work, 'provision-' + folder_name(a.serial))
    os.makedirs(tmp, mode=0o700, exist_ok=True)
    # makedirs leaves a folder already there as it was, and the umask can loosen a new one.
    os.chmod(tmp, 0o700)

    def push_text(text, remote, mode='600'):
        push_text_file(adb, tmp, text, remote, mode)

    if ssh_key:
        adb.sh('mkdir -p %s/ssh; chmod 700 %s/ssh' % (STATE, STATE))
        have = adb.sh('cat %s/ssh/authorized_keys 2>/dev/null' % STATE)
        if ssh_key.split()[1] not in have:
            push_text('\n'.join(x for x in (have, ssh_key) if x) + '\n', STATE + '/ssh/authorized_keys')
        note('SSH key set')
    if wifi_conf:
        push_text(wifi_conf, LINUX_DIR + '/wifi.conf')
        note('Wi-Fi network written')
    if name:
        push_text(name, STATE + '/name')
        push_text(psk, STATE + '/psk')
        note("provisioned '%s'" % name)
    if a.for_someone_else:
        # An empty file in the state directory (echod's layout.StateDir): the Dot starts its own setup
        # (first run) and wipes what a giver left the first time it sees it. Nothing of the giver's stays:
        # techo5-net uses a kept wpa_supplicant.conf as it is and falls back to the network Fire OS saved
        # only when there is none, so a configuration with no network goes in.
        adb.sh('rm -f %s/name %s/psk %s/wifi.conf' % (STATE, STATE, LINUX_DIR))
        push_text('', FIRSTRUN_MARKER)
        push_text(EMPTY_WIFI_CONF, LINUX_DIR + '/wpa_supplicant.conf')
        note('first-run marker written; the name, key and any saved network are cleared')
    if models:
        adb.sh('mkdir -p %s/models' % STATE)
        for m in sorted(os.listdir(models)):
            adb.push(os.path.join(models, m), STATE + '/models/' + m)
        adb.sh('chmod 644 %s/models/*' % STATE)
    os.rmdir(tmp)
    adb.sh('rm -rf %s; sync' % stage)

    # ---------------------------------------------------------------------------------------- 8
    step('first boot of slot B')
    print('   %s. Afterwards %s.' % (slot_b_power_on(), fireos_power_on()))
    wait_healthy(a, shown, key_file, rootfs is not None)


def push_text_file(adb, tmp, text, remote, mode='600'):
    """text onto the unit at remote, through a file in tmp that only this user can read (it can be the
    Wi-Fi passphrase or the Home Assistant key) and that is gone after, whether the push worked or not."""
    local = os.path.join(tmp, os.path.basename(remote))
    if os.path.lexists(local):
        os.remove(local)
    fd = os.open(local, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
        adb.push(local, remote)
    finally:
        try:
            os.remove(local)
        except FileNotFoundError:
            pass
    adb.sh('chmod %s %s' % (mode, remote))


def write_boot_b(unit, image, twrp_copy):
    """An image into boot_b from Fire OS with ubiupdatevol, pushed through memory (RAM_STAGE) and read back
    by sha256."""
    vols = dict((nm, (n, b)) for n, nm, b in unit.volumes())
    n, room = vols['boot_b']
    size = os.path.getsize(image)
    if size > room:
        fail('%s is %d bytes; boot_b holds %d' % (image, size, room))
    want = hash_file(image)
    unit.checked('rm -rf %s && mkdir -m 700 %s' % (RAM_STAGE, RAM_STAGE), 'a folder in memory')
    free = unit.checked("%s df -Pk %s | %s tail -n 1 | %s awk '{print $4}'" % (unit.bb, RAM_STAGE, unit.bb, unit.bb),
                        'free memory')
    if not free.isdigit():
        fail('could not read the room in %s (%r); nothing written' % (RAM_STAGE, free))
    if int(free) * 1024 < size + (4 << 20):
        unit.sh('rm -rf %s' % RAM_STAGE)
        fail('%s has %d KB free, too little for the %d-byte image; nothing written' % (RAM_STAGE, int(free), size))
    remote = RAM_STAGE + '/boot_b.img'
    try:
        unit.adb.push(image, remote)
        if unit.sha256(remote) != want:
            fail('the image pushed to the unit differs; nothing written')
        with uninterrupted(unit.adb):
            unit.checked('$(command -v ubiupdatevol || echo /system/vendor/bin/ubiupdatevol) /dev/ubi0_%d %s'
                         % (n, remote), 'ubiupdatevol')
            back = unit.sha256('/dev/ubi0_%d' % n, size)
    finally:
        unit.sh('rm -rf %s' % RAM_STAGE)
    if back != want:
        fail('boot_b reads back %s, not %s. Do not boot slot B. TWRP is at %s: ubiupdatevol /dev/ubi0_%d with it '
             'from Fire OS puts it back.' % (back, want, twrp_copy, n))
    note('written and read back, sha256 %s' % want)


def rootfs_names(rootfs):
    """The paths a root filesystem tarball makes, each once, and the bytes its files hold."""
    names, size = set(), 0
    with tarfile.open(rootfs, 'r:gz') as t:
        for m in t:
            n = m.name[2:] if m.name.startswith('./') else m.name
            n = n.rstrip('/')
            if n and n != '.':
                names.add(n)
                if m.isfile():
                    size += m.size
    return names, size


def split_rootfs(rootfs, out_dir, limit):
    """The tarball as parts that are each a whole tarball of their own, in order, each holding at most
    limit bytes of its files (so at most about that much compressed, as a part is never bigger than what
    it holds). A part goes onto the unit, is checked, unpacked and deleted before the next: userdata
    after a factory reset has about 155 MB free, and the slot alone takes 63 MiB. Hard links name a file
    of an earlier part or their own, which is on disk by then."""
    os.makedirs(out_dir, exist_ok=True)
    for old in os.listdir(out_dir):
        os.remove(os.path.join(out_dir, old))
    parts, out, held = [], None, 0
    with tarfile.open(rootfs, 'r:gz') as src:
        for m in src:
            if out is None or (held and held + m.size > limit):
                if out:
                    out.close()
                path = os.path.join(out_dir, 'part-%03d.tar.gz' % len(parts))
                out = tarfile.open(path, 'w:gz', format=src.format)
                parts.append(path)
                held = 0
            out.addfile(m, src.extractfile(m) if m.isfile() else None)
            held += m.size if m.isfile() else 0
    if out:
        out.close()
    return parts


def unpack_rootfs(unit, rootfs, work, stage, drop_b=False):
    """The root filesystem into the store's slot a, in parts that fit the room userdata has: each pushed,
    checked by sha256 on the unit, unpacked with tar's own exit status and errors read back, and deleted.
    Then SLOT_DONE checks the slot has every path the tarball has, the four init-cannoli boots, and a
    symlink (busybox's tar makes symlinks last, so a tar cut short loses them first).

    The Echo Dot 5th gen's userdata is 179 MB beside Fire OS's own files: two of today's slots fit (about
    55 MB each on UBIFS), but an earlier, larger slot b can leave too little room. Then slot b goes too,
    after asking (drop_b answers for somebody who is not there)."""
    names, size = rootfs_names(rootfs)
    S = STORE
    # An earlier slot a goes first: the room is short. It is marked bad before anything of it goes, so a
    # run cut short here leaves no active slot a that init-cannoli would boot half-written: slotctl falls
    # back to slot b if it is good, or the ramdisk stays in rescue. SLOT_DONE marks it good at the end.
    unit.checked('umask 022 && mkdir -p %s/slots && echo bad > %s/slots/a.state && sync && rm -rf %s/slots/a %s/slots/a.old '
                 '%s/incoming-*.tar.gz && mkdir %s/slots/a' % ((S,) * 6), 'the slot')
    # What the slot takes on UBIFS: its files, and a block for every path; then room for what comes after
    # it (the Bluetooth payload, the wake words).
    slot = size + 4096 * len(names)
    free = userdata_free(unit)
    room = free - slot - SPARE
    if room < MIN_PART and unit.checked('[ -d %s/slots/b ] && echo yes' % S, 'slot b') == 'yes':
        confirm(drop_b, ['userdata has %d MB free; slot a needs about %d MB and %d MB besides.'
                         % (free >> 20, slot >> 20, (SPARE + MIN_PART) >> 20),
                         'The earlier root filesystem in slot b takes the rest, so slot b is removed to make room,',
                         'and with it the way back to that root filesystem.',
                         'Until slot a is whole, slot B boots the rescue environment.'], 'SLOT')
        unit.checked('echo bad > %s/slots/b.state && sync && rm -rf %s/slots/b %s/slots/b.old && rm -f %s/slots/b.state'
                     % ((S,) * 4), 'slot b')
        note('slot b removed for room')
        free = userdata_free(unit)
        room = free - slot - SPARE
    if room < MIN_PART:
        fail('userdata has %d MB free; the slot needs about %d MB and %d MB besides. Nothing of the root filesystem '
             'was written. Free room in Fire OS (or factory-reset it) and run the installer again.'
             % (free >> 20, slot >> 20, (SPARE + MIN_PART) >> 20))
    whole = os.path.getsize(rootfs)
    parts = [rootfs] if whole <= room else split_rootfs(rootfs, os.path.join(work, 'cannoli-rootfs-parts'), room)
    note('unpacking the root filesystem into slot a: %d paths, %d MB, in %d part%s (userdata has %d MB free)'
         % (len(names), size >> 20, len(parts), '' if len(parts) == 1 else 's', free >> 20))
    for i, part in enumerate(parts):
        remote = '%s/incoming-%03d.tar.gz' % (S, i)
        unit.adb.push(part, remote)
        got = unit.sha256(remote)
        if got != hash_file(part):
            unit.sh('rm -f %s' % remote)
            fail('part %d of the root filesystem arrived as %s, not %s (cut short over USB). %s'
                 % (i + 1, got, hash_file(part), dot.CABLE))
        out = unit.checked('umask 022 && %s tar xzf %s -C %s/slots/a 2>%s/tar.err; echo "rc=$?"; %s head -c 2000 %s/tar.err; '
                           'rm -f %s %s/tar.err' % (unit.bb, remote, S, stage, unit.bb, stage, remote, stage), 'tar')
        if not out.startswith('rc=0'):
            fail('unpacking part %d of the root filesystem failed (%s). boot_b is written; run the installer again.'
                 % (i + 1, out))
    script = os.path.join(work, 'techo5-cannoli-slot.sh')
    with open(script, 'w', newline='\n') as f:
        f.write(SLOT_DONE)
    unit.adb.push(script, stage + '/slot-done.sh')
    os.remove(script)
    result = unit.sh('sh %s/slot-done.sh %s %d %s 2>&1' % (stage, S, len(names), unit.bb))
    if not result.startswith('slot a: '):
        fail('the root filesystem is not whole in slot a: %s\nboot_b is written; run the installer again.' % result)
    if len(parts) > 1:
        for part in parts:
            os.remove(part)
    note(result)


def userdata_free(unit):
    """The bytes free on userdata."""
    free = unit.checked("%s df -Pk /data | %s tail -n 1 | %s awk '{print $4}'" % (unit.bb, unit.bb, unit.bb), 'free space')
    if not free.isdigit():
        fail('could not read the free space on userdata (%r)' % free)
    return int(free) * 1024


def identity(a, adb, root):
    """Step 6: the Wi-Fi network and the Home Assistant name and key, as install-dot.py has them. Returns
    (wifi_conf, name, psk, shown, key_file): what to write (None for nothing), and the name and key to
    print at the end. A gift install (--for-someone-else) asks for none of it and writes none of it."""
    if a.for_someone_else:
        note('gift install: no Wi-Fi network, name or Home Assistant key is asked for or written; the new '
             'owner gives it a network over Bluetooth (Improv) and their Home Assistant adds it')
        return None, None, None, None, None
    wifi_conf = None
    saved = adb.sh('sed -n "s/^[ \\t]*ssid=//p" /data/misc/wifi/wpa_supplicant.conf 2>/dev/null | head -1')
    own_wifi = adb.sh('test -s %s/wifi.conf && echo yes' % LINUX_DIR) == 'yes'
    if saved and not own_wifi and not a.wifi_ssid and interactive():
        if input('   Fire OS has the Wi-Fi network %s saved. Join it? [Y/n]: ' % saved).strip().lower() in ('n', 'no'):
            saved = ''
    if a.wifi_ssid or (not saved and not own_wifi):
        ssid = a.wifi_ssid
        if not ssid:
            if not interactive():
                fail('%s has no saved Wi-Fi network: pass --wifi, or --for-someone-else to leave the network to '
                     'Improv over Bluetooth' % a.serial)
            ssid = ask('Wi-Fi network name')
        if a.wifi_copied:
            wifi_conf = a.wifi_copied
        elif a.wifi_passphrase_file:
            with open(a.wifi_passphrase_file, encoding='utf-8-sig') as f:
                wifi_conf = techo5_wifi_conf(ssid, f.read().rstrip('\r\n'))
        else:
            wifi_conf = ask_wifi(ssid)
        note("will join '%s'" % ssid)
    elif own_wifi:
        note('Wi-Fi network set on the unit before; keeping it')
    else:
        note('saved Wi-Fi network %s (the one Fire OS saved)' % saved)
    have_name = adb.sh('cat %s/name 2>/dev/null' % STATE)
    have_key = adb.sh('cat %s/psk 2>/dev/null' % STATE)
    key_file = a.key_file or os.path.join(root, 'home-assistant.key')
    name, psk = None, None
    if have_name and valid_api_key(have_key):
        note("keeping '%s' and its key: Home Assistant sees the same device" % have_name)
        if not os.path.exists(key_file):
            write_private(key_file, have_key)
        shown = (have_name, have_key)
    else:
        name = ask_name(a.name, 'Echo Dot 5')
        if os.path.exists(key_file):
            with open(key_file) as f:
                psk = f.read().strip()
            if not valid_api_key(psk):
                fail('the key in %s is not 32 bytes of base64' % key_file)
        else:
            psk = new_api_key()
            write_private(key_file, psk)
            note('new key written to %s' % key_file)
        note("will provision '%s'" % name)
        shown = (name, psk)
    return wifi_conf, name, psk, shown, key_file


def write_bytes(path, data):
    tmp = path + '.partial'
    with open(tmp, 'wb') as f:
        f.write(data)
    os.replace(tmp, path)


HWFIXUP = 'cannoli_hwfixup.ko'
# Where the root filesystem carries it (build-dot-rootfs.py --board cannoli). Slot B's ramdisk loads its own copy.
ROOTFS_HWFIXUP = 'usr/lib/techo5/modules/' + HWFIXUP
# find_hwfixup()'s answer for the root filesystem's: taken out of it once the backup is there to check it with.
FROM_ROOTFS = object()

HWFIXUP_MISSING = ('without it slot B boots with no speaker, microphones, wake word or LED ring (#132). Releases after '
                   'dot-v1.0.119 carry it in techo5-cannoli-rootfs-<version>.tar.gz: give that with --rootfs, or your '
                   'own with --hwfixup <file> (tools/linux/build-cannoli-hwfixup.sh, docs/building.md, "Kernel modules")')


def rootfs_hwfixup(rootfs):
    """The root filesystem's cannoli_hwfixup.ko, or None when it carries none, as releases up to dot-v1.0.119."""
    data = None
    try:
        with tarfile.open(rootfs, 'r:gz') as t:
            for m in t:  # the last entry of a name is the one an unpack leaves
                if (m.name[2:] if m.name.startswith('./') else m.name) == ROOTFS_HWFIXUP:
                    data = t.extractfile(m).read() if m.isfile() else None
    except (tarfile.TarError, EOFError, OSError, zlib.error) as e:
        fail('%s is not a readable tarball (%s): download it again. Nothing was written.' % (rootfs, e))
    return data


def find_hwfixup(a, repo, rootfs=None):
    """The cannoli_hwfixup.ko slot B is built with: --hwfixup, else the root filesystem's (FROM_ROOTFS), else
    build/cannoli-hwfixup/, else <unit>/builds/; None with --no-hwfixup or when there is none (said here;
    need_hwfixup() stops a real run). Without the module U-Boot's disabled nodes stay disabled on a slot-B
    boot: no sound card and no LED ring. build-cannoli-image.py takes an image without it with only a note."""
    if a.hwfixup and a.no_hwfixup:
        fail('--hwfixup and --no-hwfixup cannot go together. Nothing was written.')
    if a.no_hwfixup and a.hwfixup_args:
        fail('--hwfixup-args is for cannoli_hwfixup.ko, and --no-hwfixup leaves it out: give one or the other. '
             'Nothing was written.')
    if a.hwfixup:
        if not os.path.isfile(a.hwfixup):
            fail('no %s (--hwfixup). Nothing was written.' % a.hwfixup)
        return a.hwfixup
    if a.no_hwfixup:
        note('--no-hwfixup: slot B is built without cannoli_hwfixup.ko, so it has no speaker, microphones, wake '
             'word or LED ring')
        return None
    if rootfs and os.path.isfile(rootfs) and rootfs_hwfixup(rootfs) is not None:
        return FROM_ROOTFS
    places = (os.path.join(repo, 'build', 'cannoli-hwfixup', HWFIXUP), os.path.join(a.unit, 'builds', HWFIXUP))
    found = first_file(*places)
    if not found:
        note('no cannoli_hwfixup.ko (%s): %s. %s' % (
            ' or '.join(places), HWFIXUP_MISSING,
            'This dry run goes on without it.' if a.dry_run else
            'This run stops once the backup is taken, before slot B is built or anything is written to it.'))
    return found


def need_hwfixup(a, hwfixup, m0):
    """A real run stops here without the module, unless --no-hwfixup: before slot B is built, the BL2 question
    or anything written for TECHO5."""
    if hwfixup or a.no_hwfixup or a.dry_run:
        return
    fail('no cannoli_hwfixup.ko: %s. A build of your own is made from the backup, in %s now. --no-hwfixup installs '
         'without it anyway. Slot B was not written.' % (HWFIXUP_MISSING, m0))


def fitting_hwfixup(hwfixup, rootfs, out, boot_a, m0):
    """The module's file, once it is known to load on this unit's own kernel (boot_a and the drivers in m0, both
    just backed up): the kernel refuses one with another vermagic or import CRC, and slot B would come up with
    no sound and no LED ring. Stops before slot B is built or written; None when there is no module."""
    if not hwfixup:
        return None
    what = hwfixup
    if hwfixup is FROM_ROOTFS:
        # Not builds/cannoli_hwfixup.ko: update-boot.py takes that one for a build of the owner's.
        hwfixup = os.path.join(out, 'cannoli_hwfixup.from-rootfs.ko')
        write_bytes(hwfixup, rootfs_hwfixup(rootfs))
        what = "the root filesystem's"
    try:
        n = cannoli_module.check(hwfixup, boot_a, cannoli_module.stock_modules(os.path.join(m0, 'modules')), 'cannoli_hwfixup')
    except cannoli_module.Mismatch as e:
        fail("cannoli_hwfixup.ko does not fit this Dot's kernel, so slot B would have no sound and no LED ring: %s. "
             'Slot B was not written. Open an issue with this message, or build the module for this Dot '
             '(docs/building.md, "Kernel modules") and pass it with --hwfixup.' % e)
    note("cannoli_hwfixup.ko: %s (%s), and all %d of its symbol checks match this Dot's kernel"
         % (what, hash_file(hwfixup)[:16], n))
    return hwfixup


def rescue_wpa_supplicant(a, rootfs, out):
    """The wpa_supplicant slot B's rescue gets: --wpa-supplicant's, else the root filesystem's
    /sbin/wpa_supplicant, else None (which leaves build-cannoli-image.py's default
    build/wpa_supplicant/wpa_supplicant, for --rescue-only or a dry run with no root filesystem yet)."""
    if a.wpa_supplicant:
        if not os.path.isfile(a.wpa_supplicant):
            fail('no %s (--wpa-supplicant). Nothing was written.' % a.wpa_supplicant)
        note('wpa_supplicant for the rescue: %s' % a.wpa_supplicant)
        return os.path.abspath(a.wpa_supplicant)
    if rootfs:
        board = 'Echo Dot 5th gen with clock' if BOARD == 'cheesecake' else 'Echo Dot 5th gen'
        path = rootfs_wpa_supplicant(rootfs, os.path.join(out, 'wpa_supplicant'), board)
        note("wpa_supplicant for the rescue: the root filesystem's (%s)" % hash_file(path)[:16])
        return path
    return None


def first_file(*paths):
    for p in paths:
        if os.path.exists(p):
            return p
    return None


def run_tool(cmd, what):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = r.stdout.decode('utf-8', 'replace').strip()
    for line in out.splitlines():
        if line.strip() and not line.startswith(('write it', '  adb', 'then power', 'copy it', '  cmd', '  ssh')):
            note(line)
    if r.returncode != 0:
        fail('building %s failed' % what)


def fetch_models(work, wake_words):
    models = os.path.join(work, 'models')
    os.makedirs(models, exist_ok=True)
    words = [w.strip() for w in wake_words.split(',') if w.strip()]
    for w in words:
        if '%s.tflite' % w not in dot.MODEL_SHA256:
            fail("no wake word model '%s' is pinned" % w)
        tf, js = os.path.join(models, w + '.tflite'), os.path.join(models, w + '.json')
        if w in dot.EXTRA_MODELS:
            path, phrase = dot.EXTRA_MODELS[w]
            download_checked('%s/%s' % (dot.EXTRA_MODELS_REPO, path), tf, dot.MODEL_SHA256[w + '.tflite'])
            if not os.path.exists(js):
                with open(js, 'w') as f:
                    json.dump({'wake_word': phrase, 'model': w + '.tflite', 'trained_languages': ['en']}, f, indent=2)
        else:
            for ext, out in (('json', js), ('tflite', tf)):
                download_checked('%s/%s.%s' % (dot.MODELS_REPO, w, ext), out, dot.MODEL_SHA256['%s.%s' % (w, ext)])
    keep_models = {'%s.%s' % (w, ext) for w in words for ext in ('tflite', 'json')}
    for stale in os.listdir(models):
        if stale not in keep_models and stale.endswith(('.tflite', '.json')):
            os.remove(os.path.join(models, stale))
    note('wake word models: %s' % ', '.join(words))
    return models


def boot_verdict(kv, with_rootfs):
    """What the console's answers say: 'healthy' (a slot booted and its boot.sh reset the try count to
    "0 healthy" once echod stayed up), 'rescue' (the ramdisk, no slot), 'booting', or '' for no answer.
    Without a root filesystem, the rescue with an address is as far as it goes."""
    if not kv:
        return ''
    slot = kv.get('slot', '').strip()
    if slot:
        return 'healthy' if kv.get('tries', '').strip().startswith('0 healthy') else 'booting'
    if not with_rootfs and kv.get('ip', '').strip():
        return 'healthy'
    return 'rescue' if 'rescue' in kv.get('release', '') else 'booting'


def wait_healthy(a, shown, key_file, with_rootfs):
    """The unit on its USB console (the ACM gadget init-cannoli and the slot's boot.sh both make, under
    its serial): a slot booted and healthy, on Wi-Fi, and Home Assistant's API port answering."""
    console = Console(a.serial, CONSOLE_TECHO5)
    query = ('echo slot=$(cat /run/techo5/slot 2>/dev/null); echo release=$(cat /etc/techo5-release 2>/dev/null); '
             'echo echod=$(pidof echod); echo tries=$(cat /store/techo5/tries /data/techo5-store/techo5/tries 2>/dev/null | head -1); '
             "echo ip=$(ip -4 addr show wlan0 2>/dev/null | sed -n 's/.*inet \\([0-9.]*\\).*/\\1/p' | head -1)")
    start, said, kv, verdict = time.time(), '', {}, ''
    while time.time() < start + 15 * 60:
        out = console.run(query, 8)
        if out:
            kv = dict(re.findall(r'^(\w+)=(.*)$', out, re.M))
            verdict = boot_verdict(kv, with_rootfs)
            now = '%s, slot %s, address %s, echod %s' % (kv.get('release'), kv.get('slot') or 'none',
                                                         kv.get('ip') or 'none yet', 'running' if kv.get('echod') else 'not running')
            if now != said:
                note(now)
                said = now
            if verdict == 'healthy':
                break
        elif time.time() - start > 60 and int(time.time() - start) % 30 < 5:
            h = console.waiting_hint()
            if h:
                note(h)
        time.sleep(5)
    ip = (kv.get('ip') or '').strip()
    if not ip and shown and dot.node_slug(shown[0]):
        ip = dot.find_on_network(dot.node_slug(shown[0])) or ''
    up = bool(ip) and with_rootfs and dot.api_port_open(ip)
    print()
    if shown:
        print("Home Assistant will discover '%s' as an ESPHome device. When it asks for the encryption key, paste:\n\n"
              "    %s\n\n(also saved in %s)\n" % (shown[0], shown[1], key_file))
    if a.for_someone_else and verdict == 'healthy':
        print('Done: %s runs TECHO5 Linux from slot B (slot %s), healthy, and starts its own setup: about 45 s'
              % (a.serial, kv.get('slot')))
        print('after it starts, its ring breathes and it offers Improv over Bluetooth. Give it a network from Home')
        print("Assistant (or improv-wifi.com); its owner's Home Assistant then adds it with nothing typed. Every")
        print('power-on %s boots it; %s.' % (slot_b_button(), fireos_power_on()))
    elif verdict == 'healthy' and with_rootfs:
        print('Done: %s runs TECHO5 Linux from slot B (slot %s), healthy%s.' % (
            a.serial, kv.get('slot'), ", and Home Assistant's API port answers at %s:6053" % ip if up else ''))
        print('Every power-on %s boots it; %s.' % (slot_b_button(), fireos_power_on()))
    elif verdict == 'healthy':
        print('Done: %s runs the TECHO5 rescue environment from slot B at %s (SSH with your key).' % (a.serial, ip))
    elif kv:
        print('%s booted slot B but is not confirmed healthy (%s). /data/techo5-linux/first-boot.log says what the '
              'ramdisk did; techo5-retry on the console tries the slots again. Otherwise %s.'
              % (a.serial, verdict, fireos_power_on()))
        sys.exit(1)
    else:
        print("This PC never saw the unit's USB console. Check that it was powered on %s (the console comes "
              'up within a minute); %s.' % (slot_b_button(), fireos_power_on()))
        sys.exit(1)


if __name__ == '__main__':
    run_main(main)
