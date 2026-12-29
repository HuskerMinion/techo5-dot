#!/usr/bin/env python3
"""Move an Echo Dot 4th gen (brownie, MT8512, SPI NAND, UBI) from TECHO5 on Linux 4.9 to TECHO5 on Linux 6.18.
It takes both models, the plain one and the one with clock (ganache), and asks the unit which it is. Where this file names
install-brownie.py or docs/install-brownie.md, the model with clock uses install-ganache.py and docs/install-ganache.md.

    python3 tools/install-brownie618.py --host 198.51.100.7 --ssh-key ~/.ssh/techo5 --dry-run
    python3 tools/install-brownie618.py --host 198.51.100.7 --ssh-key ~/.ssh/techo5
    python3 tools/install-brownie618.py --host 198.51.100.7 --ssh-key ~/.ssh/techo5 --abort
    python3 tools/install-brownie618.py --host 198.51.100.7 --ssh-key ~/.ssh/techo5 --release-gate
    python3 tools/install-brownie618.py --host 198.51.100.7 --ssh-key ~/.ssh/techo5 --way-back
    python3 tools/install-brownie618.py --host 198.51.100.7 --ssh-key ~/.ssh/techo5 --usb-reinstall --rootfs-tar brownie-rootfs.tar.gz \\
        --firebreak ../firebreak --laser-os-builder ../laser-os-builder --s49-new-bound <bytes>

The kernel and the root filesystem come from the signed release (--release, or your own with --kernel-fit and --rootfs). The 6.18
loader is made from the unit's own, on this computer.

The unit must already run the standard TECHO5 4.9 install (install-brownie.py: 4.9 in slot B, stock Fire OS in
slot A, TECHO5's root filesystem in the store on userdata) with SSH on, so that this computer can reach it as
root with that key; or a unit techo5-only converted, started from boot slot B; or it must be a unit that went back from 6.18 to 4.9 and now chooses 6.18 again
(--choose-618). Slot A (uboot_a, boot_a, system_a), tee1, tee2, idme_nand, persist and misc are never written.
Keep the Dot plugged in from the first question to the end: a power cut in the middle of a write is the one
thing this cannot guard against (the steps that need USB if they tear are named in docs/install-brownie.md).

TWO FLASH CHIPS ARE SUPPORTED, the SPI NANDs Linux 6.18 is proven to write: the Macronix MX35LF4G24AD and the Micron
MT29F4G01ABAFD. The installer reads the chip's identity from the unit and refuses any other chip, and a chip it cannot
identify.

What it does, each step checked before the next, stopping at the first thing not right (design section 5.3):

  Before that, on a unit whose updates left it on its second slot, or with a release in both: the running release goes to
  slot a, the unit restarts from it once, and the other copy is removed (asked first; --one-slot does only this).
  On a unit techo5-only converted (TECHO5 in both boot slots, slot b on system_a) the same step takes system_a out of use with
  another restart. Its release stays on it, and --restore-two-slots puts it back in use on 4.9.

  0. checks   a lock and a gate on the unit first, then the read-only checks (state standard or returned-49,
              chip, volumes, health, space, slot A and the TEEs proved intact), the typed question, the backups
              (the original set is never written again) and the way-back set on the unit; then "go"
  1. uboot_b  the 6.18 loader, read back in full (skipped when it is already there)
  2. reboot   4.9 under the 6.18 loader: a new boot id, 4.9, the loader read back
  3. system_b the 6.18 root filesystem as a SquashFS image, read back in full
  4. records  the image's .meta, the 6.18 marker, the slot state, the tries record, each read back
  5. boot_b   the 6.18 kernel FIT, read back in full
  6. active   the store's active slot becomes b
  7. reboot   and a bounded wait for 6.18
  8. checks   the 6.18 overlay root, the storage health and the sticky faults; the way-back set is verified again
  9. gate     the gate is removed last

--way-back, on a unit that runs 6.18 (design 9, 16 item 7), stages the return on the unit (the 4.9 boot image from your backup folder,
the file list of its 4.9 tree), arms it, reboots into the boot ramdisk's return mode and follows it to the end on 4.9. A unit in
return-49-mode usb-only is refused with nothing written; installer-only takes only the streamed entry (its channel is not built:
TODO(U31)). Until the unit's own 4.9 hook exists (TODO(U16)) the installer itself restores the rescue payload and cleans up.
--usb-reinstall (item 10, design 10.7a) is the way on for a unit with no room: a read-only capacity proof first, then the same four
flash writes as install-brownie.py (imported from it), the cleanup of the stale 6.18 records, a fresh space proof, and the push.

--dry-run runs the read-only checks and writes nothing, on the unit or in backups/. --abort, on 4.9 and only
before boot_b was written, puts the backed-up volumes and records back. --release-gate removes the gate of a
run that never reached "go". If 6.18 does not come up, the rescue text printed at the end (and
docs/install-brownie.md, "Dot 4 on Linux 6.18") says how to get back to 4.9.
"""
import argparse
import collections
import contextlib
import datetime
import hashlib
import importlib.util
import io
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from techo5lib import CONSOLE_TECHO5, Fail, Release, check_ssh_identity, default_dir, fail, interactive, note, run_main, step, verify_manifest  # noqa: E402

REPO = 'HuskerMinion/techo5-dot'
# What a release calls the 6.18 files: the kernel FIT is one of its signed assets, the root filesystem image the manifest's rootfs
# entry. The loader is not in it (see UBOOT_618_SHA256).
KERNEL_ASSET = 'techo5-boot-brownie618-%s.fit'
ROOTFS_KEY_49 = 'arm-brownie'                        # the 4.9 system's key in the release manifest
ROOTFS_KEY = 'arm64-brownie618'                     # the 6.18 image's key there (echod's image618.go)
PINS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'brownie618-pins.txt')
PIN_KINDS = ('uboot', 'fit', 'rootfs')

DOC_LINK = 'docs/install-brownie.md#dot-4-on-linux-618'
GANACHE_DOC_LINK = 'docs/install-ganache.md#linux-618'
GANACHE_USB_NOTE = '''  * This Dot has USB pads (docs/install-ganache.md). There, install-ganache.py --select-a starts Fire OS again if you
    kept it (not after TECHO5 only). That has not been tried on a torn 6.18 move, so ask in an issue first.
'''

# The flash chips Linux 6.18 is proven to write, by the id Amazon's 4.9 nandx driver reports in sysfs as nand_ids: the
# id bytes packed low byte first (NAND_PACK_ID) and printed as hex, so the MX35LF4G24AD's C2 35 03 reads 335c2 and the
# MT29F4G01ABAFD's 2C 34 reads 342c. The file is always there on 4.9, so it is the only source: a missing, empty,
# malformed, extra or unlisted value means refuse. The chip does not say which model a Dot 4 is.
PROVEN_CHIPS = {'335c2': 'MX35LF4G24AD', '342c': 'MT29F4G01ABAFD'}
CHIP_PROBE = 'for f in $(find /sys/devices -name nand_ids 2>/dev/null); do echo "NAND_IDS $(cat "$f" 2>/dev/null)"; done; echo PROBE_END'

UBOOT_SLOT_LIMIT = 0xF8000           # 4 LEBs of 253,952 B
BOOT_SLOT_LIMIT = 0xC1C000           # 12,697,600 B
FIT_MAGIC = b'\xd0\x0d\xfe\xed'
SQFS_MAGIC = b'hsqs'
UBIFS_MAGIC = b'\x31\x18\x10\x06'
MISC_BYTES = 0x3E000
MISC_MAGIC_OFFSET = 0x360
MISC_MAGIC = b'\x00ABB'
MISC_SLOT_A_OFFSET = 0x365
MISC_SLOT_B_OFFSET = 0x366
MISC_A_STANDARD = 0xBE               # priority 14, 3 tries, good
MISC_B_STANDARD = (0xBF, 0x8F)       # what install-brownie.py writes (0xBF) and what the bench read after its own move (0x8F)

# The loader install-brownie.py writes to uboot_b ("techo5b", its pinned hash, install-brownie.py LOADERS). The
# image is the FIT, filled up to 4 KiB with zeros; the rest of the volume is 0xff.
STANDARD_UBOOT_B_SHA256 = '34fa7cfedffe053d87a39ebef860b12610ba68bd750ec42619f65bbe9ab9a13a'
# The 6.18 loader is that one with one more change (U-Boot takes the TECHO5 kernel's FIT), so it is made on this computer from the
# Dot's own copy and never downloaded: it is Amazon's code. (offset, old bytes, new bytes) in the image, then the payload the
# FIT's hash covers and where that hash is. The result must be, byte for byte, the loader 6.18 was brought up on.
UBOOT_618_SHA256 = '534cd33a5fc2e4b2d32379ae33e7c59b506f52f4e9b3c0a00f1b1d4baaa761a5'
UBOOT_618_PATCH = (0x14A2C, 'fd7bbfa9800700d0', '20008052c0035fd6')
UBOOT_PAYLOAD = (0xCC, 968264)
UBOOT_HASH_AT = 0xEC79C
# The stock Fire OS images in slot A, per Fire OS build: {build: {volume: (sha256, length)}}. A standard 4.9 install leaves Fire OS
# on slot A at whatever build the user had, so slot A passes when all three volumes match ONE build here. The hash is over the
# image's own length (what the OTA wrote); the rest of the volume must read 0xff. Taken from the OTA files of builds 8349 (NS6575)
# and every other build FTVDB lists for brownie (6562, 8149, 8338, 8344, 8349, 8888), with install-brownie.py's own extraction. The
# U-Boot is byte-identical in all six (the LK and TEE are the same in every brownie build from 6562 to 8888, install-brownie.py). UNVERIFIED on a unit: that a read of the A volume has exactly this
# length and a 0xff tail is an assumption until the read-only T0 of the bench unit (design 14.1).
STOCK_A = {
    '6562': {'uboot_a': ('f36461be638c384170bf4f3bca6989d785a73d2ff1ea77a4098254366b262c78', 970752),
             'boot_a': ('ce8582bf8b6a72350cbc37208b1f0c8601303b2cd67671689c00f6a552b1ca53', 11157504),
             'system_a': ('7b43af86c439fa6791b44040df267f6116e2a517f04a38257b038ff13137f073', 124944384)},
    '8149': {'uboot_a': ('f36461be638c384170bf4f3bca6989d785a73d2ff1ea77a4098254366b262c78', 970752),
             'boot_a': ('f0c3da025135e69eba80a96bf8057efc7428e6ac7c2d1353f8a9a57032d6b19f', 11161600),
             'system_a': ('c4b8820a391a0642981c22d4aad8d5a66d0b208c4724a192480bfd7d70236c64', 124944384)},
    '8338': {'uboot_a': ('f36461be638c384170bf4f3bca6989d785a73d2ff1ea77a4098254366b262c78', 970752),
             'boot_a': ('758d48e2af6139f232039b95e384df069091701ac8912f37f5644d0466d9155c', 11161600),
             'system_a': ('96afeae62a574144c65791f7bd43321027e1537232336f0da4bd5cebe53d8f68', 124944384)},
    '8344': {'uboot_a': ('f36461be638c384170bf4f3bca6989d785a73d2ff1ea77a4098254366b262c78', 970752),
             'boot_a': ('f17732b4a7552732e4357a570deac5df222c66d55fe8419daaf733e58a9fa81d', 11161600),
             'system_a': ('d037eff39000be516c50a561634a254a3b1cdcb0339906b5dbbc019a53fdae20', 124944384)},
    '8349': {'uboot_a': ('f36461be638c384170bf4f3bca6989d785a73d2ff1ea77a4098254366b262c78', 970752),
             'boot_a': ('32d150fe98eccdfbab264aea94c7c8963c9f0aa1b351dcb55aa6c951c273b69a', 11161600),
             'system_a': ('cf05be36d67b920fea1652bfc243445965607d52cd1b6a8a136fc450aa0174f5', 124944384)},
    '8888': {'uboot_a': ('f36461be638c384170bf4f3bca6989d785a73d2ff1ea77a4098254366b262c78', 970752),
             'boot_a': ('ac72f7403c0c8a90e2fd6aa40433ff751decee29d1b58b0193de1df066583876', 11161600),
             'system_a': ('1409a414b7f04dbe2c67eb2395a9c460ccd3a7eb4c31a582127741785aca5e0d', 124944384)},
}

# --- The model with clock (ganache). The same values for its own images: the loader is install-ganache.py's "techo5b", the
# 6.18 loader is that one with UBOOT_618_PATCH (same offset and bytes), and slot A is its Fire OS. 8349 is from the OTA file. FTVDB has no
# file of 6448 (NS6572): read from a unit, with Amazon's signatures on the boot image and on the system's hash table checked.
GANACHE_STANDARD_UBOOT_B_SHA256 = '2b5b49bb20fa9202e0f131a4dfd73afd78b5024123d3fbbb580c6e4b4c72998d'
GANACHE_UBOOT_618_SHA256 = 'e94a1074a81dc5e3cb7ab7e4d35f5598fc19990ed8c13f8f65f67763161bacea'
GANACHE_UBOOT_PAYLOAD = (0xCC, 967160)
GANACHE_UBOOT_HASH_AT = 0xEC34C
GANACHE_STOCK_A = {
    '6448': {'uboot_a': ('bc79ebbe5df04b32994e8e388ebc8e53c2cd4bc415d21bd38b6e92b81848a164', 970752),
             'boot_a': ('d8ce980fe1454a6e75cfb7460e7cd50f9e4162b5d1de2a1df47832e5976cc78a', 10797056),
             'system_a': ('4e11f66bb2ed96995563fad05a5a9732e845db4d54b0aafccfab1767abe155c5', 124944384)},
    '8349': {'uboot_a': ('bc79ebbe5df04b32994e8e388ebc8e53c2cd4bc415d21bd38b6e92b81848a164', 970752),
             'boot_a': ('58c01955a014c6d06a9aa80772b5023fca729920cffe85a7c177b7020329427e', 10805248),
             'system_a': ('d25104f528ef0cbfafa12e50ee4c8df3d181244908f3a9748b8347205acb2d45', 124944384)},
}
# The first 4.9 release with the clock model's restart hold (t5_dsphold).
GANACHE_RELEASE_MIN = (1, 0, 114)
# Which model a unit is: its device type id (dotimage.py's, read off units; 4.9 only) or its device tree. The clock model is
# looked for first, as the daemon and boot.sh do: its 6.18 tree also lists amazon,brownie. A unit that says neither is
# refused, never taken for the plain one.
GANACHE_TYPE_ID = 'A2H4LV5GIZ1JFT'
BROWNIE_TYPE_ID = 'A2U21SRK4QGSE1'
GANACHE_TREE = ('amazon,ganache', 'amzn,ganache-')       # 6.18's own name, and the prefix both trees use
BROWNIE_TREE = ('amazon,brownie', 'amzn,brownie-')
GANACHE_CONF = '/configurations/ganache-mt8512-nand-recovery'
MODEL_PROBE = ('echo "TYPE $(cat /proc/idme/device_type_id 2>/dev/null | tr -d \'\\000 \\r\\n\')"; '
               'cat /proc/device-tree/compatible 2>/dev/null | tr \'\\000\' \'\\n\'; echo; echo MODEL_END')
# Only the clock model is asked this: the light ring's driver, the readout's name and frame file, and the restart hold.
CLOCK_PROBE = ('b=/sys/bus/i2c/devices; r=$(basename "$(readlink $b/0-0031/driver)"); n=$(cat $b/0-0030/name 2>/dev/null); '
               'f=noframe; [ -f $b/0-0030/frame ] && f=frame; h=nohold; grep -q "^t5_dsphold " /proc/modules && h=held; '
               'echo CLOCK ${r:-none} ${n:-none} $f $h')

Model = collections.namedtuple('Model', 'clock std_uboot uboot_618 payload hash_at stock_a release_min usb_installer')


def models():
    """The per-model table, built when asked so that it follows the globals above."""
    return {'brownie': Model(False, STANDARD_UBOOT_B_SHA256, UBOOT_618_SHA256, UBOOT_PAYLOAD, UBOOT_HASH_AT, STOCK_A,
                             GATE_RELEASE_MIN, 'install-brownie.py'),
            'ganache': Model(True, GANACHE_STANDARD_UBOOT_B_SHA256, GANACHE_UBOOT_618_SHA256, GANACHE_UBOOT_PAYLOAD,
                             GANACHE_UBOOT_HASH_AT, GANACHE_STOCK_A, GATE_RELEASE_MIN and max(GATE_RELEASE_MIN, GANACHE_RELEASE_MIN),
                             'install-ganache.py')}


def model_of(text):
    """'ganache' or 'brownie' from MODEL_PROBE's answer, or None when neither its type id nor its device tree names one."""
    lines = [ln.strip() for ln in text.replace('\r', '').splitlines()]
    if 'MODEL_END' not in lines:
        return None
    for model, type_id, (name, prefix) in (('ganache', GANACHE_TYPE_ID, GANACHE_TREE), ('brownie', BROWNIE_TYPE_ID, BROWNIE_TREE)):
        if 'TYPE ' + type_id in lines or any(ln == name or ln.startswith(prefix) for ln in lines):
            return model
    return None


# Volumes: the three the move may write, and the set it backs up. misc is read and verified, never written.
MOVE_VOLS = ('uboot_b', 'system_b', 'boot_b')
WRITE_VOLS = ('system_b', 'uboot_b', 'boot_b', 'misc')       # the backed-up set; only MOVE_VOLS are ever written
FORBIDDEN_VOLS = frozenset({'tee1', 'tee2', 'uboot_a', 'boot_a', 'system_a', 'idme_nand', 'persist', 'cache', 'userdata', 'misc'})
PROTECTED = ('uboot_a', 'tee1', 'tee2', 'idme_nand', 'persist', 'boot_a', 'system_a')
EXPECTED_VOLS = ('uboot_a', 'uboot_b', 'tee1', 'tee2', 'idme_nand', 'persist', 'misc', 'boot_a', 'boot_b',
                 'system_a', 'system_b', 'cache', 'userdata')
SYSB_MNT = '/mnt/b618-system-b'

# --- the unit's store (the 4.9 mount of /data/techo5-store/techo5) and the records of the move (design 5.1, 5.3)
STORE = '/store/techo5'
LOCK = STORE + '/.update.lock'
GATE = STORE + '/migrating-618'
MOVE_DIR = STORE + '/move-618'
INTENT = MOVE_DIR + '/intent'
STEPS = MOVE_DIR + '/steps'
WAYBACK = STORE + '/way-back-4.9'
WAYBACK_NEXT = STORE + '/way-back-4.9.next'
MARKER_618 = STORE + '/slot-volumes-618'
MARKER_OLD = STORE + '/slot-volumes'
RETURN_DIR = STORE + '/return-49'
PHASE = RETURN_DIR + '/phase'
RETURN_MODE = STORE + '/return-49-mode'
CHOSE_49 = STORE + '/chose-4.9'
INPLACE_PENDING = STORE + '/inplace.pending'
# What a techo5-only unit's second root slot (on system_a) had in the store, for --restore-two-slots.
KEPT_49 = STORE + '/techo5-only-49'
# The store records the move reads and the abort puts back (relative to STORE). The first five are the
# standard-layout ones; the last two are the 6.18 records a move adds.
META_FILES = ('active', 'tries', 'slots/a.state', 'slots/b.state', 'slot-volumes', 'slot-volumes-618', 'slots/b.meta')
# Step 4's order (design 5.3): the .meta FIRST, the marker, then the names 4.9 and 6.18 both read.
RECORD_ORDER = ('slots/b.meta', 'slot-volumes-618', 'slots/b.state', 'tries')
# List L (design 10.7a): the stale 6.18 records. The last two are removed last. W is way-back-4.9.
# TODO(U45): the real name of a.img.part's progress record is not fixed yet (design: "its progress record").
L_MEMBERS = ('slot-volumes-618', 'return-49-mode', 'slots/a.img', 'slots/a.img.part', 'slots/a.img.part.progress',
             'slots/a.meta', 'slots/b.meta', 'update-618', 'b.progress', 'way-back-4.9', 'return-49', 'migrating-618')
L_WAY_BACK = 'way-back-4.9'
# Leftovers of an earlier move of this installer (not in L, but never a standard unit).
OWN_LEFTOVERS = ('move-618', 'way-back-4.9.next')
WAYBACK_FILES = ('boot_b.img', 'uboot_b.img', 'system_b-payload.sqfs', 'store-meta.json', 'tree.list')
GATE_STATES = ('opened', 'preflight', 'backup', 'prepared', 'go', 'done', 'aborting')
STARTED = ('go', 'done', 'aborting')      # a volume may have been written: an unknown result here is a freeze, not a plain failure
RELEASABLE = ('opened', 'preflight', 'backup', 'prepared')
STEP_NAMES = {1: 'uboot_b', 2: 'reboot 4.9', 3: 'system_b', 4: 'records', 5: 'boot_b', 6: 'active', 7: 'reboot 6.18',
              8: 'boot checks', 9: 'cleanup'}
# The first 4.9 release whose slotctl, echod and update_boot_ubi.py take the lock and honor the gate and the
# boot-class rule. The kernel's build.sh takes the same release as T5_RETURN_FLOOR. None refuses every unit.
GATE_RELEASE_MIN = (1, 0, 113)
RELEASE_FILE = '/etc/techo5-release'
# The drivers bound to the amplifier and to the microphone converter (read on a unit on 4.9, 2026-12-21).
CHIPS_PROBE = ('b=/sys/bus/i2c/devices; echo CHIPS $(basename "$(readlink $b/0-002c/driver)") '
               '$(basename "$(readlink $b/2-004c/driver)")')

# The measured space model of design 12.3 (bytes). TODO(U8, U40, U41): T49 and the new tree's bound come from the
# signed 4.9 manifest and G from real units; these are the documented figures.
MIB = 1 << 20
MB = 1000 * 1000
GROWTH_RESERVE = 10 * MB
RETRY_MARGIN = 1 * MB
MARGIN = 8 * MIB + RETRY_MARGIN
STAGING_SLACK = 2 * MIB

# One slot (5.0): the running release's tree is put in slot a from slot b. The folders a running system does not write to are
# hard linked, as the daemon's delta updates do, the rest is copied, so it takes about 6 MB and no download.
LINK_DIRS = ('usr', 'lib', 'bin', 'sbin')
ONE_SLOT_FREE = 8 * MIB
# A start from slot a that never gets healthy takes two tries of up to ten minutes before b starts again, and b then commits.
ONE_SLOT_SECONDS = 1800
SPARE_PROBE = ('[ -d %s/slots/b ] && [ -n "$(ls -A %s/slots/b)" ] && echo TREE || echo EMPTY; '
               'grep -q " %s/slots/b " /proc/mounts && echo MOUNT || echo PLAIN' % (STORE, STORE, STORE))
# Both scripts check the live unit again under the lock (exit 68, nothing written): a script queued behind another run's must not
# touch the slot that run has started. MOVE_B_TO_A empties a, copies b, compares the two and puts a on trial under ONE lock, so
# no other run can change a between the compare and the trial. A failure before the trial leaves a without a state (never started).
LIVE = '[ "$(cat /run/techo5/slot)" = {x} ] && [ "$(cat {s}/active)" = {x} ] && [ "$(cat {s}/slots/{x}.state)" = good ] || exit 68; '
RUN_A, RUN_B = LIVE.format(x='a', s=STORE), LIVE.format(x='b', s=STORE)
EMPTY_A = 'cd {s} && rm -f a.state a.flash && sync && rm -rf a && sync && mkdir a && chmod 755 a || exit 9; '.format(s=STORE + '/slots')
COPY_B_TO_A = ('for e in b/* b/.[!.]* b/..?*; do [ -e "$e" ] || [ -L "$e" ] || continue; '
               'case "${e#b/}" in %s) cp -al "$e" a/ || exit 9;; *) cp -a "$e" a/ || exit 9;; esac; done; sync; ' % '|'.join(LINK_DIRS))
# owner, mode, type and link target of every entry, then the sha256 of every file; the hash of that list and its length
COMPARE_SLOTS = ('l() { ( cd $1 && find . -xdev -type d -exec stat -c "%f %u %g %n" {} + && find . -xdev ! -type d -exec stat -c "%f %u %g %s %N" {} + '
                 '&& find . -xdev -type f -exec sha256sum {} + ) > /tmp/b618slot || return 1; sort /tmp/b618slot | sha256sum; wc -l < /tmp/b618slot; '
                 'rm -f /tmp/b618slot; }; x=$(l a) && y=$(l b) && [ "$x" = "$y" ] && [ "${x##*[!0-9]}" -gt 0 ] && '
                 '[ -x a/sbin/init ] && [ -f a/etc/techo5/boot.sh ] || exit 10; ')
TRY_A = ("printf 'trial 2\\n' > a.state.new && mv -f a.state.new a.state && sync && "
         "printf 'a\\n' > {s}/active.new && mv -f {s}/active.new {s}/active && sync").format(s=STORE)
MOVE_B_TO_A = RUN_B + EMPTY_A + COPY_B_TO_A + COMPARE_SLOTS + TRY_A
# A techo5-only unit has slot b on another volume (system_a), where cp -al can't link and cp -a would store echod's own hard links
# (btbridge) twice. tar keeps them; COMPARE_SLOTS then checks the result.
MOVE_VOL_B_TO_A = RUN_B + EMPTY_A + '{ ( cd b && tar -cf - . ) | ( cd a && tar -xpf - ); } || exit 9; sync; ' + COMPARE_SLOTS + TRY_A
B_MOUNTED = 'grep -q " %s/slots/b " /proc/mounts' % STORE
# techo5-only's marker goes, so the next start leaves system_a alone. While the marker is there it decides and what was kept is
# made again; once it is gone what was kept is never touched. A cut anywhere is finished by running it again.
RETIRE = RUN_A + ('if [ -e {s}/slot-volumes ]; then rm -rf {k} {k}.new && sync && mkdir {k}.new || exit 9; '
                  'for f in slots/b.state slots/b.flash slot-volumes; do [ ! -e {s}/$f ] || cp -p {s}/$f {k}.new/ || exit 9; done; '
                  'sync && mv {k}.new {k} && sync && rm -f {s}/slot-volumes && sync || exit 9; fi; [ -e {k}/slot-volumes ] || exit 9; '
                  'rm -f {s}/slots/b.state {s}/slots/b.flash && sync').format(s=STORE, k=KEPT_49)
# The way back from RETIRE: the marker returns after the records, and what was kept goes last.
TWO_SLOTS = RUN_A + ('if [ ! -e {s}/slot-volumes ]; then [ -e {k}/slot-volumes ] || exit 9; '
                     'for f in b.state b.flash; do [ ! -e {k}/$f ] || {{ cp -p {k}/$f {s}/slots/$f.new && mv -f {s}/slots/$f.new {s}/slots/$f; }} || exit 9; done; '
                     'sync && cp -p {k}/slot-volumes {s}/slot-volumes.new && mv -f {s}/slot-volumes.new {s}/slot-volumes && sync || exit 9; fi; '
                     'rm -rf {k} && sync').format(s=STORE, k=KEPT_49)
DROP_B = RUN_A + B_MOUNTED + ' && exit 69; ' + 'rm -f {s}/b.state {s}/b.flash && sync && rm -rf {s}/b && mkdir {s}/b && sync'.format(s=STORE + '/slots')
# The gate goes only when the unit runs the slot it starts next and that slot is good, checked under the same lock as the removal.
# Not between RETIRE and its restart either: an update would then go into a slot b that the next start no longer mounts.
RELEASE_SETTLED = ('x=$(cat /run/techo5/slot) && [ "$(cat {s}/active)" = "$x" ] && [ "$(cat {s}/slots/$x.state)" = good ] || exit 68; '
                   '[ -e {s}/slot-volumes ] || ! ' + B_MOUNTED + ' || exit 68; '
                   'rm -rf {m} && sync && rm -f {g} && sync').format(s=STORE, m=MOVE_DIR, g=GATE)
# "prepared" ends in one of two ways, each one script under one lock behind the gate guard, so two runs cannot do half of both.
# AUTHORIZE_GO: the intent says go, then the gate. The intent decides (5.1): after a cut between the two the move is in "go".
# release_script(): refused once the intent says go. The gate goes back to "backup" before the way-back set goes, so a cut in
# between leaves a gate that --release-gate still removes, never a "prepared" one without its files. A gate already in "backup" is
# not written again: on a full disk that write fails, and the removal is what frees the space.
# The end of --abort (abort=True) is the same behind the state "aborting", with the intent back to "prepared" first.
AUTHORIZE_GO = ('[ "$(sed -n "s/^id=//p" {i})" = "$(sed -n "s/^id=//p" {g})" ] || exit 68; '
                'case "$(sed -n "s/^state=//p" {i})" in prepared|go) ;; *) exit 68;; esac; '
                'for f in {i} {g}; do sed "s/^state=prepared$/state=go/" $f > $f.new && mv -f $f.new $f && sync || exit 9; done'
                ).format(i=INTENT, g=GATE)


def release_script(way_back, abort=False):
    first = ('sed "s/^state=.*/state=prepared/" {i} > {i}.new && mv -f {i}.new {i} && sync || exit 9; ' if abort else
             '[ "$(sed -n "s/^state=//p" {i} 2>/dev/null)" != go ] || exit 68; ')
    return (first + '[ "$(sed -n "s/^state=//p" {g})" = backup ] || '
            '{{ sed "s/^state=.*/state=backup/" {g} > {g}.new && mv -f {g}.new {g} && sync; }} || exit 9; '
            'rm -rf {w} {m} && sync && rm -f {g} && sync').format(i=INTENT, g=GATE, w=way_back, m=MOVE_DIR)


RESTART = 'sync && reboot && sleep 60'

