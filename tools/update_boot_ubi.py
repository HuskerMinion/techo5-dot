"""Board-neutral UBI boot_b update helpers shared by Echo Dot 4th gen (brownie) and 5th gen (cannoli).

Both boards keep their TECHO5 boot FIT image in a UBI volume named boot_b on NAND and run from a root
filesystem slot under /store/techo5. Volume lookup, ramdisk inspection, the critical-file guard, locking,
staging, detached write + readback + restore and --forget-previous are identical; only the board's image
builder, backup layout, size limits and volume writer differ (update_boot_brownie.py, update_boot_cannoli.py).
"""
import hashlib
import json
import lzma
import os
import posixpath
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from techo5lib import fail, hash_file, note, step  # noqa: E402

STORE = '/store/techo5'
STAGE = '/run/techo5'
PREV = STORE + '/boot_b-prev.img'
NEXT = STAGE + '/boot_b-next.img'
RESULT = STAGE + '/boot_b-write.result'
LOCK = STAGE + '/boot_b-write.lock'
SCRIPT = STAGE + '/boot_b-write.sh'
MARGIN = 4 << 20

# First-update bridge (--stage): copies a release rootfs .tar.gz into the store's own mount
# (matching echod's tarballDir so staging is a rename, never a second copy) and stages it with
# this checkout's slotctl.
SLOT_MARGIN = 8 << 20
INCOMING_DIR = STORE + '/incoming'
INCOMING_TAR = INCOMING_DIR + '/techo5-stage.tar.gz'
INPLACE_TAR = STORE + '/inplace.tar.gz'
INPLACE_MARK = STORE + '/inplace.pending'
STAGE_SLOTCTL = STAGE + '/slotctl-stage'
SLOTCTL_SRC = os.path.join(HERE, 'linux', 'rootfs', 'usr', 'local', 'sbin', 'slotctl')
REQUIRED_ROOTFS = ('sbin/init', 'usr/local/bin/echod', 'etc/techo5/boot.sh', 'etc/inittab')

# Read-only probe of the store layout, booted slot and space on the unit (safe in --dry-run).
# Running-slot bytes sum apparent regular-file sizes (stat -c %s, not st_blocks): UBIFS reports
# st_blocks rounded up to 4 KiB uncompressed, which would credit more room than emptying the slot
# actually frees; the 10% overhead and SLOT_MARGIN in in_place_need cover UBIFS bookkeeping.
STAGE_PROBE = (
    'S=%(store)s; '
    '[ -e $S/.techo5-store ] && echo store=ok || echo store=missing; '
    '[ -e %(mark)s ] && echo pending=1 || echo pending=0; '
    '[ -e $S/slot-volumes ] && echo slot_volumes=1 || echo slot_volumes=0; '
    'b=$(cat /run/techo5/slot 2>/dev/null); echo booted=$b; '
    '[ -n "$b" ] && echo state=$(cat $S/slots/$b.state 2>/dev/null || echo none) || echo state=none; '
    'devof() { p=$1; while [ ! -e "$p" ] && [ "$p" != / ] && [ "$p" != . ]; do p=$(dirname "$p"); done; '
    'stat -c %%d "$p" 2>/dev/null; }; '
    'echo dev_store=$(devof $S); echo dev_a=$(devof $S/slots/a); echo dev_b=$(devof $S/slots/b); '
    'grep -q " $S/slots/a " /proc/mounts 2>/dev/null && echo mnt_a=1 || echo mnt_a=0; '
    'grep -q " $S/slots/b " /proc/mounts 2>/dev/null && echo mnt_b=1 || echo mnt_b=0; '
    'echo free_kb=$(df -Pk $S | tail -n 1 | awk \'{print $4}\'); '
    'echo prev_bytes=$(stat -c %%s %(prev)s 2>/dev/null || echo 0); '
    'if [ -n "$b" ] && [ -d "$S/slots/$b" ]; then '
    'echo running_bytes=$(find $S/slots/$b -xdev -type f -exec stat -c %%s {} + 2>/dev/null | '
    'awk \'{s+=$1} END {printf "%%.0f\\n", s}\'); else echo running_bytes=0; fi'
) % {'store': STORE, 'mark': INPLACE_MARK, 'prev': PREV}

VOLUMES = ('for d in /sys/class/ubi/ubi0_*; do [ -e $d/name ] && '
           'echo "${d##*/} $(cat $d/name) $(cat $d/data_bytes)"; done')
SERIAL = ("{ cat /proc/idme/serial || cat /proc/device-tree/idme/serial/value; } 2>/dev/null | tr -d '\\000\\r\\n'")

# What may differ between the ramdisk the unit boots and the new one: the init script, slotctl (the two
# this change is about) and the release label. Anything else changed or missing is refused.
MAY_DIFFER = ('init', 'usr/local/sbin/slotctl', 'etc/techo5-release', 'etc/techo5-version')

# What the rescue environment cannot lose or have swapped without losing its way back (Wi-Fi, SSH, the shell
# and the unit's own drivers): any change here is refused, whatever was accepted. A trailing / is a prefix;
# the bare directory entries count too. The C library and what the binaries below link against are named
# here as prefixes and also found from the current ramdisk itself (critical_deps: every DT_NEEDED of a
# critical binary, followed to the files that provide it).
CRITICAL = ('sbin/wpa_supplicant', 'usr/sbin/dropbear', 'usr/bin/dropbearkey', 'bin/busybox', 'bin/busybox.static',
            'lib/modules/', 'lib/firmware/', 'vendor/', 'etc/wpa_supplicant/')
