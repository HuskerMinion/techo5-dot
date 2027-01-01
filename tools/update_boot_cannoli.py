"""update-boot.py for an Echo Dot 5th gen (cannoli) running TECHO5, over SSH.

The Dot 5's boot image lives in the UBI volume boot_b on NAND (there is no eMMC and no MISC), so none of
the other Dots' steps apply. This module builds the unit's slot-B image the way the installer does
(tools/linux/build-cannoli-image.py, from the unit's own backup in <backups>/<serial>/m0), checks it
against the volume and U-Boot's read length, keeps the image the unit boots now (on the unit's store and
here), writes the new one with TECHO5's own `ubiblock update` (TECHO5 carries no ubiupdatevol; the
installer uses ubiupdatevol from Fire OS) and reads the volume back by sha256. Nothing is written unless
every check before it passed, and a readback that differs puts the previous image back.
"""
import hashlib
import importlib.util
import os
import subprocess
import sys
import tempfile
import time  # noqa: F401 (shared stdlib module, patched by tests)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cannoli_module  # noqa: E402
import techo5lib  # noqa: E402
from techo5lib import fail, folder_name, hash_file, note, rootfs_wpa_supplicant, step  # noqa: E402
import update_boot_ubi as ubi  # noqa: E402
from update_boot_ubi import (  # noqa: E402, F401
    BINARIES, CRITICAL, INCOMING_DIR, INCOMING_TAR, INPLACE_MARK, INPLACE_TAR,
    LIBDIRS, LIBRARIES, LOCK, MARGIN, MAY_DIFFER, NEXT, PREV, RESULT, SCRIPT,
    SERIAL, SLOT_MARGIN, STAGE, STAGE_PROBE, STAGE_SLOTCTL, STORE, VOLUMES,
    changes_digest, cpio_entries, cpio_files, cpio_index, critical, critical_deps,
    elf_needed, elf_soname, extract_current_rescue, forget_previous,
    gzip_unpacked_size, in_place_need, in_place_room, library, line_name,
    live_volume_sha256, manifest_file, parse_volumes, ramdisk_of, ramdisk_problems,
    ramdisk_supports_inplace, remove_spare_slot, replaced_libraries, resolve_link,
    short, split_problems, volume_named, write_cpio,
)

CANNOLI_TYPE_ID = 'A4ZXE0RM7LQ7A'
# The Echo Dot 5th gen with clock (cheesecake) runs the same root filesystem on a slot-B image of its own.
CHEESECAKE_TYPE_ID = 'A2DS1Q2TPDJ48U'