TAR_PATHS = ('/data/techo5-linux', '/store/techo5', '/data/misc/echolocal')
HOLD = '/run/techo5/hold'
EXPECT_KERNEL = '6.18.56-mt8512'
WAIT_SECONDS = 600
HEALTHY_SECONDS = 420      # init commits the boot (tries -> 0) after about 90+ s of a healthy run
CMD_SECONDS = 900          # every command to the unit has a bound
POLL_CMD_SECONDS = 30
LOCK_WAIT = 20
RESERVE_MTDS = ('/dev/mtd1', '/dev/mtd3', '/dev/mtd5')
HEALTHY_TRIES = ('0 healthy',)      # what boot.sh writes once the boot is healthy; a bare 0 is not accepted
HEALTHY_TRIES_TEXT = ('0 healthy\n',)
FAULT_CHECKS = ('safety fatal 0', 'no write-verify failures', 'UBI not read-only', 'no bad blocks (UBI)',
                'no mtd ecc failures or bad blocks', 'no storage errors in dmesg', 'same boot', 'mtd7 ECC 12/9',
                'root is a read-only image under a read-write overlay', 'userdata read-write')
POLL_SECONDS = 5
READ_RETRIES = 3           # how often a read whose SSH connection was lost is tried again
ECHOD_STOP_SECONDS = 20    # how long the daemon may take to stop before the settings backup
PROBE_SECONDS = 8
# real storage errors only; any match is unhealthy, at baseline too
DMESG_ERRORS = (r'ubi[0-9]*:? (error|warning)|ubifs (error|warning)|uncorrectable|ecc (fail|error)|'
                r'mark(ing)? peb [0-9]+ (as )?bad')
# The kernel line a character-device read of a volume with its update marker set logs (cdev.c, -EBADF). The 4.9 init mounts the payload
# through /dev/ubiblock, which fails without this line (it logs block I/O and SQUASHFS errors, which DMESG_ERRORS does not match), so the
# line comes from reads by tools, including ours. Excluded from the storage-error count ONLY while a known cut of a volume this run
# rewrites is being handled (self.tolerate_damaged); any other UBI error still counts. Harmless where it never appears.
DAMAGED_LINE = 'vol_cdev_read: damaged volume, update marker is set'
T5_FATAL = r't5safety: (FATAL|MTD device [0-9]+: |refusing to )'
# the lock self-test: exactly this one line, exactly once per boot, is expected on 6.18
SELFTEST_LINE = r'ubi0 error: [0-9a-fx]*:? ?cannot open device 0, volume 2, error -30$'

LOW_SPACE_TEXT = ('This Dot 4 does not have room for any way back to 4.9 after this update. Going back would need a full '
                  'reinstall over USB from a computer.')
LOW_SPACE_CAVEAT = 'A full USB reinstall on a nearly full unit has not been shown to work yet.'
RESCUE = '''
The unit may not be on 4.9 or on 6.18 cleanly. Do not unplug it and do not retry in a hurry.

  * boot_b was not written (said above) and the unit still answers on 4.9: run
      python3 tools/install-brownie618.py --host <address> --ssh-key <key> --abort
    (if it asks for the files of the move, add what it says)
    to put the backed-up volumes and records back (backups/<unit-id>/, checksummed). Do not move or delete
    that folder first. --abort refuses when 4.9 is in its rescue (no /store), when misc is not the backed-up
    record, and when anything protected changed.
  * boot_b was written and 6.18 does not answer, or answers but is unhealthy: do not power-cycle in a loop.
    THERE IS NO PUBLIC USB RESCUE YET FOR A TORN boot_b OR uboot_b. The board's USB loader takes at most
    30 MiB per download. Keep the whole backups/<unit-id>/ folder (it holds recovery-b/, the unit's own 4.9 boot
    files for a USB rewrite) and open an issue with the output above (leave out your Wi-Fi name, keys and
    addresses). Until the 6.18 rescue from userdata passes its tests (design section 8, U11) every rescue is USB;
    after that a 6.18 that boots gets a rescue network from the live Wi-Fi and key files on userdata (no snapshot),
    and if userdata does not mount there is no rescue network, only the USB console.
  * When the store records are mixed (some new, some old) and the rescue system has no payload in system_b,
    4.9 may not bring up Wi-Fi or SSH at all: that case may need the board's serial console. Do not count on SSH.
  Full steps: ''' + DOC_LINK + '''
'''
FREEZE_RESCUE = '''
FREEZE: the unit's state is unknown or changed under the installer. Do NOT run --abort, do not retry and do not
reboot or power-cycle. Keep the unit powered, keep backups/<unit-id>/ and this output, copy off the unit's kernel
log if it still answers, and open an issue. The gate on the unit stays; only a state the installer can prove
lets it go. Full steps: ''' + DOC_LINK + '''
'''


class Freeze(Fail):
    """Unknown or unexpected unit state: stop, no automatic revert and no retry."""


def freeze(msg):
    raise Freeze('FREEZE: %s -- no reboot, no retry; keep the unit powered and see the rescue text' % msg)


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def kv(text):
    """{key: value} from 'key=value' lines (the store's small records)."""
    out = {}
    for ln in text.splitlines():
        if '=' in ln:
            k, v = ln.split('=', 1)
            out[k.strip()] = v.strip()
    return out


def kv_text(d):
    return ''.join('%s=%s\n' % (k, v) for k, v in d.items())


def load_pins(path):
    """{kind: sha256} from a pins file of lines '<sha256>  <kind>' (kind: uboot, fit, rootfs)."""
    pins = {}
    if not path or not os.path.exists(path):
        return pins
    with open(path, encoding='utf-8') as f:
        for n, line in enumerate(f, 1):
            line = line.split('#', 1)[0].strip()
            if not line:
                continue
            m = re.match(r'^([0-9a-f]{64})  (uboot|fit|rootfs)$', line)
            if not m:
                fail('%s line %d is not "<sha256>  <uboot|fit|rootfs>": %r' % (path, n, line))
            pins[m.group(2)] = m.group(1)
    return pins


# ------------------------------------------------------------------------------------- local input checks

def check_fit(data, label, limit):
    if not data:
        fail('%s is empty' % label)
    if data[:4] != FIT_MAGIC:
        fail('%s does not start with the FIT/FDT magic d00dfeed' % label)
    if len(data) > limit:
        fail('%s is %d bytes; its slot holds at most %d' % (label, len(data), limit))


def fit_length(head):
    """The FIT's own length (the FDT total size, big endian at byte 4) from its first 8 bytes, or None."""
    if len(head) < 8 or head[:4] != FIT_MAGIC:
        return None
    n = struct.unpack('>I', head[4:8])[0]
    return n if 8 <= n <= BOOT_SLOT_LIMIT else None


def fdt_props(data):
    """{(node path, property): value} of a flattened device tree (a FIT is one), or None when it does not parse."""
    try:
        at, names = struct.unpack('>2I', data[8:16])
        out, path = {}, []
        while True:
            token = struct.unpack('>I', data[at:at + 4])[0]
            at += 4
            if token == 1:
                end = data.index(b'\0', at)
                path.append(data[at:end].decode())
                at = align(end + 1, 4)
            elif token == 2:
                path.pop()
            elif token == 3:
                size, name = struct.unpack('>2I', data[at:at + 8])
                name = data[names + name:data.index(b'\0', names + name)].decode()
                if at + 8 + size > len(data):
                    return None
                out['/'.join(path), name] = data[at + 8:at + 8 + size]
                at = align(at + 8 + size, 4)
            elif token == 9:
                return None if path else out
            elif token != 4:
                return None
    except (struct.error, ValueError, IndexError):
        return None


RAMDISK = ('/images/ramdisk-1', 'data')
RAMDISK_HASH = ('/images/ramdisk-1/hash-1', 'value')


def same_but_ramdisk(a, b):
    """True when FIT a is a 4.9 boot image of TECHO5 that starts what b starts: build-brownie-image.py changes the ramdisk, its hash
    and the default configuration of Amazon's image, so two of ours differ in the ramdisk and its hash only."""
    a, b = fdt_props(a), fdt_props(b)
    if not a or not b or RAMDISK not in a or a.get(RAMDISK_HASH) != hashlib.sha256(a[RAMDISK]).digest():
        return False
    return all(k in (RAMDISK, RAMDISK_HASH) or a.get(k) == b.get(k) for k in set(a) | set(b))


def kernel_release(fit):
    """The release name (`uname -r`) of the kernel in a FIT, from the kernel's own banner, or None when it cannot be read."""
    at = [0] + [m.start() for m in re.finditer(b'\x1f\x8b\x08', fit)]
    for i in at:
        data = fit
        if i:
            try:
                data = zlib.decompressobj(31).decompress(fit[i:])
            except zlib.error:
                continue
        m = re.search(rb'Linux version (\d+\.\d+\.\d+[0-9A-Za-z.+_-]*) ', data)
        if m:
            return m.group(1).decode()
    return None


def sqfs_bytes_used(head):
    """The SquashFS superblock's bytes_used (little endian at 40) from the first 48 bytes, or None."""
    if len(head) < 48 or head[:4] != SQFS_MAGIC:
        return None
    return struct.unpack('<Q', head[40:48])[0]


def check_rootfs_image(data, vol_bytes):
    """The 6.18 root filesystem is ONE SquashFS image (design 10.1): the magic, a plausible superblock, a size that
    fits system_b. It is never a tar and never unpacked. The builder rejects etc/techo5-payload (10.1, U18)."""
    if not data:
        fail('the root filesystem image is empty')
    if data[:4] != SQFS_MAGIC:
        fail('the root filesystem is not a SquashFS image (no "hsqs" magic); the tarball of the old installer is not accepted')
    used = sqfs_bytes_used(data[:48])
    if used is None or used > len(data) or used < 96:
        fail('the root filesystem image has an implausible SquashFS superblock (bytes_used %r for %d bytes)' % (used, len(data)))
    if len(data) > vol_bytes:
        fail('the root filesystem image is %d bytes; system_b holds at most %d' % (len(data), vol_bytes))
    if b'etc/techo5-payload' in data[:1 << 20]:
        fail('the root filesystem image names etc/techo5-payload; it is the rescue payload, not a root filesystem')


def patched_misc_ok(raw):
    """misc is read and judged, never written: its length, its magic, and which slot it selects (design 2.1)."""
    if len(raw) != MISC_BYTES:
        fail('misc is %d bytes, expected %d' % (len(raw), MISC_BYTES))
    if raw[MISC_MAGIC_OFFSET:MISC_MAGIC_OFFSET + 4] != MISC_MAGIC:
        fail('misc has no boot-control magic 00414242 at 0x360')
    a, b = raw[MISC_SLOT_A_OFFSET], raw[MISC_SLOT_B_OFFSET]
    if a != MISC_A_STANDARD or b not in MISC_B_STANDARD:
        fail('misc is A 0x%02x / B 0x%02x, not the standard record (A 0xbe, B 0xbf or 0x8f); refusing' % (a, b))
    if not (b & 15) > (a & 15):
        fail('misc does not select slot B by the priority rule (A 0x%02x, B 0x%02x); refusing' % (a, b))


def way_back_check(avail, s49_old, image, t49, s49_new, growth=GROWTH_RESERVE):
    """Design 12.3: (ok, needed) for `A >= T49 + max(I, s49_new_bound) - s49_old + M`, M = 8 MiB + retry + G."""
    need = t49 + max(image, s49_new) - s49_old + MARGIN + growth
    return avail >= need, need


# The most the 4.9 tree may count for: a low figure for what any released tree the move starts from takes on flash (the
# smallest of v1.0.109 to v1.0.112 is v1.0.111, about 67.3 MB). The same number as echod's creditCap.
OLD_TREE_CREDIT_MAX = 48000000


def tree_credit(logical):
    """What removing the 4.9 tree is counted to free (12.3), the same rule as echod's treeCredit. `du` on UBIFS gives the
    logical size, not the flash use. The released 4.9 trees (v1.0.109 to v1.0.112) take 0.70 of it with the kernel's LZO, so
    half is a low figure for them. Never more than OLD_TREE_CREDIT_MAX: files a user added to slot a can compress far
    better, and neither they nor a larger new release may raise the credit."""
    return min(logical // 2, OLD_TREE_CREDIT_MAX)


def make_uboot_618(raw, model='brownie'):
    """The 6.18 loader out of `raw`, which starts with either loader of this model on TECHO5; None when it is neither."""
    m = models()[model]
    raw = raw[:align(fit_length(raw[:8]) or 0)]
    if sha256_bytes(raw) == m.uboot_618:
        return raw
    if sha256_bytes(raw) != m.std_uboot:
        return None
    at, old, new = UBOOT_618_PATCH
    old, new, b = bytes.fromhex(old), bytes.fromhex(new), bytearray(raw)
    if b[at:at + len(old)] != old:
        fail('the 4.9 loader does not have the expected bytes; no 6.18 loader was made')
    b[at:at + len(new)] = new
    start, size = m.payload
    b[m.hash_at:m.hash_at + 32] = hashlib.sha256(bytes(b[start:start + size])).digest()
    if sha256_bytes(bytes(b)) != m.uboot_618:
        fail('the 6.18 loader made from this Dot\'s own does not come out as the known one; nothing was changed')
    return bytes(b)


def align(n, a=4096):
    return (n + a - 1) // a * a




ECC_RE = re.compile(r't5-ubiattach: (mtd\d+) ecc_strength (\d+) bitflip_threshold (\d+)(?: \(expected [^)]*\))?\s*$')


def ecc_records(text):
    """One-line t5-ubiattach records only; a malformed one counts as a bad record, never dropped."""
    out = []
    for ln in text.splitlines():
        ln = re.sub(r'^\s*\[[^\]]*\]\s*', '', ln).strip()
        if ('ecc_strength' not in ln and 'bitflip_threshold' not in ln) or not ln.startswith('t5-ubiattach:'):
            continue
        m = ECC_RE.fullmatch(ln)
        out.append(m.groups() if m else ('malformed', ln[:80], ''))
    return out


def check_settings_tar(raw):
    """The settings/store archive must be readable and hold real files from the settings and the store."""
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode='r:gz') as tf:
            names = [m.name.lstrip('./') for m in tf.getmembers() if m.isfile()]
    except (tarfile.TarError, EOFError, OSError) as e:
        fail('the settings/store archive is not readable: %s' % e)
    if not any(n.startswith('store/techo5/') for n in names):
        fail('the settings/store archive holds no files under /store/techo5/; refusing an empty backup')
    if not any(n.startswith(('data/techo5-linux/', 'data/misc/echolocal/')) for n in names):
        fail('the settings/store archive holds no settings (/data/techo5-linux or /data/misc/echolocal); refusing an empty backup')


# ------------------------------------------------------------------------------------- the flash chip gate

def chip_verdict(text):
    """(ok, message, id): passes only when the probe shows exactly one nand_ids file and it reads a proven chip's id."""
    if not text.rstrip().endswith('PROBE_END'):
        return False, 'could not read the flash chip identity from the unit. Nothing was changed.', None
    vals = [ln[len('NAND_IDS '):] for ln in text.splitlines() if ln.startswith('NAND_IDS')]
    proven = ' and the '.join(PROVEN_CHIPS.values())
    if len(vals) == 1 and vals[0] in PROVEN_CHIPS:
        return True, 'flash chip %s' % PROVEN_CHIPS[vals[0]], vals[0]
    if len(vals) == 1 and re.fullmatch(r'[0-9a-f]{3,12}', vals[0]):
        return False, ('this Dot 4 has a different flash chip (id %s). Linux 6.18 is proven only on the %s, so this '
                       'unit stays on 4.9 until 6.18 has been tested on its chip. Nothing was changed.'
                       % (vals[0], proven)), None
    return False, ('could not tell which flash chip this Dot 4 has (its nand_ids read %r). Linux 6.18 is '
                   'proven only on the %s, so a unit whose chip cannot be identified stays on 4.9. Nothing was '
                   'changed.' % (vals, proven)), None


# ------------------------------------------------------------------------------------- the unit

HOSTKEY_RE = re.compile(r'^(ssh-[a-z0-9@.-]+|ecdsa-sha2-nistp[0-9]+|sk-[a-z0-9@.-]+) [A-Za-z0-9+/=]+$')


@contextlib.contextmanager
def no_interrupt():
    """Ctrl-C (and the Windows console break) does nothing while writes to the unit are in flight."""
    saved = {}
    for name in ('SIGINT', 'SIGBREAK'):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            saved[sig] = signal.signal(sig, signal.SIG_IGN)
        except (ValueError, OSError):
            pass
    try:
        yield
    finally:
        for sig, h in saved.items():
            signal.signal(sig, h)


def shield_kwargs():
    if os.name == 'nt':
        return {'creationflags': getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0x200) |
                getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)}
    return {'start_new_session': True}


class SshUnit:
    """One unit over SSH as root with a key. exec(cmd, data=None, shield=False) returns (status, stdout bytes);
    255 is ssh's own (could not connect). Host key: first contact is accept-new into a private temporary file
    (or strict from the start with --ssh-host-key); pin_to() then keeps that file in backups/<unit-id>/ and every
    later connection, the ones after the reboot too, is strict against it."""

    def __init__(self, host, key=None, ssh='ssh', host_key=None):
        self.host, self.key, self.ssh = host, key, ssh
        self.strict = False
        self.temp = None
        fd, self.known_hosts = tempfile.mkstemp(prefix='t5-known-hosts-')
        self.temp = self.known_hosts
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            if host_key:
                if not HOSTKEY_RE.match(host_key.strip()):
                    fail('--ssh-host-key must look like "<type> <base64>"')
                f.write('%s %s\n' % (host, host_key.strip()))
                self.strict = True
        if os.name != 'nt':
            os.chmod(self.known_hosts, 0o600)

    def ssh_args(self):
        kh = self.known_hosts
        if ' ' in kh or '"' in kh:
            kh = '"%s"' % kh
        a = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=%d' % PROBE_SECONDS,
             '-o', 'StrictHostKeyChecking=%s' % ('yes' if self.strict else 'accept-new'),
             '-o', 'UserKnownHostsFile=' + kh, '-o', 'GlobalKnownHostsFile=none',
             '-o', 'LogLevel=ERROR', '-o', 'ServerAliveInterval=15']
        if self.key:
            a += ['-i', self.key, '-o', 'IdentitiesOnly=yes']
        return a

    def pin_to(self, dest):
        """Keep the first contact's key in dest; an existing dest wins, so a changed key is a refusal."""
        if not os.path.exists(dest):
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copyfile(self.known_hosts, dest)
            if os.name != 'nt':
                os.chmod(dest, 0o600)
        self.known_hosts, self.strict = dest, True
        self.close()

    def close(self):
        if self.temp and os.path.exists(self.temp):
            os.remove(self.temp)
        self.temp = None

    def exec(self, cmd, data=None, shield=False, timeout=None):
        argv = [self.ssh] + self.ssh_args() + ['root@' + self.host, cmd]
        kw = shield_kwargs() if shield else {}
        try:
            p = subprocess.run(argv, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, **kw)
        except subprocess.TimeoutExpired:
            return 255, b''
        except OSError as e:
            fail('could not run %s: %s' % (self.ssh, e))
        return p.returncode, p.stdout


def confirm_go(yes, lines, word='INSTALL'):
    """One question before the first write; --yes answers it for a script."""
    if yes:
        return
    if not interactive():
        fail('nobody is at the terminal to confirm this; pass --yes to go on without asking')
    for line in lines:
        print('   ' + line)
    if input('   Type %s to go on: ' % word).strip() != word:
        fail('stopped; nothing was changed on the unit')



# ------------------------------------------------------------------------------------- the installer

def sq(s):
    return shlex.quote(s)


def rb_file(path):
    with open(path, 'rb') as f:
        return f.read()