# The libraries those programs load (the musl loader and libc, and what their ELF headers name: critical_deps).
# They must stay in the ramdisk, but a package update may change them (the dbus 1.16.6 pin did): a change goes in
# only through --accept-ramdisk-changes, whose digest covers the exact contents a --dry-run showed.
LIBRARIES = ('lib/ld-musl', 'lib/libc.musl', 'lib/libz', 'usr/lib/libutmps', 'usr/lib/libskarnet', 'lib/libutmps')
BINARIES = ('sbin/wpa_supplicant', 'usr/sbin/dropbear', 'usr/bin/dropbearkey', 'bin/busybox', 'bin/busybox.static')
LIBDIRS = ('lib/', 'usr/lib/', 'usr/local/lib/')


def parse_volumes(text):
    """'ubi0_N name bytes' lines into [(N, name, bytes)]."""
    out = []
    for line in text.splitlines():
        m = re.fullmatch(r'ubi0_(\d+) (\S+) (\d+)', line.strip())
        if m:
            out.append((int(m.group(1)), m.group(2), int(m.group(3))))
    return out


def volume_named(volumes, name):
    """(N, bytes) of the one volume called name; its number is only ever looked up, never assumed."""
    found = [(n, b) for n, nm, b in volumes if nm == name]
    if len(found) != 1:
        fail('the unit has %d volumes named %s; nothing was written' % (len(found), name))
    return found[0]


def cpio_files(data, wanted):
    """The contents of the named files in a newc cpio."""
    out, at = {}, 0
    while at + 110 <= len(data) and data[at:at + 6] == b'070701':
        f = [int(data[at + 6 + 8 * i:at + 14 + 8 * i], 16) for i in range(13)]
        size, namesize = f[6], f[11]
        name = data[at + 110:at + 110 + namesize - 1].decode('utf-8', 'replace')
        body = (at + 110 + namesize + 3) & ~3
        if name == 'TRAILER!!!':
            break
        if wanted is None or name in wanted:
            out[name] = data[body:body + size]
        at = (body + size + 3) & ~3
    return out


def cpio_index(data):
    """{name: '<mode octal>:<sha256 of the contents>'} for every entry of a newc cpio: a file turned into a
    link, or a changed mode, is a change."""
    out, at = {}, 0
    while at + 110 <= len(data) and data[at:at + 6] == b'070701':
        f = [int(data[at + 6 + 8 * i:at + 14 + 8 * i], 16) for i in range(13)]
        size, namesize = f[6], f[11]
        name = data[at + 110:at + 110 + namesize - 1].decode('utf-8', 'replace')
        body = (at + 110 + namesize + 3) & ~3
        if name == 'TRAILER!!!':
            break
        out[name] = '%06o:%s' % (f[1], hashlib.sha256(data[body:body + size]).hexdigest())
        at = (body + size + 3) & ~3
    return out


def cpio_entries(data):
    """{name: (mode, contents)} for every entry of a newc cpio (a symlink's contents are its target)."""
    out, at = {}, 0
    while at + 110 <= len(data) and data[at:at + 6] == b'070701':
        f = [int(data[at + 6 + 8 * i:at + 14 + 8 * i], 16) for i in range(13)]
        size, namesize = f[6], f[11]
        name = data[at + 110:at + 110 + namesize - 1].decode('utf-8', 'replace')
        body = (at + 110 + namesize + 3) & ~3
        if name == 'TRAILER!!!':
            break
        out[name] = (f[1], data[body:body + size])
        at = (body + size + 3) & ~3
    return out


def resolve_link(name, target):
    """Where a symlink at name points, as a ramdisk path (relative to its folder, or from the root)."""
    t = target.decode('utf-8', 'replace')
    return posixpath.normpath(t.lstrip('/') if t.startswith('/') else posixpath.join(posixpath.dirname(name), t))


def critical(name, extra=()):
    """A rescue program, driver, firmware or their folders: never changed, added or removed by this tool."""
    for c in CRITICAL:
        if c.endswith('/'):
            if name == c.rstrip('/') or name.startswith(c):
                return True
        elif name == c:
            return True
    return False


def library(name, extra=()):
    """A library the rescue programs load: kept, changed only by an accepted digest."""
    return name in extra or any(name.startswith(c) for c in LIBRARIES)


def elf_needed(data):
    """The DT_NEEDED names of a 32-bit little-endian ELF (the unit is ARM), or []."""
    try:
        if data[:4] != b'\x7fELF' or data[4] != 1 or data[5] != 1:
            return []
        phoff, = struct.unpack_from('<I', data, 28)
        phentsize, phnum = struct.unpack_from('<HH', data, 42)
        loads, dyn = [], None
        for i in range(phnum):
            t, off, vaddr, _, filesz, memsz = struct.unpack_from('<6I', data, phoff + i * phentsize)
            if t == 1:
                loads.append((vaddr, off, filesz))
            elif t == 2:
                dyn = (off, filesz)
        if not dyn:
            return []
        needed, strtab = [], None
        for at in range(dyn[0], dyn[0] + dyn[1], 8):
            tag, val = struct.unpack_from('<II', data, at)
            if tag == 0:
                break
            if tag == 1:
                needed.append(val)
            elif tag == 5:
                strtab = val
        if strtab is None:
            return []
        base = next((o + strtab - v for v, o, sz in loads if v <= strtab < v + sz), None)
        if base is None:
            return []
        out = []
        for n in needed:
            end = data.index(b'\0', base + n)
            out.append(data[base + n:end].decode('ascii', 'replace'))
        return out
    except (struct.error, ValueError, IndexError):
        return []


