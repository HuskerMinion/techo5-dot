"""update-boot.py for an Echo Dot 4th gen (brownie) running TECHO5, over SSH.

The Dot 4's boot image lives in the UBI volume boot_b on NAND (no eMMC, no MISC in TECHO5's layout), and
holds the signed 8349 kernel and device tree with a shell-only ramdisk (Wi-Fi, SSH and the DSP firmware sit
in system_b's SquashFS payload, untouched here; the amplifier, microphone ADC and LED ring drivers are built
into brownie's kernel, so there is no hwfixup module). This module builds the new boot_b the way
install-brownie.py / build-brownie-image.py build it, checks it against the volume's capacity and U-Boot's
read length (BOOT_VOLUME), keeps the image the unit boots now (on the unit's store and here), writes the new
one with the unit's `ubiupdatevol` (mtd-utils-ubi) and reads the volume back by sha256. Nothing is written
unless every check before it passed, and a readback that differs puts the previous image back. Before the write, slot b is put on trial (3 tries, slot a as fallback) using this checkout's `techo5-bootslot`.
"""
import hashlib
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import time  # noqa: F401 (shared stdlib module, patched by tests)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from techo5lib import fail, folder_name, hash_file, note, step  # noqa: E402
import update_boot_ubi as ubi  # noqa: E402
from update_boot_ubi import (  # noqa: E402, F401
    BINARIES, CRITICAL, INCOMING_DIR, INCOMING_TAR, INPLACE_MARK, INPLACE_TAR,
    LIBDIRS, LIBRARIES, LOCK, MARGIN, MAY_DIFFER, NEXT, PREV, RESULT, SCRIPT,
    SERIAL, SLOT_MARGIN, STAGE, STAGE_PROBE, STAGE_SLOTCTL, STORE, VOLUMES,
    changes_digest, cpio_entries, cpio_files, cpio_index, critical, critical_deps,
    elf_needed, elf_soname, extract_current_rescue, gzip_unpacked_size,
    in_place_need, in_place_room, library, line_name, live_volume_sha256,
    manifest_file, parse_volumes, ramdisk_of, ramdisk_problems,
    ramdisk_supports_inplace, remove_spare_slot, replaced_libraries, resolve_link,
    short, split_problems, volume_named, write_cpio,
)

STAGE_BOOTSLOT = STAGE + '/techo5-bootslot-trial'
# The running boot's own mark-good: boot.sh runs it once, 60-210 s after the boot (a minute, then up to five
# 30 s checks that echod stays up), and only while the booted slot's good bit is clear. A trial set inside that
# window is undone by it: b would be written, or boot unproven, good and first, with no fallback to a. So the
# trial waits until that window has closed: boot.sh said "healthy" (mark-good, if any, ran just before it), or
# the boot is older than the window could ever be (a daemon that never got healthy never marks anything).
HEALTH_PROBE = "cut -d' ' -f1 /proc/uptime; dmesg 2>/dev/null | grep -c 'techo5-brownie boot: healthy'"
MARK_GOOD_WINDOW = 240
BOOTSLOT_SRC = os.path.join(HERE, 'linux', 'rootfs-brownie', 'usr', 'local', 'sbin', 'techo5-bootslot')