def rt_file(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


STATE_DIR = '/data/misc/echolocal'
CONTROL_CHARS = re.compile(r'[\x00-\x1f\x7f]')

# ------------------------------------------------------------------------------------- the way back (items 7 and 10)

RETURN_FIT = RETURN_DIR + '/fit.img'
RETURN_TREE_LIST = RETURN_DIR + '/tree.list'
RETURN_TREE_TAR = RETURN_DIR + '/tree.tar'
RETURN_AUTH = RETURN_DIR + '/auth'
RETURN_MANIFEST = RETURN_DIR + '/manifest.json'
RETURN_SIG = RETURN_DIR + '/manifest.json.sig'
RETURN_ATTEMPTS = RETURN_DIR + '/attempts'
RETURN_PAYLOAD_WRITE = RETURN_DIR + '/payload-write'
RETURN_TOOLS = '/run/techo5/return-tools'
UPDATE_TXN = STORE + '/update-618/txn'
UPDATE_PENDING = STORE + '/update-618/pending-switch'
RETURN_STATES = ('staging', 'active', 'done', 'cancelling')
GO_BACK_WORD = 'GO-BACK'
HOOK_SECONDS = 90          # how long the 4.9 hook gets to move on-49 along before the installer does it (TODO(U16))

# The owner's words (design 9.1b, 10.7). The two mode messages are the same ones slotctl return49 prints.
USB_ONLY_TEXT = ('This Dot 4 does not have room for any way back to 4.9 after this update. Going back would need a full '
                 'reinstall over USB from a computer.')
NO_WIRELESS_TEXT = ('This unit does not have room for the wireless way back. Use the TECHO5 installer on your computer to go '
                    'back to 4.9.')
NO_ROOM_TEXT = ('This unit does not have room for the wireless way back right now. Free space (remove add-ons or logs) and '
                'try again.')
RETURN_RESCUE = '''
The return stopped. Do not unplug the unit and do not retry in a hurry.

  * If it says nothing was destroyed (the return was canceled, or never armed), the unit still runs 6.18 and you can
    run --way-back again.
  * If boot_b was being written, nothing boots until it is rewritten over USB: keep backups/<unit-id>/ whole (it
    holds recovery-b/, the unit's own 4.9 boot files) and open an issue with the output above (leave out your Wi-Fi
    name, keys and addresses). Every rescue is USB until the 6.18 rescue from userdata passes its tests (design section 8).
  * If the unit came back on 4.9 and this stopped later, run --way-back again: it resumes from the phase file on the unit.
  Full steps: ''' + DOC_LINK + '''
'''
USB_FAILURE = '''
The USB reinstall stopped after the flash was written. Do not unplug the unit.

  * The unit holds 4.9 in slot B with no slot A tree, or with the stale 6.18 records still there. Its rescue network
    (if the Wi-Fi came up) or the USB console is the way on; running --usb-reinstall again repeats the cleanup
    and the capacity proof with the figures then measured.
  * Whether the user data may be wiped to make room is the owner's decision and is not made here (design U45).
  Full steps: ''' + DOC_LINK + '''
'''
# The unit's store in the 4.9 rescue (no /store bind there): the push writes under it (push-brownie-rootfs.py S).
RESCUE_STORE = '/data/techo5-store/techo5'
# install-brownie.py:588-591: the write set and its order, and the name each volume's image has in build()'s result.
USB_WRITE_SET = (('boot_b', 'boot_b'), ('system_b', 'payload'), ('uboot_b', 'techo5b'), ('misc', 'misc_b'))


def parse_return_mode(text):
    """slotctl's reading of return-49-mode: `mode=X` on any line, else the first word of line 1. Only `installer-only` is
    anything but the usb message (fail closed)."""
    m = re.search(r'(?m)^mode=(\S+)', text)
    word = m.group(1) if m else (text.split('\n', 1)[0].split() or [''])[0]
    return 'installer-only' if word == 'installer-only' else 'usb-only'


# What 4.9 itself rewrites in slot a while it boots (boot.sh adds its service users to etc/passwd and etc/group) and the directories
# it writes runtime state and logs into. The tree is compared strictly BEFORE the reboot (here and in the ramdisk, before 4.9 can write);
# on 4.9 only these may differ. The list comes from reading boot.sh, not from a unit: a device read can add to it.
TREE_REWRITTEN = ('etc/passwd', 'etc/group', 'etc/resolv.conf', '.ash_history', 'root/.ash_history')
TREE_VOLATILE = ('var/', 'tmp/', 'run/')


def tree_drift(recorded, now, fresh=False):
    """Paths where the tree now differs from the recorded list, apart from the ones a 4.9 boot rewrites or adds. A `fresh` tree came
    out of a release and has booted once since the ramdisk compared all of it with the signed list: that boot added its own files
    and put links to the store and /data in place of some folders (boot.sh), so there only what the release had is looked at."""
    def parse(b):
        out = {}
        for ln in b.decode('utf-8', 'replace').splitlines():
            if ln.startswith('l  '):
                path, _, target = ln[3:].partition('  ')
                out[path] = 'l ' + target
            elif ln.startswith('x  '):
                out[ln[3:]] = 'x'
            else:
                h, _, path = ln.partition('  ')
                out[path] = h
        return out
    a, b = parse(recorded), parse(now)
    ok = lambda p: p in TREE_REWRITTEN or p.startswith(TREE_VOLATILE)
    if fresh:
        linked = {p for p, v in b.items() if v.startswith(('l /store/techo5/', 'l /data/'))}

        def moved(p):
            parts = p.split('/')
            return any('/'.join(parts[:i]) in linked for i in range(1, len(parts) + 1))
        return sorted(p for p in a if a[p] != b.get(p) and not ok(p) and not moved(p))
    return sorted(p for p in set(a) | set(b) if a.get(p) != b.get(p) and not ok(p))


def tree_list_from_tar(path):
    """The file list the boot ramdisk makes of an unpacked 4.9 tree (tree_listing's format), from the tarball itself. The ramdisk's
    t5-sigverify makes its own and refuses the return when the two differ."""
    rows = {}
    with tarfile.open(path, 'r:gz') as t:
        for m in t:
            name = m.name[2:] if m.name.startswith('./') else m.name
            if name in ('', '.') or m.isdir():
                continue
            if m.issym():
                rows[name] = 'l  %s  %s' % (name, m.linkname)
            elif m.islnk():
                rows[name] = rows[m.linkname[2:] if m.linkname.startswith('./') else m.linkname][:64] + '  ' + name
            elif m.isfile():
                h = hashlib.sha256()
                f = t.extractfile(m)
                for b in iter(lambda: f.read(1 << 20), b''):
                    h.update(b)
                rows[name] = h.hexdigest() + '  ' + name
            else:
                fail('%s in the 4.9 system is neither a file nor a link' % name)
    return ''.join(rows[n] + '\n' for n in sorted(rows, key=lambda n: ('./' + n).encode())).encode()


def mb(n):
    return '%.1f MB' % (n / 1e6)


class ReturnFront:
    """--way-back (design 16 item 7): stage the return, arm it, reboot into the ramdisk return mode, follow the phases.
    Every write to the unit is under the update lock, behind a guard that the gate is this return's (id, state, direction)
    and that the phase file is where the step expects it. Slot A, the TEEs, idme, persist and misc are never written; the
    only volume the installer writes is system_b, with the payload, on 4.9, when the 4.9 hook is not there (TODO(U16))."""

    # --- guards and writes
    def rguard(self, states=None, phases=None, absent=False):
        if absent:
            g = '[ ! -e %s ] || exit 66; ' % GATE
        else:
            pats = '|'.join('"%s %s return"' % (self.mid, s) for s in states)
            g = ('case "$(sed -n \'s/^id=//p\' %s) $(sed -n \'s/^state=//p\' %s) $(sed -n \'s/^direction=//p\' %s)" in %s) ;; '
                 '*) exit 66;; esac; ' % (GATE, GATE, GATE, pats))
        if phases == 'any':
            return g
        if phases is None:
            return g + '[ ! -e %s ] || exit 67; ' % PHASE
        pp = '|'.join('"%s"' % p for p in phases)
        return g + 'case "$(sed -n \'1{s/ .*//;p}\' %s)" in %s) ;; *) exit 67;; esac; ' % (PHASE, pp)

    def rput(self, path, data, states, phases, what):
        self.put(path, data, None, what, guard=self.rguard(states, phases))

    def rremove(self, paths, states, phases, what):
        self.remove(paths, None, what, guard=self.rguard(states, phases))

    def rgate_text(self, state):
        g = dict(self.rgate) if getattr(self, 'rgate', None) else {'id': self.mid, 'owner': 'installer',
                                                                    'time': int(self.wallclock()), 'direction': 'return'}
        g['state'] = state
        return kv_text(g)

    def rset_gate(self, state, was, phases='any'):
        self.put(GATE, self.rgate_text(state), None, 'the gate (%s)' % state, guard=self.rguard(was, phases))
        self.rstate = state

    def read_phase(self):
        """(phase word, {field: value}) of the phase file, or None when there is none."""
        t = self.rd(PHASE)
        if t is None:
            return None
        parts = (t.split('\n', 1)[0].split() or [''])
        return parts[0], dict(p.split('=', 1) for p in parts[1:] if '=' in p)

    def return_mode(self):
        t = self.rd(RETURN_MODE)
        return None if t is None else parse_return_mode(t)

    def return_tools(self):
        """What the boot ramdisk can do for the return (it publishes the list under /run, like the kernel ABI)."""
        rc, out = self.sh_rc('cat %s' % RETURN_TOOLS)
        return out.decode('utf-8', 'replace').split() if rc == 0 else []

    def df_avail(self):
        df = self.sh('df -k /data | tail -1', 'reading free space').split()
        if len(df) < 4 or not df[3].isdigit():
            fail('could not read the free space on /data')
        return int(df[3]) * 1024

    def find_backup(self):
        """The newest backup set of this unit that verifies and, while the unit still has its way-back set, is the same
        files (design 9.1b step 1, U32: they cannot be rebuilt, so a missing or different file is a refusal)."""
        root = os.path.join(self.a.backups, self.unit_id)
        names = [d for d in (os.listdir(root) if os.path.isdir(root) else []) if re.fullmatch(r'original|set-\d+', d)]
        names.sort(key=lambda d: 1 if d == 'original' else int(d[4:]), reverse=True)
        wsums = self.rd(WAYBACK + '/SHA256SUMS')
        why = []
        for name in names:
            self.bdir = os.path.join(root, name)
            try:
                self.verify_backup()
            except Fail as e:
                why.append('%s: %s' % (name, e))
                continue
            if wsums is not None and self.wb_sums.decode() != wsums:
                why.append('%s: its recovery-b/SHA256SUMS differs from the unit\'s way-back-4.9/SHA256SUMS' % name)
                continue
            self.set_name = name
            return name
        fail('keep your installer backup folder: no backup set of this unit (%s) verifies (%s); the per-unit boot files cannot be '
             'rebuilt (design U32), so nothing was changed' % (root, '; '.join(why) or 'none found'))

    def uboot_pinned_ok(self):
        """uboot_b already holds the pinned 6.18 loader (D3, 9.1b step 4): its own length, its hash against the pin."""
        a, pins = self.a, {}
        if not self.spec().clock:          # a pins file's uboot line is the plain Dot 4's loader, never the clock model's
            pins = dict(load_pins(PINS_FILE))
            pins.update(load_pins(a.pins) if a.pins else {})
        if a.expect_uboot_sha256:
            pins['uboot'] = a.expect_uboot_sha256.lower()
        pins.setdefault('uboot', self.spec().uboot_618)
        v = self.vols['uboot_b']
        ul = self.image_length(v)
        return ul is not None and ul <= UBOOT_SLOT_LIMIT and self.remote_sha(v['dev'], ul) == pins['uboot']

    def slot_a_state(self):
        """The table of 9.1b step 3: S0 legacy tree, S1 nothing, S2 a.img.part, S3 a.img, with the bytes each would reclaim."""
        tree, img, part = self.a_tree_ok(), self.exists(STORE + '/slots/a.img'), self.exists(STORE + '/slots/a.img.part')
        ast = (self.rd(STORE + '/slots/a.state') or '').split()
        ast = ast[0] if ast else None
        if img and not tree:
            return 'S3', self.file_size(STORE + '/slots/a.img') or 0
        if part and not img and not tree:
            return 'S2', self.file_size(STORE + '/slots/a.img.part') or 0
        if tree and not img and not part and ast == 'good':
            return 'S0', 0
        if not tree and not img and not part and ast == 'installing':
            return 'S1', 0
        fail('slot a is in a state the way back does not handle (tree %s, a.img %s, a.img.part %s, a.state %s); nothing was changed'
             % (tree, img, part, ast))

    def reuse_problem(self):
        """None when the 4.9 tree in slots/a is the install-time tree (S0, 9.3a): it equals the computer's copy of tree.list
        and the way-back set on the unit verifies. Else why not."""
        if self.rd(WAYBACK + '/SHA256SUMS') is None:
            return 'the way-back set (way-back-4.9/) is not on the unit'
        try:
            if self.parse_wayback(WAYBACK) != {f: sha256_bytes(self.wb[f]) for f in WAYBACK_FILES}:
                return 'the way-back set on the unit is not the one in your backup folder'
        except Fail as e:
            return str(e)
        if self.tree_listing() != self.wb['tree.list']:
            return 'the 4.9 tree in slot a is not the one that was installed (its file list differs from your backup)'
        return None

    # --- the front end
    def way_back(self):
        a = self.a
        for flag, name in (('abort', '--abort'), ('release_gate', '--release-gate'), ('choose_618', '--choose-618'),
                           ('finish_choice', '--finish-choice'), ('reset_stale_618', '--reset-stale-618'),
                           ('usb_reinstall', '--usb-reinstall')):
            if getattr(a, flag):
                fail('--way-back does not go with %s' % name)
        self.say('the way back to 4.9%s' % (' (dry run)' if self.dry else ''))
        self.connect_checks()
        mode = self.return_mode()           # FIRST, before anything else is looked at or staged (10.7)
        if mode == 'usb-only':
            fail(USB_ONLY_TEXT)
        self.unit_id = self.unit_identity()
        kh = os.path.join(a.backups, self.unit_id, 'known_hosts')
        if os.path.isfile(kh):
            self.unit.pin_to(kh)
        g = self.read_gate()
        if g is not None:
            return self.return_resume(g, mode)
        if self.exists(PHASE) or self.exists(RETURN_DIR):
            fail('a return phase or staged return files are on the unit without a gate; not touching them')
        if self.running != '618':
            if self.exists(CHOSE_49) and not self.stale_members('returned-49'):
                note('this unit already went back to 4.9 (chose-4.9, no 6.18 records left); nothing to do')
                return True
            fail('the unit runs 4.9: this goes back from 6.18')
        return self.return_fresh(mode)

    def return_start_state(self):
        self.vols = self.discover()
        if set(self.vols) != set(EXPECTED_VOLS):
            fail('the UBI volumes are not the expected 13 (missing %s, extra %s)'
                 % (sorted(set(EXPECTED_VOLS) - set(self.vols)), sorted(set(self.vols) - set(EXPECTED_VOLS))))
        self.misc0 = sha256_bytes(self.read_misc())
        self.allow_marker = set()
        if self.running == '49' and self.exists(RETURN_PAYLOAD_WRITE):
            self.tolerate_damaged = True        # a cut payload write is being handled: DAMAGED_LINE (a tool's read) is not an error
            ph = self.read_phase()
            if ph and ph[0] == 'on-49':
                self.allow_marker = {'system_b'}
        self.base = self.baseline()
        self.mid = None
        self.rgate = None

    def return_fresh(self, mode):
        a = self.a
        self.return_start_state()
        rec = self.read_records()
        if rec['slot-volumes'] is not None or rec['slot-volumes-618'] is None:
            fail('the store is not a 6.18 image-mode store (the 6.18 marker is missing or the old marker is there)')
        if self.exists(CHOSE_49) or self.exists(INPLACE_PENDING):
            fail('this unit already went back to 4.9, or an in-place update is pending')
        if self.exists(UPDATE_TXN) or self.exists(UPDATE_PENDING):
            fail('an update is pending on the unit (update-618/); finish or cancel it first. Nothing was changed')
        if self.sh_rc('slotctl verify b')[0] != 0:
            fail('slot b is not good; the way back needs it as the fallback. Run a 6.18 update to rewrite it (design 9.1b). '
                 'Nothing was changed')
        self.find_backup()
        fit = self.wb['boot_b.img']
        check_fit(fit, 'the 4.9 boot image in your backup', BOOT_SLOT_LIMIT)
        if not self.uboot_pinned_ok():
            fail('uboot_b is not the pinned 6.18 loader; not going back from here')
        state, reclaim = self.slot_a_state()
        problem = self.reuse_problem() if state == 'S0' else 'slot a is not the legacy 4.9 tree (%s)' % state
        reuse = problem is None
        if mode is None:
            entry = 'wireless'
            tools = self.return_tools()
            if 'boot_b_writer' not in tools:
                fail('this unit\'s boot ramdisk has no boot_b writer yet; the way back is not available. Nothing was changed')
            if not reuse:
                if 'sig_verifier' not in tools:
                    fail('%s, so the way back needs a downloaded 4.9 system, and this unit\'s boot ramdisk cannot check one. Update '
                         'its 6.18 kernel first. Nothing was changed' % problem)
                self.download_49()
        else:
            entry = 'streamed'
        self.admission(entry, state, reuse, reclaim, len(fit))
        note('the way back is %s from state %s%s' % (entry, state, ' (the 4.9 tree in slot a is reused)' if reuse else ''))
        if entry == 'streamed':
            tools = self.return_tools()
            for need, why in (('boot_b_writer', 'boot_b writer'), ('channel_tool', 'installer channel')):
                if need not in tools:
                    fail('this unit\'s boot ramdisk has no %s (TODO(U31): the streamed way back is not built); nothing was '
                         'staged or deleted' % why)
        if self.dry:
            note('dry run: every check passes; nothing was written')
            return True
        self.confirm_return(entry, state)
        self.check_protected('before staging the return')
        with no_interrupt():
            self.stage_return(entry, reuse, fit)
            self.request_and_arm(entry)
        return self.follow_return(entry)

    def admission(self, entry, state, reuse, rc, f_bytes):
        """9.1b step 3: P1 `A_now >= F + M` before anything is staged or deleted (also the wireless reuse: the FIT is staged);
        P2 `A_now + Rc >= F + s49_new_bound + M` for the streamed tree. W is never credited, `Rc` is what the table says."""
        a_now, m = self.df_avail(), MARGIN + GROWTH_RESERVE
        note('space: %s free on the unit, boot image %s, margin %s' % (mb(a_now), mb(f_bytes), mb(m)))
        if a_now < f_bytes + m:
            fail('not enough room to stage the 4.9 boot image (check P1, before anything is staged or deleted): %s free, %s '
                 'needed, %s short. Free space (remove add-ons or logs) and try again' % (mb(a_now), mb(f_bytes + m),
                                                                                       mb(f_bytes + m - a_now)))
        if entry == 'streamed' and not reuse:
            if self.a.s49_new_bound is None:
                fail('--s49-new-bound is needed: it is the tree_flash_bytes of the 4.9 release\'s signed manifest')
            need = f_bytes + self.a.s49_new_bound + m
            if a_now + rc < need:
                fail('not enough room for the 4.9 tree after the old slot a is gone (check P2): %s free plus %s the %s step '
                     'gives back, %s needed, %s short. Nothing was changed' % (mb(a_now), mb(rc), state, mb(need),
                                                                              mb(need - a_now - rc)))
        if entry == 'wireless' and not reuse:
            # The tarball stays on the unit until 4.9 runs, beside the unpacked tree. The second check is the ramdisk's own
            # (rp_space_ok): only a finished slot image gives its room back.
            # The small files beside the tarball and what UBIFS adds come out of STAGING_SLACK, so the ramdisk does not find less room.
            tar, m = os.path.getsize(self.dl['tar']) + STAGING_SLACK, MARGIN + GROWTH_RESERVE
            after = a_now - f_bytes - tar + (rc if state == 'S3' else 0)
            need = self.dl['entry']['tree_flash_bytes'] + m
            short = max(f_bytes + tar + m - a_now, need - after)
            if short > 0:
                fail('%s The 4.9 system does not fit: %s short. Nothing was changed' % (NO_ROOM_TEXT, mb(short)))

    def download_49(self):
        """The signed 4.9 release (--release), its tarball and the file list, checked here before anything goes to the unit. The unit's
        boot ramdisk checks all of it again (t5-sigverify) except the expiry: it has no clock."""
        if GATE_RELEASE_MIN is None:
            fail('no 4.9 release is known yet that can finish the way back (TODO U10); nothing was changed')
        self.say('getting the 4.9 system')
        rel = self.RELEASE(REPO, self.a.release or 'latest', self.a.work)
        self.manifest_fresh(rel.manifest)
        entry = self.signed_49(rel.manifest)
        path = rel.rootfs(ROOTFS_KEY_49)
        if os.path.getsize(path) != entry['size']:
            fail('the 4.9 system of %s is not the size its signed manifest says; nothing was changed' % rel.version)
        self.staged_manifest = rel.manifest
        self.dl = {'raw': rel.raw, 'sig': rel.sig, 'entry': entry, 'tar': path, 'list': tree_list_from_tar(path), 'version': rel.version}
        note('TECHO5 %s on Linux 4.9: %s to send' % (rel.version, mb(entry['size'])))

    def manifest_fresh(self, manifest):
        t = manifest.get('expires')
        if not t:
            return
        try:
            end = datetime.datetime.strptime(t, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=datetime.timezone.utc).timestamp()
        except (TypeError, ValueError):
            fail('the release manifest has an expiry that cannot be read (%r)' % t)
        if self.wallclock() >= end:
            fail('the signed manifest of %s expired on %s. Check this computer\'s clock, or try again later' % (manifest.get('version'), t))

    def signed_49(self, manifest):
        """The Dot 4's 4.9 entry of a signed manifest, once the release is new enough and the entry is whole (the ramdisk's rules)."""
        v = re.fullmatch(r'v(\d+)\.(\d+)\.(\d+)', str(manifest.get('version')))
        floor = self.spec().release_min
        if not v or tuple(int(x) for x in v.groups()) < tuple(floor):
            fail('release %s is older than the first 4.9 release that can finish the way back (%s)'
                 % (manifest.get('version'), '.'.join(str(x) for x in floor)))
        e = (manifest.get('rootfs') or {}).get(ROOTFS_KEY_49) or {}
        if not re.fullmatch(r'[0-9a-f]{64}', str(e.get('sha256'))) or \
                not all(isinstance(e.get(k), int) and e[k] > 0 for k in ('size', 'tree_flash_bytes')):
            fail('release %s does not say how large its Dot 4 system is, so it cannot be put back' % manifest.get('version'))
        return e

    def confirm_return(self, entry, state):
        lines = ['This takes unit %s back to TECHO5 on Linux 4.9%s (%s way back, slot a was %s).'
                 % (self.unit_id, ', release ' + self.dl['version'] if self.dl else '', entry, state),
                 'It puts the 4.9 boot image in boot_b and the 4.9 rescue payload in system_b, and reboots the unit. Slot A '
                 'and misc are not touched.',
                 'Keep the Dot plugged in until it says done. Your backup folder is %s.' % os.path.join(self.a.backups, self.unit_id)]
        confirm_go(self.a.yes, lines, GO_BACK_WORD)

    def auth_text(self, entry, reuse, fit, tree_list):
        payload = self.wb['system_b-payload.sqfs']
        kind = 'local' if reuse else 'manifest' if entry == 'wireless' else 'streamed'
        d = {'id': self.mid, 'board': 'brownie', 'entry': entry, 'kind': kind,
             'unit': self.unit_id, 'nonce': secrets.token_hex(8), 'authorized_at': int(self.wallclock()),
             'fit_sha256': sha256_bytes(fit), 'fit_size': len(fit), 'tree_list_sha256': sha256_bytes(tree_list),
             'payload_sha256': sha256_bytes(payload), 'payload_size': len(payload)}
        if kind == 'manifest':
            # the names of what was staged; what the tarball must be, the ramdisk takes from the signed manifest itself
            d.update(manifest_sha256=sha256_bytes(self.dl['raw']), release=self.dl['version'])
            return kv_text(d)
        # need_bytes: what must still be free after the FIT is staged, for the tree of a replaced slot a;
        # a reused tree needs nothing more
        d['need_bytes'] = 0 if reuse else (self.a.s49_new_bound or 0) + MARGIN + GROWTH_RESERVE
        if self.a.s49_new_bound is not None:
            d['s49_new_bound'] = self.a.s49_new_bound
        return kv_text(d)

    def stage_return(self, entry, reuse, fit):
        """Gate `staging` FIRST, then the files, then `active` (9.1). Each file is read back; a failure takes the cancelling path."""
        self.mid = secrets.token_hex(8)
        self.rgate = None
        self.say('staging the return on the unit')
        self.put(GATE, self.rgate_text('staging'), None, 'the gate (staging)', guard=self.rguard(absent=True))
        self.rstate = 'staging'
        try:
            tree_list = self.dl['list'] if self.dl else self.wb['tree.list']
            files = [(RETURN_FIT, fit, 'the staged boot image'), (RETURN_TREE_LIST, tree_list, 'the staged tree list')]
            if self.dl:
                with open(self.dl['tar'], 'rb') as f:
                    files += [(RETURN_TREE_TAR, f.read(), 'the staged 4.9 system'), (RETURN_MANIFEST, self.dl['raw'], 'the release manifest'),
                              (RETURN_SIG, self.dl['sig'], 'the release signature')]
            files.append((RETURN_AUTH, self.auth_text(entry, reuse, fit, tree_list), 'the return authorization'))
            for path, data, what in files:
                self.rput(path, data, ('staging',), None, what)
            self.rset_gate('active', ('staging',), None)
        except Fail:
            self.cancel_return(quiet=True)
            raise

    def still_fresh(self):
        """The last looks at the expiry of a staged download: before the return is armed and before the restart. The boot ramdisk has no
        clock, and once slot a is touched finishing is the only safe way."""
        if self.staged_manifest is None:
            return
        try:
            self.manifest_fresh(self.staged_manifest)
        except Fail as e:
            self.cancel_return(quiet=True)
            fail('%s. The staging was removed; nothing was destroyed. Run it again to download the current release' % e)

    def request_and_arm(self, entry):
        """slotctl return49 for the wireless entry (it reads the mode first, checks the assets and slot b, writes requested then
        armed). The streamed entry writes the two phases itself: slotctl refuses an installer-only unit, by design."""
        self.still_fresh()
        if entry == 'wireless':
            rc = self.locked('slotctl return49', 'slotctl return49', guard=self.rguard(('active',), None))
            if rc != 0:
                why = self.last_out.strip() or 'status %s' % rc
                self.cancel_return(quiet=True)
                fail('slotctl return49 refused: %s. The staging was removed; nothing was destroyed' % why)
            return
        line = 'requested id=%s entry=streamed\n' % self.mid
        self.rput(PHASE, line, ('active',), None, 'the phase (requested)')
        self.rput(PHASE, line.replace('requested', 'armed', 1), ('active',), ('requested',), 'the phase (armed)')

    def cancel_return(self, quiet=False):
        """The cancelling path of 9.1: the gate says `cancelling` BEFORE anything is deleted, then the phase file, then the
        staged files, the gate LAST. Allowed only while nothing was destroyed (no phase, requested or armed)."""
        if not quiet:
            note('canceling the return (nothing was destroyed)')
        if self.rstate != 'cancelling':
            self.rset_gate('cancelling', ('staging', 'active'), ('', 'requested', 'armed'))
        self.rremove([PHASE], ('cancelling',), ('', 'requested', 'armed'), 'removing the return phase')
        self.rremove([RETURN_DIR], ('cancelling',), None, 'removing the staged return files')
        self.rremove([GATE], ('cancelling',), None, 'removing the gate')
        self.rstate = None
        self.rgate = None

    # --- following the unit
    def ramdisk_words(self):
        """What the boot ramdisk said about the return last, from the kernel log of this boot."""
        rc, out = self.sh_rc('dmesg')
        said = re.findall(r'init-brownie: return mode: (.*)', out.decode('utf-8', 'replace')) if rc == 0 else []
        return '. It said: ' + said[-1].strip() if said else ''

    def follow_return(self, entry):
        self.wrote = True
        old = self.boot_id()
        if not old:
            fail('could not read the boot id before the reboot; not rebooting')
        self.say('rebooting into the return mode')
        self.verify_misc_same('before the reboot')
        self.still_fresh()
        self.restart(guard=self.rguard(('active',), ('armed',)))
        self.wait_boot(old, '', 'reboot into the return mode')
        un = self.kernel() or ''
        if un.startswith('4.9.'):
            self.running = '49'
            self.vols = self.discover()
            return self.finish_on_49()
        self.running = '618'
        g, ph = self.read_gate(), self.read_phase()
        if g is None and ph is None:
            fail('the unit started 6.18 again and ended the return before touching anything (the boot ramdisk canceled it; '
                 'nothing was destroyed)%s. It can be started again with --way-back' % self.ramdisk_words())
        if ph is not None and ph[0] == 'armed':
            if ph[1].get('entry') == 'streamed':
                return self.stream_tree()
            fail('the unit is on 6.18 and the return is still armed (the boot ramdisk handed back without going on). Nothing was '
                 'destroyed; run --way-back again to try again')
        fail('the unit is on 6.18 and the return is at %r with the gate held; the boot ramdisk owns it from here (see the rescue text)'
             % (ph[0] if ph else 'no phase'))

    def stream_tree(self):
        """TODO(U31): the streamed way back's channel: the ramdisk's hello bound to the transaction id, then the 4.9 tree streamed
        from this computer into the emptied slot a, hashed against the signed manifest (U40). Neither side exists, so this refuses
        BEFORE any destructive step (no hello is answered, so the ramdisk deletes nothing) and takes the return back."""
        self.cancel_return()
        fail('the streamed way back cannot go on: the installer channel is not built (TODO(U31)) and the signed 4.9 tree is not '
             'available (TODO(U40)). Nothing was destroyed and the unit still runs 6.18')

    def verify_misc_same(self, what):
        if sha256_bytes(self.read_misc()) != self.misc0:
            freeze('%s: misc changed (the way back never writes it)' % what)

    def return_resume(self, g, mode):
        if g.get('direction') == 'move':
            fail('a move to 6.18 is in progress on the unit (gate %s); finish it by running the installer without --way-back'
                 % g.get('state'))
        if g.get('direction') != 'return' or not re.fullmatch(r'[A-Za-z0-9._-]+', g.get('id', '')) or g.get('state') not in RETURN_STATES:
            fail('the gate on the unit (%s) is not a return this installer knows; not touching it' % kv_text(g).replace('\n', ' '))
        self.return_start_state()
        self.mid, self.rgate, self.rstate = g['id'], dict(g), g['state']
        ph = self.read_phase()
        note('an earlier run left the return at gate state %s, phase %s; resuming from there' % (self.rstate, ph[0] if ph else 'none'))
        self.find_backup()
        if self.dry:
            note('dry run: the return can be resumed; nothing was written')
            return True
        entry = (ph[1].get('entry') if ph else None) or kv(self.rd(RETURN_AUTH) or '').get('entry') or 'wireless'
        was = self.rstate
        if was in ('staging', 'cancelling'):
            self.cancel_return()
            if was == 'cancelling':
                note('the canceled return was cleaned up; nothing was destroyed')
                return True
            note('the unfinished staging was removed; starting again')
            return self.return_fresh(mode)
        if self.running == '49':
            self.vols = self.discover()
            return self.finish_on_49()
        if self.rstate == 'done':
            fail('the return finished on the unit but it runs 6.18 with its gate in state done; not touching it (see the rescue text)')
        auth = kv(self.rd(RETURN_AUTH) or '')
        if entry == 'streamed' and (ph is None or ph[0] in ('requested', 'armed')) and 'channel_tool' not in self.return_tools():
            return self.stream_tree()           # the channel comes before any phase is written; the return is taken back
        if ph is None:
            self.check_staged(auth)
            self.request_and_arm(entry)
        elif ph[0] == 'requested':
            self.check_staged(auth)
            self.still_fresh()
            self.rput(PHASE, 'armed id=%s entry=%s\n' % (self.mid, entry), ('active',), ('requested',), 'the phase (armed)')
        elif ph[0] == 'armed':
            self.check_staged(auth)
        elif ph[0] in ('a-installing', 'a-valid') and entry == 'streamed':
            # 9.1b step 7: the rerun re-arms (attempts=0) and the stream restarts: both need the channel
            self.streamed_resume_admission(auth)
            return self.stream_tree_resume()
        else:
            fail('the return is at phase %r on 6.18: the boot ramdisk owns it from here and the installer writes nothing (see the '
                 'rescue text)' % ph[0])
        return self.follow_return(entry)

    def streamed_resume_admission(self, auth):
        """S4 (9.1b step 3): no P1 (the FIT is staged); the remaining stream plus M must fit. The bytes already streamed are
        not known without the progress record (TODO(U31)), so the whole bound is assumed remaining."""
        bound = int(auth.get('s49_new_bound') or 0)
        a_now, m = self.df_avail(), MARGIN + GROWTH_RESERVE
        if a_now < bound + m:
            fail('not enough room to finish the 4.9 tree (check S4): %s free, %s needed, %s short' % (mb(a_now), mb(bound + m), mb(bound + m - a_now)))

    def stream_tree_resume(self):
        """TODO(U31): re-arm (attempts=0, under the lock) and stream again. Refuses before writing anything."""
        fail('the streamed way back is past a-installing and needs the installer channel to go on (TODO(U31)); it is not built, so '
             'nothing was changed. The unit boots its fallback slot with the gate held')

    def check_staged(self, auth):
        """The staged assets still are what auth names (and the FIT is the one in the backup), before arming or rebooting."""
        for path, key in ((RETURN_FIT, 'fit_sha256'), (RETURN_TREE_LIST, 'tree_list_sha256')):
            want = auth.get(key, '')
            if not re.fullmatch(r'[0-9a-f]{64}', want) or self.file_sha(path) != want:
                fail('%s is missing or not the one the return authorization names; nothing was changed' % path)
        if auth.get('fit_sha256') != sha256_bytes(self.wb['boot_b.img']):
            fail('the staged boot image is not the one in your backup folder; nothing was changed')
        if auth.get('kind') == 'manifest':
            raw, sig = (self.rd(RETURN_MANIFEST) or '').encode(), (self.rd(RETURN_SIG) or '').encode()
            if sha256_bytes(raw) != auth.get('manifest_sha256'):
                fail('the staged release manifest is not the one the return authorization names; nothing was changed')
            verify_manifest(raw, sig)
            self.staged_manifest = json.loads(raw.decode('utf-8'))
            if GATE_RELEASE_MIN is None or self.file_sha(RETURN_TREE_TAR) != self.signed_49(self.staged_manifest)['sha256']:
                fail('the staged 4.9 system is not the one the release signed; nothing was changed')

    # --- 4.9 side (design 9.2); TODO(U16): the unit's own resume hook is not built, the installer does what it would
    def verify_49(self, auth):
        """9.2: the facts before on-49: boot_b is the way-back image, uboot_b the pinned 6.18 loader, slot a booted and its tree
        the recorded one. Any mismatch freezes."""
        if not self.facts49():
            freeze('the unit is not a 4.9 boot from slot a with its store')
        fs, fz = auth.get('fit_sha256', ''), auth.get('fit_size', '')
        if not fz.isdigit() or self.remote_sha(self.vols['boot_b']['dev'], int(fz)) != fs:
            freeze('boot_b is not the staged 4.9 image')
        if fs != sha256_bytes(self.wb['boot_b.img']):
            freeze('the staged 4.9 image is not the one in your backup folder')
        if not self.uboot_pinned_ok():
            freeze('uboot_b is not the pinned 6.18 loader')
        want = (self.rd(RETURN_TREE_LIST) or '').encode()
        if not want or sha256_bytes(want) != auth.get('tree_list_sha256'):
            freeze('the staged tree list is not the one the return authorization names')
        # a downloaded tree has no list in the backup folder: the ramdisk wrote this one from the signed tarball
        if auth.get('kind') != 'manifest' and want != self.wb['tree.list']:
            freeze('the staged tree list is not the one in your backup folder')
        bad = tree_drift(want, self.tree_listing(), fresh=auth.get('kind') == 'manifest')
        if bad:
            freeze('the 4.9 tree in slot a differs from the recorded one beyond what a 4.9 boot rewrites: %s' % ', '.join(bad[:5]))

    def finish_on_49(self):
        self.say('the unit is on 4.9; finishing the way back')
        self.wrote = True
        if not self.facts49():
            freeze('the unit answers on 4.9 but not as a boot from slot a with its store')
        if self.rstate == 'done':
            return self.return_cleanup()
        ph = self.read_phase()
        if ph is None or ph[0] not in ('records', 'boot-written', 'on-49', 'payload-restored'):
            fail('the unit runs 4.9 but the return is at phase %r, which this does not finish (see the rescue text)' % (ph[0] if ph else None))
        auth = kv(self.rd(RETURN_AUTH) or '')
        entry = ph[1].get('entry', 'wireless')
        word = ph[0]
        if word in ('records', 'boot-written'):
            self.verify_49(auth)
            word = self.wait_hook(word)
            if word in ('records', 'boot-written'):
                note('no 4.9 hook moved the return on (TODO(U16)): the installer does it')
                self.rput(PHASE, 'on-49 id=%s entry=%s by=installer\n' % (self.mid, entry), ('active',), ('records', 'boot-written'),
                          'the phase (on-49)')
                word = 'on-49'
                ph = self.read_phase()
        if word == 'on-49':
            self.verify_49(auth)
            # an on-49 the installer wrote itself (by=installer) is its own to finish, also after a cut; one the unit's hook wrote
            # is the hook's: give it time and never write system_b beside it
            if ph[1].get('by') != 'installer':
                word = self.wait_hook('on-49', until='payload-restored')
            if word == 'on-49':
                self.restore_payload(auth)
        ph = self.read_phase()
        if ph is None or ph[0] != 'payload-restored':
            fail('the payload restore did not reach payload-restored (phase %r); nothing more was done' % (ph[0] if ph else None))
        self.rset_gate('done', ('active',), 'any')
        return self.return_cleanup()

    def wait_hook(self, word, until=None):
        """Give the 4.9 hook (U16, not built) a bounded time to move the phase along itself; the new phase word, or `word`."""
        deadline = self.clock() + self.a.hook_seconds
        while self.clock() <= deadline:
            ph = self.read_phase()
            w = ph[0] if ph else None
            if w not in (word, 'records', 'boot-written') or (until and w == until):
                return w
            self.sleep(POLL_SECONDS)
        if until:
            fail('the unit\'s 4.9 hook began the payload restore but did not finish it in %d seconds; not writing system_b at the same time'
                 % self.a.hook_seconds)
        return word

    def cut_state(self, vol):
        """(update marker, storage-error count) of system_b: what tells a cut payload write from a sticky fault (9.2)."""
        name = vol['dev'].rsplit('/', 1)[1]
        rc, out = self.sh_rc('m=$(cat /sys/class/ubi/%s/upd_marker); d=$(dmesg) && [ -n "$d" ] || exit 4; '
                              'n=$(printf "%%s\\n" "$d" | grep -vF %s | grep -ciE %s); echo "MARK=$m ERR=$n"'
                              % (name, sq(DAMAGED_LINE), sq(DMESG_ERRORS)))
        m = re.fullmatch(r'MARK=(\d+) ERR=(\d+)', out.decode().strip()) if rc == 0 else None
        return (int(m.group(1)), int(m.group(2))) if m else (None, None)

    def known_cut(self, vol):
        """9.2: a payload write cut and told from a sticky fault: the phase is on-49, our payload-write record exists, the UBI update
        marker is set on system_b, and dmesg has no storage errors."""
        return self.cut_state(vol) == (1, 0) and self.exists(RETURN_PAYLOAD_WRITE)

    def restore_payload(self, auth):
        """The payload into system_b (9.2), and `payload-restored`, in ONE locked call: the write, a hash check of what was written,
        and the phase rename happen under one hold of the lock, so nothing can run between them.

        CONTRACT FOR THE UNIT'S 4.9 HOOK (TODO(U16)): the phase `on-49 ... by=installer` belongs to the installer. The hook must
        leave it alone and never write system_b beside the installer; an `on-49` without `by=installer` is the hook's own and the
        installer then only waits for `payload-restored`."""
        want = self.wb['system_b-payload.sqfs']
        w = self.rd(WAYBACK + '/SHA256SUMS')
        if w is not None and self.parse_wayback(WAYBACK).get('system_b-payload.sqfs') != sha256_bytes(want):
            freeze('the payload in the unit\'s way-back set is not the one in your backup folder')
        if auth.get('payload_sha256') != sha256_bytes(want) or auth.get('payload_size') != str(len(want)):
            freeze('the payload in your backup folder is not the one the return authorization expects')
        vol = self.vols['system_b']
        target = self.padded_sha(want, vol)
        resumed = self.exists(RETURN_PAYLOAD_WRITE)
        tries = 2
        blind = False                   # the volume carries the marker of a cut write: it is not read before its rewrite
        if resumed:
            # the marker and the storage-error count FIRST, before anything reads system_b (a read of a marked volume fails and
            # logs an error of its own)
            mark, errs = self.cut_state(vol)
            if mark == 1:
                if errs != 0:
                    freeze('a payload write was cut and dmesg shows storage errors: no blind retry (USB)')
                note('the payload write was cut earlier; writing it once more without reading it (a known cut, design 9.2)')
                blind, tries = True, 1
                self.tolerate_damaged = True
                self.health()           # the full BAD/RO/VOL/MTD check before the write nothing else gates (allow_marker is system_b)
            elif mark == 0:
                self.health()
            else:
                freeze('cannot read the UBI update marker of system_b')
        else:
            self.health()               # a first write needs a healthy store
            self.rput(RETURN_PAYLOAD_WRITE, kv_text({'token': self.mid, 'size': len(want), 'sha256': sha256_bytes(want)}),
                      ('active',), ('on-49',), 'the payload write record')
        entry = (self.read_phase() or ('', {}))[1].get('entry', 'wireless')
        line = 'payload-restored id=%s entry=%s' % (self.mid, entry)
        q = shlex.quote(vol['dev'])
        script = ('ubiupdatevol -s %d %s - && sync && [ "$(head -c %d %s | sha256sum | cut -d" " -f1)" = %s ] && echo %s > %s.new && '
                  'mv -f %s.new %s && sync' % (len(want), q, len(want), q, sha256_bytes(want), sq(line), sq(PHASE), sq(PHASE), sq(PHASE)))
        for attempt in range(tries):
            if not blind and not self.marked(vol) and self.full_sha(vol) == target:
                break
            rc = self.locked(script, 'writing the payload to system_b', data=want, guard=self.rguard(('active',), ('on-49',)))
            if rc == 0 and self.full_sha(vol) == target:     # the marker clears with a finished write: now it can be read
                break
            if attempt + 1 < tries and rc != 0 and self.known_cut(vol):
                note('the payload write was cut; trying once more (a known cut, design 9.2)')
                continue
            freeze('the payload write to system_b failed (status %s) and is not a known cut: no blind retry (USB)' % rc)
        ph = self.read_phase()
        if ph is not None and ph[0] == 'on-49':      # the volume was right but the cut came before the phase rename
            self.rput(PHASE, line + '\n', ('active',), ('on-49',), 'the phase (payload-restored)')

    def return_cleanup(self):
        """9.1 `done`: the gate holds `done` for the whole cleanup, so it is repeatable after any cut. chose-4.9 first, the
        gate LAST; afterwards no member of list L is left except W."""
        self.say('cleaning up (the return is done)')
        g = ('done',)
        if not self.exists(CHOSE_49):
            self.rput(CHOSE_49, 'yes\n', g, 'any', 'chose-4.9')
        for rel in ('slot-volumes-618', 'slots/b.state'):
            if self.exists('%s/%s' % (STORE, rel)):
                self.rremove(['%s/%s' % (STORE, rel)], g, 'any', 'removing %s' % rel)
        for path in [RETURN_TREE_TAR] + ['%s/%s' % (STORE, m) for m in ('slots/b.meta', 'slots/a.meta', 'slots/a.img', 'slots/a.img.part',
                                                                       'slots/a.img.part.progress', 'b.progress', 'update-618',
                                                                       'return-49-mode')] + [PHASE, RETURN_DIR]:
            if self.exists(path):
                self.rremove([path], g, 'any', 'removing %s' % path)
        self.rremove([GATE], g, 'any', 'removing the gate')
        self.rstate = None
        left = self.stale_members('returned-49')
        if left:
            freeze('the cleanup left list-L members behind: %s' % ', '.join(left))
        self.verify_misc_same('after the way back')
        self.check_protected('after the way back')
        print('\ndone: unit %s is back on TECHO5 on Linux 4.9. Keep backups/%s.' % (self.unit_id, self.unit_id))
        return True


# ------------------------------------------------------------------------------------- the USB reinstall (item 10, 10.7a)

class UsbTransport:
    """The USB and fastboot side of --usb-reinstall. It is install-brownie.py's own code, imported and never copied (design U49):
    build() (the OTA, the loaders, boot_b, the payload, misc whole), RamLoader (the access loader in RAM, fastboot flash of slot
    B's volumes only, its WRITABLE check), rescue_setup (the USB console, Wi-Fi, SSH key) and the push script. What install-brownie.py's
    main() does inline and cannot be called from outside is redone here in the same order: the firebreak environment, the flash
    sequence (USB_WRITE_SET, tested against that file's own lines), the push with --only and the wait for a healthy boot. The point
    of the split: main() runs the push right after the console is up, with no hook, and the cleanup of list L has to run between."""

    def __init__(self, script='install-brownie.py'):          # install-ganache.py for the model with clock
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), script)
        spec = importlib.util.spec_from_file_location(script[:-3].replace('-', '_') + '_std', path)
        self.ib = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.ib)
        self.loader = None
        self.console = None

    def prepare(self, a):
        if not a.firebreak or not a.laser_os_builder:
            fail('--firebreak and --laser-os-builder are needed (the same checkouts install-brownie.py takes)')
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
        for exe in ('mksquashfs', 'cpio', 'fastboot'):
            if not shutil.which(exe):
                fail('%s is not installed' % exe)

    def rootfs_error(self, path):
        return self.ib.load_push().board_error(path) if os.path.isfile(path) else 'no ' + path

    def public_key(self, path):
        return self.ib.read_pubkey(path)

    def check_key(self, identity, pub):
        check_ssh_identity(identity, pub, 'give the matching public key with --ssh-pub')

    def build(self, a):
        # install-brownie.py's own names: its rootfs is the 4.9 tarball, where the rescue's wpa_supplicant comes from. Here
        # --rootfs is the 6.18 SquashFS, and there is no --wpa-supplicant.
        b = argparse.Namespace(**dict(vars(a), select_a=False, wpa_supplicant=None, rootfs=a.rootfs_tar))
        os.makedirs(b.work, exist_ok=True)
        return self.ib.build(b, b.work)

    def load(self, images):
        self.loader = self.ib.RamLoader()
        self.loader.load(images['access'])

    def flash(self, part, path):
        self.loader.flash(part, path)

    def rescue(self, a, pub, name):
        self.console = self.ib.Console(self.loader.serial, CONSOLE_TECHO5)
        return self.ib.rescue_setup(a, self.loader.serial, self.console, pub, name)

    def connect(self, ip, key, known, ssh):
        u = SshUnit(ip, key, ssh)
        u.pin_to(known)
        return u

    def push(self, ip, identity, known, tarball):
        cmd = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'linux', 'push-brownie-rootfs.py'), '--only',
               '--host', ip, '-i', identity, '--known-hosts', known, tarball]
        return subprocess.run(cmd).returncode

    def reboot_and_wait(self):
        self.console.run('sync; reboot', 5)
        time.sleep(15)
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            out = self.console.run('dmesg | grep -c "healthy; slot committed"', 10)
            if out and any(ln.strip().isdigit() and int(ln.strip()) > 0 for ln in out.splitlines()):
                return True
            time.sleep(10)
        return False