def critical_deps(ramdisk):
    """Names in a ramdisk that the critical binaries need to run, from their ELF headers, followed through
    the libraries' own DT_NEEDED. Empty when the ramdisk cannot be read."""
    if not ramdisk:
        return set()
    entries = cpio_entries(ramdisk)
    got, seen = set(), set()

    def follow(name):
        """The real file behind name, adding every link on the way to got; None on a loop or a dead link."""
        hops = 0
        while name in entries and entries[name][0] & 0o170000 == 0o120000:
            hops += 1
            if hops > 16:
                return None
            if name not in BINARIES:
                got.add(name)
            name = resolve_link(name, entries[name][1])
            if name in entries and name not in BINARIES:
                got.add(name)
        return name if name in entries else None

    todo = list(BINARIES)
    while todo:
        real = follow(todo.pop())
        if real is None or real in seen:
            continue
        seen.add(real)
        for lib in elf_needed(entries[real][1]):
            for d in LIBDIRS:
                if d + lib in entries:
                    got.add(d + lib)
                    todo.append(d + lib)
    return got


def line_name(line):
    kind, rest = line.split(': ', 1)
    return rest.rsplit(' ', 2 if kind == 'changed' else 1)[0] if kind in ('changed', 'added', 'missing') else rest


def ramdisk_problems(old, new):
    """What the new ramdisk lost, changed or added against the old one, beyond MAY_DIFFER: lines to print,
    with the full old and new contents hashes: 'changed: NAME OLD NEW', 'added: NAME NEW', 'missing: NAME OLD'."""
    out = []
    for name in sorted(old):
        if name not in new:
            out.append('missing: %s %s' % (name, old[name]))
        elif new[name] != old[name] and name not in MAY_DIFFER:
            out.append('changed: %s %s %s' % (name, old[name], new[name]))
    for name in sorted(set(new) - set(old)):
        if name not in MAY_DIFFER:
            out.append('added: %s %s' % (name, new[name]))
    return out


def short(line):
    """A line for people: the 64-hex hashes cut to 12."""
    return re.sub(r'([0-9a-f]{12})[0-9a-f]{52}', r'\1', line)


def split_problems(problems, extra=()):
    """(critical lines, other lines): the first always stop an update, the second only until accepted."""
    crit = [p for p in problems
            if critical(line_name(p)) or (p.startswith('missing: ') and library(line_name(p), extra))]
    return crit, [p for p in problems if p not in crit]


def changes_digest(lines):
    """A short name for exactly this list of other changes (full hashes), which --accept-ramdisk-changes must repeat."""
    return hashlib.sha256('\n'.join(sorted(lines)).encode()).hexdigest()[:12]


def ramdisk_of(tool, fit):
    """The decompressed ramdisk of a FIT, or None."""
    try:
        return lzma.decompress(tool.Fdt(fit).get('/images/ramdisk-1', 'data'))
    except Exception:
        return None


def ramdisk_index(tool, fit):
    return cpio_index(ramdisk_of(tool, fit) or b'')


def ramdisk_supports_inplace(ramdisk):
    """True when a ramdisk's init and slotctl both carry inplace-apply."""
    if not ramdisk:
        return False
    files = cpio_files(ramdisk, ('init', 'usr/local/sbin/slotctl'))
    return (b'inplace-apply' in files.get('init', b'')
            and b'inplace-apply' in files.get('usr/local/sbin/slotctl', b''))


def gzip_unpacked_size(path):
    """Unpacked size from a gzip file's 4-byte ISIZE trailer (mod 4 GiB), or 0 when not gzip.

    The gzip ISIZE trailer is modulo 4 GiB and covers only the last member, so an ISIZE smaller than
    the compressed file rejects multi-member and >4 GiB tarballs (any real rootfs compresses smaller
    than its tar size).
    """
    try:
        size = os.path.getsize(path)
        if size < 18:
            return 0
        with open(path, 'rb') as f:
            if f.read(2) != b'\x1f\x8b':
                return 0
            f.seek(size - 4)
            isize = struct.unpack('<I', f.read(4))[0]
    except OSError:
        return 0
    if isize < size:
        fail('%s reports an unpacked size (%d bytes) smaller than its compressed size (%d bytes): '
             'the gzip ISIZE trailer only covers the last member modulo 4 GiB, so multi-member or '
             '>4 GiB tarballs are not supported; nothing was written' % (path, isize, size))
    return isize


def in_place_need(unpacked):
    """Bytes an unpacked tree of this apparent size needs on UBIFS: tree + 10% overhead + margin."""
    return unpacked + unpacked // 10 + SLOT_MARGIN


def in_place_room(free, running, tarball, unpacked):
    """Why an in-place stage does not fit, or None when it fits (matches echod's inPlaceRoom)."""
    if free < tarball + SLOT_MARGIN:
        return ('%d bytes free in %s for the tarball of %d bytes (and %d to spare)'
                % (free, STORE, tarball, SLOT_MARGIN))
    left = free + running - tarball
    needed = in_place_need(unpacked)
    if left < needed:
        return ('the new root filesystem needs %d bytes once unpacked and the store has %d for it '
                'with the running slot emptied' % (needed, left))
    return None


def load_stage_slotctl():
    """Read this checkout's slotctl with LF line endings and confirm it supports inplace."""
    if not os.path.isfile(SLOTCTL_SRC):
        fail('missing %s in this checkout; nothing was written' % SLOTCTL_SRC)
    with open(SLOTCTL_SRC, 'rb') as f:
        data = f.read().replace(b'\r\n', b'\n')
    if b'cmd_inplace()' not in data or b'inplace-apply' not in data:
        fail('%s does not support in-place staging; nothing was written' % SLOTCTL_SRC)
    return data