def load_image_tool():
    spec = importlib.util.spec_from_file_location('cannoli_image', os.path.join(HERE, 'linux', 'build-cannoli-image.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def ramdisk_index(tool, fit):
    return cpio_index(ramdisk_of(tool, fit) or b'')


def is_techo5_fit(tool, fit):
    rd = ramdisk_of(tool, fit)
    return rd is not None and b'techo5-cannoli' in rd


HWFIXUP_FILES = ('lib/modules/techo5/cannoli_hwfixup.ko', 'lib/modules/techo5/cannoli_hwfixup.args')


def current_hwfixup(tool, fit):
    """(has the module, its arguments) of the image the unit boots now."""
    rd = ramdisk_of(tool, fit) or b''
    files = cpio_files(rd, ('lib/modules/techo5/cannoli_hwfixup.ko', 'lib/modules/techo5/cannoli_hwfixup.args'))
    args = files.get('lib/modules/techo5/cannoli_hwfixup.args', b'').decode('utf-8', 'replace').strip()
    return 'lib/modules/techo5/cannoli_hwfixup.ko' in files, args


def check_hwfixup(path, boot_a, m0):
    """Stops unless the module loads on the unit's own kernel (cannoli_module.py): boot_a is the copy just
    compared with the unit's, and m0/modules its own drivers."""
    try:
        n = cannoli_module.check(path, boot_a, cannoli_module.stock_modules(os.path.join(m0, 'modules')), 'cannoli_hwfixup')
    except cannoli_module.Mismatch as e:
        fail("cannoli_hwfixup.ko does not fit this Dot's kernel, so slot B would have no sound and no LED ring: %s; "
             'nothing was written' % e)
    note("cannoli_hwfixup.ko: all %d of its symbol checks match this Dot's kernel" % n)


def find_wpa_supplicant(a, old_rd, stage_path, out_dir, repo_root, board='cannoli'):
    """The wpa_supplicant the new boot_b gets, in order:
    1. explicit --wpa-supplicant (must exist);
    2. the unit's current boot_b ramdisk (kept byte-for-byte so the critical ramdisk check stays unchanged);
    3. --stage root filesystem's /sbin/wpa_supplicant;
    4. local build/wpa_supplicant/wpa_supplicant.
    """
    if a.wpa_supplicant:
        if not os.path.isfile(a.wpa_supplicant):
            fail('no patched wpa_supplicant at %s (--wpa-supplicant); nothing was written' % a.wpa_supplicant)
        return a.wpa_supplicant
    old_wpa = cpio_files(old_rd, {'sbin/wpa_supplicant'}).get('sbin/wpa_supplicant')
    if old_wpa:
        # Keep the wpa_supplicant the unit's rescue joins Wi-Fi with today, byte for byte, so the
        # critical ramdisk check finds it unchanged even when --stage or build/ carries another copy.
        wpa = os.path.join(out_dir, 'wpa_supplicant.from-boot_b')
        with open(wpa, 'wb') as f:
            f.write(old_wpa)
        os.chmod(wpa, 0o755)
        note('wpa_supplicant: the one in the image the unit boots now (%s)' % hashlib.sha256(old_wpa).hexdigest()[:12])
        return wpa
    if stage_path:
        label = 'Echo Dot 5th gen with clock' if board == 'cheesecake' else 'Echo Dot 5th gen'
        wpa = rootfs_wpa_supplicant(stage_path, os.path.join(out_dir, 'wpa_supplicant.from-stage'), label)
        note("wpa_supplicant: the staged root filesystem's (%s)" % hash_file(wpa)[:12])
        return wpa
    built = os.path.join(repo_root, 'build', 'wpa_supplicant', 'wpa_supplicant')
    if os.path.isfile(built):
        return built
    fail('no patched wpa_supplicant: none in the image the unit boots now, no --stage root filesystem, '
         'no --wpa-supplicant, and no %s (tools/linux/build-wpa-supplicant.sh); without it the rescue '
         'environment could not join Wi-Fi; nothing was written' % built)


def stage_only(a, ssh, remote, repo_root):
    """Stage a release rootfs .tar.gz alone when boot_b already holds an in-place-capable ramdisk."""
    stage_path = getattr(a, 'stage', None)
    if not stage_path:
        fail('--stage-only requires --stage <rootfs.tar.gz>; nothing was written')
    tar_info = ubi.inspect_rootfs_tarball(stage_path, 'techo5-cannoli', 'Echo Dot 5th gen (cannoli)')
    slotctl_bytes = ubi.load_stage_slotctl()
    tool = load_image_tool()
    unit = os.path.join(a.backups, folder_name(a.serial))

    step('the unit')
    ubi.check_unit_serial(a, remote, unit)
    rc, vols_text = remote(VOLUMES)
    vols = parse_volumes(vols_text)
    n, room = volume_named(vols, 'boot_b')
    dev = '/dev/ubi0_%d' % n
    ubi.check_write_lock(remote)

    with tempfile.TemporaryDirectory(prefix='update-boot-stage-') as tmp:
        cur, _ = ubi.read_current_boot_b(
            ssh, remote, tool, dev, room, tmp, is_techo5_fit, 'tools/install-cannoli.py', keep_local=False)
    if not ubi.ramdisk_supports_inplace(ramdisk_of(tool, cur) or b''):
        fail('boot_b on the unit does not hold an in-place-capable ramdisk yet; update boot_b first '
             '(run without --stage-only); nothing was written')
    stage_unit = ubi.check_stage_unit(
        remote, tar_info, reserve_prev=0,
        drop_spare_slot=getattr(a, 'drop_spare_slot', False),
        dry=getattr(a, 'dry_run', False),
    )

    if getattr(a, 'dry_run', False):
        step('dry run: nothing was written (unit or here)')
        note('boot_b: in-place-capable ramdisk confirmed (%s)' % dev)
        for line in ubi.stage_dry_notes(tar_info, stage_unit, reserve_prev=0):
            note(line)
        return
    ubi.stage_tarball(ssh, remote, tar_info, stage_unit, slotctl_bytes, recheck_room=False, boot_b_written=False)


def update(a, ssh, remote, repo_root):
    """The whole update. ssh: the ssh command list up to the target; remote(cmd) -> (rc, output)."""
    if getattr(a, 'stage_only', False):
        return stage_only(a, ssh, remote, repo_root)
    stage_path = getattr(a, 'stage', None)
    tar_info = slotctl_bytes = None
    if stage_path:
        tar_info = ubi.inspect_rootfs_tarball(stage_path, 'techo5-cannoli', 'Echo Dot 5th gen (cannoli)')
        slotctl_bytes = ubi.load_stage_slotctl()

    tool = load_image_tool()
    unit = os.path.join(a.backups, folder_name(a.serial))
    m0 = os.path.join(unit, 'm0')

    step('the unit')
    ubi.check_unit_serial(a, remote, unit)
    rc, vols_text = remote(VOLUMES)
    vols = parse_volumes(vols_text)
    n, room = volume_named(vols, 'boot_b')
    dev = '/dev/ubi0_%d' % n
    note('boot_b is %s, %d bytes' % (dev, room))
    # By full path first: a TECHO5 slot keeps it in /usr/local/bin, which an ssh session's PATH may not have.
    writer = None
    for exe in ('/usr/local/bin/ubiblock', 'ubiblock'):
        rc, out = remote('%s 2>&1 | grep -c "ubiblock update"' % exe)
        if rc == 0 and out.strip() not in ('', '0'):
            writer = exe
            break
    if not writer:
        fail("this TECHO5's ubiblock has no `update` (it needs a newer root filesystem); nothing was written")

    ubi.check_write_lock(remote)
    dry = getattr(a, 'dry_run', False)
    scratch = tempfile.mkdtemp(prefix='update-boot-dry-') if dry else None
    out_dir = scratch or unit  # a dry run writes its local files under a temp folder only
    cur, prev_local = ubi.read_current_boot_b(
        ssh, remote, tool, dev, room, out_dir, is_techo5_fit, 'tools/install-cannoli.py')
    old_rd = ramdisk_of(tool, cur) or b''
    has_hw, hw_args = current_hwfixup(tool, cur)

    step('the new image')
    image = os.path.join(out_dir, 'builds', 'techo5-cannoli-boot_b.img')
    os.makedirs(os.path.dirname(image), exist_ok=True)
    bundle = getattr(a, 'bundle', None)
    try:
        boot_a = manifest_file(
            m0, 'boot_a',
            live_sha256=lambda: ubi.live_volume_sha256(vols, 'boot_a', remote),
            bundle_hint=True,
        )
        uboot_b = manifest_file(
            m0, 'uboot_b',
            live_sha256=lambda: ubi.live_volume_sha256(vols, 'uboot_b', remote),
            bundle_hint=True,
        )
    except techo5lib.Fail:
        if not bundle:
            raise
        boot_a, uboot_b = os.path.join(bundle, 'boot_a.img'), os.path.join(bundle, 'uboot_b.img')
        if not (os.path.exists(boot_a) and os.path.exists(uboot_b)):
            fail('no boot_a.img and uboot_b.img in %s; nothing was written' % bundle)
    # Slot B is made from slot A's own kernel and device trees: whichever copy was picked (the one backup,
    # one of several, or the bundle's), it must be what the unit's boot_a volume holds now, or the new
    # image could carry another Fire OS build's kernel (8349's on an 8888 unit, or the other way round).
    # A FIT is compared over its own length (a bundle's is cut from the volume and padded), anything else whole.
    with open(boot_a, 'rb') as f:
        mine = f.read()
    if mine[:4] == b'\xd0\x0d\xfe\xed' and len(mine) >= 8:
        fit = int.from_bytes(mine[4:8], 'big')
        if fit < 8 or fit > len(mine):
            fail('%s is cut short (its FIT says %d bytes, the file has %d); nothing was written' % (boot_a, fit, len(mine)))
        mine = mine[:fit]
    elif not mine:
        fail('%s is empty; nothing was written' % boot_a)
    an, aroom = volume_named(vols, 'boot_a')
    rc, out = remote('head -c %d /dev/ubi0_%d | sha256sum' % (len(mine), an))
    if len(mine) > aroom or rc != 0 or out.split()[:1] != [hashlib.sha256(mine).hexdigest()]:
        fail('the unit\'s boot_a volume is not the boot image in %s: slot B is built from slot A\'s own kernel, '
             'and that copy is not it; nothing was written' % boot_a)
    # U-Boot's read length comes from uboot_b; the copy here must be the unit's live one.
    un, uroom = volume_named(vols, 'uboot_b')
    size_b = os.path.getsize(uboot_b)
    rc, out = remote('head -c %d /dev/ubi0_%d | sha256sum' % (size_b, un))
    if size_b > uroom or out.split()[:1] != [hash_file(uboot_b)]:
        fail('the unit\'s uboot_b volume is not the one in the backup (%s); nothing was written' % uboot_b)
    board = getattr(a, 'board', 'cannoli')
    wpa = find_wpa_supplicant(a, old_rd, stage_path, out_dir, repo_root, board)
    # Keep busybox.static, the SSH programs and the rescue libraries from the image the unit boots now so freshly fetched
    # Alpine inputs cannot break or replace the binaries and libraries the rescue already runs.
    kept_busybox, kept_libs, kept_lib_count = ubi.extract_current_rescue(old_rd, out_dir)
    if kept_busybox:
        note('busybox.static: the one in the image the unit boots now (%s)' % hash_file(kept_busybox)[:12])
    if kept_libs:
        note('rescue libraries and SSH programs: %d entries kept from the image the unit boots now' % kept_lib_count)
    hwfixup = a.hwfixup
    no_hw = getattr(a, 'no_hwfixup', False)
    if hwfixup and no_hw:
        fail('--hwfixup and --no-hwfixup cannot go together; nothing was written')
    if no_hw and a.hwfixup_args is not None:
        fail('--hwfixup-args is for cannoli_hwfixup.ko, and --no-hwfixup leaves it out: give one or the other; '
             'nothing was written')
    if hwfixup and not os.path.isfile(hwfixup):
        fail('no %s (--hwfixup); nothing was written' % hwfixup)
    if has_hw and no_hw:
        fail('the image on the unit carries cannoli_hwfixup.ko (ring, speaker, microphones): --no-hwfixup would take '
             'it out; nothing was written')
    built = [p for p in (os.path.join(repo_root, 'build', 'cannoli-hwfixup', 'cannoli_hwfixup.ko'),
                         os.path.join(unit, 'builds', 'cannoli_hwfixup.ko')) if os.path.exists(p)]
    kept = cpio_files(old_rd, HWFIXUP_FILES[:1]).get(HWFIXUP_FILES[0]) if has_hw else None
    if hwfixup:
        with open(hwfixup, 'rb') as f:
            if f.read() != kept:  # the unit's own module already runs there
                check_hwfixup(hwfixup, boot_a, m0)
    elif kept:
        # The module the unit runs today, byte for byte: check_ramdisk_diff() refuses any other in its place.
        hwfixup = os.path.join(out_dir, 'cannoli_hwfixup.from-boot_b.ko')
        with open(hwfixup, 'wb') as f:
            f.write(kept)
        note('cannoli_hwfixup.ko: the one in the image the unit boots now (%s)' % hashlib.sha256(kept).hexdigest()[:12])
    elif has_hw and built:
        # Only when the unit's image has the module is one picked up from build/; one is added to an image
        # without it only by --hwfixup, a ramdisk change a --dry-run lists to accept.
        hwfixup = built[0]
    if has_hw and not hwfixup:
        fail('the image on the unit carries cannoli_hwfixup.ko (ring, speaker, microphones) and there is none to '
             'build the new one with: build it (tools/linux/build-cannoli-hwfixup.sh) or pass --hwfixup; nothing was written')
    if not has_hw and not hwfixup:
        if not no_hw:
            # #132: an image built without the module has no sound card and no ring. Rebuilding it the same
            # way would keep that without a word, so the choice is asked for.
            fail('the image on the unit has no cannoli_hwfixup.ko, so slot B runs with no speaker, microphones, wake '
                 'word or LED ring. Take it from the release (docs/cannoli-details.md, "No sound, wake word or light '
                 'ring") or build it (tools/linux/build-cannoli-hwfixup.sh, docs/building.md), and pass '
                 '--hwfixup %s (a --dry-run lists the ramdisk change to accept with --accept-ramdisk-changes), or '
                 'pass --no-hwfixup to keep the image without it; nothing was written'
                 % (built[0] if built else 'build/cannoli-hwfixup/cannoli_hwfixup.ko'))
        note('--no-hwfixup: the image on the unit has no cannoli_hwfixup.ko and none is added')
    elif not has_hw:
        note('cannoli_hwfixup.ko is added: %s (the image on the unit has none)' % hwfixup)
    args = a.hwfixup_args if a.hwfixup_args is not None else hw_args
    if board == 'cheesecake' and hwfixup and not args:
        fail("the image on the unit doesn't name its light ring and display chips to cannoli_hwfixup.ko, and without "
             'them both stay dark: pass them with --hwfixup-args, or run tools/install-cannoli.py again from Fire OS, '
             'which reads them (docs/cannoli-details.md, "The Dot with a clock"); nothing was written')
    cmd = [sys.executable, os.path.join(HERE, 'linux', 'build-cannoli-image.py'), '--unit', unit, '--inputs', a.inputs,
           '--boot', boot_a, '--uboot', uboot_b, '--wpa-supplicant', wpa, '-o', image, '--board', board]
    if kept_busybox:
        cmd += ['--busybox-static', kept_busybox]
    if kept_libs:
        cmd += ['--keep-cpio', kept_libs]
    if not hwfixup:
        # build-cannoli-image.py would add build/cannoli-hwfixup/ by itself: point it at nothing.
        cmd += ['--hwfixup', os.path.join(out_dir, 'no-hwfixup.ko')]
    else:
        cmd += ['--hwfixup', hwfixup]
        if args:
            cmd += ['--hwfixup-args', args]
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if r.returncode != 0:
        fail('building the image failed; nothing was written:\n%s' % r.stdout.decode('utf-8', 'replace').strip())
    with open(image, 'rb') as f:
        new = f.read()
    with open(uboot_b, 'rb') as f:
        limit = tool.uboot_read_length(f.read())
    if not new or new[:4] != b'\xd0\x0d\xfe\xed' or not is_techo5_fit(tool, new):
        fail('%s is not a TECHO5 slot-B image; nothing was written' % image)
    if len(new) > room:
        fail('the new image is %d bytes; boot_b holds %d; nothing was written' % (len(new), room))
    if len(new) > limit:
        fail('the new image is %d bytes; U-Boot reads only %d of boot_b; nothing was written' % (len(new), limit))
    old_idx, new_idx = ramdisk_index(tool, cur), ramdisk_index(tool, new)
    new_rd = ramdisk_of(tool, new) or b''
    # The module going into an image without one is an added file under lib/modules/, which the guard would
    # refuse whatever was accepted: added (never changed or removed), it goes through the digest instead.
    ubi.check_ramdisk_diff(a, old_idx, new_idx, old_rd, new_rd, dry,
                           may_add=HWFIXUP_FILES if hwfixup and not has_hw else ())
    stage_unit = None
    if stage_path:
        if not ubi.ramdisk_supports_inplace(new_rd):
            fail('the newly built boot_b ramdisk does not carry inplace-apply; refusing to stage %s; nothing was written'
                 % stage_path)
        stage_unit = ubi.check_stage_unit(
            remote, tar_info, reserve_prev=len(cur),
            drop_spare_slot=getattr(a, 'drop_spare_slot', False),
            dry=dry,
        )
    want = hashlib.sha256(new).hexdigest()
    note('%d bytes of %d (volume) and %d (U-Boot), sha256 %s' % (len(new), room, limit, want))

    if dry:
        extra_notes = ('hwfixup module in the old image: %s, args %r' % (has_hw, hw_args),)
        if stage_path:
            extra_notes += ubi.stage_dry_notes(tar_info, stage_unit, reserve_prev=len(cur))
        ubi.finish_dry_run(
            a, cur, new, want, old_idx, new_idx,
            'limits: boot_b volume %d bytes, U-Boot reads %d bytes' % (room, limit),
            scratch,
            extra_notes=extra_notes,
        )
        return
    ubi.lock_and_write(a, ssh, remote, dev, writer + ' update', cur, new, want, image, prev_local,
                       quiet_done=bool(stage_path))
    if stage_path:
        ubi.stage_tarball(ssh, remote, tar_info, stage_unit, slotctl_bytes, recheck_room=True, boot_b_written=True)