class UsbRoute:
    """--usb-reinstall (design 16 item 10, 10.7a): the way on for a usb-only unit. Read-only preflight with Rc_pre = 0 BEFORE any
    flash write; the write set of install-brownie.py:588-591 (misc rebuilt whole, always); after the unit boots 4.9 from the B set
    and BEFORE the push, the idempotent list-L cleanup; a fresh df with no second credit; then push-brownie-rootfs.py --only."""

    def usb_transport(self):
        if getattr(self, 'usb', None) is None:
            self.usb = UsbTransport(self.spec().usb_installer)
        return self.usb

    def usb_chip(self):
        probe = self.sh(CHIP_PROBE, 'reading the flash chip identity').replace('\r', '')
        ok, msg, _ = chip_verdict(probe)
        if ok:
            return note(msg)
        if self.running == '618' and 'NAND_IDS' not in probe:
            # TODO: how 6.18 names the chip is not known; the move proved it on 4.9 and recorded it in the backup's space report
            rep = os.path.join(self.bdir, 'space-report.txt')
            try:
                text = rt_file(rep)
            except OSError:
                text = ''
            m = re.search(r'chip ([0-9a-f]+)\b', text)
            if m and m.group(1) in PROVEN_CHIPS:
                return note('flash chip %s (6.18 cannot read it; the move recorded it in %s)' % (PROVEN_CHIPS[m.group(1)], rep))
        fail(msg)

    def usb_proof(self, avail, when):
        """10.7a step 1: `A_now + Rc_pre >= s49_new_bound + M`, A_now from a df taken NOW and Rc_pre ZERO: a unit that would fit only
        after the cleanup is refused here, because the bytes the cleanup frees are not trusted before a flash."""
        need = self.a.s49_new_bound + MARGIN + GROWTH_RESERVE
        if avail < need:
            fail('not enough free space for the 4.9 system after a USB reinstall (%s): %s free now, %s needed, %s short. Free space '
                 '(remove add-ons or logs) and run again; no credit is taken for what the cleanup would free. Nothing was written'
                 % (when, mb(avail), mb(need), mb(need - avail)))
        note('capacity proof (%s): %s free, %s needed' % (when, mb(avail), mb(need)))

    def usb_figures(self):
        sizes = {}
        for m in L_MEMBERS + OWN_LEFTOVERS:
            p = '%s/%s' % (STORE, m)
            if self.exists(p):
                rc, out = self.sh_rc('du -sk %s | cut -f1' % sq(p))
                t = out.decode().strip()
                sizes[m] = int(t) * 1024 if rc == 0 and t.isdigit() else None
        return sizes

    def usb_reinstall(self):
        a = self.a
        for flag, name in (('techo5_only', '--techo5-only'), ('select_a', '--select-a')):
            if getattr(a, flag):
                fail('%s is not allowed with --usb-reinstall (design 10.7a): this route writes the standard 4.9 install only' % name)
        for flag, name in (('abort', '--abort'), ('release_gate', '--release-gate'), ('choose_618', '--choose-618'),
                           ('finish_choice', '--finish-choice'), ('reset_stale_618', '--reset-stale-618'), ('way_back', '--way-back')):
            if getattr(a, flag):
                fail('--usb-reinstall does not go with %s' % name)
        if a.s49_new_bound is None:
            fail('--s49-new-bound is needed: it is the tree_flash_bytes of the 4.9 release\'s signed manifest')
        un = self.kernel()
        if un is None:
            fail('the unit does not answer over SSH at %s' % a.host)
        self.read_model()                           # which installer's USB side to use
        usb = self.usb_transport()
        pub = name = None
        if not self.dry:
            if not a.rootfs_tar or not a.ssh_key:
                fail('--rootfs-tar (build-dot-rootfs.py --board brownie\'s tarball) and --ssh-key (the private key; its .pub goes to the '
                     'unit) are needed')
            err = usb.rootfs_error(a.rootfs_tar)
            if err:
                fail('--rootfs-tar: ' + err)
            pub = usb.public_key(a.ssh_pub or a.ssh_key + '.pub')
            usb.check_key(a.ssh_key, pub)
        self.say('the USB reinstall: read-only checks first%s' % (' (dry run)' if self.dry else ''))
        if un.startswith('4.9.'):
            return self.usb_resume(usb)             # a run that was cut or stopped after the flash
        self.connect_checks()
        self.unit_id = self.unit_identity()
        kh = os.path.join(a.backups, self.unit_id, 'known_hosts')
        if os.path.isfile(kh):
            self.unit.pin_to(kh)
        self.return_start_state()
        self.find_backup()
        self.usb_chip()
        name = a.name or (self.rd(STATE_DIR + '/name') or '').strip() or 'Echo Dot'
        if CONTROL_CHARS.search(name):
            fail('the unit\'s name holds control characters')
        sizes = self.usb_figures()
        avail = self.df_avail()
        note('members of list L on the unit: %s' % (', '.join('%s %s' % (m, 'unknown' if s is None else mb(s)) for m, s in sizes.items()) or 'none'))
        self.usb_proof(avail, 'before any flash write')
        if self.dry:
            note('dry run: every read-only check passes; nothing was written')
            return True
        self.confirm_usb()
        self.usb_dir = self.new_usb_dir()
        self.usb_settings_backup(avail, sizes)
        usb.prepare(a)
        images = usb.build(a)
        self.check_usb_images(images)
        plan = self.flash_plan(images)
        self.write_private_file('flash-plan.json', json.dumps(plan, indent=1, sort_keys=True).encode())
        self.usb_proof(self.df_avail(), 'right before the first flash write')
        self.wrote = True
        usb.load(images)
        for part, key in USB_WRITE_SET:
            usb.flash(part, images[key])
        self.usb_after_flash(usb, plan, pub, name)
        return True

    def flash_plan(self, images):
        """What the flash writes, as {volume: [sha256, length]}: the record a rerun checks the unit against."""
        plan = {}
        for part, key in USB_WRITE_SET:
            data = rb_file(images[key])
            plan[part] = [sha256_bytes(data), len(data)]
        return plan

    def usb_resume(self, usb):
        """The unit already runs 4.9 (the rescue): a run was stopped after the flash. If the B set is exactly what the earlier run
        recorded before flashing, the flash is NOT repeated: the cleanup, the fresh space proof and the push go on."""
        a = self.a
        self.running = '49'
        self.unit_id = self.unit_identity()
        kh = os.path.join(a.backups, self.unit_id, 'known_hosts')
        if os.path.isfile(kh):
            self.unit.pin_to(kh)
        root = os.path.join(a.backups, self.unit_id)
        dirs = sorted((d for d in (os.listdir(root) if os.path.isdir(root) else []) if re.fullmatch(r'usb-reinstall-\d+', d)),
                      key=lambda d: int(d.rsplit('-', 1)[1]), reverse=True)
        plan = None
        for d in dirs:
            try:
                plan = json.loads(rt_file(os.path.join(root, d, 'flash-plan.json')))
            except (OSError, ValueError):
                continue
            self.usb_dir = os.path.join(root, d)
            break
        if plan is None or set(plan) != {p for p, _ in USB_WRITE_SET}:
            fail('the unit runs 4.9 and no USB reinstall of it is in progress (no flash-plan.json in backups/%s); this route starts '
                 'from a unit that runs 6.18' % self.unit_id)
        if os.path.exists(os.path.join(self.usb_dir, 'record.json')):
            fail('the USB reinstall in %s already finished (record.json is there); nothing to resume' % self.usb_dir)
        if not self.exists(RESCUE_STORE):
            fail('the store is not on the unit\'s userdata (%s)' % RESCUE_STORE)
        self.lock_path = RESCUE_STORE + '/.update.lock'
        self.vols = self.discover()
        if set(self.vols) != set(EXPECTED_VOLS):
            freeze('the UBI volumes are not the expected 13')
        # slot A, the TEEs, idme and persist against what the preflight saw on the 6.18 unit before the flash
        try:
            pre = json.loads(rt_file(os.path.join(self.usb_dir, 'preflight.json')))
            self.base = dict(pre['protected'])
            self.base['health'] = pre['health']
        except (OSError, ValueError, KeyError):
            fail('%s has no readable preflight.json (the protected volumes\' hashes); not going on' % self.usb_dir)
        self.check_protected('on resuming the USB reinstall')
        self.check_flashed(plan)
        note('an earlier USB reinstall of this unit was flashed; the B set on the unit is exactly what it wrote. Not flashing again')
        if self.dry:
            note('dry run: the reinstall can go on from the cleanup; nothing was written')
            return True
        self.wrote = True
        if not os.path.exists(os.path.join(self.usb_dir, 'baseline.json')):
            self.write_private_file('baseline.json', json.dumps({'unit': self.unit_id, 'misc_sha256': plan['misc'][0],
                                                                 'misc_rebuilt': 'whole'}, indent=1).encode())
        self.usb_finish(usb, a.host, getattr(self.unit, 'known_hosts', None))
        return True

    def confirm_usb(self):
        lines = ['This reinstalls TECHO5 on Linux 4.9 on unit %s over USB. It rewrites boot_b, system_b, uboot_b and misc, removes the '
                 '6.18 records from userdata, and puts the 4.9 system in. Slot A is not touched.' % self.unit_id,
                 'Your settings and store are saved first under %s.' % os.path.join(self.a.backups, self.unit_id),
                 LOW_SPACE_CAVEAT, 'The Dot must be unplugged and plugged in again when it asks.']
        confirm_go(self.a.yes, lines, 'REINSTALL')

    def new_usb_dir(self):
        root = os.path.join(self.a.backups, self.unit_id)
        n = 1
        while os.path.exists(os.path.join(root, 'usb-reinstall-%d' % n)):
            n += 1
        return os.path.join(root, 'usb-reinstall-%d' % n)

    def write_private_file(self, name, data):
        path = os.path.join(self.usb_dir, name)
        os.makedirs(self.usb_dir, mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(data)

    def usb_settings_backup(self, avail, sizes):
        """A verified settings backup on the computer (10.7a step 1), read back and checksummed before any flash write."""
        raw = self.tar_settings()
        self.write_private_file('settings-and-store.tar.gz', raw)
        rec = json.dumps({'unit': self.unit_id, 'available': avail, 'list_l': sizes, 'backup_set': self.set_name,
                          's49_new_bound': self.a.s49_new_bound,
                          'protected': {n: self.base[n] for n in PROTECTED}, 'health': self.base['health']},
                         indent=1, sort_keys=True).encode()
        self.write_private_file('preflight.json', rec)
        self.write_private_file('SHA256SUMS', ('%s  settings-and-store.tar.gz\n%s  preflight.json\n' % (sha256_bytes(raw), sha256_bytes(rec))).encode())
        back = rb_file(os.path.join(self.usb_dir, 'settings-and-store.tar.gz'))
        if back != raw:
            fail('the settings backup did not read back as written; nothing was flashed')
        check_settings_tar(back)
        note('settings and store saved in %s' % self.usb_dir)

    def check_usb_images(self, images):
        for k in ('access', 'boot_b', 'payload', 'techo5b', 'misc_b'):
            if k not in images or not os.path.isfile(images[k]):
                fail('the build did not produce the %s image; nothing was written' % k)
        check_fit(rb_file(images['boot_b']), 'boot_b image', BOOT_SLOT_LIMIT)
        check_fit(rb_file(images['techo5b']), 'uboot_b image', UBOOT_SLOT_LIMIT)
        pay = rb_file(images['payload'])
        if pay[:4] != SQFS_MAGIC or len(pay) > self.vols['system_b']['data']:
            fail('the rescue payload is not a SquashFS that fits system_b; nothing was written')
        misc = rb_file(images['misc_b'])
        if len(misc) != MISC_BYTES or misc[MISC_MAGIC_OFFSET:MISC_MAGIC_OFFSET + 4] != MISC_MAGIC or \
                not (misc[MISC_SLOT_B_OFFSET] & 15) > (misc[MISC_SLOT_A_OFFSET] & 15):
            fail('the misc image is not a whole boot-control block that selects slot B; nothing was written')

    def check_flashed(self, plan):
        """The B set on the unit is what the plan says: each volume's first bytes (the image's own length), misc whole."""
        for part, (want, length) in plan.items():
            if part == 'misc':
                if sha256_bytes(self.read_misc()) != want:
                    freeze('misc on the unit is not the block that was flashed')
            elif self.remote_sha(self.vols[part]['dev'], length) != want:
                freeze('%s on the unit is not the image that was flashed' % part)

    def usb_after_flash(self, usb, plan, pub, name):
        a = self.a
        ip, key, known = usb.rescue(a, pub, name)
        self.unit = usb.connect(ip, a.ssh_key, known, a.ssh)
        a.host = ip
        self.lock_path = RESCUE_STORE + '/.update.lock'
        un = self.kernel() or ''
        if not un.startswith('4.9.'):
            fail('the unit did not come up on 4.9 after the flash (it reads %r); see the rescue text' % un)
        self.running = '49'
        if not self.exists(RESCUE_STORE):
            fail('the store is not on the unit\'s userdata (%s)' % RESCUE_STORE)
        self.vols = self.discover()
        if set(self.vols) != set(EXPECTED_VOLS):
            freeze('the UBI volumes are not the expected 13 after the flash')
        self.check_protected('after the flash')
        self.check_flashed(plan)
        self.write_private_file('baseline.json', json.dumps({'unit': self.unit_id, 'misc_sha256': plan['misc'][0],
                                                             'misc_rebuilt': 'whole'}, indent=1).encode())
        note('4.9 boots from the B set; misc is the block that was written (recorded as the new baseline)')
        self.usb_finish(usb, ip, known)

    def usb_finish(self, usb, ip, known):
        """Cleanup of list L, the fresh space proof, the push, the wait for a healthy boot. Repeatable from any cut."""
        a = self.a
        removed = self.usb_cleanup()
        post = self.df_avail()
        self.usb_proof(post, 'after the cleanup, a fresh df; the bytes it freed are not counted twice')
        if usb.push(ip, a.ssh_key, known, a.rootfs_tar) != 0:
            fail('pushing the root filesystem failed; the rescue is still up at %s' % ip)
        if not usb.reboot_and_wait():
            fail('the root filesystem did not report healthy in 5 minutes; the unit falls back to the rescue on its own')
        self.write_private_file('record.json', json.dumps({'unit': self.unit_id, 'written': [p for p, _ in USB_WRITE_SET],
                                                           'removed': removed, 'available_after_cleanup': post}, indent=1).encode())
        print('\ndone: unit %s is on TECHO5 Linux 4.9 again (a standard unit). Keep backups/%s.' % (self.unit_id, self.unit_id))

    def usb_cleanup(self):
        """10.7a step 2: list L, removed idempotently under the lock in a fixed order, the gate and return-49/ last, each synced.
        The old marker `slot-volumes` is never in it (U14)."""
        order = [m for m in L_MEMBERS if m not in ('return-49', 'migrating-618')] + list(OWN_LEFTOVERS) + ['return-49', 'migrating-618']
        assert 'slot-volumes' not in order
        removed = []
        for m in order:
            path = '%s/%s' % (RESCUE_STORE, m)
            if not self.exists(path):
                continue
            rc = self.locked('rm -rf %s && sync' % sq(path), 'removing the stale record %s' % m, guard='')
            if rc != 0 or self.exists(path):
                fail('removing the stale record %s did not complete (status %s); the push was not started' % (m, rc))
            removed.append(m)
        if removed:
            note('removed the stale 6.18 records (list L): %s' % ', '.join(removed))
        return removed



class Install(ReturnFront, UsbRoute):
    # the banner the test-only module prints on every screen; empty in the shipped installer
    BANNER = ''
    RELEASE = Release           # where a downloaded 4.9 system comes from; a stand-in in the tests

    def __init__(self, a, unit, sleep=time.sleep, clock=time.monotonic, wallclock=time.time):
        self.a, self.unit, self.sleep, self.clock, self.wallclock = a, unit, sleep, clock, wallclock
        self.dry = bool(getattr(a, 'dry_run', False))
        self.wrote = False          # the first write to the unit has started
        self.boot_b_started = False
        self.vols = {}
        self.base = None
        self.bdir = ''
        self.unit_id = ''
        self.uboot = self.fit = self.image = b''
        self.hold = False
        self.timeout = CMD_SECONDS
        self.imgs = None
        self._lost = False
        self.pending = set()
        self.faults = {}
        self.from_release = False
        self.expired = None         # why the release's signed manifest is too old for a new move
        self.staged_manifest = None # the manifest a downloaded 4.9 system came with
        self.dl = None              # the downloaded 4.9 system of a wireless way back that needs one
        self.owns_gate = False      # this run opened the gate or took it over; only then may its clean-up remove it
        self.keep_trial = False     # the gate was taken over from another run, or this run put slot a on trial
        self.slot_need = None       # None, 'drop-b', 'move-to-a' or 'retire': what one_slot() has to do before the move
        self.two_volumes = False    # slot b is on system_a (techo5-only), so one_slot() also retires that
        self.kind = None            # 'standard' or 'returned-49'
        self.mid = None             # the move id (gate, intent)
        self.gate_state = None
        self.set_name = None
        self.intent = {}
        self.journal = {}           # step -> (state, extra)
        self.target = {}            # volume -> sha256 of the full volume after its write
        self.backup_sha = {}        # volume -> sha256 of the full volume in the backup
        self.running = None         # '49' or '618': the kernel of the session
        self.low_space = False
        self.info = {}
        self.started_at = int(wallclock())
        self.last_out = ''
        self.lock_path = LOCK
        self.usb = None             # the USB transport of --usb-reinstall (tests give a fake)
        self.model = 'brownie'      # which Dot 4: read from the unit (read_model); until then the plain one's lower floor
        self.chip_id = None         # the flash chip's nand_ids, as read
        self.release_manifest = None    # the manifest the move's files came with
        self.rstate = None          # the return gate's state (--way-back)
        self.rgate = None
        self.misc0 = None
        self.tolerate_damaged = False   # health() and cut_state() do not count DAMAGED_LINE (see there)
        self.allow_marker = set()   # volumes whose UBI update marker health() lets pass: a cut write this run will redo

    # --- plumbing
    def say(self, what):
        step(what)

    def spec(self):
        return models()[self.model]

    def read_model(self):
        rc, out = self.read_rc(MODEL_PROBE)
        model = model_of(out.decode('utf-8', 'replace')) if rc == 0 else None
        if model is None:
            fail('could not tell which Dot 4 this is (neither its device type id nor its device tree names a Dot 4 or a Dot 4 '
                 'with clock). Nothing was changed')
        self.model = model

    def guide_text(self, text):
        """A rescue text, naming this model's guide; the two about a move or a return that stopped also name its USB pads."""
        if not self.spec().clock:
            return text
        out = text.replace(DOC_LINK, GANACHE_DOC_LINK)
        at = out.find('  Full steps: ')
        return out[:at] + GANACHE_USB_NOTE + out[at:] if text in (RESCUE, RETURN_RESCUE) and at >= 0 else out

    def sh(self, cmd, what, data=None, shield=False):
        rc, out = self.unit.exec(cmd, data=data, shield=shield, timeout=self.timeout)
        if rc != 0:
            fail('%s failed on the unit (status %s)' % (what, rc))
        return out.decode('utf-8', 'replace')

    def sh_rc(self, cmd, data=None, shield=False):
        return self.unit.exec(cmd, data=data, shield=shield, timeout=self.timeout)

    def read_rc(self, cmd):
        """sh_rc for a command that only reads: a lost connection (255) is tried again a few times, since a short Wi-Fi drop says
        nothing about the unit. Never for a write."""
        for left in range(READ_RETRIES, -1, -1):
            rc, out = self.sh_rc(cmd)
            if rc != 255 or not left:
                return rc, out
            self.sleep(POLL_SECONDS)

    def remote_sha(self, dev, n):
        """sha256 of the first n bytes of dev in ONE read, with the byte count of that same read."""
        q = shlex.quote(dev)
        rc, out = self.read_rc('f=/tmp/b618sha.$$; rm -f $f $f.c; mkfifo $f || exit 3; (wc -c < $f > $f.c) & '
                             'head -c %d %s | tee $f | sha256sum | cut -d" " -f1; wait; echo "COUNT $(cat $f.c)"; '
                             'rm -f $f $f.c' % (n, q))
        t = out.decode('utf-8', 'replace').split()
        self._lost = self._lost or rc == 255
        if rc != 0 or len(t) != 3 or t[1] != 'COUNT' or t[2] != str(n) or not re.fullmatch(r'[0-9a-f]{64}', t[0]):
            freeze('read of %s not verified (status %s, short or failed read)' % (dev, rc))
        return t[0]

    def marked(self, vol):
        """True when the UBI update marker of vol is set (a cut write). Such a volume cannot be read: the kernel answers EBADF and
        logs `vol_cdev_read: damaged volume, update marker is set`, which is also a storage error in dmesg. So nothing reads a
        marked volume; the only thing done to it is its rewrite, and the read-back comes after (the marker clears with the write)."""
        rc, out = self.read_rc('cat /sys/class/ubi/%s/upd_marker' % vol['dev'].rsplit('/', 1)[1])
        t = out.decode('utf-8', 'replace').strip()
        if rc != 0 or t not in ('0', '1'):
            freeze('cannot read the update marker of %s' % vol['name'])
        return t == '1'

    def full_sha(self, vol):
        a = self.remote_sha(vol['dev'], vol['data'])
        if self.remote_sha(vol['dev'], vol['data']) != a:
            freeze('%s: two full reads differ' % vol['name'])
        return a

    def head(self, vol, n):
        rc, raw = self.read_rc('head -c %d %s' % (n, shlex.quote(vol['dev'])))
        if rc != 0 or len(raw) != n:
            fail('could not read the first %d bytes of %s' % (n, vol['name']))
        return raw

    def image_length(self, vol):
        """How long the image in a FIT volume is, or None when it holds no FIT. The build tools fill an image up to 4 KiB with zeros
        behind the FIT's own length, and that fill is part of what was written and hashed; what follows it is 0xff (ff_tail)."""
        n = fit_length(self.head(vol, 8))
        if n is None or n > vol['data']:
            return None
        end = min(align(n), vol['data'])
        if end == n:
            return n
        rc, fill = self.read_rc('tail -c +%d %s | head -c %d' % (n + 1, shlex.quote(vol['dev']), end - n))
        if rc != 0 or len(fill) != end - n:
            fail('could not read the end of the image in %s' % vol['name'])
        return n + len(fill.rstrip(b'\xff'))

    def ff_tail(self, vol, start):
        """True when every byte of the volume from `start` on is 0xff (read only, on the unit)."""
        rc, out = self.read_rc("tail -c +%d %s | tr -d '\\377' | wc -c" % (start + 1, shlex.quote(vol['dev'])))
        t = out.decode('utf-8', 'replace').strip()
        if rc != 0 or not t.isdigit():
            fail('could not check the tail of %s' % vol['name'])
        return t == '0'

    @staticmethod
    def padded_sha(payload, vol):
        if len(payload) > vol['data']:
            fail('%s: payload larger than the volume' % vol['name'])
        return sha256_bytes(payload + b'\xff' * (vol['data'] - len(payload)))

    def discover(self):
        rc, out = self.read_rc('for d in /sys/class/ubi/ubi0_*; do [ -d "$d" ] || continue; n=$(cat "$d/name" 2>/dev/null) || continue; '
                               'db=$(cat "$d/data_bytes" 2>/dev/null || echo 0); echo "$n|/dev/${d##*/}|$db"; done')
        if rc != 0:
            fail('listing the UBI volumes failed on the unit (status %s)' % rc)
        vols = {}
        for line in out.decode('utf-8', 'replace').splitlines():
            p = line.strip().split('|')
            if len(p) == 3 and p[2].isdigit():
                vols[p[0]] = {'name': p[0], 'dev': p[1], 'data': int(p[2])}
        return vols

    def health(self):
        """bad PEBs, ro_mode, every volume's update/corrupt flags, mtd ecc/bad counters, and a COUNT of real
        storage-error lines in dmesg. Anything unhealthy, even at baseline, freezes, but for worn blocks before the first
        write, which only refuse. On 6.18 exactly one lock self-test
        line (the expected `error -30`, as check_618 allows) is not an error; a second one is."""
        rc, out = self.read_rc('echo BAD $(cat /sys/class/ubi/ubi0/bad_peb_count); echo RO $(cat /sys/class/ubi/ubi0/ro_mode); '
                             'for v in /sys/class/ubi/ubi0_*; do echo VOL $(cat $v/name) $(cat $v/upd_marker) $(cat $v/corrupted); done; '
                             'for m in /sys/class/mtd/mtd*; do [ -e $m/ecc_failures ] && echo MTD ${m##*/} $(cat $m/ecc_failures) $(cat $m/bad_blocks); done; '
                             'd=$(dmesg) && [ -n "$d" ] || exit 4; '
                             'n=$(printf "%%s\\n" "$d" | %sgrep -ciE %s); s=$(printf "%%s\\n" "$d" | grep -ciE %s); '
                             '[ %d = 1 ] && [ "$s" -gt 0 ] && n=$((n-1)); echo DMESG $n; echo END'
                             % ('grep -vF %s | ' % shlex.quote(DAMAGED_LINE) if self.tolerate_damaged or self.allow_marker else '',
                                shlex.quote(DMESG_ERRORS), shlex.quote(SELFTEST_LINE), 1 if self.running == '618' else 0))
        t = out.decode('utf-8', 'replace')
        if rc != 0 or not t.rstrip().endswith('END'):
            freeze('cannot read storage health')
        h = {}
        for ln in t.splitlines():
            p = ln.split(' ', 1)
            if p[0] in ('BAD', 'RO', 'DMESG'):
                h[p[0]] = p[1] if len(p) > 1 else ''
            elif p[0] in ('VOL', 'MTD'):
                k, rest = (p[1].split(' ', 1) + [''])[:2]
                h[p[0] + ':' + k] = rest
        want = {'BAD', 'RO', 'DMESG'} | {'VOL:' + n for n in EXPECTED_VOLS} | {'MTD:mtd%d' % i for i in range(8)}
        if set(h) != want:
            freeze('storage health evidence incomplete or unexpected: %s' % sorted(set(h) ^ want))
        for n in self.allow_marker:
            if h.get('VOL:' + n) in ('1 0', '1 1'):
                h['VOL:' + n] = '0 0'       # a cut write of a volume this run is about to rewrite itself (abort, the payload restore)
        # Worn blocks and nothing else (the one kernel line is UBI's own warning about them), found on 4.9 before the
        # first write of an install (a way back may have a write of its own cut short): a no, not an emergency, so none
        # of the rescue words, and the gate is let go (techo5-dot#193).
        if h['BAD'].isdigit() and h['BAD'] != '0' and h['RO'] == '0' and h['DMESG'] in ('0', '1') and not self.wrote and self.running != '618' and \
                not (self.a.way_back or self.a.abort or self.a.usb_reinstall) and \
                all(h[k] == '0 0' for k in want if k.startswith('VOL:')) and \
                all(re.fullmatch('0 [0-9]+', h[k]) for k in want if k.startswith('MTD:')):
            fail("this Dot's flash has worn bad blocks (%s), and 6.18 is only installed on flash without any. No system on "
                 'the Dot was changed: it stays on 4.9, works as before and can be used and restarted as usual' % h['BAD'])
        if h['BAD'] != '0' or h['RO'] != '0' or h['DMESG'] != '0' or \
                any(h[k] != '0 0' for k in want if k.startswith(('VOL:', 'MTD:'))):
            freeze('storage not healthy: %s' % h)
        return h

    def storage_gate(self, what):
        if self.health() != self.base['health']:
            freeze('%s: storage health changed' % what)

    def baseline(self):
        b = {n: self.full_sha(self.vols[n]) for n in PROTECTED}
        b['health'] = self.health()
        return b

    def check_protected(self, what):
        """Slot A, the TEEs, idme and persist are byte-identical to the baseline taken before the first write.
        The test-only module also compares them with its T0 record here (design 14.2)."""
        now = self.baseline()
        for n in PROTECTED:
            if now[n] != self.base[n]:
                freeze('%s: protected volume %s changed' % (what, n))
        if now['health'] != self.base['health']:
            freeze('%s: UBI health changed' % what)
        self.extra_protected_check(what, now)

    def extra_protected_check(self, what, now):
        """Hook for the test-only module; the shipped installer has nothing more to compare."""

    def stock_a_check(self):
        """Slot A must be a stock Fire OS build this installer knows (design 3, 14.2): uboot_a, boot_a and system_a each equal that
        build's hash over its length with a 0xff tail, all three of ONE build (a mix is refused)."""
        seen = {}

        def matches(n, want, length):
            key = (n, want, length)
            if key not in seen:
                v = self.vols[n]
                seen[key] = length <= v['data'] and self.remote_sha(v['dev'], length) == want and self.ff_tail(v, length)
            return seen[key]
        if self.exists(MARKER_OLD):
            return self.techo5_a_check()
        stock = self.spec().stock_a
        for build, pins in stock.items():
            if all(matches(n, *pins[n]) for n in ('uboot_a', 'boot_a', 'system_a')):
                self.info['fireos_build'] = build
                note('slot A is stock Fire OS build %s' % build)
                return
        if self.exists(KEPT_49):
            return self.techo5_a_check()
        fail('slot A is not the stock Fire OS of a build this installer knows (known builds: %s), so nothing is written. If '
             'your Fire OS is stock but another build, please report it with the build number from Settings; this moves units with a '
             'stock slot A only' % ', '.join(sorted(stock)))

    def techo5_a_check(self):
        """Slot A of a techo5-only unit (U13): TECHO5's 4.9 loader, a 4.9 boot image that differs from boot_b's in the ramdisk at most
        (update-boot.py updates boot_b alone), and system_a holding the second root slot. It is the fallback and is never written."""
        v = self.vols
        n = self.image_length(v['uboot_a'])
        # or the 6.18 loader, which starts 4.9 as well: a way back keeps it in uboot_b, and techo5-only then copies it
        m = self.spec()
        if n is None or self.remote_sha(v['uboot_a']['dev'], n) not in (m.std_uboot, m.uboot_618) or not self.ff_tail(v['uboot_a'], n):
            fail('slot A does not hold TECHO5\'s own loader (uboot_a); nothing was written')
        fits = {}
        for name in ('boot_a', 'boot_b'):
            n = self.image_length(v[name])
            if n is None or not self.ff_tail(v[name], n):
                fail('%s does not hold a whole 4.9 boot image, so slot A cannot be checked; nothing was written' % name)
            fits[name] = self.head(v[name], n)
            if sha256_bytes(fits[name]) != self.remote_sha(v[name]['dev'], n):
                freeze('%s: two reads differ' % name)
        if not same_but_ramdisk(fits['boot_a'], fits['boot_b']):
            fail('slot A does not hold a boot image of TECHO5 on 4.9 (boot_a); nothing was written')
        if self.head(v['system_a'], 4) != UBIFS_MAGIC:
            fail('slot A is not as techo5-only leaves it: system_a does not hold a root file system slot; nothing was written')
        note('slot A is TECHO5 on 4.9 (TECHO5 only, no Fire OS)')

    def verify_misc(self, what):
        """misc is read and verified, never written: still the backed-up record, B still selected."""
        raw = self.read_misc()
        want = self.backup_sha.get('misc')
        if want is not None and sha256_bytes(raw) != want:
            freeze('%s: misc is no longer the backed-up record (this installer never writes it)' % what)
        return raw

    def umount_verified(self, mnt):
        q = shlex.quote(mnt)
        rc, out = self.sh_rc("if grep -q ' %s ' /proc/mounts; then sync; umount %s || exit 9; fi; "
                             "grep -q ' %s ' /proc/mounts; echo GREP=$?" % (mnt, q, mnt))
        if rc != 0 or out.decode().strip() != 'GREP=1':
            fail('%s: unmount not verified; stopping' % mnt)

    def unit_identity(self):
        out = self.sh("s=$(idme print serial 2>/dev/null); [ -n \"$s\" ] || s=$(cat /proc/idme/serial 2>/dev/null); "
                      "[ -n \"$s\" ] || s=$(cat /proc/device-tree/idme/serial/value 2>/dev/null); "
                      "printf '%s' \"$s\" | tr -d '\\0 \\r\\n\\t'", 'reading the unit identity').strip()
        if not re.fullmatch(r'[0-9A-Za-z]{8,32}', out):
            fail('could not read the unit identity, needed to name its backup folder')
        return 'dot4-' + hashlib.sha256(out.encode()).hexdigest()[:12]   # the serial itself is never printed or kept

    def read_misc(self):
        v = self.vols['misc']
        rc, raw = self.read_rc('head -c %d %s' % (MISC_BYTES, shlex.quote(v['dev'])))
        if rc != 0 or len(raw) != MISC_BYTES or raw[MISC_MAGIC_OFFSET:MISC_MAGIC_OFFSET + 4] != MISC_MAGIC:
            fail('misc does not hold a readable boot-control record')
        return raw

    def boot_id(self):
        rc, out = self.sh_rc('cat /proc/sys/kernel/random/boot_id')
        t = out.decode('utf-8', 'replace').strip()
        return t if rc == 0 and re.fullmatch(r'[0-9a-f-]{32,36}', t) else None

    def kernel(self):
        rc, out = self.sh_rc('uname -r')
        if rc == 255:
            return None
        return out.decode('utf-8', 'replace').strip() if rc == 0 else None

    # --- the unit's store: reads, and writes under the lock and the gate (design 5.1, 11)
    def rd(self, path):
        """The text of a store file, or None when it is absent. A read that fails freezes."""
        q = shlex.quote(path)
        rc, out = self.read_rc("if [ -e %s ]; then printf 'PRESENT\\n'; cat %s || exit 7; else printf 'ABSENT\\n'; fi" % (q, q))
        t = out.decode('utf-8', 'replace')
        if rc != 0:
            freeze('cannot read store record %s' % path)
        if t == 'ABSENT\n':
            return None
        if t.startswith('PRESENT\n'):
            return t[len('PRESENT\n'):]
        freeze('unexpected output reading store record %s' % path)

    def exists(self, path):
        rc, out = self.read_rc('[ -e %s ] && echo YES || echo NO' % shlex.quote(path))
        t = out.decode().strip()
        if rc != 0 or t not in ('YES', 'NO'):
            freeze('cannot tell whether %s exists' % path)
        return t == 'YES'

    def ls(self, path):
        """Names in a store directory, or None when it is not a directory."""
        rc, out = self.read_rc('if [ -d %s ]; then ls -A %s; echo LS_END; else echo NOT_DIR; fi' % (sq(path), sq(path)))
        t = out.decode('utf-8', 'replace')
        if rc != 0:
            freeze('cannot list %s' % path)
        if t.strip() == 'NOT_DIR':
            return None
        if not t.endswith('LS_END\n'):
            freeze('listing of %s incomplete' % path)
        return sorted(t[:-len('LS_END\n')].split())

    def file_sha(self, path):
        rc, out = self.read_rc("sha256sum %s | cut -d' ' -f1" % sq(path))
        t = out.decode().strip()
        return t if rc == 0 and re.fullmatch(r'[0-9a-f]{64}', t) else None

    def read_records(self):
        return {f: self.rd('%s/%s' % (STORE, f)) for f in META_FILES}

    def guard(self, states=None, absent=False):
        """The shell guard every locked write starts with: the gate is ours and in one of `states` (or absent), and no
        return phase exists. A mismatch exits 66/67 before anything is written (the recheck under the lock, 5.1)."""
        if absent:
            g = '[ ! -e %s ] || exit 66; ' % GATE
        else:
            pats = '|'.join('"%s %s"' % (self.mid, s) for s in states)
            g = ('case "$(sed -n \'s/^id=//p\' %s) $(sed -n \'s/^state=//p\' %s)" in %s) ;; *) exit 66;; esac; '
                 % (GATE, GATE, pats))
        return g + '[ ! -e %s ] || exit 67; ' % PHASE

    def locked(self, script, what, data=None, states=None, absent=False, guard=None):
        """One write to the unit's store under the shared update lock, shielded, behind the gate guard. Returns the
        status; a lost reply is returned as 255 for the caller to settle by reading back."""
        # The descriptor is read only: a restart holds it until the unit is down, and an open writable file keeps the store from a
        # clean unmount. The script says T5LOCK once it holds the lock: busybox's flock has no option to give a lock failure its own exit
        # status, and a script's own status 1 must not be mistaken for it. The unit's flock applet has no -w either, so
        # the bounded wait is a loop of flock -n, once a second, on a descriptor held for the whole script.
        g = guard if guard is not None else self.guard(states, absent)
        pre = ('(umask 077; : >>%s) && exec 7< %s || exit 3; t=0; while ! flock -x -n 7; do t=$((t+1)); [ $t -le %d ] || exit 3; sleep 1; done; export T5_LOCK_FD=7; '
               'printf T5LOCK; ' % (sq(self.lock_path), sq(self.lock_path), LOCK_WAIT))
        cmd = 'sh -c %s' % sq(pre + g + script)
        rc, out = self.sh_rc(cmd, data=data, shield=True)
        self.last_out = out.decode('utf-8', 'replace').replace('T5LOCK', '', 1)
        self.wrote = self.wrote or self.gate_state in STARTED
        if rc == 255 or rc < 0:
            return rc
        if b'T5LOCK' not in out:
            fail('%s: another writer holds the update lock on the unit; nothing was written' % what)
        if rc == 66:
            fail('%s: the gate on the unit is not in the state this run expects; nothing was written' % what)
        if rc == 67:
            fail('%s: a return phase exists on the unit; nothing was written' % what)
        return rc

    def restart(self, states=None, guard=None):
        """A restart goes through the lock and the gate like a write, or it could cut off another run's. The script keeps the lock
        until the unit goes down, so nothing else starts in between. The connection drops with the unit, so no reply is normal;
        the caller waits for the new boot id."""
        rc = self.locked(RESTART, 'the restart', states=states, guard=guard)
        if rc > 0 and rc != 255:
            fail('the unit did not take the restart (status %s)' % rc)

    def put(self, path, data, states, what=None, absent=False, guard=None):
        """A store file written aside, renamed, synced under the lock, then read back."""
        what = what or path
        if isinstance(data, str):
            data = data.encode()
        script = 'mkdir -p %s && cat > %s.new && mv -f %s.new %s && sync' % (sq(os.path.dirname(path)), sq(path), sq(path), sq(path))
        rc = self.locked(script, what, data=data, states=states, absent=absent, guard=guard)
        got = self.file_sha(path)
        if got == sha256_bytes(data):
            return
        if rc not in (0, 255) and rc >= 0:
            fail('%s: the write failed on the unit (status %s)' % (what, rc))        # a clean failure: nothing was written
        if self.gate_state in STARTED:
            freeze('%s: the unit did not confirm the write (status %s), so it is unknown whether it finished' % (what, rc))
        fail('%s did not read back as written (status %s)' % (what, rc))

    def remove(self, paths, states, what=None, guard=None):
        what = what or 'removing ' + ', '.join(paths)
        rc = self.locked('rm -rf %s && sync' % ' '.join(sq(p) for p in paths), what, states=states, guard=guard)
        if rc != 0 or any(self.exists(p) for p in paths):
            if self.gate_state in STARTED:
                freeze('%s did not complete (status %s)' % (what, rc))
            fail('%s did not complete (status %s)' % (what, rc))

    # --- the gate and the intent
    def read_gate(self):
        t = self.rd(GATE)
        return None if t is None else kv(t)

    def gate_text(self, state):
        return kv_text({'id': self.mid, 'owner': 'installer', 'time': int(self.wallclock()), 'direction': 'move', 'state': state})

    def set_gate(self, state, was=None):
        if state not in GATE_STATES:
            raise AssertionError(state)
        if was is None:
            self.put(GATE, self.gate_text(state), None, 'the gate', absent=True)
        else:
            self.put(GATE, self.gate_text(state), was, 'the gate (%s)' % state)
        self.gate_state = state

    def drop_gate(self, was):
        self.remove([GATE], was, 'removing the gate')
        self.gate_state = None

    def put_intent(self, state, was):
        self.intent['state'] = state
        self.put(INTENT, kv_text(self.intent), was, 'the move intent (%s)' % state)

    def set_journal(self, n, state, extra='', was=('go',)):
        self.journal[n] = (state, extra)
        text = ''.join('%d %s%s\n' % (i, s, (' ' + x) if x else '') for i, (s, x) in sorted(self.journal.items()))
        self.put(STEPS, text, was, 'the step journal')

    def read_journal(self):
        t = self.rd(STEPS)
        j = {}
        for ln in (t or '').splitlines():
            p = ln.split(' ', 2)
            if len(p) >= 2 and p[0].isdigit() and 1 <= int(p[0]) <= 9 and p[1] in ('pending', 'started', 'done'):
                j[int(p[0])] = (p[1], p[2] if len(p) > 2 else '')
            else:
                freeze('the step journal is not readable: %r' % ln)
        return j

    # --- inputs
    def load_release(self):
        """The kernel FIT, the root filesystem image and the figures of a signed release, as if they were given by hand; their pins."""
        a = self.a
        rel = self.RELEASE(REPO, a.release or 'latest', a.work)
        try:
            self.manifest_fresh(rel.manifest)
        except Fail as e:
            self.expired = str(e)       # refused once the gate says that no move has begun; one that has must be finished
        img = (rel.manifest.get('rootfs') or {}).get(ROOTFS_KEY) or {}
        fit = rel.signed(KERNEL_ASSET % rel.version)
        if not img or not fit:
            fail('release %s has no Linux 6.18 for the Dot 4. Nothing was changed' % rel.version)
        if not isinstance(img.get('min_kernel_abi'), int) or img['min_kernel_abi'] < 1:
            fail('release %s does not say which kernel its Dot 4 system needs. Nothing was changed' % rel.version)
        old = self.signed_49(rel.manifest)
        self.release_manifest = rel.manifest
        a.kernel_fit, a.rootfs = rel.asset(KERNEL_ASSET % rel.version), rel.rootfs(ROOTFS_KEY)
        a.rootfs_release, a.min_kernel_abi = rel.version, img['min_kernel_abi']
        a.t49_bytes, a.s49_new_bound = a.t49_bytes or old['size'], a.s49_new_bound or old['tree_flash_bytes']
        return {'fit': fit['sha256'], 'rootfs': img['sha256']}

    def unit_loader(self):
        """The 6.18 loader, made from the Dot's own uboot_b, or from the copy in its backup folder when a cut write left uboot_b
        unreadable."""
        v = self.discover().get('uboot_b') or fail('the unit has no uboot_b')
        if not self.marked(v):
            self.uboot = make_uboot_618(self.head(v, v['data']), self.model)
        root = os.path.join(self.a.backups, self.unit_id)
        for name in sorted(os.listdir(root)) if os.path.isdir(root) else ():
            p = os.path.join(root, name, 'uboot_b.img')
            if self.uboot is None or not self.uboot:
                if os.path.isfile(p):
                    with open(p, 'rb') as f:
                        self.uboot = make_uboot_618(f.read(), self.model)
        if not self.uboot:
            fail('uboot_b holds neither the 4.9 loader TECHO5 installs nor the 6.18 one; nothing was changed')
        check_fit(self.uboot, 'uboot_b image', UBOOT_SLOT_LIMIT)
        note('the 6.18 loader was made from this Dot\'s own')

    def check_model_inputs(self):
        """What the model, once read, asks of the files: a loader given by hand is this model's, and for the model with clock
        the kernel FIT has its configuration and the release is new enough."""
        if self.a.uboot:
            sha, m = sha256_bytes(self.uboot), self.spec()
            others = [h for o in models().values() if o.clock != m.clock for h in (o.std_uboot, o.uboot_618)]
            if sha in others or (m.clock and sha != m.uboot_618):
                fail('the --uboot file is not this model\'s 6.18 loader; nothing was changed. Leave --uboot out and it is made '
                     'from the Dot\'s own')
        if not self.spec().clock:
            return
        if (GANACHE_CONF, 'fdt') not in (fdt_props(self.fit) or {}):
            fail('this kernel FIT has no %s configuration, so it does not start the Dot with clock. Use a newer release; '
                 'nothing was changed' % GANACHE_CONF.rsplit('/', 1)[1])
        if self.from_release:
            self.signed_49(self.release_manifest)

    def same_files(self):
        if sha256_bytes(self.image) != self.intent['image_sha256'] or sha256_bytes(self.uboot) != self.intent['uboot_sha256'] or \
                sha256_bytes(self.fit) != self.intent['fit_sha256']:
            fail('the files given now are not the ones this move was started with (the intent names other hashes).%s' % self.other_release())

    def other_release(self):
        """What to do about files that are not the ones a move was started with."""
        tag = self.intent_tag()
        return ' Add --release %s, the release it was started with.' % tag if tag and self.intent['release'] != self.a.rootfs_release else ''

    def intent_tag(self):
        r = self.intent.get('release', '')
        return 'dot-' + r if re.fullmatch(r'v\d+\.\d+\.\d+', r) else None

    def load_inputs(self):
        a = self.a
        signed = {}
        self.from_release = not a.kernel_fit and not a.rootfs
        if self.from_release:
            signed = self.load_release()
        pins = dict(load_pins(PINS_FILE))
        pins.update(load_pins(a.pins) if a.pins else {})
        for kind, flag in (('uboot', a.expect_uboot_sha256), ('fit', a.expect_fit_sha256), ('rootfs', a.expect_rootfs_sha256)):
            if flag:
                pins[kind] = flag.lower()
        pins.update(signed)
        paths = {'fit': a.kernel_fit, 'rootfs': a.rootfs}
        if a.uboot:                      # without it, unit_loader makes it once the unit answers
            paths['uboot'] = a.uboot
        for kind, p in paths.items():
            if not p:
                fail('give --kernel-fit and --rootfs together, or neither (then they come from the release)')
            if not os.path.isfile(p):
                fail('%s is not a file' % p)
            if not re.fullmatch(r'[0-9a-f]{64}', pins.get(kind, '')):
                fail('no sha256 pinned for the %s (use --expect-%s-sha256 or a pins file); an unpinned input is never written'
                     % (kind, kind))
        data = {}
        for kind, p in paths.items():
            with open(p, 'rb') as f:
                data[kind] = f.read()
            if sha256_bytes(data[kind]) != pins[kind]:
                fail('%s %s is not the pinned file (sha256 differs); refusing it' % (kind, p))
        if a.uboot:
            check_fit(data['uboot'], 'uboot_b image', UBOOT_SLOT_LIMIT)
        check_fit(data['fit'], 'kernel FIT', BOOT_SLOT_LIMIT)
        check_rootfs_image(data['rootfs'], 1 << 40)
        if not re.fullmatch(r'[0-9A-Za-z._+-]{1,64}', a.rootfs_release or ''):
            fail('--rootfs-release must be the image\'s release name (letters, digits and . _ + -)')
        self.uboot, self.fit, self.image = data.get('uboot', b''), data['fit'], data['rootfs']
        self.image_sha = pins['rootfs']
        if not a.expect_kernel:
            a.expect_kernel = kernel_release(self.fit) or EXPECT_KERNEL
        if not a.expect_kernel.startswith('6.18.'):
            fail('the kernel FIT holds Linux %s, not 6.18; nothing was changed' % a.expect_kernel)
        note('inputs match their pins: boot_b %d B, rootfs image %d B' % (len(self.fit), len(self.image)))

    def want_meta(self):
        i = self.intent
        return kv_text({'release': i['release'], 'key': ROOTFS_KEY, 'min_kernel_abi': i['min_abi'],
                        'image_sha256': i['image_sha256'], 'image_size': i['image_size'], 'installed_at': i['installed_at']})

    def record_ok(self, f):
        """A step-4 record reads as written. `tries` may have moved on: `0 healthy` once a boot committed, or on 6.18 the
        init's bare count until boot.sh commits the boot about 90 seconds later."""
        got, want = self.rd('%s/%s' % (STORE, f)), self.want_records()[f]
        if got == want:
            return True
        # on 4.9 only the exact step-4 record counts; on 6.18 a boot has moved it on
        return f == 'tries' and got is not None and self.running == '618' and \
            (got in HEALTHY_TRIES_TEXT or re.fullmatch(r'\d+\n', got) is not None)

    def want_records(self):
        return {'slots/b.meta': self.want_meta(), 'slot-volumes-618': 'system_b\n', 'slots/b.state': 'good\n', 'tries': '0 b618\n'}

    # --- 0. preflight (read only)
    def connect_checks(self):
        un = self.kernel()
        if un is None:
            fail('the unit does not answer over SSH at %s' % self.a.host)
        if re.fullmatch(r'4\.9\.[0-9A-Za-z.+_-]*', un):
            self.running = '49'
        elif un.startswith('6.18.'):
            self.running = '618'
        else:
            fail('the unit runs %r, not Linux 4.9; this moves a Dot 4 that runs TECHO5 on 4.9' % un)
        rc, out = self.sh_rc('[ -d %s ] && grep -q " /store " /proc/mounts && echo STORE_OK || echo NO_STORE' % shlex.quote(STORE))
        if rc != 0 or out.decode().strip() != 'STORE_OK':
            fail('%s is not there (4.9 in its rescue?); not creating it' % STORE)
        self.read_model()

    def stale_members(self, kind):
        """Members of list L (10.7a) on the unit. standard: all of L; returned-49: all except W. The gate is ours."""
        out = []
        for m in L_MEMBERS:
            if m == 'migrating-618' or (kind == 'returned-49' and m == L_WAY_BACK):
                continue
            if self.exists('%s/%s' % (STORE, m)):
                out.append(m)
        for m in OWN_LEFTOVERS:
            if self.exists('%s/%s' % (STORE, m)):
                out.append(m)
        return out

    def parse_wayback(self, root):
        """The way-back set on the unit: {file: sha256} from its SHA256SUMS, each file read back on the unit."""
        sums = self.rd(root + '/SHA256SUMS')
        if sums is None:
            return None
        want = {}
        for ln in sums.splitlines():
            m = re.fullmatch(r'([0-9a-f]{64})  (\S+)', ln)
            if not m:
                fail('%s/SHA256SUMS has a line that is not "<sha256>  <file>"' % root)
            want[m.group(2)] = m.group(1)
        if set(want) != set(WAYBACK_FILES):
            fail('%s/SHA256SUMS does not list exactly the way-back files' % root)
        for f, h in want.items():
            if self.file_sha('%s/%s' % (root, f)) != h:
                fail('%s/%s is missing or does not match its checksum' % (root, f))
        return want

    def release_ok(self):
        if GATE_RELEASE_MIN is None:
            fail('no 4.9 release honors the update lock and the gate yet (TODO U10), so this installer cannot make the unit safe '
                 'for a move; nothing was changed')
        t = (self.rd(RELEASE_FILE) or '').strip()
        m = re.fullmatch(r'techo5-brownie v(\d+)\.(\d+)\.(\d+) \([0-9a-f]+\)', t)     # build-dot-rootfs.py writes it
        floor = self.spec().release_min
        if not m or tuple(int(x) for x in m.groups()) < tuple(floor):
            fail('the unit\'s 4.9 release (%r) is older than the first release this Dot can move from '
                 '(%s); update the unit first' % (t, '.'.join(str(x) for x in floor)))

    def chips_ok(self):
        """The 6.18 kernel drives the TI amplifier and microphone converter only. Units with other chips (MAX98396, AK5704,
        ES7210) work on 4.9 and would have no sound or no microphones after the move, so they are refused."""
        rc, out = self.sh_rc(CHIPS_PROBE)
        if rc != 0 or out.decode().split() != ['CHIPS', 'tas5805m', 'tlv320adc5140']:
            fail('this Dot 4 does not have the audio chips the 6.18 system supports (it needs the TAS5805M amplifier and the '
                 'TLV320ADC5140 microphone converter; the unit answered %r). It stays on 4.9; nothing was changed'
                 % out.decode('utf-8', 'replace').strip())
        if self.spec().clock:
            self.clock_ok()

    def clock_parts(self):
        """CLOCK_PROBE's four words: ring driver, readout name, frame file, restart hold."""
        rc, out = self.read_rc(CLOCK_PROBE)
        p = out.decode('utf-8', 'replace').split()
        return p[1:] if rc == 0 and len(p) == 5 and p[0] == 'CLOCK' else ['none', 'none', 'noframe', 'nohold']

    def clock_ok(self):
        """The model with clock: the ring and the readout the 6.18 system drives, and the restart hold loaded on 4.9."""
        ring, readout, frame, hold = self.clock_parts()
        if ring != 'lp50xx':
            fail('this Dot 4 does not have the light ring the 6.18 system drives (an LP5036 at 0-0031; its driver reads %r). '
                 'It stays on 4.9; nothing was changed' % ring)
        if (readout, frame) != ('lp5036-frame', 'frame'):
            fail('the clock readout the 6.18 system drives was not found (an lp5036-frame device with a frame file at 0-0030; '
                 'the unit answered %r, %r). It stays on 4.9; nothing was changed' % (readout, frame))
        if hold != 'held':
            fail('the restart fix (t5_dsphold) is not loaded, so the Dot must not be restarted yet. Update to dot-v1.0.114 or '
                 'newer, unplug the Dot for 10 seconds, give it five minutes and run this again; nothing was changed')

    def restart_ok(self):
        """Asked right before a restart of 4.9: the model with clock restarts only with the hold loaded."""
        if self.spec().clock and self.clock_parts()[3] != 'held':
            fail('the restart fix (t5_dsphold) is not loaded on the Dot, so it was not restarted. Unplug it for 10 seconds, give '
                 'it five minutes and run this again')

    def config_ok(self):
        """The stored Wi-Fi modules, firmware, the DSP firmware and the SSH config a 4.9 boot needs (design 2.3)."""
        rc, out = self.sh_rc('S=%s; ok=1; ls $S/modules/*.ko >/dev/null 2>&1 || ok=0; [ -s $S/modules/wlan_mt76x3_sdio.ko ] || ok=0; '
                             '[ -s $S/firmware/WIFI_RAM_CODE_MT7663.bin ] || ok=0; [ -s $S/firmware/dsp_firmware.bin ] || ok=0; '
                             '[ -s /data/techo5-linux/authorized_keys ] || [ -d /data/misc/echolocal/ssh ] || ok=0; echo CONFIG_$ok' % STORE)
        if rc != 0 or out.decode().strip() != 'CONFIG_1':
            fail('the store does not hold the Wi-Fi modules, firmware, DSP firmware and SSH config a 4.9 boot needs; refusing')

    def layout_ok(self, kind):
        """boot_b, uboot_b and system_b match the 4.9 layout (design 2.1): each a FIT or SquashFS with a 0xff tail."""
        v = self.vols
        bl = self.image_length(v['boot_b'])
        if bl is None or not self.ff_tail(v['boot_b'], bl):
            fail('boot_b is not the 4.9 boot FIT of the standard layout')
        ul = self.image_length(v['uboot_b'])
        if ul is None or ul > UBOOT_SLOT_LIMIT or not self.ff_tail(v['uboot_b'], ul):
            fail('uboot_b is not a loader image of the standard layout')
        used = sqfs_bytes_used(self.head(v['system_b'], 48))
        if used is None or not self.ff_tail(v['system_b'], align(used)):
            fail('system_b does not hold the rescue payload (a SquashFS with a 0xff tail); refusing')
        # the loader: the pinned 4.9 one in standard, the pinned 6.18 one in returned-49
        sha = self.remote_sha(v['uboot_b']['dev'], ul)
        if kind == 'standard' and sha != self.spec().std_uboot:
            fail('uboot_b is not the standard 4.9 loader (techo5b); refusing')
        if kind == 'returned-49' and sha != sha256_bytes(self.uboot):
            fail('uboot_b is not the pinned 6.18 loader; a unit that went back keeps it (D3), so this is not that state')
        self.info['boot_len'], self.info['uboot_len'], self.info['payload_len'] = bl, ul, align(used)

    def decide_kind(self, rec):
        """standard or returned-49, from the records (design 3). Anything else is refused with its reason."""
        if self.exists(INPLACE_PENDING):
            fail('an in-place update is pending (inplace.pending); finish or remove it first')
        if self.exists(PHASE):
            fail('a return phase file exists on the unit; a return is in progress')
        if rec['active'] != 'a\n' or rec['slots/a.state'] != 'good\n':
            fail('the store is not "active a, a good" (a trial or a failed slot is refused). If the Dot was just updated or restarted, '
                 'give it five minutes and run this again')
        if (rec['tries'] or '').strip() not in HEALTHY_TRIES:
            fail('tries reads %r, not "0 healthy": the last boot did not commit' % rec['tries'])
        if rec['slot-volumes'] is not None:
            fail('the store holds the old marker slot-volumes (a techo5-only or in-place layout); refused and never cleared')
        chose = self.exists(CHOSE_49)
        if not chose:
            if rec['slots/b.state'] is not None:
                fail('slots/b.state exists on a unit with no chose-4.9 record: not the standard layout')
            return 'standard'
        return 'returned-49'

    def spare_slot(self, rec, booted):
        """What the unit's updates left (5.0): None (slot a alone), 'drop-b' (it runs slot a and slot b holds another release)
        or 'move-to-a' (it runs slot b). With slot b on system_a (techo5-only, two_volumes): 'retire' or 'move-to-a'. Only a settled unit counts: the slot it runs is the active one, good and healthy.
        Everything else is None here and decide_kind refuses it with its reason."""
        self.two_volumes = False
        if self.exists(INPLACE_PENDING) or self.exists(PHASE) or \
                (rec['tries'] or '').strip() not in HEALTHY_TRIES:
            return None
        if booted + '\n' != rec['active']:
            fail('the unit runs slot %s and starts slot %s next: an update or a rollback waits for a restart. Restart the Dot, give '
                 'it five minutes, and run this again; nothing was changed' % (booted, (rec['active'] or 'none').strip()))
        if rec['slots/%s.state' % booted] != 'good\n':
            return None
        out = self.sh(SPARE_PROBE, 'reading slot b').split()
        if len(out) != 2 or out[0] not in ('TREE', 'EMPTY') or out[1] not in ('MOUNT', 'PLAIN'):
            fail('could not read slot b')
        marker = rec['slot-volumes'] is not None
        if marker and out[1] != 'MOUNT':
            fail('this Dot is set up as "TECHO5 only", but its second slot (system_a) is not in use there. Restart the Dot, give it five '
                 'minutes and run this again; if it says the same, please report it. Nothing was changed')
        if out[1] == 'MOUNT':
            if not marker and not self.exists(KEPT_49):
                fail('slot b is on a volume of its own, but not as techo5-only sets it up; refused')
            self.two_volumes = True         # without the marker: an earlier run retired it and was cut before the restart
            return 'move-to-a' if booted == 'b' else 'retire'
        if booted == 'b':
            return 'move-to-a'
        return 'drop-b' if rec['slots/b.state'] is not None or out[0] == 'TREE' else None

    def checked(self):
        """The preflight. A unit with a second slot in use gets the checks that could refuse it first, is brought to slot a
        alone, and then goes through the whole preflight."""
        kind = self.preflight(spare_ok=True)
        if self.slot_need:
            self.one_slot()
            kind = self.preflight()
        return kind

    def one_slot(self):
        """Bring the unit to slot a alone, on 4.9 and under the gate (5.0). Until the unit has started healthy from slot a, slot b
        is kept good and a is only on trial, so a cut or a bad start at any point goes back to b."""
        gate = ('opened', 'preflight')
        two, move = self.two_volumes, self.slot_need == 'move-to-a'
        if two:
            lines = ['This Dot is set up as "TECHO5 only", with a second slot where Fire OS was. The move needs TECHO5 in slot a only.',
                     '%s the Dot restarts %s. That takes about %s minutes.'
                     % (('The version it runs now goes to slot a, and', 'twice', 'ten') if move else ('For that', 'once', 'five')),
                     'The other version stays where it is but is no longer used. On 4.9, --restore-two-slots brings it back.']
        else:
            lines = ['This Dot has TECHO5 in two slots, as updates from Home Assistant leave it. The move needs it in slot a only.']
            if move:
                lines += ['The version it runs now goes to slot a, and the Dot restarts once. That takes about five minutes.']
            lines += ['The other version on it is removed, so you can no longer roll back to that one.']
        confirm_go(self.a.yes, lines, 'ONE-SLOT')
        if move:
            self.say('moving the running version to slot a')
            avail, need = self.df_kb('/data', 3), ONE_SLOT_FREE
            if two:         # a whole copy, less what slot a's old tree frees
                need = self.df_kb(STORE + '/slots/b', 2) + ONE_SLOT_FREE - tree_credit(self.du_a() or 0)
            if avail < need:
                fail('not enough free space on /data to put the running version in slot a (%d MiB needed, %d MiB free). Both versions '
                     'are still there; nothing was removed' % (need // MIB, avail // MIB))
            old = self.boot_id()
            if not old:
                fail('could not read the boot id before the restart; nothing was changed')
            self.keep_trial = True
            self.one_slot_write(MOVE_VOL_B_TO_A if two else MOVE_B_TO_A, 'putting the running version in slot a', gate)
            if self.rd(STORE + '/slots/a.state') != 'trial 2\n' or self.rd(STORE + '/active') != 'a\n':
                fail('slot a did not go on trial')
            self.say('restarting from slot a')
            self.restart(gate)
            note('this can take up to half an hour if the start from slot a fails; the Dot then goes back to slot b by itself')
            try:
                self.wait_boot(old, '4.9.', 'restart into slot a', ONE_SLOT_SECONDS)
                self.wait_tries('4.9', ONE_SLOT_SECONDS)
            except Freeze:
                raise
            except Fail as e:
                fail('%s. Slot b was kept, and the Dot goes back to it by itself if slot a does not start. Leave it plugged in, wait '
                     '15 minutes, and run this again' % e)
            if not self.facts49() or self.rd(STORE + '/active') != 'a\n' or self.rd(STORE + '/slots/a.state') != 'good\n':
                fail('the Dot did not settle on slot a; slot b was kept')
        if two:
            self.say('taking the second slot out of use')
            self.keep_trial = True          # from here a refusal keeps the gate until the restart (RELEASE_SETTLED)
            self.one_slot_write(RETIRE, 'taking the second slot out of use', gate)
            if self.rd(MARKER_OLD) is not None or not self.exists(KEPT_49):
                fail('the second slot was not taken out of use')
            self.restart_49(gate)
            if self.sh(SPARE_PROBE, 'reading slot b').split()[1:] != ['PLAIN']:
                fail('the second slot is still in use after the restart; run this again')
        self.say('removing %s (slot b)' % ('what is left of the second slot' if two else 'the other version'))
        self.one_slot_write(DROP_B, 'removing slot b', gate)
        if self.rd(STORE + '/slots/b.state') is not None or self.sh(SPARE_PROBE, 'reading slot b').split() != ['EMPTY', 'PLAIN']:
            fail('slot b was not removed')
        self.slot_need, self.two_volumes = None, False
        note('the Dot now has TECHO5 in slot a only')

    def restart_49(self, gate):
        """A restart on 4.9 that comes back healthy on slot a."""
        old = self.boot_id()
        if not old:
            fail('could not read the boot id before the restart; run this again')
        self.say('restarting')
        self.restart(gate)
        self.wait_boot(old, '4.9.', 'restart')
        self.wait_tries('4.9')
        if not self.facts49() or self.rd(STORE + '/active') != 'a\n' or self.rd(STORE + '/slots/a.state') != 'good\n':
            fail('the Dot did not come back on slot a; give it five minutes and run this again')

    def df_kb(self, path, column):
        """Bytes from one column of `df -k` (2: used, 3: available)."""
        df = self.sh('df -k %s | tail -1' % path, 'reading free space').split()
        if len(df) < 4 or not df[column].isdigit():
            fail('could not read the free space on %s; nothing was changed' % path)
        return int(df[column]) * 1024

    def du_a(self):
        """The size of slots/a in bytes as du says it, or None."""
        rc, out = self.sh_rc("du -sk %s/slots/a | cut -f1" % STORE)
        t = out.decode().strip()
        return int(t) * 1024 if rc == 0 and t.isdigit() else None

    def one_slot_write(self, script, what, gate):
        rc = self.locked(script, what, states=gate)
        if rc == 68:
            fail('%s: the Dot no longer runs the slot this run started from, or another run changed it; nothing was written' % what)
        if rc == 69:
            fail('%s: slot b is on a volume of its own; nothing was removed' % what)
        if rc == 10:
            fail('%s: slot a is not the same as the running version. The Dot still starts slot b; run this again' % what)
        if rc != 0:
            fail('%s did not complete (status %s); run this again when the Dot answers' % (what, rc))

    def preflight(self, spare_ok=False):
        """All the read-only checks. spare_ok: a second slot in use is noted in slot_need instead of refused, and the checks
        that need slot a alone (the tree, space, the baseline) are left for the run after one_slot()."""
        self.slot_need = None
        self.say('checking the unit (read only)')
        self.connect_checks()
        if self.running != '49':
            fail('the unit runs 6.18; run the installer on a unit that runs 4.9 (or resume with the gate on the unit)')
        probe = self.sh(CHIP_PROBE, 'reading the flash chip identity').replace('\r', '')
        ok, msg, self.chip_id = chip_verdict(probe)
        if not ok:
            fail(msg)
        note(msg)
        if not self.unit_id:
            self.unit_id = self.unit_identity()
        self.vols = self.discover()
        if set(self.vols) != set(EXPECTED_VOLS):
            fail('the UBI volumes are not the expected 13 (missing %s, extra %s)'
                 % (sorted(set(EXPECTED_VOLS) - set(self.vols)), sorted(set(self.vols) - set(EXPECTED_VOLS))))
        for n, data in (('uboot_b', self.uboot), ('boot_b', self.fit)):
            if len(data) > self.vols[n]['data']:
                fail('%s image (%d B) is larger than the %s volume (%d B)' % (n, len(data), n, self.vols[n]['data']))
        check_rootfs_image(self.image, self.vols['system_b']['data'])
        if self.vols['misc']['data'] != MISC_BYTES:
            fail('misc volume is %d bytes, expected %d' % (self.vols['misc']['data'], MISC_BYTES))
        rc, out = self.sh_rc("bm=$(idme print bootmode 2>/dev/null); [ -n \"$bm\" ] || bm=$(cat /proc/idme/bootmode 2>/dev/null); "
                             "[ -n \"$bm\" ] || bm=$(cat /proc/device-tree/idme/bootmode/value 2>/dev/null); "
                             "bm=$(printf '%s' \"$bm\" | tr -d '\\0 \\r\\n\\t'); "
                             "[ -n \"$bm\" ] || { echo BOOTMODE_MISSING; exit 0; }; "
                             "[ \"$bm\" = 3 ] && echo BOOTMODE_IS_3 || echo BOOTMODE_OK")
        if rc != 0 or out.decode().strip() != 'BOOTMODE_OK':
            fail('idme bootmode check returned %r (bootmode 3 or unreadable is refused)' % out.decode().strip())
        for dev in RESERVE_MTDS:
            q = shlex.quote(dev)
            rc, out = self.sh_rc('[ -r %s ] || { echo RESERVE_UNREADABLE; exit 0; }; '
                                 'v=$(od -An -tx1 -j 864 -N 4 %s) || { echo RESERVE_ODFAIL; exit 0; }; '
                                 'echo "RESERVE $(printf "%%s" "$v" | tr -d " \\n\\r")"' % (q, q))
            m = re.fullmatch(r'RESERVE ([0-9a-f]{8})', out.decode().strip())
            if rc != 0 or not m:
                fail('could not read 4 bytes at 0x360 of the reserve partition %s (od must succeed and print 8 hex '
                     'digits); refusing' % dev)
            if m.group(1) == '00414242':
                fail('%s holds the boot-control magic at 0x360: U-Boot would overwrite misc from it; refusing' % dev)
        afe = ' '.join(shlex.quote('%s/%s/AFE.cfg' % (STORE, d)) for d in ('audio-algorithms', 'fireos-audio-algorithms'))
        rc, out = self.sh_rc('for f in %s; do [ -s "$f" ] && { echo AFE_OK; exit 0; }; done; echo AFE_MISSING' % afe)
        if rc != 0 or out.decode().strip() != 'AFE_OK':
            fail('the speaker/microphone tuning AFE.cfg is missing or empty under %s' % STORE)
        rc, out = self.sh_rc('cat /run/techo5/slot')
        booted = out.decode().strip()
        if rc != 0 or booted not in ('a', 'b'):
            fail('the unit did not boot a TECHO5 slot (/run/techo5/slot reads %r)' % booted)
        self.release_ok()
        self.chips_ok()
        rec, misc = self.read_records(), self.read_misc()
        if rec['slot-volumes'] is not None and misc[MISC_SLOT_A_OFFSET] & 15 > misc[MISC_SLOT_B_OFFSET] & 15:
            fail('this "TECHO5 only" Dot starts from boot slot A, and the move needs it to start from slot B. On the Dot, run '
                 '`techo5-bootslot select b`, restart it, give it five minutes and run this again; nothing was changed')
        patched_misc_ok(misc)
        need = self.spare_slot(rec, booted)
        if need and not spare_ok:
            fail('the unit still has a second slot in use')
        if need:
            rec = dict(rec, **{'active': 'a\n', 'slots/a.state': 'good\n', 'slots/b.state': None, 'slot-volumes': None})   # as one_slot() leaves it
        kind = self.decide_kind(rec)
        if kind == 'returned-49' and not self.a.choose_618 and not self.a.one_slot:
            fail('this unit went back to 4.9 (chose-4.9). To choose 6.18 again, run with --choose-618 and type CHOOSE-6.18')
        if kind == 'standard' and self.a.choose_618:
            fail('--choose-618 is for a unit that went back from 6.18 to 4.9; this one is a standard 4.9 unit')
        self.kind = kind
        stale = self.stale_members(kind)
        if stale and not self.a.reset_stale_618:
            fail('stale 6.18 records from an earlier install or a USB reinstall are on the unit: %s. The move refuses them. '
                 'After your backup is verified, --reset-stale-618 removes them (design 10.7a, list L).' % ', '.join(stale))
        self.info['stale'] = stale
        self.layout_ok(kind)
        wb_old = None
        if kind == 'returned-49':
            wb_old = self.parse_wayback(WAYBACK)
            if wb_old is None:
                fail('a unit that went back must still hold way-back-4.9/; it is missing')
            plen = self.file_size(WAYBACK + '/system_b-payload.sqfs')
            if plen is None or plen > self.vols['system_b']['data'] or \
                    self.remote_sha(self.vols['system_b']['dev'], plen) != wb_old['system_b-payload.sqfs'] or \
                    not self.ff_tail(self.vols['system_b'], plen):
                fail('system_b does not hold the payload recorded in way-back-4.9/; the return did not finish')
            if not need and self.a_tree_ok() is not True:
                fail('slots/a is not a valid 4.9 tree (no sbin/init or etc/techo5/boot.sh)')
            self.check_original_backup()
        self.config_ok()
        self.stock_a_check()
        if need:
            if not self.a.one_slot:
                self.space_figures()            # the full preflight needs them; a run without them must stop before slot b goes
            self.health()                       # unhealthy storage freezes here, before anything is written
            self.computer_space()
            self.slot_need = need
            return kind
        if self.a.one_slot:
            self.health()
            return kind                         # slot a is alone already: the move's space figures do not matter here
        self.measure_space(kind, wb_old)
        self.base = {'health': self.health()}   # unhealthy storage freezes here, before anything is written
        self.base.update(self.baseline())
        self.computer_space()
        note('unit %s: %s, Dot 4 on 4.9, slot a good, B selected, supported flash chip, UBI healthy' % (self.unit_id, kind))
        return kind

    def file_size(self, path):
        rc, out = self.sh_rc('wc -c < %s' % sq(path))
        t = out.decode().strip()
        return int(t) if rc == 0 and t.isdigit() else None

    def a_tree_ok(self):
        rc, out = self.sh_rc('[ -x %s/slots/a/sbin/init ] && [ -f %s/slots/a/etc/techo5/boot.sh ] && echo TREE_OK || echo TREE_BAD' % (STORE, STORE))
        return rc == 0 and out.decode().strip() == 'TREE_OK'

    def check_original_backup(self):
        root = os.path.join(self.a.backups, self.unit_id, 'original')
        if not os.path.isfile(os.path.join(root, 'SHA256SUMS')):
            fail('the original backup of this unit (%s) is missing; a unit that went back needs it kept' % root)

    def space_figures(self):
        if self.a.t49_bytes is None or self.a.s49_new_bound is None:
            fail('--t49-bytes and --s49-new-bound are needed with --kernel-fit and --rootfs (a release says them itself); there is no '
                 'built-in guess')

    def measure_space(self, kind, wb_old):
        """df Available only (design 12.3). Counts W, and 2W while an old W is kept. The way-back keep/drop decision is
        12.3's check with the figures measured here."""
        df = self.sh('df -k /data | tail -1', 'reading free space').split()
        if len(df) < 4 or not df[1].isdigit() or not df[3].isdigit():
            fail('could not read the free space on /data')
        avail = int(df[3]) * 1024
        s49 = self.du_a()
        if s49 is None:
            fail('could not measure the size of the 4.9 tree (slots/a)')
        w = self.info['boot_len'] + self.info['uboot_len'] + self.info['payload_len'] + MB // 10
        self.info.update(avail=avail, s49=s49, total=int(df[1]) * 1024, w=w)
        need = w * (2 if kind == 'returned-49' else 1) + MARGIN
        self.space_figures()
        if avail < need:
            fail('not enough free space on the unit\'s /data for the way-back set (need about %d MiB, %d MiB free)'
                 % (need // MIB, avail // MIB))
        # on a standard unit the way-back set will still be written to /data; on returned-49 it is already there
        check_avail = avail - w if kind == 'standard' else avail
        ok, need12 = way_back_check(check_avail, tree_credit(s49), len(self.image), self.a.t49_bytes, self.a.s49_new_bound)
        self.info['wb_ok'], self.info['wb_need'], self.info['wb_avail'] = ok, need12, check_avail
        self.low_space = not ok
        note('space report: userdata %d KiB, available %d KiB, used49 %d KiB (du), chip %s' %
             (self.info['total'] // 1024, avail // 1024, s49 // 1024, self.chip_id))
        if not ok:
            note('the way back to 4.9 needs %d MiB free on /data after this move and the unit has %d MiB: the unit cannot keep '
                 'the 4.9 way-back files (design 12.3)' % (need12 // MIB, check_avail // MIB))

    def computer_space(self):
        need = sum(self.vols[n]['data'] for n in WRITE_VOLS) * 1.2 + 64 * MIB
        probe_dir = os.path.abspath(self.a.backups)
        while not os.path.isdir(probe_dir) and os.path.dirname(probe_dir) != probe_dir:
            probe_dir = os.path.dirname(probe_dir)       # the folder is created only by a real run's backup
        if shutil.disk_usage(probe_dir).free < need:
            fail('not enough free space on this computer for the backups (%d MiB needed)' % (need // MIB))

    # --- 0. backups (design 5.2): the original set is never written again
    def pick_set(self):
        root = os.path.join(self.a.backups, self.unit_id)
        name = 'original'
        n = 1
        while os.path.exists(os.path.join(root, name)):
            n += 1
            name = 'set-%d' % n
        return name

    def write_new(self, name, data):
        path = os.path.join(self.bdir, name)
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            fail('refusing to overwrite the existing backup %s' % path)
        with os.fdopen(fd, 'wb') as f:
            f.write(data)

    def backup(self):
        """The computer-only set (full volume images, settings tar, records) and the unit-specific B pair for a USB
        recovery (recovery-b/), which is also the way-back set W put on the unit. Every file is checksummed."""
        self.set_name = self.pick_set()
        self.bdir = os.path.join(self.a.backups, self.unit_id, self.set_name)
        self.say('backing the unit up to %s' % self.bdir)
        os.makedirs(self.bdir, mode=0o700)
        self.unit.pin_to(os.path.join(self.a.backups, self.unit_id, 'known_hosts'))
        sums = {}

        def add(name, data):
            self.write_new(name, data)
            sums[name] = sha256_bytes(data)
        recs = self.read_records()
        mj = json.dumps(recs, indent=1, sort_keys=True).encode()
        add('store-meta.json', mj)
        raws = {}
        for n in WRITE_VOLS:
            v = self.vols[n]
            rc, raw = self.sh_rc('head -c %d %s' % (v['data'], shlex.quote(v['dev'])))
            if rc != 0 or len(raw) != v['data']:
                fail('backup of %s came back short (%d of %d bytes)' % (n, len(raw), v['data']))
            if sha256_bytes(raw) != self.full_sha(v):
                fail('backup of %s does not match the unit\'s own checksum' % n)
            raws[n] = raw
            add('%s.img' % n, raw)
        tar = self.tar_settings()
        add('settings-and-store.tar.gz', tar)
        # the unit-specific B pair, the payload, the records and the file list of the 4.9 tree (U37)
        bl, ul = self.info['boot_len'], self.info['uboot_len']
        if raws['boot_b'][bl:].strip(b'\xff') or raws['uboot_b'][ul:].strip(b'\xff'):
            fail('boot_b or uboot_b holds data after its image; not the standard layout')
        payload = raws['system_b'].rstrip(b'\xff')
        if sqfs_bytes_used(payload[:48]) is None or not payload:
            fail('system_b does not hold the rescue payload; refusing')
        tree_list = self.tree_listing()
        if not tree_list:
            fail('the 4.9 tree (slots/a) is empty; refusing')
        wb = {'boot_b.img': raws['boot_b'][:bl], 'uboot_b.img': raws['uboot_b'][:ul], 'system_b-payload.sqfs': payload,
              'store-meta.json': mj, 'tree.list': tree_list}
        self.wb = wb
        wsums = ''.join('%s  %s\n' % (sha256_bytes(wb[f]), f) for f in WAYBACK_FILES).encode()
        self.wb_sums = wsums
        for f, data in wb.items():
            add('recovery-b/' + f, data)
        add('recovery-b/SHA256SUMS', wsums)
        self.base = self.baseline()
        bj = json.dumps(self.base, indent=1, sort_keys=True).encode()
        add('protected-baseline.json', bj)
        rec = {'kind': self.kind, 's49': self.info['s49'], 's49_credit': tree_credit(self.info['s49']), 'available': self.info['avail'], 'w': self.info['w'],
               'image_size': len(self.image), 'image_sha256': self.image_sha, 'set': self.set_name,
               'way_back_check': 'pass' if self.info['wb_ok'] else 'short by %d' % (self.info['wb_need'] - self.info['wb_avail'])}
        add('move-record.json', json.dumps(rec, indent=1, sort_keys=True).encode())
        add('space-report.txt', ('userdata %d KiB, available %d KiB, used49 %d KiB (du), chip %s\n' %
                                 (self.info['total'] // 1024, self.info['avail'] // 1024, self.info['s49'] // 1024,
                                  self.chip_id)).encode())
        self.write_new('SHA256SUMS', ''.join('%s  %s\n' % (h, n) for n, h in sorted(sums.items())).encode())
        for dirpath, _, files in os.walk(self.bdir):
            for f in files:
                os.chmod(os.path.join(dirpath, f), 0o400)    # the set is immutable from here on
        note('backed up: system_b, uboot_b, boot_b, misc, store records, settings/keys/store tar, recovery-b (checksummed)')

    def tree_listing(self):
        """The file list of slots/a on the unit, in the format of way-back-4.9/tree.list (and of the ramdisk's reading)."""
        tl = self.sh('cd %s/slots/a && find . ! -type d | sort | while IFS= read -r p; do p=${p#./}; '
                     'if [ -L "./$p" ]; then echo "l  $p  $(readlink "./$p")"; '
                     'elif [ -f "./$p" ]; then echo "$(sha256sum "./$p" | cut -d\' \' -f1)  $p"; else echo "x  $p"; fi; done; echo TL_END' % STORE,
                     'listing the 4.9 tree')
        if not tl.endswith('TL_END\n'):
            fail('the 4.9 tree listing is incomplete')
        return tl[:-len('TL_END\n')].encode()

    def verify_backup(self):
        """The backup set, checked: SHA256SUMS covers every file this installer reads from it, each file matches, and
        the records and baseline parse. Returns (images, old_meta, baseline)."""
        sp = os.path.join(self.bdir, 'SHA256SUMS')
        if not os.path.isfile(sp):
            fail('%s has no SHA256SUMS: the backup is missing or incomplete, so nothing is written from it.' % self.bdir)
        want = {}
        with open(sp, encoding='utf-8') as sf:
            sums_text = sf.read()
        for ln in sums_text.splitlines():
            m = re.fullmatch(r'([0-9a-f]{64})  (\S+)', ln)
            if not m:
                fail('SHA256SUMS has a line that is not "<sha256>  <file>": %r' % ln)
            want[m.group(2)] = m.group(1)
        need = ['system_b.img', 'uboot_b.img', 'boot_b.img', 'misc.img', 'store-meta.json', 'settings-and-store.tar.gz',
                'protected-baseline.json', 'move-record.json'] + ['recovery-b/' + f for f in WAYBACK_FILES + ('SHA256SUMS',)]
        data = {}
        for name in need:
            if name not in want:
                fail('SHA256SUMS does not cover %s; refusing the backup' % name)
            try:
                with open(os.path.join(self.bdir, name), 'rb') as f:
                    data[name] = f.read()
            except OSError as e:
                fail('backup file %s unreadable: %s' % (name, e))
            if sha256_bytes(data[name]) != want[name]:
                fail('backup file %s does not match its checksum (edited or damaged); refusing it' % name)
        try:
            old_meta = json.loads(data['store-meta.json'])
            base = json.loads(data['protected-baseline.json'])
        except ValueError as e:
            fail('backup record unreadable: %s' % e)
        if set(old_meta) != set(META_FILES) or old_meta['active'] != 'a\n' or old_meta['slot-volumes'] is not None:
            fail('store-meta.json is not a complete pre-move record')
        if set(base) != set(PROTECTED) | {'health'}:
            fail('protected-baseline.json is not a complete baseline')
        check_settings_tar(data['settings-and-store.tar.gz'])
        imgs = {n: data[n + '.img'] for n in WRITE_VOLS}
        for n, b in imgs.items():
            if len(b) != self.vols[n]['data']:
                fail('backup %s.img is %d bytes; the volume is %d' % (n, len(b), self.vols[n]['data']))
            if not b.rstrip(b'\xff'):
                fail('backup %s.img holds nothing but 0xff: it could not be restored, so nothing is written' % n)
        self.wb = {f: data['recovery-b/' + f] for f in WAYBACK_FILES}
        self.wb_sums = data['recovery-b/SHA256SUMS']
        return imgs, old_meta, base

    def tar_settings(self):
        """File-level tar of settings, keys and the store, taken with echod held stopped; the hold is always removed."""
        rc, out = self.sh_rc('set -C; : > %s && echo HELD' % HOLD)
        if rc != 0 or out.decode().strip() != 'HELD':
            fail('could not take the hold file (%s); not touching echod' % HOLD)
        self.hold = True
        try:
            self.sh('killall echod; sync; echo KILLED', 'stopping echod')
            # it needs a moment: it stops its services and gates the amplifier first
            for left in range(ECHOD_STOP_SECONDS, -1, -1):
                rc, out = self.sh_rc('pidof echod; echo PID=$?')
                if rc == 0 and out.decode().split()[-1:] == ['PID=1']:
                    break
                if rc != 0 or not left:
                    fail('echod did not stop; no backup taken')
                self.sleep(1)
            # a path that is not there (a unit with no /data/techo5-linux) is skipped, not an error
            rc, raw = self.sh_rc('tar -czf - $(for p in %s; do [ -e "$p" ] && echo "$p"; done)' % ' '.join(TAR_PATHS))
            if rc != 0 or not raw:
                fail('the settings/store tar came back empty or failed (status %s)' % rc)
            check_settings_tar(raw)
            return raw
        finally:
            rc, out = self.sh_rc('rm -f %s; [ -e %s ] && echo EXISTS || echo FREE' % (HOLD, HOLD))
            self.hold = False
            if rc != 0 or out.decode().strip() != 'FREE':
                fail('CLEANUP FAILED: the hold file %s could not be verified removed, so echod may stay down. Nothing '
                     'was written to the volumes; remove it by hand on the unit, then run again' % HOLD)

    def put_wayback(self):
        """The way-back set W on the unit (about 22 MB): aside, renamed, read back on the unit and compared with the
        computer's copy. Standard: way-back-4.9/. returned-49: beside the old set, as way-back-4.9.next/ (2W)."""
        root = WAYBACK if self.kind == 'standard' else WAYBACK_NEXT
        for f in WAYBACK_FILES:
            self.put('%s/%s' % (root, f), self.wb[f], ('backup',))
        self.put(root + '/SHA256SUMS', self.wb_sums, ('backup',))
        got = self.parse_wayback(root)
        if got != {f: sha256_bytes(self.wb[f]) for f in WAYBACK_FILES}:
            fail('the way-back set on the unit does not match the computer\'s copy')

    def reset_stale(self):
        stale = self.info.get('stale') or []
        if not stale:
            return
        order = [m for m in L_MEMBERS if m in stale] + [m for m in OWN_LEFTOVERS if m in stale]
        note('removing stale 6.18 records (list L): %s' % ', '.join(order))
        for m in order:
            self.remove(['%s/%s' % (STORE, m)], ('backup',), 'removing the stale record %s' % m)
        if self.stale_members(self.kind):
            fail('stale records are still there after the cleanup')

    def build_intent(self, imgs):
        self.backup_sha = {n: sha256_bytes(imgs[n]) for n in WRITE_VOLS}
        self.target = {'uboot_b': self.padded_sha(self.uboot, self.vols['uboot_b']), 'boot_b': self.padded_sha(self.fit, self.vols['boot_b']),
                       'system_b': self.padded_sha(self.image, self.vols['system_b'])}
        i = {'id': self.mid, 'board': 'brownie', 'kind': self.kind, 'set': self.set_name, 'state': 'prepared',
             'installed_at': str(self.started_at), 'release': self.a.rootfs_release, 'min_abi': str(self.a.min_kernel_abi),
             'image_sha256': self.image_sha, 'image_size': str(len(self.image)), 'uboot_sha256': sha256_bytes(self.uboot),
             'fit_sha256': sha256_bytes(self.fit), 'consent': 'usb-only' if self.low_space else 'none',
             'steps': '1-9', 'reset': ','.join(self.info.get('stale') or []),
             'fig_userdata': str(self.info['total']), 'fig_avail': str(self.info['wb_avail']),
             'fig_s49_old': str(tree_credit(self.info['s49'])),
             'fig_way_back': str(self.info['w']), 'fig_t49': str(self.a.t49_bytes), 'fig_s49_new_bound': str(self.a.s49_new_bound),
             'fig_fit': str(len(self.fit)), 'fig_margin': str(MARGIN + GROWTH_RESERVE)}
        for n in WRITE_VOLS:
            i['backup_' + n] = self.backup_sha[n]
        for n in MOVE_VOLS:
            i['target_' + n] = self.target[n]
        self.intent = i

    def load_intent(self):
        t = self.rd(INTENT)
        if t is None:
            freeze('the gate is past "backup" but the move intent is missing')
        i = kv(t)
        if i.get('id') != self.mid or i.get('board') != 'brownie' or i.get('kind') not in ('standard', 'returned-49'):
            freeze('the move intent is not this run\'s (id or board differs)')
        self.intent = i
        self.kind = i['kind']
        self.set_name = i['set']
        self.backup_sha = {n: i.get('backup_' + n) for n in WRITE_VOLS}
        self.target = {n: i.get('target_' + n) for n in MOVE_VOLS}
        if not all(re.fullmatch(r'[0-9a-f]{64}', h or '') for h in list(self.backup_sha.values()) + list(self.target.values())):
            freeze('the move intent holds an unreadable hash')
        self.low_space = i.get('consent') == 'usb-only'
        self.started_at = int(i.get('installed_at', self.started_at))

    def expected_old(self, old_meta):
        """The backed-up records, with the stale list-L members this run removed (--reset-stale-618) counted as absent."""
        gone = [m for m in (self.intent.get('reset') or '').split(',') if m]
        return {k: (None if k in gone else v) for k, v in old_meta.items()}

    def prepare(self):
        """5.1: the intent is written (state prepared), then every write volume is read and equals the backup."""
        imgs, old_meta, base = self.verify_backup()
        self.imgs = imgs
        self.build_intent(imgs)
        self.put_intent('prepared', ('backup',))
        for n in WRITE_VOLS:
            if self.full_sha(self.vols[n]) != self.backup_sha[n]:
                fail('%s changed since it was backed up; nothing was written' % n)
        if self.read_records() != self.expected_old(old_meta):
            fail('the store records changed since they were backed up; nothing was written')
        patched_misc_ok(self.verify_misc('before prepared'))
        self.check_protected('before prepared')
        self.set_gate('prepared', ('backup',))

    # --- the typed question
    def confirm(self):
        if self.kind == 'returned-49':
            if self.a.yes:
                if not self.a.choose_618:
                    fail('--yes does not answer CHOOSE-6.18; run with --choose-618 and type it')
                return
            word = 'CHOOSE-6.18'
        else:
            word = 'INSTALL'
        lines = ['This moves unit %s to TECHO5 on Linux 6.18 (%s). Slot A is not touched; misc is not written.' % (self.unit_id, self.kind),
                 'It rewrites uboot_b, system_b and boot_b and the store records, reboots twice, and keeps a gate on the unit.',
                 'Keep the Dot plugged in until it says done. The backup goes to %s.' % os.path.join(self.a.backups, self.unit_id)]
        if self.low_space:
            lines.append(LOW_SPACE_TEXT)
            lines.append(LOW_SPACE_CAVEAT)
            if not self.a.accept_usb_only:
                if self.a.yes or not interactive():
                    fail('the unit has no room to keep the way back to 4.9; add --accept-usb-only to go on without it')
                if input('   Type USB-ONLY to accept this: ').strip() != 'USB-ONLY':
                    fail('stopped; nothing was changed on the unit')
        if self.a.yes and word == 'INSTALL':
            return
        confirm_go(self.a.yes, lines, word)

    # --- the steps (design 5.3)
    def write_volume(self, name, data, n):
        """One volume write: only a MOVE_VOLS volume, only in gate state go, the volume read first (backup, target or the
        recorded in-flight prefix, else freeze), shielded, read back in full. A clean mismatch is put back once."""
        if name not in MOVE_VOLS or name in FORBIDDEN_VOLS:
            fail('refusing to write %s' % name)
        v = self.vols[name]
        if self.marked(v):
            # a cut write of THIS step (the journal says it began): it cannot be read, and its rewrite is the way on
            if self.journal.get(n, ('pending',))[0] != 'started':
                freeze('%s has an update marker set but this step was not begun: not touching it' % name)
            note('%s carries the update marker of a cut write; writing it again without reading it' % name)
            self.allow_marker = {name}
            self.tolerate_damaged = True
        else:
            cur = self.full_sha(v)
            if cur == self.target[name]:
                return
            if cur != self.backup_sha[name] and not (self.journal.get(n, ('pending',))[0] == 'started' and self.in_flight(v, data)):
                freeze('%s is neither the backup, the target nor a recorded in-flight prefix of the target (a volume changed '
                       'that the move did not plan to touch)' % name)
        self.storage_gate('before writing %s' % name)
        self.allow_marker = set()
        if name == 'boot_b':
            self.boot_b_started = True
        q = shlex.quote(v['dev'])
        rc = self.locked('ubiupdatevol -s %d %s - && sync' % (len(data), q), 'writing %s' % name, data=data, states=('go',))
        if rc != 0:
            freeze('%s write returned status %s: outcome unknown' % (name, rc))
        if self.full_sha(v) == self.target[name]:
            note('%s written and read back in full' % name)
            return
        bak = self.imgs[name] if name != 'system_b' else self.imgs[name].rstrip(b'\xff')
        self.storage_gate('before rolling back %s' % name)
        rc = self.locked('ubiupdatevol -s %d %s - && sync' % (len(bak), q), 'putting %s back' % name, data=bak, states=('go',))
        if rc != 0 or self.full_sha(v) != self.backup_sha[name]:
            freeze('%s readback was wrong and the rollback did not verify' % name)
        fail('%s: readback did not match; the backup was put back and verified. Run --abort to finish putting things back' % name)

    def in_flight(self, vol, data):
        """A cut mid-write leaves a prefix of the new image and then 0xff (the volume was truncated and refilled): the
        only unknown content a started step may rewrite."""
        raw = self.head(vol, vol['data']).rstrip(b'\xff')
        return data.startswith(raw)

    def state_y_ok(self, payload=True):
        """State Y (5.3 row 2): 4.9 from slot a with its store, the payload in system_b, and the boot committed. `payload` is False
        once step 3 began: system_b is then the 6.18 image or a cut write (unreadable), and state Y was proven before it. Once step 4
        began, `tries` may be step 4's own record: the unit has not restarted since. Repeating step 2 then would start 6.18."""
        if not self.facts49() or (payload and self.head(self.vols['system_b'], 4) != SQFS_MAGIC):
            return False
        rc, out = self.read_rc('cat %s/tries' % STORE)
        ours = self.journal.get(4, ('pending', ''))[0] != 'pending' and out.decode().strip() == self.want_records()['tries'].strip()
        return rc == 0 and (out.decode().strip() in HEALTHY_TRIES or ours)

    def in_flight_known(self, vol, n):
        """The prefix check of write_volume for --abort; needs the files the move wrote (the same --uboot and --rootfs)."""
        data = {'uboot_b': self.uboot, 'system_b': self.image}[n]
        return bool(data) and self.in_flight(vol, data)

    def facts49(self):
        """The 4.9 boot's facts (design 5.1): 4.9, /run/techo5/slot a, a bind of slots/a on /, userdata mounted."""
        rc, out = self.read_rc('uname -r')
        if rc != 0 or not out.decode('utf-8', 'replace').startswith('4.9.'):
            return False
        rc, out = self.read_rc('cat /run/techo5/slot')
        if rc != 0 or out.decode().strip() != 'a':
            return False
        rc, out = self.read_rc('cat /proc/self/mountinfo')
        rows = [ln.split() for ln in out.decode('utf-8', 'replace').splitlines()] if rc == 0 else []
        root = [r for r in rows if len(r) > 4 and r[4] == '/']
        data = [r for r in rows if len(r) > 8 and r[4] == '/data' and 'ubifs' in r]
        return bool(root) and root[-1][3].rstrip('/').endswith('/slots/a') and bool(data)

    def wait_boot(self, old, prefix, what, seconds=None):
        self.timeout = POLL_CMD_SECONDS
        self.sleep(POLL_SECONDS * 2)
        seconds = seconds or self.a.wait_seconds
        deadline = self.clock() + seconds
        while True:
            now = self.boot_id()
            if now and now != old:
                un = self.kernel()
                if un and un.startswith(prefix):
                    self.timeout = CMD_SECONDS
                    return now
                if un and prefix == '6.' and un.startswith('4.'):
                    fail('the unit came back on Linux 4.9 after a NEW boot, not on 6.18 (the boot FIT is written, '
                         'so something stopped 6.18 from starting); do not retry, see the rescue text')
            if self.clock() > deadline:
                fail('the unit did not come back from the %s with a new boot within %d seconds (it %s)'
                     % (what, seconds, 'is still the old boot' if now == old else 'did not answer'))
            self.sleep(POLL_SECONDS)

    def evidence(self, n):
        """Is step n done? Decided by reading the unit, never by the journal alone (5.1); the reboot steps also need a
        boot id that differs from the one recorded before the reboot."""
        j = self.journal.get(n, ('pending', ''))
        if n in (1, 3, 5) and self.marked(self.vols[{1: 'uboot_b', 3: 'system_b', 5: 'boot_b'}[n]]):
            return False                # a cut write: not done, and not readable
        if n == 1:
            return self.full_sha(self.vols['uboot_b']) == self.target['uboot_b']
        if n == 3:
            return self.full_sha(self.vols['system_b']) == self.target['system_b']
        if n == 4:
            return all(self.record_ok(f) for f in RECORD_ORDER)
        if n == 5:
            return self.full_sha(self.vols['boot_b']) == self.target['boot_b']
        if n == 6:
            return self.rd(STORE + '/active') == 'b\n'
        if n in (2, 7):
            # a journal `done` alone never counts (5.1): the recorded boot id must differ from this session's
            old = j[1].replace('boot_id=', '') if j[0] in ('started', 'done') else ''
            now = self.boot_id()
            if not old or not now or now == old:
                return False
            if n == 7:
                return self.running == '618' and (self.kernel() or '').startswith('6.')
            if self.full_sha(self.vols['uboot_b']) != self.target['uboot_b']:
                return False
            if self.running == '618':
                return j[0] == 'done'      # the 4.9 facts cannot be read from 6.18; a later boot id and the loader hash are
            return self.state_y_ok(payload=self.journal.get(3, ('pending', ''))[0] == 'pending')
        return j[0] == 'done' if n == 8 else False

    def step_hook(self, n):
        """After every step: misc is still the backed-up record, storage is as healthy as before; slot A and the TEEs
        are re-proved after the volume steps."""
        self.verify_misc('after step %d' % n)
        self.storage_gate('after step %d' % n)
        if n in (1, 3, 5, 8):
            self.check_protected('after step %d' % n)

    def do_step(self, n):
        j = self.journal.get(n, ('pending', ''))
        if n < 9 and self.evidence(n):
            if j[0] != 'done':
                self.set_journal(n, 'done', j[1])
            return
        if self.running == '618' and n == 6 and self.read_rc('cat /run/techo5/slot')[1].decode().strip() == 'b':
            pass        # a cut between boot_b and active: 6.18 came up on slot b by its own identity check; active follows
        elif self.running == '618' and n <= 6:
            freeze('the unit runs 6.18 but step %d (%s) is not complete' % (n, STEP_NAMES[n]))
        if self.running == '49' and n == 8:
            freeze('step 8 needs the unit on 6.18')
        self.say('step %d: %s%s' % (n, STEP_NAMES[n], ' (resuming)' if j[0] == 'started' else ''))
        if n == 9:
            return self.step9()
        extra = ''
        if n in (2, 7) and j[0] == 'started' and j[1].startswith('boot_id='):
            extra = j[1]            # keep the id recorded before the reboot that may already have happened
        elif n in (2, 7):
            old = self.boot_id()
            if not old:
                fail('could not read the boot id before the reboot; not rebooting')
            extra = 'boot_id=%s' % old
        self.set_journal(n, 'started', extra)
        getattr(self, 'step%d' % n)()
        self.step_hook(n)
        self.set_journal(n, 'done', extra)

    def step1(self):
        self.write_volume('uboot_b', self.uboot, 1)

    def step2(self):
        old = self.journal[2][1].replace('boot_id=', '')
        now = self.boot_id()
        if now and now != old and (self.kernel() or '').startswith('4.9.') and self.facts49() and \
                self.full_sha(self.vols['uboot_b']) == self.target['uboot_b']:
            note('the unit already rebooted into 4.9 under the 6.18 loader; waiting for its boot to commit')
        else:
            self.restart_ok()
            self.restart(('go',))
            self.wait_boot(old, '4.9.', 'reboot under the 6.18 loader')
        self.running = '49'
        if not self.facts49():
            fail('the unit came back, but not as a 4.9 boot from slot a with its store (state Y not proven); do not retry blindly')
        if self.full_sha(self.vols['uboot_b']) != self.target['uboot_b']:
            freeze('uboot_b changed across the reboot')
        if self.head(self.vols['system_b'], 4) != SQFS_MAGIC:
            fail('system_b does not hold the payload after the reboot')
        self.wait_tries('4.9')
        if not self.state_y_ok():
            fail('state Y is not proven after the reboot')

    def wait_tries(self, what, seconds=None):
        seconds = seconds or self.a.healthy_seconds
        deadline = self.clock() + seconds
        while True:
            rc, out = self.sh_rc('cat %s/tries' % STORE)
            if rc == 0 and out.decode().strip() in HEALTHY_TRIES:
                return
            if self.clock() > deadline:
                fail('%s did not commit its boot (tries stays %r) within %d seconds' % (what, out.decode().strip(), seconds))
            self.sleep(POLL_SECONDS)

    def step3(self):
        self.umount_verified(SYSB_MNT)
        self.write_volume('system_b', self.image, 3)

    def step4(self):
        want = self.want_records()
        for f in RECORD_ORDER:
            if self.rd('%s/%s' % (STORE, f)) == want[f]:
                continue
            self.put('%s/%s' % (STORE, f), want[f], ('go',), 'store record %s' % f)
            self.storage_gate('after store record %s' % f)

    def step5(self):
        for f in RECORD_ORDER:
            if not self.record_ok(f):
                freeze('store record %s is not the new record; not writing boot_b' % f)
        self.write_volume('boot_b', self.fit, 5)

    def step6(self):
        self.put(STORE + '/active', 'b\n', ('go',), 'the active slot')

    def step7(self):
        old = self.journal[7][1].replace('boot_id=', '')
        self.verify_misc('before the reboot')
        self.restart_ok()
        self.restart(('go',))
        self.boot_id_new = self.wait_boot(old, '6.', 'reboot into 6.18')
        self.running = '618'
        self.discover_again()

    def discover_again(self):
        vols = self.discover()
        if set(vols) != set(EXPECTED_VOLS):
            freeze('the UBI volumes are not the expected 13 after the reboot')
        self.vols = vols

    def step8(self):
        j7 = self.journal.get(7, ('pending', ''))[1].replace('boot_id=', '')
        if not j7 or j7 == self.boot_id() or self.full_sha(self.vols['uboot_b']) != self.target['uboot_b']:
            freeze('step 8 needs the boot id recorded before the step-7 reboot to differ from this one, and uboot_b read back')
        self.say('checking 6.18')
        ok = self.check_loop()
        if not ok:
            print('\n6.18 came up but a check failed.' + self.guide_text(RESCUE), file=sys.stderr)
            fail('the unit is on 6.18 but did not pass every check (above); do not power-cycle it in a loop')
        root = WAYBACK if self.kind == 'standard' else WAYBACK_NEXT
        if self.parse_wayback(root) != {f: sha256_bytes(self.wb[f]) for f in WAYBACK_FILES}:
            fail('the way-back set on the unit no longer matches the backup')

    def step9(self):
        self.set_journal(9, 'started')
        returned = self.kind == 'returned-49'
        if self.low_space:
            # capacity was proven short and the consent recorded in the intent before anything was removed (reviewer list)
            text = self.return_mode_text()
            if self.rd(RETURN_MODE) != text:
                self.put(RETURN_MODE, text, ('go',), 'the return mode')
            self.remove([WAYBACK, WAYBACK_NEXT], ('go',), 'dropping the way-back set (no room for it)')
        elif returned and self.exists(WAYBACK_NEXT):
            rc = self.locked('rm -rf %s && mv -f %s %s && sync' % (sq(WAYBACK), sq(WAYBACK_NEXT), sq(WAYBACK)),
                             'replacing the old way-back set', states=('go',))
            if rc != 0 or self.exists(WAYBACK_NEXT):
                freeze('the way-back sets could not be swapped (status %s)' % rc)
        if returned:
            self.remove([CHOSE_49], ('go',), 'removing chose-4.9')
        self.put_intent('done', ('go',))
        self.set_gate('done', ('go',))
        self.cleanup_done()

    def return_mode_text(self):
        """Like echod's writer: mode= first (the only line that starts with it), then the id, the figures and the time."""
        i = self.intent
        total, avail = int(i['fig_userdata']), int(i['fig_avail'])
        return ('mode=usb-only\ntxn=%s\nuserdata=%d\nused=%d\navail=%d\ns49_old=%s\nway_back=%s\nt49=%s\ns49_new_bound=%s\n'
                'image=%s\nfit=%s\nmargin=%s\ncard=1\ntime=%s\n'
                % (i['id'], total, total - avail, avail, i['fig_s49_old'], i['fig_way_back'], i['fig_t49'], i['fig_s49_new_bound'],
                   i['image_size'], i['fig_fit'], i['fig_margin'], i['installed_at']))

    def cleanup_done(self):
        """Repeatable: the staging goes, the gate goes LAST (a rerun that finds the gate in `done` repeats this)."""
        self.remove([MOVE_DIR], ('done',), 'removing the move staging')
        self.drop_gate(('done',))
        self.gate_state = None

    # --- step 8: the overlay-aware boot check (design 5.4)
    def check_loop(self):
        bid = self.boot_id()
        self.sleep(0)
        deadline = self.clock() + self.a.healthy_seconds
        self.faults = {}
        while True:
            checks = self.check_618(bid)
            # a definite bad answer to a fault check is kept for good: one bad sample fails the run. A check that
            # got no answer is retried until the deadline.
            for n, (ok, detail) in checks.items():
                if not ok and n in FAULT_CHECKS and n not in self.pending:
                    self.faults.setdefault(n, detail)
            kernel_bad = not checks['kernel'][0] and 'kernel' not in self.pending
            if self.faults or kernel_bad:
                break
            if all(ok for ok, _ in checks.values()):
                break
            if self.clock() > deadline:
                break
            self.sleep(POLL_SECONDS)
        for name, (ok, detail) in checks.items():
            print('   %s %s%s' % ('PASS' if ok else 'FAIL', name, '' if ok or not detail else ' (%s)' % detail))
        for n, detail in self.faults.items():
            print('   FAULT seen during the wait: %s (%s)' % (n, detail))
        return all(ok for ok, _ in checks.values()) and not self.faults

    @staticmethod
    def parse_mountinfo(text):
        rows = []
        for ln in text.splitlines():
            p = ln.split()
            if len(p) < 10 or '-' not in p[6:]:
                continue
            d = p.index('-', 6)
            if len(p) < d + 4:
                continue
            rows.append({'root': p[3], 'mp': p[4], 'opts': p[5], 'fstype': p[d + 1], 'source': p[d + 2], 'super': p[d + 3]})
        return rows

    def check_618(self, boot_id):
        checks = {}
        self.pending = set()
        self._lost = False

        def sh(cmd):
            rc, out = self.sh_rc(cmd)
            if rc == 255 or rc < 0:
                self._lost = True            # no answer: not a verdict
            return out.decode('utf-8', 'replace').strip() if rc == 0 else None

        def take():
            lost, self._lost = self._lost, False
            return lost

        def chk(name, ok, detail='', lost=None):
            lost = take() if lost is None else lost
            checks[name] = (bool(ok), detail)
            if lost and not ok:
                self.pending.add(name)

        un = sh('uname -r') or ''
        chk('kernel', un == self.a.expect_kernel, '%r, expected %s' % (un, self.a.expect_kernel))
        bid = self.boot_id()
        chk('same boot', bid == boot_id, lost=not bid)
        slot = sh('cat /run/techo5/slot')
        chk('slot b', slot == 'b')
        rows = self.parse_mountinfo(sh('cat /proc/self/mountinfo') or '')
        mlost = take()
        last = {r['mp']: r for r in rows}
        root, up, low, ud = last.get('/'), last.get('/.t5/upper'), last.get('/.t5/lower'), last.get('/data')
        rw = lambda r: bool(r) and 'rw' in r['opts'].split(',')
        info = kv(sh('cat /run/techo5/overlay.info') or '')
        ilost = take()
        meta = self.intent
        vol = self.vols['system_b']
        vol_ok = False
        if not ilost:
            try:
                vol_ok = self.remote_sha(vol['dev'], int(meta['image_size'])) == meta['image_sha256']
            except (Fail, ValueError):
                vol_ok = False
            ilost = take()
        ovl = bool(root) and root['fstype'] == 'overlay' and rw(root) and 'lowerdir=/.t5/lower' in root['super'] and \
            'upperdir=/.t5/upper/' in root['super'] and bool(up) and up['fstype'] == 'tmpfs' and bool(low) and \
            low['fstype'] == 'squashfs' and 'ro' in low['opts'].split(',') and 'ubiblock' in low['source'] and \
            info.get('slot') == 'b' and info.get('lower') == low['source'] and info.get('upper') == 'tmpfs' and \
            info.get('image_sha256') == meta['image_sha256'] and info.get('image_size') == meta['image_size'] and vol_ok
        chk('root is a read-only image under a read-write overlay', ovl, 'overlay/lower/upper/facts do not all match', lost=mlost or ilost)
        chk('userdata read-write', bool(ud) and ud['fstype'] == 'ubifs' and rw(ud), lost=mlost)
        abi = (sh('cat /run/techo5/kernel-abi') or '').replace('T5_KERNEL_ABI=', '').strip()
        want_abi = self.a.expect_abi
        chk('kernel ABI as expected', abi == str(want_abi) if want_abi else abi.isdigit() and int(abi) >= self.a.min_kernel_abi,
            '%r, expected %s' % (abi, want_abi or 'at least %d' % self.a.min_kernel_abi))
        t5 = {}
        raw = sh('[ -d /sys/kernel/t5safety ] && for f in /sys/kernel/t5safety/*; do [ -f "$f" ] && echo "${f##*/}=$(cat "$f")"; done; '
                 '[ -d /sys/kernel/t5safety ] && echo T5END')
        if raw and raw.endswith('T5END'):
            for ln in raw.splitlines():
                if '=' in ln:
                    k, v = ln.split('=', 1)
                    t5[k] = v.strip()
        tlost = take()
        chk('safety fatal 0', t5.get('fatal') == '0', t5.get('fatal', 'missing'), lost=tlost)
        chk('no write-verify failures', t5.get('write_verify_fail') == '0', t5.get('write_verify_fail', 'missing'), lost=tlost)
        chk('write-verify counter reported', t5.get('write_verify_ok', '').isdigit(), t5.get('write_verify_ok', 'missing'), lost=tlost)
        chk('UBI not read-only', sh('cat /sys/class/ubi/ubi0/ro_mode') == '0')
        chk('no bad blocks (UBI)', sh('cat /sys/class/ubi/ubi0/bad_peb_count') == '0')
        mtd = sh('for d in /sys/class/mtd/mtd[0-9]*; do [ -d "$d" ] && echo "${d##*/} $(cat $d/ecc_failures 2>/dev/null || echo -) '
                 '$(cat $d/bad_blocks 2>/dev/null || echo -)"; done') or ''
        mtlost = take()
        mrows = {ln.split()[0]: ln.split()[1:] for ln in mtd.splitlines() if len(ln.split()) == 3}
        bad = [n for n in ('mtd%d' % i for i in range(8)) if mrows.get(n) != ['0', '0']]
        chk('no mtd ecc failures or bad blocks', not bad, str(bad), lost=mtlost)
        d = self.sh_rc('dmesg')
        text = d[1].decode('utf-8', 'replace') if d[0] == 0 else ''
        dlost = d[0] == 255 or d[0] < 0
        skipped, errs = False, []
        for ln in text.splitlines():
            if re.search(SELFTEST_LINE, ln, re.I) and not skipped:
                skipped = True
                continue
            if re.search(DMESG_ERRORS, ln, re.I) or re.search(T5_FATAL, ln):
                errs.append(ln)
        chk('dmesg captured', bool(text.strip()), lost=dlost)
        chk('no storage errors in dmesg', bool(text.strip()) and not errs, '%d lines' % len(errs), lost=dlost)
        n_self = sum(1 for ln in text.splitlines() if re.search(SELFTEST_LINE, ln, re.I))
        chk('lock self-test exactly once', n_self == 1, '%d lines' % n_self, lost=dlost)
        recs = ecc_records(text)
        bad_ecc = [r for r in recs if r != ('mtd7', '12', '9')]
        chk('mtd7 ECC 12/9', bool(recs) and not bad_ecc, '%d records, bad %s' % (len(recs), bad_ecc), lost=dlost)
        bstate = sh('cat %s/slots/b.state' % STORE)
        chk('store: active b, b good', sh('cat %s/active' % STORE) == 'b' and bstate == 'good')
        tries = sh('cat %s/tries' % STORE)
        chk('boot committed (tries 0)', (tries or '').strip() in HEALTHY_TRIES, repr(tries))
        chk('echod running', bool(sh('pidof echod')))
        return checks

    # --- release the gate, abort
    def foreign_gate(self, g):
        return g.get('owner') != 'installer' or g.get('direction') != 'move' or not g.get('id')

    def load_gate_ours(self):
        g = self.read_gate()
        if g is None:
            return None
        if self.foreign_gate(g):
            fail('the gate on the unit (%s) is not this installer\'s; not touching it' % kv_text(g).replace('\n', ' '))
        if g.get('state') not in GATE_STATES:
            freeze('the gate state %r is not one this installer writes' % g.get('state'))
        self.mid, self.gate_state = g['id'], g['state']
        if self.gate_state == 'prepared':
            i = kv(self.rd(INTENT) or '')
            if i.get('id') == self.mid and i.get('state') == 'go':
                self.gate_state = 'go'          # the intent decides; mirror_gate() writes it to the gate before the first other write
        return g

    def mirror_gate(self):
        """The intent says go: the gate must too, or every write behind the guard is refused (a cut inside AUTHORIZE_GO)."""
        if (self.read_gate() or {}).get('state') == 'prepared':
            self.put(GATE, self.gate_text('go'), ('prepared', 'go'), 'the gate (go)')

    def authorize_go(self):
        rc = self.locked(AUTHORIZE_GO, 'starting the move', states=('prepared',))
        want, g = dict(self.intent, state='go'), self.read_gate() or {}
        if self.file_sha(INTENT) != sha256_bytes(kv_text(want).encode()) or (g.get('id'), g.get('state')) != (self.mid, 'go'):
            fail('starting the move did not complete (status %s); no volume was written' % rc)
        self.intent, self.gate_state = want, 'go'

    def release_gate(self):
        """--release-gate: only in opened, preflight, backup or prepared (nothing was written to a volume); in prepared every
        write volume is read and compared with the backup first. Never in go or later."""
        self.connect_checks()
        g = self.load_gate_ours()
        if g is None:
            note('no gate on the unit')
            return True
        if self.gate_state not in RELEASABLE:
            fail('the gate is in state %s: from "go" on it is never released by hand. Run the installer again to resume, or '
                 '--abort while the unit still runs 4.9 and boot_b was not written' % self.gate_state)
        if self.dry:
            note('dry run: the gate (state %s) can be released' % self.gate_state)
            return True
        self.vols = self.discover()
        self.release_inner()
        note('the gate was removed; nothing had been written to the unit\'s volumes')
        return True

    def take_gate(self):
        """A run that resumes in opened or preflight makes the gate its own under a new id. A run that is still going with the
        old id can then write nothing more, and cannot remove the gate on its way out."""
        text = self.gate_text(self.gate_state)
        new = secrets.token_hex(8)
        self.put(GATE, text.replace('id=%s\n' % self.mid, 'id=%s\n' % new, 1), (self.gate_state,), 'taking over the gate')
        self.mid, self.keep_trial, self.owns_gate = new, True, True

    def release_inner(self, keep_trial=True):
        state = self.gate_state
        if keep_trial and state in ('opened', 'preflight') and self.running == '49':
            rc = self.locked(RELEASE_SETTLED, 'removing the gate', states=(state,))
            if rc == 68:
                fail('the Dot has not settled on the slot it starts next, so the gate stays. Restart it, give it five '
                     'minutes, then run this again')
            if rc != 0 or self.exists(GATE) or self.exists(MOVE_DIR):
                fail('removing the gate did not complete (status %s); run --release-gate' % rc)
            self.gate_state = None
            return
        kind = 'returned-49' if self.exists(CHOSE_49) else 'standard'
        if state == 'prepared':
            self.load_intent()
            for n in WRITE_VOLS:
                if self.full_sha(self.vols[n]) != self.backup_sha[n]:
                    freeze('%s differs from the backup in state prepared; the gate is kept' % n)
        if state in ('backup', 'prepared'):
            script = release_script(WAYBACK_NEXT if kind == 'returned-49' else WAYBACK)
        else:
            script = 'rm -rf %s && sync && rm -f %s && sync' % (MOVE_DIR, GATE)
        rc = self.locked(script, 'removing the gate', states=(state,))
        if rc == 68:
            fail('another run has started the move, so the gate stays. Let it finish; if it stopped, run the installer again or --abort')
        if rc != 0 or self.exists(GATE) or self.exists(MOVE_DIR):
            fail('removing the gate did not complete (status %s); run --release-gate. If the Dot\'s storage is full, free some space '
                 'first' % rc)
        self.gate_state = None

    def auto_release(self):
        """After a refusal in a releasable state (preflight, failed backup): the gate goes with a note; never in go."""
        try:
            if self.owns_gate and self.gate_state in RELEASABLE:
                if self.gate_state == 'backup' and self.bdir and os.path.isdir(self.bdir) and \
                        not os.path.isfile(os.path.join(self.bdir, 'SHA256SUMS')):
                    shutil.rmtree(self.bdir, ignore_errors=True)       # the partial set this run began
                self.release_inner(self.keep_trial)
                note('the gate was removed again (nothing was written to the unit\'s volumes)')
        except Fail as e:
            print('the gate could not be removed (%s); run --release-gate' % e, file=sys.stderr)

    def abort(self):
        self.say('putting the backed-up volumes back (4.9, before boot_b was written)%s' % (' (dry run)' if self.dry else ''))
        self.connect_checks()
        if self.running != '49':
            fail('--abort runs on 4.9; this unit does not answer as 4.9')
        self.unit_id = self.unit_identity()
        kh = os.path.join(self.a.backups, self.unit_id, 'known_hosts')
        if not os.path.isfile(kh):
            fail('no backups/%s/known_hosts: there is no install to abort from this computer' % self.unit_id)
        self.unit.pin_to(kh)
        g = self.load_gate_ours()
        if g is None:
            fail('there is no gate on the unit: no move to abort')
        self.vols = self.discover()
        if set(self.vols) != set(EXPECTED_VOLS):
            fail('the UBI volumes are not the expected 13')
        if self.gate_state in RELEASABLE:
            note('the move never reached "go": --abort is --release-gate here')
            if not self.dry:
                self.release_inner()
            return True
        if self.gate_state == 'done':
            fail('the move is complete (gate state done); there is nothing to abort')
        if self.gate_state == 'aborting' and self.abort_lost():
            self.leave_abort()
        self.load_intent()
        self.bdir = os.path.join(self.a.backups, self.unit_id, self.set_name)
        imgs, old_meta, base = self.verify_backup()
        self.imgs = imgs
        given = [bool(x) for x in (self.a.kernel_fit, self.a.rootfs)]
        if any(given) != all(given) or self.a.uboot and not all(given):
            fail('give --kernel-fit and --rootfs (with their pins and --rootfs-release) together, or none of them')
        if all(given) or self.a.release:
            self.load_inputs()           # the in-flight prefix check needs the files the move wrote
            self.check_model_inputs()
            if not self.a.uboot:
                self.unit_loader()
            for key, data in (('uboot_sha256', self.uboot), ('fit_sha256', self.fit), ('image_sha256', self.image)):
                if sha256_bytes(data) != self.intent[key]:
                    fail('the files given now are not the ones this move was started with (the move record names other hashes).%s'
                         % self.other_release())
        else:
            for n in ('system_b', 'uboot_b'):
                if self.marked(self.vols[n]):
                    continue                # a cut write is judged below by the journal; it cannot be read
                cur = self.full_sha(self.vols[n])
                if cur not in (self.backup_sha[n], self.target[n]):
                    fail('%s is neither the backup nor the finished image, so --abort must check it against the files the move '
                         'wrote: run the same command plus --abort, with %sthe same --kernel-fit, --rootfs, their '
                         'pins and --rootfs-release as before' % (n, '--release %s, or ' % self.intent_tag() if self.intent_tag() else ''))
        self.journal = self.read_journal()
        if self.journal.get(5, ('pending',))[0] != 'pending' or self.marked(self.vols['boot_b']) or \
                self.full_sha(self.vols['boot_b']) != self.backup_sha['boot_b']:
            fail('boot_b was written (or is not the backed-up image): --abort does not run after step 5. See the rescue text')
        if self.rd(STORE + '/active') != 'a\n':
            fail('the store\'s active slot is not a: --abort does not run after step 6')
        verify = self.verify_misc('before --abort')
        patched_misc_ok(verify)
        self.allow_marker = {'system_b', 'uboot_b'}     # a cut write of these is what --abort puts back
        self.tolerate_damaged = True
        health = self.health()
        if health != base['health']:
            freeze('storage health differs from the backup baseline: %s' % health)
        self.base = dict(base)
        self.check_protected('before --abort')
        if self.dry:
            note('dry run: the backup verifies and the unit is in the state --abort accepts; nothing was written')
            return True
        confirm_go(self.a.yes, ['This puts system_b, uboot_b and the store records back from %s and removes the gate.' % self.bdir], 'ABORT')
        self.umount_verified(SYSB_MNT)
        self.mirror_gate()
        self.wrote = True
        with no_interrupt():
            # A run that is still going writes only behind "go", so from here on it writes nothing. What it did while the question
            # was open is read again before anything is put back.
            self.set_gate('aborting', ('go', 'aborting'))
            if self.abort_lost():
                self.leave_abort()
            self.journal = self.read_journal()
            old_meta = self.expected_old(old_meta)
            for f in reversed(RECORD_ORDER):
                old = old_meta[f]
                if self.rd('%s/%s' % (STORE, f)) == old:
                    continue
                if old is None:
                    self.remove(['%s/%s' % (STORE, f)], ('aborting',), 'removing store record %s' % f)
                else:
                    self.put('%s/%s' % (STORE, f), old, ('aborting',), 'restoring store record %s' % f)
            if self.read_records() != old_meta:
                freeze('the store records do not read back as the backup')
            for n in ('system_b', 'uboot_b'):
                v = self.vols[n]
                step = self.journal.get({'uboot_b': 1, 'system_b': 3}[n], ('pending',))[0]
                started = step == 'started'
                if self.marked(v):
                    if step == 'pending':       # `done` is a cut restore of an earlier --abort
                        freeze('%s has an update marker set but its step was not begun: not touching it' % n)
                else:
                    cur = self.full_sha(v)
                    if cur == self.backup_sha[n]:
                        continue
                    if cur != self.target[n] and not (started and self.in_flight_known(v, n)):
                        freeze('%s is neither the backup, the target nor a recorded in-flight prefix of the target' % n)
                data = imgs[n].rstrip(b'\xff') if n == 'system_b' else imgs[n]
                self.storage_gate('before restoring %s' % n)
                rc = self.locked('ubiupdatevol -s %d %s - && sync' % (len(data), shlex.quote(v['dev'])), 'restoring %s' % n,
                                 data=data, states=('aborting',))
                if rc != 0 or self.full_sha(v) != self.backup_sha[n]:
                    freeze('%s did not read back as the backup after the restore' % n)
            self.verify_misc('after --abort')
            self.check_protected('after --abort')
            rc = self.locked(release_script(WAYBACK_NEXT if self.kind == 'returned-49' else WAYBACK, abort=True), 'removing the gate',
                             states=('aborting',))
            if rc != 0 or self.exists(GATE) or self.exists(MOVE_DIR):
                fail('everything was put back, but removing the gate did not complete (status %s); run --abort again. If the Dot\'s '
                     'storage is full, free some space first' % rc)
            self.gate_state = None
        note('restored; the unit is as it was before the install. The gate is gone. Reboot it by hand when ready.')
        return True

    def abort_lost(self):
        """The move got to boot_b before --abort had the gate. The journal says so before boot_b is written, under the same lock."""
        return self.read_journal().get(5, ('pending',))[0] != 'pending'

    def leave_abort(self):
        """Nothing was put back yet: the gate goes back to "go", so that the move can be finished."""
        if not self.dry:
            self.set_gate('go', ('aborting',))
        fail('boot_b was written while --abort waited: --abort does not run after step 5 and put nothing back. Run the installer '
             'again to finish the move')

    # --- the whole run
    def go(self):
        try:
            return self.run()
        except BaseException as e:
            if isinstance(e, Fail) and not isinstance(e, Freeze) and not self.dry and self.mid and not self.a.abort:
                self.auto_release()
            if self.wrote:
                if isinstance(e, Freeze):
                    print(self.guide_text(FREEZE_RESCUE), file=sys.stderr)
                elif self.a.abort:
                    pass
                elif self.a.way_back:
                    print(self.guide_text(RETURN_RESCUE), file=sys.stderr)
                elif self.a.usb_reinstall:
                    print(self.guide_text(USB_FAILURE), file=sys.stderr)
                else:
                    print('\nboot_b (the kernel) %s.' % ('WAS started' if self.boot_b_started else 'was NOT written'), file=sys.stderr)
                    print(self.guide_text(RESCUE), file=sys.stderr)
            raise

    def run(self):
        a = self.a
        if a.way_back and a.usb_reinstall:
            fail('--way-back and --usb-reinstall are different runs; give one')
        if a.way_back:
            return self.way_back()
        if a.usb_reinstall:
            return self.usb_reinstall()
        for flag, name in (('techo5_only', '--techo5-only'), ('select_a', '--select-a')):
            if getattr(a, flag):
                fail('%s is not allowed (it is accepted only to be refused)' % name)
        if a.release_gate:
            return self.release_gate()
        if a.abort:
            return self.abort()
        if a.restore_two_slots:
            return self.restore_two_slots()
        if self.BANNER:
            print(self.BANNER)
        self.load_inputs()
        self.connect_checks()
        self.check_model_inputs()
        self.unit_id = self.unit_identity()
        if not a.uboot:
            self.unit_loader()
        g = None if self.dry else self.load_gate_ours()
        if g is None and self.running != '49':
            fail('the unit runs 6.18; this moves a unit that runs 4.9 (or resumes a move whose gate is on the unit)')
        if self.expired and (g is None or self.gate_state not in STARTED):
            fail(self.expired)
        if self.dry:
            self.preflight(spare_ok=True)
            if self.slot_need:
                note('this Dot has TECHO5 in two slots. The real run first brings it to slot a only%s, and measures the free space '
                     'after that. To do only that part now: --one-slot'
                     % {0: '', 1: ', with one restart', 2: ', with two restarts'}[(self.slot_need == 'move-to-a') + self.two_volumes])
            note('dry run: nothing was written on the unit or in backups/')
            return True
        if a.one_slot:
            return self.only_one_slot(g)
        if g is None:
            self.fresh()
        else:
            self.resume()
        return self.finish()

    def only_one_slot(self, g):
        """--one-slot: the gate, the checks, one_slot() and the gate off again; the move itself is not begun."""
        if g is None:
            self.open_gate()
        elif self.gate_state not in ('opened', 'preflight') or self.running != '49':
            fail('a move is already under way on the unit (gate state %s); run the installer without --one-slot' % self.gate_state)
        else:
            self.take_gate()
        with no_interrupt():
            self.preflight(spare_ok=True)
            if self.slot_need:
                self.one_slot()
            else:
                note('the Dot already has TECHO5 in slot a only')
            self.release_inner()
        return True

    def restore_two_slots(self):
        """--restore-two-slots: undo RETIRE on a techo5-only unit that runs 4.9: slot b is on system_a again, with the release it held."""
        self.connect_checks()
        if self.running != '49':
            fail('the unit runs 6.18; go back to 4.9 first (--way-back), then run this again')
        g = None if self.dry else self.load_gate_ours()
        if g is not None and self.gate_state not in ('opened', 'preflight'):
            fail('a move is already under way on the unit (gate state %s); finish it first' % self.gate_state)
        marker = self.exists(MARKER_OLD)
        if not self.exists(KEPT_49) and g is None:
            if marker:
                note('the Dot already has both TECHO5 slots')
                return True
            fail('this Dot has no second slot that was taken out of use: nothing to put back')
        if self.exists(PHASE):
            fail('a return phase file exists on the unit; a return is in progress')
        if self.exists(INPLACE_PENDING):
            fail('an in-place update is pending (inplace.pending); finish or remove it first')
        rec = self.read_records()
        if rec['slot-volumes-618'] is not None:
            fail('the store still has records of 6.18 (slot-volumes-618): the way back to 4.9 did not finish; nothing was changed')
        if rec['active'] != 'a\n' or rec['slots/a.state'] != 'good\n' or self.sh('cat /run/techo5/slot', 'reading the slot').strip() != 'a':
            fail('the store is not "active a, a good"; give the Dot five minutes and run this again')
        if (rec['tries'] or '').strip() not in HEALTHY_TRIES:
            fail('tries reads %r, not "0 healthy": the last boot did not commit' % rec['tries'])
        self.vols = self.discover()
        if set(self.vols) != set(EXPECTED_VOLS):
            fail('the UBI volumes are not the expected 13')
        if self.head(self.vols['system_a'], 4) != UBIFS_MAGIC:
            fail('system_a no longer holds the second slot; nothing was changed')
        slot = self.sh(SPARE_PROBE, 'reading slot b').split()
        if slot != ['EMPTY', 'PLAIN'] and slot[1:] != ['MOUNT'] and not marker:
            fail('slot b is in use for something else; nothing was changed')
        self.health()
        self.restart_ok()
        if self.dry:
            note('dry run: the second slot can be put back, with one restart')
            return True
        confirm_go(self.a.yes, ['The second TECHO5 slot, where Fire OS was, is put back in use with the version it held. The Dot restarts once.'],
                   'TWO-SLOTS')
        if g is None:
            self.open_gate()
        else:
            self.take_gate()
        gate = ('opened', 'preflight')
        with no_interrupt():
            self.one_slot_write(TWO_SLOTS, 'putting the second slot back', gate)
            self.restart_49(gate)
            if not self.exists(MARKER_OLD) or self.sh(SPARE_PROBE, 'reading slot b').split()[1:] != ['MOUNT']:
                fail('the second slot did not come back')
            self.release_inner()
        note('the Dot has both TECHO5 slots again')
        return True

    def finish(self):
        print('\ndone: unit %s runs TECHO5 on Linux 6.18. Keep backups/%s.' % (self.unit_id, self.unit_id))
        return True

    def fresh(self, have_gate=False):
        """Gate first (opened), then the read-only checks (preflight), the typed question, the backups (backup), the
        intent and the check that every write volume equals the backup (prepared), then go (design 5.1)."""
        self.open_gate()
        self.run_prefix('opened')

    def open_gate(self):
        if self.exists(PHASE) or self.exists(GATE):
            fail('a gate or a return phase is already on the unit; nothing was changed')
        self.mid = secrets.token_hex(8)
        self.set_gate('opened', None)
        self.owns_gate = True

    def run_prefix(self, state):
        with no_interrupt():
            if state in ('opened', 'preflight'):
                self.checked()
                if self.gate_state == 'opened':
                    self.set_gate('preflight', ('opened',))
                self.confirm()
                self.set_gate('backup', ('preflight',))
                state = 'backup'
            if state == 'backup':
                self.backup()
                self.verify_backup()          # the stale-record reset and the way-back set come after the backup verifies
                self.reset_stale()
                self.put_wayback()
                self.prepare()
            else:      # prepared: an earlier run got this far
                self.prepare_resume()
            self.authorize_go()
            self.journal = {n: ('pending', '') for n in range(1, 10)}
            self.set_journal(1, 'pending')
            self.run_steps()

    def prepare_resume(self):
        self.load_intent()
        self.bdir = os.path.join(self.a.backups, self.unit_id, self.set_name)
        self.imgs, old_meta, base = self.verify_backup()
        self.base = dict(base)
        for n in WRITE_VOLS:
            if self.full_sha(self.vols[n]) != self.backup_sha[n]:
                freeze('%s differs from the backup in state prepared' % n)
        self.same_files()
        self.check_protected('before go')
        self.confirm()

    def resume(self):
        g_state = self.gate_state
        self.vols = self.discover()
        if set(self.vols) != set(EXPECTED_VOLS):
            freeze('the UBI volumes are not the expected 13')
        for n, data in (('uboot_b', self.uboot), ('boot_b', self.fit)):
            if len(data) > self.vols[n]['data']:
                fail('%s image is larger than the volume' % n)
        note('an earlier run left the gate in state %s; resuming from there' % g_state)
        if g_state == 'aborting':
            if not self.abort_lost():
                fail('an --abort was started and has not finished; run --abort again')
            self.set_gate('go', ('aborting',))      # that --abort was cut before it could give the gate back
            g_state = 'go'
        if g_state == 'done':
            self.say('the move was complete; repeating its cleanup')
            self.cleanup_done()
            return
        if self.running == '49' and g_state in ('opened', 'preflight'):
            self.take_gate()
            self.run_prefix('preflight')
            return
        if g_state == 'backup':
            self.bdir = ''
            self.mid = None        # nothing here may remove the gate or the folder on its own
            fail('an earlier run stopped during the backup. Run --release-gate (it removes the gate), delete the unfinished '
                 'folder under backups/%s by hand if there is one, and run again' % self.unit_id)
        if g_state == 'prepared':
            self.owns_gate = True       # its id is the intent's and stays; a refusal here puts the unit back, as before
            self.run_prefix('prepared')
            return
        self.load_intent()
        self.bdir = os.path.join(self.a.backups, self.unit_id, self.set_name)
        self.imgs, old_meta, base = self.verify_backup()
        self.base = dict(base)
        self.same_files()
        self.journal = self.read_journal()
        if not self.journal:
            self.journal = {n: ('pending', '') for n in range(1, 10)}
        if self.a.finish_choice:
            if self.kind != 'returned-49' or any(self.journal.get(n, ('pending',))[0] != 'done' for n in range(1, 8)):
                fail('--finish-choice finishes a move of a unit that went back, after step 7; this is not that state')
        self.mirror_gate()
        self.run_steps()

    def run_steps(self):
        with no_interrupt():
            for n in range(1, 10):
                self.do_step(n)


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--host', required=True, help="the unit's address (TECHO5 on 4.9, SSH on)")
    ap.add_argument('--ssh-key', help='the private key the unit accepts')
    ap.add_argument('--ssh-host-key', help='the unit\'s SSH host key "<type> <base64>", to trust it from the first connection')
    ap.add_argument('--kernel-fit', help='the 6.18 kernel FIT for boot_b (default: from the release)')
    ap.add_argument('--uboot', help='the 6.18 uboot_b loader image (default: made from the Dot\'s own loader)')
    ap.add_argument('--rootfs', help='the brownie 6.18 root filesystem as ONE SquashFS image, not a tarball (default: from the release)')
    ap.add_argument('--rootfs-release', default='unreleased', help='the image\'s release name, written to its .meta')
    ap.add_argument('--min-kernel-abi', type=int, default=1, help='the lowest kernel ABI the image runs on (.meta)')
    ap.add_argument('--expect-abi', type=int, help='the exact kernel ABI 6.18 must report (default: --min-kernel-abi or higher)')
    ap.add_argument('--pins', help='a pins file: lines "<sha256>  <uboot|fit|rootfs>"')
    ap.add_argument('--expect-fit-sha256')
    ap.add_argument('--expect-uboot-sha256')
    ap.add_argument('--expect-rootfs-sha256')
    ap.add_argument('--release', help='the TECHO5 Dot release to take the files from, such as dot-v1.0.120 (default: the latest). Going back, it is used '
                    'only when the Dot no longer has its own 4.9')
    ap.add_argument('--expect-kernel', help='the kernel release string expected after the move (default: what the kernel FIT says)')
    ap.add_argument('--t49-bytes', type=int, help='size of the 4.9 system a way back downloads (default: from the release)')
    ap.add_argument('--s49-new-bound', type=int, help='what that system takes on flash at most, not its du size (default: from the release)')
    ap.add_argument('--dry-run', action='store_true', help='run every read-only check; write nothing')
    ap.add_argument('--yes', action='store_true', help='do not ask before the first write (for scripts)')
    ap.add_argument('--abort', action='store_true', help='on 4.9, before boot_b was written: put the backed-up volumes and records back')
    ap.add_argument('--release-gate', action='store_true', help='remove the gate of a run that never reached "go"')
    ap.add_argument('--one-slot', action='store_true', help='only bring a unit with a second slot in use back to slot a alone; no move to 6.18')
    ap.add_argument('--restore-two-slots', action='store_true', help='on 4.9, a "TECHO5 only" unit: put the second slot that the move took out of use back')
    ap.add_argument('--choose-618', action='store_true', help='a unit that went back to 4.9 chooses 6.18 again (type CHOOSE-6.18)')
    ap.add_argument('--finish-choice', action='store_true', help='finish the choose-6.18 move after 6.18 answers (resumes steps 8 and 9)')
    ap.add_argument('--reset-stale-618', action='store_true', help='after the backup verifies, remove stale 6.18 records (list L)')
    ap.add_argument('--accept-usb-only', action='store_true', help='accept that the unit cannot keep the 4.9 way-back files')
    ap.add_argument('--way-back', action='store_true', help='on a unit that runs 6.18: go back to 4.9 (type GO-BACK); resumes a phase file')
    ap.add_argument('--hook-seconds', type=int, default=HOOK_SECONDS, help='how long the unit\'s own 4.9 hook gets to move the return on')
    ap.add_argument('--usb-reinstall', action='store_true', help='the USB route for a unit with no room: preflight, flash, cleanup, push (10.7a)')
    ap.add_argument('--rootfs-tar', help='--usb-reinstall: the 4.9 root filesystem tarball (build-dot-rootfs.py --board brownie)')
    ap.add_argument('--firebreak', help='--usb-reinstall: a firebreak checkout (as install-brownie.py takes)')
    ap.add_argument('--laser-os-builder', help='--usb-reinstall: a laser-os-builder checkout (as install-brownie.py takes)')
    ap.add_argument('--ssh-pub', help='--usb-reinstall: the public key the unit accepts (default: --ssh-key plus .pub)')
    ap.add_argument('--wifi', help='--usb-reinstall: the Wi-Fi network name (default: the one the rescue already has)')
    ap.add_argument('--key-file', help='--usb-reinstall: a Home Assistant key to use (default: the unit\'s own)')
    ap.add_argument('--name', help='--usb-reinstall: the name Home Assistant shows (default: the unit\'s own)')
    ap.add_argument('--techo5-only', action='store_true', help=argparse.SUPPRESS)       # accepted only to be refused
    ap.add_argument('--select-a', action='store_true', help=argparse.SUPPRESS)
    ap.add_argument('--wait-seconds', type=int, default=WAIT_SECONDS, help='how long to wait for a reboot to answer')
    ap.add_argument('--healthy-seconds', type=int, default=HEALTHY_SECONDS, help='how long to wait for a boot to commit (tries 0)')
    ap.add_argument('--backups', default=default_dir('TECHO5_BACKUPS', 'backups'))
    ap.add_argument('--work', default=default_dir('TECHO5_WORK', 'build'))
    ap.add_argument('--ssh', default='ssh', help='the ssh program')
    a = ap.parse_args(argv)
    for name, v in (('--t49-bytes', a.t49_bytes), ('--s49-new-bound', a.s49_new_bound)):
        if v is not None and v <= 0:
            ap.error('%s must be a size in bytes, above 0' % name)
    if a.ssh_key:
        a.ssh_key = os.path.expanduser(a.ssh_key)
    return a


def main(argv=None):
    a = parse_args(argv)
    unit = SshUnit(a.host, a.ssh_key, a.ssh, host_key=a.ssh_host_key)
    try:
        Install(a, unit).go()
    finally:
        unit.close()


if __name__ == '__main__':
    run_main(main)