def inspect_rootfs_tarball(path, board_prefix, board_name):
    """Check a release rootfs .tar.gz locally: gzip only, readable tar, matching board
    (etc/techo5-release), required TECHO5 Dot rootfs files, sizes and sha256."""
    if not os.path.isfile(path):
        fail('no rootfs tarball at %s; nothing was written' % path)
    if not path.endswith(('.gz', '.tgz')):
        fail('%s is not a gzip tarball (.tar.gz); nothing was written' % path)
    tar_size = os.path.getsize(path)
    unpacked = gzip_unpacked_size(path)
    if unpacked <= 0:
        fail('%s is not valid gzip data; nothing was written' % path)
    release = None
    found = set()
    try:
        with tarfile.open(path, 'r:gz') as t:
            for m in t:
                name = m.name[2:] if m.name.startswith('./') else m.name
                if name == 'etc/techo5-release' and m.isfile():
                    raw = t.extractfile(m).read(256).decode('utf-8', 'replace')
                    release = (raw.splitlines() or [''])[0].strip()
                if name in REQUIRED_ROOTFS:
                    found.add(name)
    except (tarfile.TarError, EOFError, OSError, zlib.error) as e:
        fail('%s is not a readable gzip tarball (%s); nothing was written' % (path, e))
    if release is None:
        fail('%s has no etc/techo5-release: not a TECHO5 root filesystem; nothing was written' % path)
    if release.split()[:1] != [board_prefix]:
        fail('%s is %r, not an %s root filesystem (expected etc/techo5-release starting with %s); '
             'nothing was written' % (path, release, board_name, board_prefix))
    missing = [f for f in REQUIRED_ROOTFS if f not in found]
    if missing:
        fail('%s is not a TECHO5 Dot rootfs (%s missing); nothing was written' % (path, ', '.join(missing)))
    return {
        'path': path,
        'release': release,
        'size': tar_size,
        'unpacked': unpacked,
        'sha256': hash_file(path),
    }


def check_stage_unit(remote, tar_info, reserve_prev=0):
    """Verify the unit's store is one volume (not TECHO5 only), has a good booted slot, has no
    pending in-place install, and has room for the tarball and unpacked tree."""
    rc, out = remote(STAGE_PROBE)
    if rc != 0 or not out:
        fail('could not inspect the store on the unit (%s); nothing was written' % (out or 'no output'))
    info = {}
    for line in out.splitlines():
        if '=' in line:
            k, v = line.split('=', 1)
            info[k.strip()] = v.strip()
    if info.get('store') != 'ok':
        fail('%s is not a TECHO5 store on the unit; nothing was written' % STORE)
    if info.get('pending') == '1':
        fail('an in-place install is already staged on the unit (%s exists; run slotctl inplace-cancel '
             'on the unit first to drop it); nothing was written' % INPLACE_MARK)
    if info.get('slot_volumes') == '1':
        fail('this unit has slot volumes (%s/slot-volumes, TECHO5 only): updates go A/B from Home '
             'Assistant, not in place; nothing was written' % STORE)
    ds, da, db = info.get('dev_store', ''), info.get('dev_a', ''), info.get('dev_b', '')
    ma, mb = info.get('mnt_a', ''), info.get('mnt_b', '')
    if not ds or da != ds or db != ds or ma != '0' or mb != '0':
        fail('the store and slots are not on one volume (a slot has a volume of its own, as on a '
             'TECHO5-only unit): updates go A/B from Home Assistant, not in place; nothing was written')
    booted = info.get('booted', '')
    if booted not in ('a', 'b'):
        fail('the unit is not booted from a root filesystem slot (booted=%r); nothing was written' % booted)
    state = info.get('state', '')
    if state != 'good':
        fail('slot %s is %s, not good: wait for a healthy boot (90 s up) before staging an in-place '
             'update; nothing was written' % (booted, state or 'unknown'))
    free_kb = info.get('free_kb', '')
    running_s = info.get('running_bytes', '')
    if not free_kb.isdigit() or not running_s.isdigit():
        fail('could not read store free space or running slot size (%s); nothing was written' % out)
    free_bytes = int(free_kb) * 1024
    running_bytes = int(running_s)
    prev_bytes = int(info['prev_bytes']) if info.get('prev_bytes', '').isdigit() else 0
    extra_prev = max(0, reserve_prev - prev_bytes)
    eff_free = free_bytes - extra_prev
    err = in_place_room(eff_free, running_bytes, tar_info['size'], tar_info['unpacked'])
    if err:
        if extra_prev > 0 and in_place_room(free_bytes, running_bytes, tar_info['size'], tar_info['unpacked']) is None:
            fail('%s (boot_b-prev.img takes %d bytes; update boot_b alone first, reboot, run '
                 '--forget-previous to free it, then run --stage with --stage-only); nothing was written'
                 % (err, extra_prev))
        if extra_prev == 0 and prev_bytes > 0 and in_place_room(
                free_bytes + prev_bytes, running_bytes, tar_info['size'], tar_info['unpacked']) is None:
            fail('%s (run --forget-previous to free the %d bytes boot_b-prev.img holds); nothing was written'
                 % (err, prev_bytes))
        fail('%s; nothing was written' % err)
    return {
        'booted': booted,
        'free': free_bytes,
        'eff_free': eff_free,
        'running': running_bytes,
        'prev_bytes': prev_bytes,
    }