def load_image_tool():
    spec = importlib.util.spec_from_file_location('brownie_image', os.path.join(HERE, 'linux', 'build-brownie-image.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def ramdisk_index(tool, fit):
    return cpio_index(ramdisk_of(tool, fit) or b'')


def is_techo5_fit(tool, fit):
    rd = ramdisk_of(tool, fit)
    return rd is not None and b'techo5-brownie' in rd


def _fit_sha256(tool, path):
    with open(path, 'rb') as f:
        return hashlib.sha256(tool.fit_image(f.read())).hexdigest()


def find_stock_boot(a, tool, unit, m0, repo_root):
    """Locate Fire OS 8349's stock boot.img, checking its FIT hash against build-brownie-image.py's pin.

    install-brownie.py extracts the 8349 boot.img into <repo>/brownie-work/{unit,img}/boot.img rather than
    writing an m0/ubi-sha256.txt manifest, while a unit backed up over SSH may have boot_a.img in
    backups/<serial>/ (which matches 8349 on an 8349 unit, or differs on an 8888 unit). Explicit --boot is
    checked strictly; an m0 manifest is still verified so a tampered or duplicate manifest stops the run.
    """
    want = tool.STOCK_BOOT_SHA256
    explicit = getattr(a, 'boot', None)
    if explicit:
        if not os.path.exists(explicit):
            fail('no stock boot image at %s; nothing was written' % explicit)
        if _fit_sha256(tool, explicit) != want:
            fail('%s is not Fire OS 8349\'s boot.img (expected sha256 %s); nothing was written' % (explicit, want))
        return explicit

    from_manifest = manifest_file(m0, 'boot_a', installer='install-brownie.py', optional=True)
    candidates = ([from_manifest] if from_manifest else []) + [
        os.path.join(unit, 'boot.img'),
        os.path.join(unit, 'boot_a.img'),
        os.path.join(repo_root, 'brownie-work', 'unit', 'boot.img'),
        os.path.join(repo_root, 'brownie-work', 'img', 'boot.img'),
    ]
    wrong = []
    for path in candidates:
        if not os.path.exists(path):
            continue
        if _fit_sha256(tool, path) == want:
            return path
        wrong.append(path)
    if wrong:
        fail('none of the local boot backups (%s) is Fire OS 8349\'s boot.img (a unit that came from 8888 has '
             '8888\'s boot_a); pass --boot <8349 boot.img> or run install-brownie.py --dry-run to populate '
             'brownie-work/unit/boot.img; nothing was written' % ', '.join(wrong))
    fail('no Fire OS 8349 boot.img found in %s or %s; pass --boot <8349 boot.img> or run install-brownie.py '
         '--dry-run first; nothing was written' % (unit, os.path.join(repo_root, 'brownie-work', 'unit')))


def find_uboot_b(unit, m0, repo_root):
    """Locate a local copy of the unit's uboot_b / techo5b loader, if one is kept here."""
    from_manifest = manifest_file(m0, 'uboot_b', installer='install-brownie.py', optional=True)
    if from_manifest:
        return from_manifest
    for path in (os.path.join(unit, 'uboot_b.img'),
                 os.path.join(repo_root, 'brownie-work', 'out', 'techo5b.img')):
        if os.path.exists(path):
            return path
    return None


def check_booted_boot_slot(remote, tail='nothing was written'):
    """Confirm the Dot 4 booted slot b (boot_b), refusing if techo5-bootslot is missing, has no
    'booted:' line, or reports another slot."""
    # techo5-bootslot looks for ubiupdatevol before any command, and an ssh session's PATH may omit
    # /usr/sbin and /sbin, where it lives.
    rc, bs_out = remote('[ -x /usr/local/sbin/techo5-bootslot ] && PATH="$PATH:/usr/sbin:/sbin" /usr/local/sbin/techo5-bootslot status')
    m = re.search(r'^booted:\s*(\S+)', bs_out, re.M)
    if rc != 0 or not m:
        fail('could not verify the booted boot slot with /usr/local/sbin/techo5-bootslot status (%s); '
             'refusing to proceed without knowing whether slot a or slot b booted; %s'
             % (bs_out or 'missing or no booted: line', tail))
    booted = m.group(1)
    if booted == 'a':
        if tail == 'nothing was written':
            fail('this unit booted slot a, not boot_b (see techo5-bootslot status; on TECHO5 only, use '
                 'techo5-bootslot install to update the other boot slot); %s' % tail)
        fail('this unit booted slot a, not boot_b (see techo5-bootslot status; U-Boot may have fallen '
             'back from the new boot_b); %s' % tail)
    if booted != 'b':
        fail('techo5-bootslot status reported booted: %s (expected b); refusing to proceed without '
             'confirming slot b booted; %s' % (booted, tail))


def forget_previous(a, remote):
    """Remove boot_b-prev.img only after confirming the Dot 4 actually booted from boot_b."""
    # On a TECHO5-only Dot 4, U-Boot falls back to boot_a if a new boot_b fails; readback, reboot
    # time and rootfs slot state would still look healthy unless boot_b itself is confirmed booted.
    return ubi.forget_previous(
        a, remote,
        check_boot_slot=lambda r: check_booted_boot_slot(r, tail='the previous image stays'))


def load_bootslot():
    """Read this checkout's techo5-bootslot with LF line endings and confirm it supports trial."""
    if not os.path.isfile(BOOTSLOT_SRC):
        return None
    with open(BOOTSLOT_SRC, 'rb') as f:
        data = f.read().replace(b'\r\n', b'\n')
    if b'trial)' not in data:
        return None
    return data


def put_slot_b_on_trial(ssh, remote):
    """Put boot slot b on trial (3 tries, slot a as fallback) with this checkout's techo5-bootslot.

    Runs BEFORE boot_b is written: a slot marked good is never counted by the LK, so a boot_b left
    unreadable by a power cut or a failed write while b is good and first would loop with no way back
    but the preloader USB route. On trial, the LK falls back to slot a after three failed starts, and the
    first healthy boot (boot.sh's mark-good) marks b good again. The unit's installed techo5-bootslot may
    predate `trial`, so this checkout's copy is pushed to /run/techo5, checked by sha256, run and removed.
    If anything fails or refuses, the run stops before anything is written.
    """
    step('putting boot slot b on trial (fallback: slot a)')
    rc, out = remote(HEALTH_PROBE)
    parts = out.split()
    try:
        up = float(parts[0])
    except (IndexError, ValueError):
        up = -1.0
    healthy = len(parts) > 1 and parts[1].isdigit() and int(parts[1]) > 0
    if not healthy and up < MARK_GOOD_WINDOW:
        fail('the unit booted %s s ago and has not said "healthy" yet: its own mark-good may still run and undo the '
             'trial, which would leave a new boot_b with no fallback. Wait until %d s after the boot (or the '
             '"techo5-brownie boot: healthy" line), then run this again; nothing was written'
             % ('%.0f' % up if up >= 0 else 'an unknown time', MARK_GOOD_WINDOW))

    def warn(reason):
        fail('could not put slot b on trial (%s): without it a boot_b that does not boot would have no '
             'automatic fallback to slot a; nothing was written' % reason)

    bootslot_bytes = load_bootslot()
    if not bootslot_bytes:
        warn('missing or outdated %s in this checkout' % BOOTSLOT_SRC)
        return False

    rc, out = remote('mkdir -p -m 700 %s' % STAGE)
    if rc != 0:
        warn('could not prepare %s on the unit: %s' % (STAGE, out or 'exit %d' % rc))
        return False

    pushed = False
    try:
        pushed = True
        r = subprocess.run(ssh + ['cat > %s' % STAGE_BOOTSLOT], input=bootslot_bytes)
        if r.returncode != 0:
            warn('copying techo5-bootslot to the unit failed (exit %d)' % r.returncode)
            return False

        want_sha = hashlib.sha256(bootslot_bytes).hexdigest()
        rc, out = remote('sha256sum < %s' % STAGE_BOOTSLOT)
        if rc != 0 or out.split()[:1] != [want_sha]:
            warn('copied techo5-bootslot sha256 mismatch (got %s)' % (out.split()[:1] or ['none'])[0])
            return False

        rc, out = remote('chmod 700 %s' % STAGE_BOOTSLOT)
        if rc != 0:
            warn('could not make %s executable: %s' % (STAGE_BOOTSLOT, out or 'exit %d' % rc))
            return False

        # An ssh session's PATH may omit /usr/sbin and /sbin, where ubiupdatevol lives.
        rc, out = remote('PATH="$PATH:/usr/sbin:/sbin" %s trial' % STAGE_BOOTSLOT)
        if rc != 0:
            warn(out.replace('\n', '; ') or 'exit %d' % rc)
            return False
        if out:
            note(out)
        else:
            note('slot b is on trial (3 tries); slot a is its fallback')
        return True
    finally:
        if pushed:
            remote('rm -f %s' % STAGE_BOOTSLOT)


def volume_capacity(remote, vol_num, fallback):
    """Total capacity of /dev/ubi0_<n> in bytes.

    For a static UBI volume, data_bytes is the currently written length rather than the volume's capacity,
    so a new boot_b slightly larger than the old one would fail a check against data_bytes. reserved_ebs *
    usable_eb_size (the same formula techo5-bootslot uses) gives the true capacity for both static and
    dynamic volumes.
    """
    rc, out = remote('d=/sys/class/ubi/ubi0_%d; [ -r $d/reserved_ebs ] && [ -r $d/usable_eb_size ] && '
                     'echo $(($(cat $d/reserved_ebs) * $(cat $d/usable_eb_size)))' % vol_num)
    if rc == 0 and out.strip().isdigit() and int(out.strip()) > 0:
        return int(out.strip())
    return fallback


def stage_only(a, ssh, remote, repo_root):
    """Stage a release rootfs .tar.gz alone when boot_b already holds an in-place-capable ramdisk."""
    stage_path = getattr(a, 'stage', None)
    if not stage_path:
        fail('--stage-only requires --stage <rootfs.tar.gz>; nothing was written')
    tar_info = ubi.inspect_rootfs_tarball(stage_path, 'techo5-brownie', 'Echo Dot 4th gen (brownie)')
    slotctl_bytes = ubi.load_stage_slotctl()
    tool = load_image_tool()
    unit = os.path.join(a.backups, folder_name(a.serial))

    step('the unit')
    ubi.check_unit_serial(a, remote, unit)
    rc, vols_text = remote(VOLUMES)
    vols = parse_volumes(vols_text)
    n, read_bytes = volume_named(vols, 'boot_b')
    dev = '/dev/ubi0_%d' % n
    check_booted_boot_slot(remote)
    ubi.check_write_lock(remote)

    with tempfile.TemporaryDirectory(prefix='update-boot-stage-') as tmp:
        cur, _ = ubi.read_current_boot_b(
            ssh, remote, tool, dev, read_bytes, tmp, is_techo5_fit, 'tools/install-brownie.py', keep_local=False)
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
        tar_info = ubi.inspect_rootfs_tarball(stage_path, 'techo5-brownie', 'Echo Dot 4th gen (brownie)')
        slotctl_bytes = ubi.load_stage_slotctl()

    tool = load_image_tool()
    unit = os.path.join(a.backups, folder_name(a.serial))
    m0 = os.path.join(unit, 'm0')

    step('the unit')
    ubi.check_unit_serial(a, remote, unit)
    rc, vols_text = remote(VOLUMES)
    vols = parse_volumes(vols_text)
    n, read_bytes = volume_named(vols, 'boot_b')
    room = volume_capacity(remote, n, read_bytes)
    dev = '/dev/ubi0_%d' % n
    note('boot_b is %s, %d bytes (%d bytes capacity)' % (dev, read_bytes, room))

    # On a TECHO5-only Dot 4, slot A can also boot TECHO5; if slot A is what booted, writing boot_b would
    # replace the inactive fallback slot instead of the running one (techo5-bootslot install handles A/B).
    check_booted_boot_slot(remote)

    # Brownie's rootfs ships mtd-utils-ubi (ubiupdatevol), not cmd/ubiblock. Check full paths first because
    # an ssh session's PATH may omit /usr/sbin or /sbin.
    writer = None
    for exe in ('/usr/sbin/ubiupdatevol', '/sbin/ubiupdatevol', '/usr/bin/ubiupdatevol', 'ubiupdatevol'):
        rc, out = remote('command -v %s >/dev/null 2>&1 && echo ok' % exe)
        if rc == 0 and 'ok' in out.split():
            writer = exe
            break
    if not writer:
        fail('no ubiupdatevol on the unit (it needs mtd-utils-ubi in the root filesystem); nothing was written')

    ubi.check_write_lock(remote)
    dry = getattr(a, 'dry_run', False)
    scratch = tempfile.mkdtemp(prefix='update-boot-dry-') if dry else None
    out_dir = scratch or unit  # a dry run writes its local files under a temp folder only
    cur, prev_local = ubi.read_current_boot_b(
        ssh, remote, tool, dev, read_bytes, out_dir, is_techo5_fit, 'tools/install-brownie.py')
    old_rd = ramdisk_of(tool, cur) or b''

    step('the new image')
    image = os.path.join(out_dir, 'builds', 'techo5-brownie-boot_b.img')
    os.makedirs(os.path.dirname(image), exist_ok=True)
    stock_boot = find_stock_boot(a, tool, unit, m0, repo_root)
    note('stock boot.img: %s' % stock_boot)

    # Confirm uboot_b exists and, when a local copy of the unit's uboot_b / techo5b loader is present,
    # verify the live volume still matches it.
    un, u_data = volume_named(vols, 'uboot_b')
    uboot_b = find_uboot_b(unit, m0, repo_root)
    if uboot_b:
        with open(uboot_b, 'rb') as f:
            uboot_bytes = f.read()
        if len(uboot_bytes) > u_data:
            uboot_bytes = tool.fit_image(uboot_bytes)
        rc, out = remote('head -c %d /dev/ubi0_%d | sha256sum' % (len(uboot_bytes), un))
        if len(uboot_bytes) > u_data or out.split()[:1] != [hashlib.sha256(uboot_bytes).hexdigest()]:
            fail('the unit\'s uboot_b volume is not the one in the backup (%s); nothing was written' % uboot_b)

    # Keep busybox.static, the SSH programs and the rescue libraries from the image the unit boots now so freshly fetched
    # Alpine inputs cannot break or replace the binaries and libraries the rescue already runs.
    kept_busybox, kept_libs, kept_lib_count = ubi.extract_current_rescue(old_rd, out_dir)
    if kept_busybox:
        note('busybox.static: the one in the image the unit boots now (%s)' % hash_file(kept_busybox)[:12])
    if kept_libs:
        note('rescue libraries and SSH programs: %d entries kept from the image the unit boots now' % kept_lib_count)

    # build-brownie-image.py builds the shell-only ramdisk by default (matching install-brownie.py);
    # Wi-Fi, SSH and DSP firmware remain in system_b's SquashFS payload, and no hwfixup module exists.
    cmd = [sys.executable, os.path.join(HERE, 'linux', 'build-brownie-image.py'), '--unit', unit,
           '--inputs', a.inputs, '--boot', stock_boot, '-o', image]
    if kept_busybox:
        cmd += ['--busybox-static', kept_busybox]
    if kept_libs:
        cmd += ['--keep-cpio', kept_libs]
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if r.returncode != 0:
        fail('building the image failed; nothing was written:\n%s' % r.stdout.decode('utf-8', 'replace').strip())
    with open(image, 'rb') as f:
        new = f.read()
    limit = tool.BOOT_VOLUME
    if not new or new[:4] != b'\xd0\x0d\xfe\xed' or not is_techo5_fit(tool, new):
        fail('%s is not a TECHO5 slot-B image; nothing was written' % image)
    if len(new) > room:
        fail('the new image is %d bytes; boot_b holds %d; nothing was written' % (len(new), room))
    if len(new) > limit:
        fail('the new image is %d bytes; U-Boot reads only %d of boot_b; nothing was written' % (len(new), limit))
    old_idx, new_idx = ramdisk_index(tool, cur), ramdisk_index(tool, new)
    new_rd = ramdisk_of(tool, new) or b''
    ubi.check_ramdisk_diff(a, old_idx, new_idx, old_rd, new_rd, dry)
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
        extra_notes = (
            'stock boot.img: %s' % stock_boot,
            'writer on unit: %s' % writer,
            'boot slot fallback: before the write, push techo5-bootslot to %s and run trial (slot b stays first with 3 tries, slot a as fallback)'
            % STAGE_BOOTSLOT,
        )
        if stage_path:
            extra_notes += ubi.stage_dry_notes(tar_info, stage_unit, reserve_prev=len(cur))
        ubi.finish_dry_run(
            a, cur, new, want, old_idx, new_idx,
            'limits: boot_b volume %d bytes, U-Boot reads %d bytes' % (room, limit),
            scratch,
            extra_notes=extra_notes,
        )
        return
    # Slot b goes on trial before the write, not after it: see put_slot_b_on_trial. If the write then
    # fails and the previous image is put back, the trial costs nothing: its first healthy boot marks b good.
    put_slot_b_on_trial(ssh, remote)
    ubi.lock_and_write(a, ssh, remote, dev, writer, cur, new, want, image, prev_local,
                       sync_after_write=True, quiet_done=True)
    if stage_path:
        ubi.stage_tarball(ssh, remote, tar_info, stage_unit, slotctl_bytes, recheck_room=True, boot_b_written=True)
    else:
        print('Done: boot_b holds the new image. The unit is not rebooted; the next boot uses it (the previous image is '
              '%s on the unit, %s here).' % (PREV, prev_local))
