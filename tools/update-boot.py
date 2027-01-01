#!/usr/bin/env python3
"""Rebuild a Dot's boot image (kernel + initramfs) and put it in the recovery partition of a unit already
running TECHO5 Linux, over SSH.

    python3 tools/update-boot.py --serial <serial> --address <address>
    python3 tools/update-boot.py --serial <serial> --address <address> --kernel build/kernel/zImage-dtb

Home Assistant updates carry the root filesystem only; the boot image is built per unit from its own
recovery backup (kept by the installer) and is never published. This is how a new kernel or rescue
environment reaches a unit without going back through Fire OS or TWRP: for example, Bluetooth for a Dot
installed without the Bluetooth kernel. By default the kernel and rescue packages come from the signed
release, the one built for the unit's board. An Echo 2nd gen (radar) keeps the kernel from its recovery
backup when the release has none for it (dot-v1.0.18 and earlier), unless --kernel is given.

The Echo 2nd gen can run LibreEcho's Linux 6.1 kernel instead (--linux-61; tools/linux/build-kernel-61.sh),
from the same recovery partition. A unit already on it stays on it; --linux-318 takes it back to 3.18.

The previous image stays in the store as linux-prev.img, and linux.img (what back-to-linux.sh and to-twrp
use) is only replaced once the new image has booted healthy. Needs SSH to the unit: turn on its SSH switch
in Home Assistant, with a key set. Windows, Linux and macOS alike; needs Python 3 and ssh.

If the new image does not come up: when its kernel boots but the system does not, the unit stays in the
new image's rescue environment after five tries (USB console, SSH). When the kernel itself does not boot
there is no rescue, because the rescue environment is in the same image. The way back is then the unit's
own TWRP: hold Volume-Down while powering on for fastboot, `fastboot flash recovery
backups/<serial>/recovery.img`, let it boot TWRP, and `adb shell sh /cache/techo5/back-to-linux.sh` puts
back the last image that booted healthy.

On the Echo Dot 5th gen (cannoli) the boot image is the UBI volume boot_b on NAND. It is built as the installer
builds it, from the unit's own backup (backups/<serial>/m0, kept by tools/install-cannoli.py), checked against
the volume and U-Boot's read length, and written with the unit's `ubiblock update` after the old one is kept
(boot_b-prev.img in the store and here) and read back by sha256. The unit is not rebooted by it. An image
on the unit without cannoli_hwfixup.ko (no sound card, no LED ring) is refused unless --hwfixup adds the
module (a ramdisk change to accept) or --no-hwfixup keeps it without one.

On the Echo Dot 4th gen (brownie) the boot image is likewise the UBI volume boot_b on NAND (signed 8349
kernel and device tree, shell-only ramdisk; Wi-Fi, SSH and DSP firmware remain in system_b's payload). It is
built by tools/linux/build-brownie-image.py from Fire OS 8349's stock boot.img (found in backups/<serial>/ or
brownie-work/unit/boot.img, or passed with --boot), checked against the volume and U-Boot's read length, and
written with the unit's `ubiupdatevol` after the old one is kept and read back by sha256. The unit is not
rebooted by it.

The Echo Dot 4th gen with clock (ganache) runs the Echo Dot 4th gen's root filesystem, and --stage-only stages
one on it the same way, but its boot_b is built from its own OTA by tools/install-ganache.py: update-boot.py
refuses to build one, and running install-ganache.py again writes it.

On the Echo Dot 3rd gen and the Echo Input the image is built on the unit's own stock kernel, from the backup
of the boot slot Fire OS runs in (backups/<serial>/boot_a.img or boot_b.img), and its TWRP backup is swdl.img.
"""
import argparse
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.dirname(os.path.abspath(__file__))
from techo5lib import default_dir, fail, folder_name, head_is_android, md5, need, note, run_main, step  # noqa: E402
from dotimage import (BOARD_NAMES, BROWNIE_TYPE_IDS, CANNOLI_TYPE_ID, CHEESECAKE_TYPE_ID, BOARD_TYPE_IDS, GANACHE_TYPE_IDS, KERNEL_61_VERSIONS,  # noqa: E402
                      DotRelease, build_boot_image,
                      donut_platform, is_techo5_image, kernel_board, kernel_is_61)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--serial', required=True)
    ap.add_argument('--address', required=True, help="the unit's address on your network")
    ap.add_argument('--kernel', help="a kernel you built for this board instead of the release's")
    ap.add_argument('--no-bluetooth-kernel', action='store_true', help="keep the kernel from the unit's recovery backup")
    line = ap.add_mutually_exclusive_group()
    line.add_argument('--linux-61', action='store_true', help="Echo 2nd gen: the release's Linux 6.1 kernel (LibreEcho's)")
    line.add_argument('--linux-318', action='store_true', help="Echo 2nd gen: back to the release's 3.18 kernel from 6.1")
    ap.add_argument('--release', default='latest', help="a release tag (dot-vX.Y.Z), or latest")
    ap.add_argument('--backups', default=default_dir('TECHO5_BACKUPS', 'backups'))
    ap.add_argument('--work', default=default_dir('TECHO5_WORK', 'build'))
    ap.add_argument('--ssh', default='ssh')
    ap.add_argument('--inputs', default=default_dir('TECHO5_INPUTS', 'inputs'),
                    help="Echo Dot 4th / 5th gen: the build inputs (docs/building.md)")
    ap.add_argument('--boot', help="Echo Dot 4th gen: Fire OS 8349's stock boot.img (default <backups>/<serial>/ or brownie-work/unit/boot.img)")
    ap.add_argument('--hwfixup', help='Echo Dot 5th gen: cannoli_hwfixup.ko (default: the one in the image on the unit; added to an image '
                    "without one only when given, and only if it fits the unit's kernel)")
    ap.add_argument('--no-hwfixup', action='store_true',
                    help='Echo Dot 5th gen: rebuild an image that has no cannoli_hwfixup.ko without one (no speaker, '
                         'microphones, wake word or LED ring); without this or --hwfixup such an image is refused')
    ap.add_argument('--wpa-supplicant',
                    help="Echo Dot 5th gen: patched wpa_supplicant (default: the unit's current boot_b, else --stage, else build/wpa_supplicant/)")
    ap.add_argument('--dry-run', action='store_true',
                    help="Echo Dot 4th / 5th gen: every read-only and local step, then stop: nothing is written to the unit or to --backups")
    ap.add_argument('--accept-ramdisk-changes', metavar='DIGEST',
                    help="Echo Dot 4th / 5th gen: accept the ramdisk changes a --dry-run listed under this digest (never Wi-Fi, SSH, the shell or drivers)")
    ap.add_argument('--forget-previous', action='store_true', help="Echo Dot 4th / 5th gen: once the unit has booted the new boot_b healthy, remove boot_b-prev.img from its store (checked)")
    ap.add_argument('--stage', metavar='ROOTFS_TAR_GZ',
                    help="Echo Dot 4th / 5th gen: stage this release rootfs .tar.gz for in-place unpack at the next boot "
                         "(bridges a unit whose running release predates in-place updates; after boot_b is updated, or alone with --stage-only)")
    ap.add_argument('--stage-only', action='store_true',
                    help="Echo Dot 4th / 5th gen, with --stage: stage the rootfs without rebuilding or writing boot_b "
                         "(requires boot_b to already hold an in-place-capable ramdisk)")
    ap.add_argument('--drop-spare-slot', action='store_true',
                    help="Echo Dot 4th / 5th gen, with --stage: when the store is short of room and a spare slot "
                         "exists that is neither active nor booted, remove only that slot (checked again over SSH) "
                         "and re-check free space")
    ap.add_argument('--keep', action='store_true', help="Echo Dot 4th / 5th gen, with --dry-run: keep the temporary folder with the built image")
    ap.add_argument('--bundle', help="Echo Dot 5th gen: firebreak's bundle (boot_a.img, uboot_b.img), when the backup's manifest lacks them")
    ap.add_argument('--hwfixup-args', default=None,
                    help="Echo Dot 5th gen: its parameters; default the ones in the image the unit boots now")
    a = ap.parse_args()
    need(a.ssh, 'an OpenSSH client (built into Windows 10 and later, Linux and macOS)')

    unit = os.path.join(a.backups, folder_name(a.serial))
    if not a.dry_run:
        os.makedirs(a.work, exist_ok=True)
    image = os.path.join(unit, 'techo5-dot-linux-next.img')

    target = 'root@' + a.address
    ssh = [a.ssh, '-o', 'ConnectTimeout=10', target]

    def remote(command):
        r = subprocess.run(ssh + [command], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return r.returncode, r.stdout.decode('utf-8', 'replace').strip()

    # Each board has its own kernel, with its own device trees: a radar on biscuit's kernel would come up
    # on biscuit's device tree, if at all, and a kernel that does not boot leaves no rescue to reach. So
    # the board is read before anything is built, and a board the release has no kernel for keeps the
    # one from its recovery backup. An id that is empty or not one of the two is refused, not guessed.
    # The 3.18 kernels have the vendor idme in /proc; LibreEcho's 6.1 has it in the device tree.
    rc, out = remote("echo type=$({ cat /proc/idme/device_type_id || cat /proc/device-tree/idme/device_type_id/value; } "
                     "2>/dev/null | tr -d '\\000'); "
                     "echo slot=$(sed -n 's/.*androidboot.slot_suffix=\\([^ ]*\\).*/\\1/p' /proc/cmdline); "
                     "echo release=$(uname -r); "
                     "echo techo5=$(head -n 1 /etc/techo5-release 2>/dev/null); "
                     "echo compatible=$(cat /proc/device-tree/compatible 2>/dev/null | tr '\\000' ' ')")
    m = re.search(r'^type=(\S*)$', out, re.M)
    if rc != 0 or not m:
        fail('could not read the board over SSH from %s (%s); nothing was flashed' % (a.address, out or 'no output'))
    type_id = m.group(1)
    if type_id in (CANNOLI_TYPE_ID, CHEESECAKE_TYPE_ID):
        import update_boot_cannoli
        a.board = 'cheesecake' if type_id == CHEESECAKE_TYPE_ID else 'cannoli'
        if a.kernel or a.no_bluetooth_kernel or a.linux_61 or a.linux_318:
            fail('the Echo Dot 5th gen keeps the unit\'s own kernel; leave out --kernel, --no-bluetooth-kernel, --linux-61 and --linux-318')
        if a.boot:
            fail('--boot is for the Echo Dot 4th gen (brownie); the Echo Dot 5th gen uses --backups or --bundle')
        if a.forget_previous:
            if a.dry_run:
                fail('--forget-previous removes a file and cannot be combined with --dry-run')
            if a.stage or a.stage_only or a.drop_spare_slot:
                fail('--forget-previous cannot be combined with --stage or --drop-spare-slot')
            update_boot_cannoli.forget_previous(a, remote)
            return
        if a.drop_spare_slot:
            if not a.stage:
                fail('--drop-spare-slot requires --stage <rootfs.tar.gz>')
            if a.dry_run:
                fail('--drop-spare-slot removes a slot on the unit and cannot be combined with --dry-run')
        if a.stage_only:
            if not a.stage:
                fail('--stage-only requires --stage <rootfs.tar.gz>')
            if (a.accept_ramdisk_changes or a.hwfixup or a.no_hwfixup or a.hwfixup_args is not None or
                    a.bundle or a.wpa_supplicant or a.keep):
                fail('--stage-only does not rebuild boot_b; leave out --accept-ramdisk-changes, --hwfixup, '
                     '--no-hwfixup, --hwfixup-args, --bundle, --wpa-supplicant and --keep')
            update_boot_cannoli.stage_only(a, ssh, remote, os.path.dirname(HERE))
            return
        update_boot_cannoli.update(a, ssh, remote, os.path.dirname(HERE))
        return
    t = re.search(r'^techo5=(.*)$', out, re.M)
    c = re.search(r'^compatible=(.*)$', out, re.M)
    is_ganache = type_id in GANACHE_TYPE_IDS or bool(c and re.search(r'\bamzn,ganache-', c.group(1)))
    is_brownie = (is_ganache or type_id in BROWNIE_TYPE_IDS or
                  (type_id not in BOARD_TYPE_IDS and bool(t and t.group(1).strip().startswith('techo5-brownie'))))
    if is_brownie:
        import update_boot_brownie
        if a.kernel or a.no_bluetooth_kernel or a.linux_61 or a.linux_318:
            fail('the Echo Dot 4th gen keeps the unit\'s own kernel; leave out --kernel, --no-bluetooth-kernel, --linux-61 and --linux-318')
        if a.hwfixup or a.no_hwfixup or a.hwfixup_args is not None or a.bundle or a.wpa_supplicant:
            fail('the Echo Dot 4th gen has no hwfixup, bundle or wpa_supplicant in boot_b; leave out --hwfixup, --no-hwfixup, '
                 '--hwfixup-args, --bundle and --wpa-supplicant')
        if a.forget_previous:
            if a.dry_run:
                fail('--forget-previous removes a file and cannot be combined with --dry-run')
            if a.stage or a.stage_only or a.drop_spare_slot:
                fail('--forget-previous cannot be combined with --stage or --drop-spare-slot')
            update_boot_brownie.forget_previous(a, remote)
            return
        if a.drop_spare_slot:
            if not a.stage:
                fail('--drop-spare-slot requires --stage <rootfs.tar.gz>')
            if a.dry_run:
                fail('--drop-spare-slot removes a slot on the unit and cannot be combined with --dry-run')
        if a.stage_only:
            if not a.stage:
                fail('--stage-only requires --stage <rootfs.tar.gz>')
            if a.accept_ramdisk_changes or a.boot or a.keep:
                fail('--stage-only does not rebuild boot_b; leave out --accept-ramdisk-changes, --boot and --keep')
            update_boot_brownie.stage_only(a, ssh, remote, os.path.dirname(HERE))
            return
        if is_ganache:
            # It runs the Echo Dot 4th gen's root filesystem, but that model's boot_b is not its own.
            fail("this is an Echo Dot 4th gen with clock (ganache): its boot_b is built from its own OTA, "
                 "which update-boot.py does not do; run install-ganache.py again to write it (it installs --rootfs "
                 "again). --stage-only works here. Nothing was flashed")
        update_boot_brownie.update(a, ssh, remote, os.path.dirname(HERE))
        return
    board = BOARD_TYPE_IDS.get(type_id)
    if not board:
        fail("%s reports device type id '%s', not an Echo Dot 2nd gen (biscuit), an Echo 2nd gen (radar), an "
             "Echo Dot 3rd gen (donut), an Echo Input (cupcake), an Echo Dot 4th gen (brownie) or an Echo Dot 5th gen (cannoli); nothing was flashed" % (a.address, type_id))
    if a.stage or a.stage_only or a.drop_spare_slot:
        fail('--stage is for the Echo Dot 4th / 5th gen (in-place updates); the %s updates A/B from Home Assistant' % BOARD_NAMES[board])
    if a.dry_run or a.forget_previous:
        fail('--dry-run and --forget-previous are for the Echo Dot 4th / 5th gen; nothing was flashed on the %s' % BOARD_NAMES[board])
    # The Echo Input (cupcake) is the Dot 3's board, and takes the Dot 3's image (dotimage.DONUT_BOARDS).
    donut = donut_platform(board)
    if donut and (a.kernel or a.no_bluetooth_kernel):
        fail('the %s always runs its own kernel; leave out --kernel and --no-bluetooth-kernel' % BOARD_NAMES[board])
    if (a.linux_61 or a.linux_318) and board not in KERNEL_61_VERSIONS:
        fail('--linux-61 and --linux-318 are for the Echo 2nd gen (radar); this is %s' % board)
    if (a.linux_61 or a.linux_318) and (a.kernel or a.no_bluetooth_kernel):
        fail("--linux-61 and --linux-318 choose the release's kernel; leave out --kernel and --no-bluetooth-kernel")
    r = re.search(r'^release=(\S*)$', out, re.M)
    # uname -r: 6.1.178-techo5-radar, with a + after it when built from a tree without a release tag.
    on61 = bool(r and board in KERNEL_61_VERSIONS and KERNEL_61_VERSIONS[board] in r.group(1))
    linux61 = a.linux_61 or (on61 and not a.linux_318)
    # recovery is the unit's TWRP backup; donor the image the new one is built on (installer, step 2).
    recovery = os.path.join(unit, 'swdl.img' if donut else 'recovery.img')
    if not os.path.exists(recovery):
        fail('no TWRP backup for %s at %s (the installer keeps one; --backups points elsewhere, or take a fresh '
             'set over SSH with: python3 tools/backup-dot.py --serial %s --address %s)'
             % (a.serial, recovery, a.serial, a.address))
    if not head_is_android(recovery) or is_techo5_image(recovery):
        fail("%s is not the unit's TWRP Android boot image; nothing was flashed" % recovery)
    donor = recovery
    if donut:
        s = re.search(r'^slot=(_[ab])$', out, re.M)
        donor = os.path.join(unit, 'boot%s.img' % (s.group(1) if s else '_a'))
        if not os.path.exists(donor):
            fail('no backup of the boot slot at %s (the installer keeps one, or take it over SSH with: '
                 'python3 tools/backup-dot.py --serial %s --address %s)' % (donor, a.serial, a.address))
        if not head_is_android(donor):
            fail('%s is not an Android boot image; nothing was flashed' % donor)

    step('boot image')
    rel = DotRelease(a.work, a.release, board)
    note('TECHO5 Dot %s: %s and rescue packages checked' % (rel.version, 'Bluetooth kernel' if not donut else 'release'))
    kernel = None if a.no_bluetooth_kernel else (os.path.abspath(a.kernel) if a.kernel else rel.kernel_for(board, linux61))
    if kernel is None and linux61 and not a.kernel:
        # Never the 3.18 kernel in its place without being asked: that is --linux-318.
        fail('release %s has no Linux 6.1 kernel for %s; nothing was flashed' % (rel.version, board))
    if kernel is None and not a.no_bluetooth_kernel and not donut:
        note('release %s has no Bluetooth kernel for %s' % (rel.version, board))
    if kernel:
        # A kernel built for the other board would not boot this one, and on the Echo 2nd gen getting back
        # means opening the case: the board is read from the kernel's own configuration first.
        if not os.path.exists(kernel):
            fail('no kernel at %s' % kernel)
        kb = kernel_board(kernel)
        if kb != board:
            fail('%s is %s, not a kernel for this %s; nothing was flashed' % (
                kernel, 'built for %s' % kb if kb else 'a kernel whose board cannot be read', board))
    if kernel and not os.path.exists(kernel):
        fail('no kernel at %s' % kernel)
    if donut:
        note("kernel: the unit's own, from %s" % os.path.basename(donor))
    else:
        note('kernel: %s' % ('%s (%s)' % (os.path.basename(kernel), 'Linux 6.1' if kernel_is_61(kernel, board) else 'Bluetooth')
                             if kernel else 'from the recovery backup (no Bluetooth)'))
    build_boot_image(donor, image, rel.alpine, rel.busybox, rel.wmtup, rel.apks, kernel, board, rel.wpa_supplicant)
    want = md5(image)
    size = os.path.getsize(image)

    # A boot is told apart from the one before it by the kernel's boot id, so the healthy mark the old boot
    # left in MISC is never mistaken for the new one's. Read before anything is written: an empty id would
    # be "in" every later reply, and the wait below could never see the new boot as healthy.
    rc, out = remote('cat /proc/sys/kernel/random/boot_id')
    m = re.search(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', out)
    if rc != 0 or not m:
        fail("could not read the running boot's id over SSH from %s (%s); nothing was flashed" % (a.address, out or 'no output'))
    boot_id = m.group(0)

    step('flashing %s' % a.address)
    with open(image, 'rb') as f:
        if subprocess.run(ssh + ['cat > /store/techo5/linux-next.img'], stdin=f).returncode != 0:
            fail('sending the image failed')
    flash = ('set -e\nS=/store/techo5\n'
             '[ "$(md5sum < $S/linux-next.img | cut -d" " -f1)" = %(w)s ] || { echo "transfer mismatch"; exit 1; }\n'
             'cp -f $S/linux.img $S/linux-prev.img\n'
             'dd if=$S/linux-next.img of=/dev/mmcblk0p12 bs=1048576 2>/dev/null\nsync\n'
             'got=$(head -c %(n)d /dev/mmcblk0p12 | md5sum | cut -d" " -f1)\n'
             '[ "$got" = %(w)s ] || { dd if=$S/linux-prev.img of=/dev/mmcblk0p12 bs=1048576 2>/dev/null; sync; echo "read back $got; previous image restored"; exit 1; }\n'
             'echo "flashed $got"\n') % {'w': want, 'n': size}
    _, out = remote(flash)
    note(out)
    if 'flashed ' + want not in out:
        fail('flashing failed')

    remote('sync; (sleep 2; reboot) >/dev/null 2>&1 &')
    note('rebooting into the new image; waiting for a healthy boot')
    time.sleep(40)
    healthy = False
    deadline = time.time() + 6 * 60
    while time.time() < deadline:
        r = subprocess.run([a.ssh, '-o', 'ConnectTimeout=4', '-o', 'BatchMode=yes', target,
                            'cat /proc/sys/kernel/random/boot_id; dd if=/dev/mmcblk0p8 bs=512 skip=14 count=1 2>/dev/null | tr -d "\\000"'],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        text = r.stdout.decode('utf-8', 'replace')
        if 'healthy' in text and boot_id not in text:
            healthy = True
            break
        time.sleep(10)
    if not healthy and donut:
        fail('the unit did not report a healthy boot.\n'
             '   If the new image boots, the unit stays in its rescue environment after five tries: reach it on the\n'
             '   USB console or over SSH. If it does not boot at all, a power cycle starts Fire OS; from there\n'
             '   (root adb) put the last image that booted healthy back:\n'
             '     adb shell dd if=/data/techo5-store/techo5/linux.img of=/dev/block/mmcblk0p12\n'
             '     adb reboot recovery\n'
             '   (linux.img in the store was not replaced). The unit\'s TWRP backup is %s.' % recovery)
    if not healthy:
        fail('the unit did not report a healthy boot.\n'
             '   If the new kernel boots, the unit stays in its rescue environment after five tries: reach it on\n'
             '   the USB console or over SSH.\n'
             '   If the new kernel does not boot at all (no console, no SSH), there is no rescue to reach, since it\n'
             '   is in the same image. Go back through TWRP: hold Volume-Down while powering on for fastboot, then\n'
             '     fastboot flash recovery %s\n'
             '   let it boot TWRP, and run: adb shell sh /cache/techo5/back-to-linux.sh\n'
             '   That puts back the last Linux image that booted healthy (linux.img in the store was not replaced).'
             % recovery)
    _, out = remote('mv -f /store/techo5/linux-next.img /store/techo5/linux.img; sync; uname -r')
    note('kernel %s' % out)
    print("Done: %s booted the new image healthy; it is now the unit's linux.img." % a.serial)


if __name__ == '__main__':
    run_main(main)