def stage_dry_notes(tar_info, unit_info, reserve_prev=0):
    """Dry-run summary lines describing what --stage would do."""
    left = unit_info['eff_free'] + unit_info['running'] - tar_info['size']
    needed = in_place_need(tar_info['unpacked'])
    free_desc = ('%d bytes free (%d bytes after boot_b-prev.img)' % (unit_info['free'], unit_info['eff_free'])
                 if reserve_prev and unit_info['eff_free'] != unit_info['free']
                 else '%d bytes free' % unit_info['free'])
    return (
        'stage rootfs: %s (%s, %d bytes, %d bytes unpacked, sha256 %s)'
        % (tar_info['path'], tar_info['release'], tar_info['size'], tar_info['unpacked'], tar_info['sha256'][:12]),
        'store: one volume, slot %s (good), %s, running slot %d bytes (%d bytes available for %d bytes needed)'
        % (unit_info['booted'], free_desc, unit_info['running'], left, needed),
        'stage plan: copy to %s, push slotctl to %s, run inplace, verify %s'
        % (INCOMING_TAR, STAGE_SLOTCTL, INPLACE_MARK),
    )


def stage_tarball(ssh, remote, tar_info, unit_info, slotctl_bytes, recheck_room=False, boot_b_written=False):
    """Copy a verified release rootfs .tar.gz into the store, stage it with this checkout's slotctl,
    verify the marker, and clean up every temporary or partial file on failure."""
    tail = 'boot_b was updated, nothing was staged' if boot_b_written else 'nothing was staged'
    step('staging %s for in-place unpack at the next boot' % os.path.basename(tar_info['path']))
    if recheck_room:
        rc, out = remote("df -Pk %s | tail -n 1 | awk '{print $4}'" % STORE)
        if rc != 0 or not out.strip().isdigit():
            fail('could not read free space on %s (%s); %s' % (STORE, out.strip() or 'no output', tail))
        live_free = int(out.strip()) * 1024
        err = in_place_room(live_free, unit_info['running'], tar_info['size'], tar_info['unpacked'])
        if err:
            fail('%s; %s' % (err, tail))

    rc, out = remote('mkdir -p %s && rm -f %s' % (INCOMING_DIR, INCOMING_TAR))
    if rc != 0:
        fail('could not prepare %s on the unit (%s); %s' % (INCOMING_DIR, out or 'no output', tail))

    cleaned = False
    inplace_sent = False
    try:
        with open(tar_info['path'], 'rb') as f:
            r = subprocess.run(ssh + ['cat > %s' % INCOMING_TAR], stdin=f)
        if r.returncode != 0:
            remote('rm -f %s' % INCOMING_TAR)
            cleaned = True
            fail('copying %s to the unit failed; %s' % (os.path.basename(tar_info['path']), tail))

        rc, out = remote('sha256sum < %s' % INCOMING_TAR)
        if rc != 0 or out.split()[:1] != [tar_info['sha256']]:
            remote('rm -f %s' % INCOMING_TAR)
            cleaned = True
            fail('the copied tarball on the unit does not match sha256 %s (got %s); partial copy removed; %s'
                 % (tar_info['sha256'], (out.split()[:1] or ['none'])[0], tail))

        rc, out = remote('mkdir -p -m 700 %s' % STAGE)
        if rc != 0:
            remote('rm -f %s' % INCOMING_TAR)
            cleaned = True
            fail('could not prepare %s on the unit (%s); %s' % (STAGE, out or 'no output', tail))

        r = subprocess.run(ssh + ['cat > %s' % STAGE_SLOTCTL], input=slotctl_bytes)
        if r.returncode != 0:
            remote('rm -f %s %s' % (INCOMING_TAR, STAGE_SLOTCTL))
            cleaned = True
            fail('copying slotctl to the unit failed; %s' % tail)

        slotctl_sha = hashlib.sha256(slotctl_bytes).hexdigest()
        rc, out = remote('sha256sum < %s' % STAGE_SLOTCTL)
        if rc != 0 or out.split()[:1] != [slotctl_sha]:
            remote('rm -f %s %s' % (INCOMING_TAR, STAGE_SLOTCTL))
            cleaned = True
            fail('the copied slotctl on the unit does not match sha256 %s; %s' % (slotctl_sha, tail))

        rc, out = remote('chmod 700 %s' % STAGE_SLOTCTL)
        if rc != 0:
            remote('rm -f %s %s' % (INCOMING_TAR, STAGE_SLOTCTL))
            cleaned = True
            fail('could not make %s executable (%s); %s' % (STAGE_SLOTCTL, out or 'no output', tail))

        # Once `slotctl inplace` is sent, an interrupt or SSH drop may leave a valid staged update on
        # the unit: do not delete it, and tell the operator how to check or cancel it.
        inplace_sent = True
        rc, out = remote('%s -s %s inplace %s' % (STAGE_SLOTCTL, STORE, INCOMING_TAR))
        if rc == 255:
            fail('lost SSH connection during slotctl inplace (%s)' % (out or 'exit 255'))
        if rc != 0:
            rm_rc, _ = remote('rm -f %s %s %s %s.tmp %s' % (
                INCOMING_TAR, INPLACE_TAR, INPLACE_MARK, INPLACE_MARK, STAGE_SLOTCTL))
            if rm_rc == 0:
                cleaned = True
                fail('slotctl inplace failed (%s); %s' % (out or 'exit %d' % rc, tail))
            fail('slotctl inplace failed (%s); cleanup could not be confirmed' % (out or 'exit %d' % rc))
        if out:
            note(out)

        rc, mark_out = remote('cat %s 2>/dev/null; [ -f %s ] && echo tar=ok || echo tar=missing'
                              % (INPLACE_MARK, INPLACE_TAR))
        if rc != 0:
            fail('could not verify the in-place marker (%s) (%s)'
                 % (INPLACE_MARK, mark_out.replace('\n', '; ') or 'exit %d' % rc))
        mark = {}
        for line in mark_out.splitlines():
            if '=' in line:
                k, v = line.split('=', 1)
                mark[k.strip()] = v.strip()
        marker_ok = (mark.get('tar') == 'ok'
                     and mark.get('slot') == unit_info['booted']
                     and mark.get('sha256') == tar_info['sha256']
                     and mark.get('size') == str(tar_info['size']))
        if not marker_ok:
            rm_rc, _ = remote('rm -f %s %s %s %s.tmp %s' % (
                INCOMING_TAR, INPLACE_TAR, INPLACE_MARK, INPLACE_MARK, STAGE_SLOTCTL))
            if rm_rc == 0:
                cleaned = True
                fail('the in-place marker (%s) did not verify (%s); staged files removed; %s'
                     % (INPLACE_MARK, mark_out.replace('\n', '; ') or 'empty', tail))
            fail('the in-place marker (%s) did not verify (%s); cleanup could not be confirmed'
                 % (INPLACE_MARK, mark_out.replace('\n', '; ') or 'empty'))

        remote('rm -f %s' % STAGE_SLOTCTL)
        cleaned = True
    finally:
        if not cleaned:
            if inplace_sent:
                note('the update may be staged on the unit: check with `slotctl status` there, '
                     'and `slotctl inplace-cancel` drops it')
            else:
                remote('rm -f %s %s' % (INCOMING_TAR, STAGE_SLOTCTL))

    if boot_b_written:
        note('after the new release boots healthy, run --forget-previous to free %s (~12 MB) from the store' % PREV)
    print('Done: %s staged (%s, slot %s). Restart the Dot; it unpacks the new release at the next boot, '
          'then updates come from Home Assistant.'
          % (os.path.basename(tar_info['path']), tar_info['release'], unit_info['booted']))


