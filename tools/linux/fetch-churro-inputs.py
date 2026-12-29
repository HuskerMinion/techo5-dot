#!/usr/bin/env python3
"""Fetch the Echo Pop's (churro, MT8519, arm64) build inputs: the aarch64 Alpine base, busybox.static and the
Dot package lists (packages-rescue.txt, packages-bt.txt, packages-rootfs.txt without the ext4 tools,
packages-brownie.txt) for aarch64, and the Echo Plus 2nd gen's own (packages-lidar.txt), into a folder of
their own (default inputs-churro/), so they never mix with the armv7 inputs of the other Dots.

    python3 tools/linux/fetch-churro-inputs.py [--out inputs-churro] [--techo5 ../techo5]

Uses TECHO5's tools/fetch-inputs.py for the package download and its checks against the Alpine index (every
package is checked against the index's own checksum). The wake word models are copied (never linked) from
--models, an inputs/models folder fetch-inputs.py already filled. Linux; needs Python 3.
"""
import argparse
import importlib.util
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
ARCH = 'aarch64'
CHURRO_SKIP = ('e2fsprogs-', 'libcom_err-')  # also e2fsprogs-libs-; build-dot-rootfs.py skips the same
ALPINE_URL = 'https://dl-cdn.alpinelinux.org/alpine/v3.24/releases/aarch64/alpine-minirootfs-3.24.2-aarch64.tar.gz'
ALPINE_PIN = os.path.join(HERE, 'alpine-aarch64.sha256')
# The MT7663's firmware, as the churro kernel recipe pins it (TECHO5 tools/linux/mainline/base.sh): mt76 loads
# the first two at probe and again after a chip reset, btmtksdio loads mt7663pr2h.bin when hci0 powers up, so
# the running system needs them in /lib/firmware, not only the boot ramdisk. MediaTek's license goes with them.
FW_TAG = '20260916'
FW_URL = 'https://git.kernel.org/pub/scm/linux/kernel/git/firmware/linux-firmware.git/plain'
FW_FILES = (
    ('d8b8488f37f65e41ded9a911950afb000d236b36e5aa94ad9650ad0c3a86fd45', 'mediatek/mt7663_n9_v3.bin', 'mediatek/mt7663_n9_v3.bin'),
    ('534f2152f9b0f48dfcec9c1727b0bab9a3727a655d76d5ec818cc39a55602336', 'mediatek/mt7663pr2h.bin', 'mediatek/mt7663pr2h.bin'),
    ('a90d3f66704d85889945fec5525ea77622549da83aced1aac99828383f8f1805', 'LICENSES/LICENCE.mediatek', 'LICENCE.mediatek'),
)


def load_fetch(techo5):
    tools = os.path.join(techo5, 'tools')
    sys.path.insert(0, tools)
    spec = importlib.util.spec_from_file_location('fetch_inputs', os.path.join(tools, 'fetch-inputs.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--out', default=os.path.join(REPO, 'inputs-churro'))
    ap.add_argument('--techo5', default=os.environ.get('TECHO5') or os.path.join(os.path.dirname(REPO), 'techo5'))
    ap.add_argument('--models', default=os.path.join(REPO, 'inputs', 'models'))
    a = ap.parse_args()
    f = load_fetch(a.techo5)
    out = os.path.abspath(a.out)
    tmp = os.path.join(out, '.fetch')
    os.makedirs(tmp, exist_ok=True)

    f.step('Alpine aarch64 base')
    with open(ALPINE_PIN) as p:
        want = p.read().split()[0]
    base = os.path.join(out, ALPINE_URL.rsplit('/', 1)[-1])
    f.download_checked(ALPINE_URL, base, want)
    for old in os.listdir(out):
        if old.startswith('alpine-minirootfs-') and os.path.join(out, old) != base:
            os.remove(os.path.join(out, old))

    f.step('busybox.static (aarch64)')
    f.from_apk(f.get_apk('busybox-static-1.37.0-r32.apk', tmp, arch=ARCH), 'bin/busybox.static',
               os.path.join(out, 'busybox.static'))

    f.step('wake word models (copied)')
    md = os.path.join(out, 'models')
    os.makedirs(md, exist_ok=True)
    if not os.path.isdir(a.models):
        f.fail('no models folder at %s (run TECHO5 tools/fetch-inputs.py --device dot first)' % a.models)
    for m in os.listdir(a.models):
        if m.endswith(('.tflite', '.json')):
            shutil.copyfile(os.path.join(a.models, m), os.path.join(md, m))

    f.step('MT7663 Wi-Fi/Bluetooth firmware (linux-firmware %s)' % FW_TAG)
    for sha, path, dest in FW_FILES:
        os.makedirs(os.path.dirname(os.path.join(out, 'firmware', dest)), exist_ok=True)
        f.download_checked('%s/%s?h=%s' % (FW_URL, path, FW_TAG), os.path.join(out, 'firmware', dest), sha)

    f.step('packages (aarch64)')
    keep = {}
    lists = os.path.join(REPO, 'tools', 'linux')
    for lst, d in (('packages-rescue.txt', 'apks-dot'), ('packages-bt.txt', 'apks-bt-dot'),
                   ('packages-rootfs.txt', 'apks-rootfs-dot'), ('packages-brownie.txt', 'apks-brownie-dot'),
                   ('packages-lidar.txt', 'apks-lidar-dot')):
        dest = os.path.join(out, d)
        keep.setdefault(os.path.abspath(dest), set())
        with open(os.path.join(lists, lst)) as fh:
            for line in fh:
                name = line.split('#', 1)[0].strip()
                if not name or name.startswith('busybox-static-'):
                    continue
                # The Pop's kernel has no ext4 (UBIFS only): no ext4 tools in its tight slots. The Echo Plus
                # 2nd gen's own list has them.
                if lst != 'packages-lidar.txt' and name.startswith(CHURRO_SKIP):
                    continue
                f.keep_apk(keep, f.get_apk(name, dest, arch=ARCH))
    f.prune_apks(keep)
    for x in os.listdir(tmp):
        os.remove(os.path.join(tmp, x))
    os.rmdir(tmp)
    print('churro inputs -> %s' % out)


if __name__ == '__main__':
    main()