def manifest_file(m0, volume, installer='install-cannoli.py', optional=False):
    """The backup file of a volume, from m0's ubi-sha256.txt, whose hash is checked.
    With optional=True, returns None if the manifest or a row for volume is absent (tampered or
    duplicate rows still fail)."""
    path = os.path.join(m0, 'ubi-sha256.txt')
    if not os.path.exists(path):
        if optional:
            return None
        fail('no backup manifest %s (the installer keeps one: python3 tools/%s)' % (path, installer))
    rows = []
    with open(path, encoding='utf-8') as f:
        for line in f:
            p = line.rstrip('\n').split('\t')
            if len(p) == 4 and p[1] == volume:
                rows.append(p)
    if not rows and optional:
        return None
    if len(rows) != 1:
        fail('the backup in %s has %d copies of %s (a changed one is kept beside the first, with a time stamp); '
             'sort out which is the unit\'s stock one first; nothing was written' % (m0, len(rows), volume))
    file = os.path.join(m0, rows[0][0] + '.bin')
    if not os.path.exists(file) or hash_file(file) != rows[0][3]:
        fail('%s does not match the manifest; nothing was written' % file)
    return file


def check_unit_serial(a, remote, unit):
    """Confirm the reachable unit's serial matches --serial so a backup is never mixed across units."""
    rc, out = remote(SERIAL)
    if rc != 0 or not out.strip():
        fail('could not read the unit\'s serial over SSH (%s); nothing was written' % (out or 'no output'))
    if out.strip().upper() != a.serial.upper():
        fail('%s is not %s: the backup in %s is another unit\'s; nothing was written' % (a.address, a.serial, unit))


def check_write_lock(remote):
    """Refuse to start while another boot_b write is running or its lock directory is still held."""
    rc, out = remote("ps w 2>/dev/null | grep -c '[b]oot_b-write.sh'; [ -d %s ] && echo held" % LOCK)
    if 'held' in out or out.split()[:1] not in (['0'],):
        fail('another boot_b write is running or its lock is held on the unit (%s, %s); do not start another or '
             'reboot until %s appears; nothing was written' % (LOCK, SCRIPT, RESULT))


def read_current_boot_b(ssh, remote, tool, dev, read_bytes, out_dir, is_techo5_fn, installer, keep_local=True):
    """Read and hash-verify the unit's current boot_b volume, keeping raw and FIT copies in out_dir."""
    step('the image the unit boots now')
    os.makedirs(out_dir, exist_ok=True)
    rc, out = remote('head -c %d %s | sha256sum' % (read_bytes, dev))
    have = out.split()[0] if out.split() else ''
    if rc != 0 or not re.fullmatch(r'[0-9a-f]{64}', have):
        fail('could not hash %s (%s); nothing was written' % (dev, out))
    whole = os.path.join(out_dir, 'boot_b-before-%s.bin' % have[:12])
    with open(whole, 'wb') as f:
        r = subprocess.run(ssh + ['head -c %d %s' % (read_bytes, dev)], stdout=f, stderr=subprocess.PIPE)
    if r.returncode != 0 or os.path.getsize(whole) != read_bytes or hash_file(whole) != have:
        fail('the copy of boot_b made here (%s) does not match what the unit hashed; nothing was written' % whole)
    with open(whole, 'rb') as f:
        cur = tool.fit_image(f.read())
    if cur[:4] != b'\xd0\x0d\xfe\xed' or not is_techo5_fn(tool, cur):
        fail('boot_b does not hold a TECHO5 image (TWRP or something else); nothing was written. '
             'The installer writes the first one (%s)' % installer)
    prev_local = os.path.join(out_dir, 'boot_b-prev.img')
    if keep_local:
        with open(prev_local, 'wb') as f:
            f.write(cur)
        note('kept on this computer: %s (sha256 %s)' % (prev_local, hashlib.sha256(cur).hexdigest()))
    return cur, prev_local


def check_ramdisk_diff(a, old_idx, new_idx, old_rd, new_rd, dry):
    """Enforce the critical-file guard and the --accept-ramdisk-changes digest against the old ramdisk."""
    extra = critical_deps(old_rd) | critical_deps(new_rd)
    crit, other = split_problems(ramdisk_problems(old_idx, new_idx), extra)
    if crit:
        fail('the new ramdisk loses or changes what the rescue environment needs (Wi-Fi, SSH, the shell, the '
             "unit's drivers); nothing was written:\n   " + '\n   '.join(short(l) for l in crit + other))
    if other:
        digest = changes_digest(other)
        listing = '\n   '.join(short(l) for l in other)
        if getattr(a, 'accept_ramdisk_changes', None) == digest:
            note('accepted ramdisk changes (%s):\n   %s' % (digest, listing))
        elif dry:
            note('ramdisk changes to accept with --accept-ramdisk-changes %s once checked:\n   %s' % (digest, listing))
        else:
            fail('the new ramdisk differs from the one the unit boots beyond init, slotctl and the release label; '
                 'check the list (a --dry-run prints it) and repeat it with --accept-ramdisk-changes %s; nothing '
                 'was written:\n   %s' % (digest, listing))


def finish_dry_run(a, cur, new, want, old_idx, new_idx, limits_note, scratch, extra_notes=()):
    """Print the dry-run summary and clean up the temporary folder unless --keep was asked for."""
    stock = [n for n in sorted(old_idx) if n in new_idx and old_idx[n] != new_idx[n] and n in MAY_DIFFER]
    step('dry run: nothing was written (unit or here)')
    note('old image %d bytes sha256 %s' % (len(cur), hashlib.sha256(cur).hexdigest()))
    note('new image %d bytes sha256 %s' % (len(new), want))
    note(limits_note)
    note('ramdisk files changed (allowed): %s' % (', '.join(stock) or 'none'))
    note('ramdisk files only in the new one: %s' % (', '.join(sorted(set(new_idx) - set(old_idx))) or 'none'))
    for line in extra_notes:
        note(line)
    if getattr(a, 'keep', False):
        note('kept: the new image and the copies are in %s' % scratch)
    else:
        shutil.rmtree(scratch, ignore_errors=True)
        note('(the temporary folder with the built image is removed; --keep keeps it)')


def lock_and_write(a, ssh, remote, dev, writer_cmd, cur, new, want, image, prev_local,
                   sync_after_write=False, quiet_done=False):
    """Acquire the unit's write lock, stage both images, run the detached UBI write and verify readback."""
    rc, out = remote('mkdir -p -m 700 %s; mkdir %s' % (STAGE, LOCK))
    if rc != 0:
        fail('the unit holds %s: another boot_b write is running (or was cut off); nothing was written' % LOCK)
    launched = []
    try:
        return _stage_and_write(a, ssh, remote, dev, writer_cmd, cur, new, want, image, prev_local, launched,
                                sync_after_write=sync_after_write, quiet_done=quiet_done)
    finally:
        if not launched:
            remote('rmdir %s' % LOCK)


def _stage_and_write(a, ssh, remote, dev, writer_cmd, cur, new, want, image, prev_local, launched,
                     sync_after_write=False, quiet_done=False):
    step('keeping the old image on the unit and staging the new one')
    rc, out = remote("df -Pk %s | tail -n 1 | awk '{print $4}'" % STORE)
    if rc != 0 or not out.strip().isdigit() or int(out.strip()) * 1024 < len(cur) + MARGIN:
        fail('the store has no room for a copy of the old image (%s KB free); nothing was written' % out.strip())
    with open(prev_local, 'rb') as f:
        if subprocess.run(ssh + ['cat > %s.tmp' % PREV], stdin=f).returncode != 0:
            remote('rm -f %s.tmp' % PREV)
            fail('sending the old image to the store failed; nothing was written')
    rc, out = remote('sha256sum < %s.tmp' % PREV)
    if rc != 0 or out.split()[:1] != [hashlib.sha256(cur).hexdigest()]:
        remote('rm -f %s.tmp' % PREV)
        fail('the old image in the store does not match; nothing was written')
    rc, out = remote('mv -f %s.tmp %s && sync' % (PREV, PREV))
    if rc != 0:
        remote('rm -f %s.tmp' % PREV)
        fail('moving the old image into place failed; nothing was written')
    rc, out = remote("mkdir -p -m 700 %s; df -Pk %s | tail -n 1 | awk '{print $4}'" % (STAGE, STAGE))
    if rc != 0 or not out.strip().isdigit() or int(out.strip()) * 1024 < len(new) + MARGIN:
        fail('%s has no room for the new image (%s KB free); nothing was written' % (STAGE, out.strip()))
    with open(image, 'rb') as f:
        if subprocess.run(ssh + ['cat > %s' % NEXT], stdin=f).returncode != 0:
            remote('rm -f %s' % NEXT)
            fail('sending the new image failed; nothing was written')
    rc, out = remote('sha256sum < %s' % NEXT)
    if rc != 0 or out.split()[:1] != [want]:
        remote('rm -f %s' % NEXT)
        fail('the new image on the unit differs from the one built here; nothing was written')

    step('writing boot_b')
    # A script on the unit, in a session of its own that a dropped connection does not end: write, read back
    # by sha256, and put the previous image back if the readback differs (and check that too).
    sync_line = 'sync\n' if sync_after_write else ''
    script = (
        'trap "" HUP INT TERM\n'
        'trap \'rmdir %(lock)s\' EXIT\n'
        'rm -f %(res)s\n'
        'rc=0\n'
        '%(w)s %(dev)s %(next)s || rc=1\n'
        '%(sync)s'
        'got=$(head -c %(n)d %(dev)s | sha256sum | cut -d" " -f1)\n'
        'if [ "$rc" = 0 ] && [ "$got" = %(want)s ]; then echo "ok $got" > %(res)s; rm -f %(next)s; exit 0; fi\n'
        '%(w)s %(dev)s %(prev)s\n'
        '%(sync)s'
        'back=$(head -c %(pn)d %(dev)s | sha256sum | cut -d" " -f1)\n'
        'if [ "$back" = %(pwant)s ]; then echo "restored: update rc $rc, read back $got, previous image put back" > %(res)s\n'
        'else echo "BROKEN: read back $got, and the previous image reads back $back" > %(res)s; fi\n'
        'exit 1\n') % {'lock': LOCK, 'res': RESULT, 'w': writer_cmd, 'dev': dev, 'next': NEXT, 'n': len(new),
                       'want': want, 'prev': PREV, 'pn': len(cur), 'pwant': hashlib.sha256(cur).hexdigest(),
                       'sync': sync_line}
    sh_path = SCRIPT
    if subprocess.run(ssh + ['cat > %s' % sh_path], input=script.encode()).returncode != 0:
        remote('rm -f %s' % sh_path)
        fail('could not send the write script; nothing was written')
    launched.append(1)
    # The old answer must be gone before polling, or an earlier run's answer could be read as this one's.
    # Only the script goes to the background: 'a && b &' would background the remove too (so it could
    # land after a poll, and ssh would wait on the list's open output), and its exit code says nothing.
    rc, _ = remote('rm -f %s || exit 1; nohup setsid sh %s >/dev/null 2>&1 </dev/null &' % (RESULT, sh_path))
    if rc != 0:
        fail('could not start the write script on the unit (ssh exit %d); check that %s is not held and %s is '
             'not there, then run this tool again; the previous image is %s here' % (rc, LOCK, RESULT, prev_local))
    result = ''
    deadline = time.time() + 180
    while time.time() < deadline:
        rc, out = remote('cat %s 2>/dev/null' % RESULT)
        if rc == 0 and out.strip():
            result = out.strip()
            break
        time.sleep(3)
    if not result:
        fail('no answer from the unit within 3 minutes: the write may STILL BE RUNNING and the lock %s is held. Do not rerun '
             'this tool or reboot until %s appears on the unit (cat it); the previous image is %s there and %s here.'
             % (LOCK, RESULT, PREV, prev_local))
    remote('rm -f %s' % sh_path)
    if result != 'ok ' + want:
        fail('boot_b was NOT updated cleanly: %s\n   Do not reboot until this is sorted out. The previous image is at %s '
             'on the unit and %s here; the volume is %s.' % (result or 'no answer from the unit within 3 minutes',
                                                             PREV, prev_local, dev))
    note('written and read back, sha256 %s' % want)
    # What --forget-previous checks later: this image is what boot_b holds, written at this unit time.
    rc, now = remote('date +%s')
    with open(os.path.join(os.path.dirname(prev_local), 'boot_b-written.json'), 'w') as f:
        json.dump({'sha256': want, 'bytes': len(new), 'unit_time': int(now) if now.isdigit() else 0}, f)
    if quiet_done:
        note('boot_b holds the new image (the previous image is %s on the unit, %s here)' % (PREV, prev_local))
    else:
        print('Done: boot_b holds the new image. The unit is not rebooted; the next boot uses it (the previous image is '
              '%s on the unit, %s here).' % (PREV, prev_local))


def forget_previous(a, remote, check_boot_slot=None):
    """Removes boot_b-prev.img from the unit's store, once the unit has booted the image update() wrote:
    boot_b still reads back as what was written, the unit has rebooted since (its boot time is after the
    write, by its own clock), the slot it booted is good (committed after 90 s up) and any board-specific
    boot-slot check passes. Nothing else is removed."""
    rec = os.path.join(a.backups, a.serial, 'boot_b-written.json')
    if not os.path.exists(rec):
        fail('no record of a boot_b write for %s at %s; nothing was removed' % (a.serial, rec))
    with open(rec) as f:
        r = json.load(f)
    if isinstance(r.get('unit_time'), bool) or not isinstance(r.get('unit_time'), int) or r['unit_time'] <= 0:
        fail('the record %s has no usable write time; the previous image stays' % rec)
    if getattr(a, 'dry_run', False):
        fail('--forget-previous removes a file and cannot be a dry run; nothing was removed')
    rc, out = remote(SERIAL)
    if out.strip().upper() != a.serial.upper():
        fail('%s is not %s; nothing was removed' % (a.address, a.serial))
    if check_boot_slot is not None:
        check_boot_slot(remote)
    rc, vols = remote(VOLUMES)
    n, room = volume_named(parse_volumes(vols), 'boot_b')
    rc, out = remote('head -c %d /dev/ubi0_%d | sha256sum' % (r['bytes'], n))
    if out.split()[:1] != [r['sha256']]:
        fail('boot_b does not hold the image written (sha256 %s); the previous image stays' % r['sha256'])
    rc, out = remote("echo $(date +%s) $(cut -d. -f1 /proc/uptime); /usr/local/sbin/slotctl -s /store/techo5 status")
    first = out.splitlines()[0].split() if out else []
    if len(first) != 2 or not all(x.isdigit() for x in first) or int(first[0]) - int(first[1]) <= r['unit_time']:
        fail('the unit has not rebooted since boot_b was written; the previous image stays')
    m = re.search(r'^booted: (\w)$', out, re.M)
    if not m or not re.search(r'^slot %s: good\b' % m.group(1), out, re.M):
        fail('the booted slot is not good yet (it commits after 90 s up); the previous image stays')
    rc, _ = remote('rm -f %s' % PREV)
    if rc != 0:
        fail('could not remove %s from the unit (ssh exit %d); nothing else was changed' % (PREV, rc))
    note('removed %s from the unit; the copy on this computer stays' % PREV)
