"""Board-neutral UBI boot_b update helpers shared by Echo Dot 4th gen (brownie) and 5th gen (cannoli).

Both boards keep their TECHO5 boot FIT image in a UBI volume named boot_b on NAND and run from a root
filesystem slot under /store/techo5. Volume lookup, ramdisk inspection, the critical-file guard, locking,
staging, detached write + readback + restore and --forget-previous are identical; only the board's image
builder, backup layout, size limits and volume writer differ (update_boot_brownie.py, update_boot_cannoli.py).
"""
import hashlib
import secrets
import json
import lzma
import os
import posixpath
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tarfile
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from techo5lib import fail, folder_name, hash_file, note, step  # noqa: E402

STORE = '/store/techo5'
STAGE = '/run/techo5'
PREV = STORE + '/boot_b-prev.img'
NEXT = STAGE + '/boot_b-next.img'
RESULT = STAGE + '/boot_b-write.result'
LOCK = STAGE + '/boot_b-write.lock'
# Design U10: a move to Linux 6.18 holds the update lock and writes the gate file first. This tool refuses
# while the gate is there, and the detached write script takes the update lock (bounded wait) before it
# writes, then looks at the gate again. Order everywhere: update lock first (every store write, and the
# taking of LOCK, runs behind locked()), then LOCK (the boot_b write lock).
GATE = STORE + '/migrating-618'
UPDATE_LOCK = STORE + '/.update.lock'
LOCK_WAIT = 30
# Every step that writes into the store (the saved old image, the incoming tarball) runs behind this prefix: the
# update lock first (bounded wait, flock -n loop: busybox flock has no -w), then the gate looked at again under it.
# Nothing persistent is written without both. The private write lock (LOCK) comes after.
LOCKED = ('refuse() { echo "REFUSED: $1; nothing was written" >&2; exit 1; }; '
          '( umask 077; : >> %(ul)s ) || refuse "cannot create the update lock"; exec 7>> %(ul)s; t=0; '
          'while ! flock -x -n 7; do t=$((t+1)); [ $t -le %(w)d ] || '
          'refuse "the update lock is held by another update or flock is missing"; sleep 1; done; '
          '{ [ -e %(g)s ] || [ -L %(g)s ]; } && refuse "a move to Linux 6.18 is in progress (migrating-618)"; '
          % {'ul': UPDATE_LOCK, 'w': LOCK_WAIT, 'g': GATE})


def locked(cmd):
    """cmd, run on the unit with the update lock held and the gate clear."""
    return LOCKED + cmd


STAGE_RX = r'^techo5-stage(\.[0-9]+\.[0-9a-f]{12})?\.tar\.gz$'


def stage_name():
    """This attempt's own incoming tarball name. It must end in .tar.gz: slotctl inplace takes only .gz/.tgz."""
    return '%s.%d.%s.tar.gz' % (INCOMING_TAR[:-len('.tar.gz')], os.getpid(), secrets.token_hex(6))


def refusal(r, default):
    """The unit's REFUSED reason from a finished ssh run (its stderr), else default."""
    err = (getattr(r, 'stderr', b'') or b'')
    err = err.decode('utf-8', 'replace') if isinstance(err, bytes) else str(err)
    for line in err.splitlines():
        if line.startswith('REFUSED:'):
            return line
    return default


STALE_MIN = 60
_SWEEP = (": t5sweep; now=$(date +%%s); for f in %(dir)s/*; do [ -f \"$f\" ] || continue; "
          "[ \"$f\" = %(own)s ] && continue; "
          "echo \"${f##*/}\" | grep -Eq '%(rx)s' || continue; "
          "m=$(stat -c %%Y \"$f\" 2>/dev/null) || continue; "
          "[ $((now - m)) -gt %(secs)d ] && rm -f \"$f\"; done; true")


def sweep_stale(remote, directory, regex, own):
    """Remove attempt files left by cut-off or failed runs: names matching regex exactly and older than STALE_MIN
    minutes, never the current attempt's own file. Under the update lock with the gate looked at again; if that
    refuses, the sweep is skipped and the update goes on. mtimes by stat -c %Y and date +%s (busybox has both)."""
    cmd = _SWEEP % {'dir': directory, 'own': own, 'rx': regex, 'secs': STALE_MIN * 60}
    rc, out = remote(locked(cmd))
    if rc != 0:
        note('stale staging files in %s were not swept: %s' % (directory, out.strip() or 'exit %d' % rc))
        return False
    return True


def cleanup(remote, paths):
    """Remove files THIS attempt wrote into the store (never slotctl's staged inplace files), under the update
    lock with the gate looked at again. If the lock or gate refuses, nothing is removed and the files are named.
    Returns True when removed."""
    rc, out = remote(locked('rm -f %s' % ' '.join(paths)))
    if rc != 0:
        warn = 'left in place on the unit (%s): %s' % (', '.join(paths), out.strip() or 'exit %d' % rc)
        note(warn)
        return False
    return True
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
BOOTED_SLOT_FILE = STAGE + '/slot'
PROC_MOUNTS = '/proc/mounts'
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
    '{ [ -e %(mark)s ] || [ -L %(mark)s ]; } && echo pending=1 || echo pending=0; '
    '{ [ -e $S/slot-volumes ] || [ -L $S/slot-volumes ]; } && echo slot_volumes=1 || echo slot_volumes=0; '
    'b=$(cat /run/techo5/slot 2>/dev/null); echo booted=$b; '
    'a=$(cat $S/active 2>/dev/null); echo active=$a; '
    '[ -n "$b" ] && echo state=$(cat $S/slots/$b.state 2>/dev/null || echo none) || echo state=none; '
    't=; [ "$b" = a ] && t=b; [ "$b" = b ] && t=a; echo spare=$t; '
    '[ -n "$t" ] && echo spare_state=$(cat $S/slots/$t.state 2>/dev/null || echo none) || echo spare_state=none; '
    'devof() { p=$1; while [ ! -e "$p" ] && [ "$p" != / ] && [ "$p" != . ]; do p=$(dirname "$p"); done; '
    'stat -c %%d "$p" 2>/dev/null; }; '
    'echo dev_store=$(devof $S); echo dev_a=$(devof $S/slots/a); echo dev_b=$(devof $S/slots/b); '
    'grep -q " $S/slots/a " /proc/mounts 2>/dev/null && echo mnt_a=1 || echo mnt_a=0; '
    'grep -q " $S/slots/b " /proc/mounts 2>/dev/null && echo mnt_b=1 || echo mnt_b=0; '
    'echo free_kb=$(df -Pk $S | tail -n 1 | awk \'{print $4}\'); '
    'echo prev_bytes=$(stat -c %%s %(prev)s 2>/dev/null || echo 0); '
    'if [ -n "$b" ] && [ -d "$S/slots/$b" ]; then '
    'echo running_bytes=$(find $S/slots/$b -xdev -type f -exec stat -c \'%%i %%s\' {} + 2>/dev/null | '
    'awk \'!seen[$1]++ {s+=$2} END {printf "%%.0f\\n", s}\'); else echo running_bytes=0; fi; '
    'if [ -n "$t" ] && [ -d "$S/slots/$t" ]; then '
    'echo spare_bytes=$(find $S/slots/$t -xdev -type f -exec stat -c %%s {} + 2>/dev/null | '
    'awk \'{s+=$1} END {printf "%%.0f\\n", s}\'); else echo spare_bytes=0; fi; '
    # Files the spare slot shares with the running one by inode (a slot built by a delta update): emptying
    # the running slot frees none of them, so an in-place update needs the spare slot empty.
    # A find or stat that fails, or output that is not inode numbers, prints "?", never 0: a scan that
    # failed is not "nothing shared" (_probe_stage_unit refuses on it).
    'if [ -n "$b" ] && [ -n "$t" ] && [ -d "$S/slots/$b" ] && [ -d "$S/slots/$t" ]; then '
    'if _r=$(find $S/slots/$b -xdev -type f -exec stat -c \'r %%i\' {} + 2>/dev/null) && '
    '_s=$(find $S/slots/$t -xdev -type f -exec stat -c \'s %%i\' {} + 2>/dev/null); then '
    'echo shared_files=$(printf \'%%s\\n%%s\\n\' "$_r" "$_s" | awk \'NF == 0 { next } '
    '!/^[rs] [0-9]+$/ { bad = 1; next } $1 == "r" { r[$2] = 1; next } ($2 in r) && !s[$2]++ { n++ } '
    'END { if (bad) print "?"; else printf "%%d\\n", n + 0 }\'); '
    'else echo "shared_files=?"; fi; '
    'else echo shared_files=0; fi'
) % {'store': STORE, 'mark': INPLACE_MARK, 'prev': PREV}

VOLUMES = ('for d in /sys/class/ubi/ubi0_*; do [ -e $d/name ] && '
           'echo "${d##*/} $(cat $d/name) $(cat $d/data_bytes)"; done')
SERIAL = ("{ cat /proc/idme/serial || cat /proc/device-tree/idme/serial/value; } 2>/dev/null | tr -d '\\000\\r\\n'")

# What may differ between the ramdisk the unit boots and the new one: the init script, slotctl (the two
# this change is about) and the release label. Anything else changed or missing is refused.
MAY_DIFFER = ('init', 'usr/local/sbin/slotctl', 'etc/techo5-release', 'etc/techo5-version')

# Alpine's own notes about a package, which boot images built up to v1.0.116 carried in / with the leading
# dot gone (mkimage.py, #200). Nothing reads them, so an image without them is no change to accept.
PACKAGE_NOTES = re.compile(r'PKGINFO|SIGN\.(RSA|DSA)[^/]*|(pre|post)-(install|upgrade|deinstall)|trigger')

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


def _elf_dyn_strings(data):
    """(DT_NEEDED list, DT_SONAME or None) of a 32-bit little-endian ELF (the unit is ARM)."""
    try:
        if data[:4] != b'\x7fELF' or data[4] != 1 or data[5] != 1:
            return [], None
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
            return [], None
        needed, soname_off, strtab = [], None, None
        for at in range(dyn[0], dyn[0] + dyn[1], 8):
            tag, val = struct.unpack_from('<II', data, at)
            if tag == 0:
                break
            if tag == 1:
                needed.append(val)
            elif tag == 5:
                strtab = val
            elif tag == 14:
                soname_off = val
        if strtab is None:
            return [], None
        base = next((o + strtab - v for v, o, sz in loads if v <= strtab < v + sz), None)
        if base is None:
            return [], None

        def read_str(off):
            end = data.index(b'\0', base + off)
            return data[base + off:end].decode('ascii', 'replace')

        soname = read_str(soname_off) if soname_off is not None else None
        return [read_str(n) for n in needed], soname
    except (struct.error, ValueError, IndexError):
        return [], None


def elf_needed(data):
    """The DT_NEEDED names of a 32-bit little-endian ELF (the unit is ARM), or []."""
    return _elf_dyn_strings(data)[0]


def elf_soname(data):
    """The DT_SONAME of a 32-bit little-endian ELF (the unit is ARM), or None."""
    return _elf_dyn_strings(data)[1]


def write_cpio(entries):
    """Build a newc cpio archive from an iterable of (name, mode, body_bytes)."""
    out = bytearray()
    ino = 1
    for name, mode, body in entries:
        nameb = name.encode('utf-8') + b'\0'
        hdr = b'070701' + b''.join(
            b'%08X' % v for v in (
                ino, mode, 0, 0, 1, 0, len(body), 0, 0, 0, 0, len(nameb), 0,
            )
        )
        ino += 1
        out += hdr + nameb
        if len(out) % 4:
            out += b'\0' * (4 - len(out) % 4)
        out += body
        if len(out) % 4:
            out += b'\0' * (4 - len(out) % 4)
    trailer = b'TRAILER!!!\0'
    out += b'070701' + b''.join(
        b'%08X' % v for v in (ino, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(trailer), 0)
    ) + trailer
    if len(out) % 4:
        out += b'\0' * (4 - len(out) % 4)
    return bytes(out)


# The rescue's SSH programs: kept from the unit's own image with the libraries below. They come from an Alpine
# package, and a build with a newer one would change them, which CRITICAL refuses (dropbear 2026.95 did).
KEPT_PROGRAMS = ('usr/sbin/dropbear', 'usr/bin/dropbearkey')


def extract_current_rescue(old_rd, out_dir):
    """Extract bin/busybox.static, the SSH programs (KEPT_PROGRAMS) and the libraries critical_deps() finds
    from the unit's current boot_b ramdisk into out_dir, returning (busybox_path_or_None,
    kept_cpio_path_or_None, count of entries kept)."""
    if not old_rd:
        return None, None, 0
    entries = cpio_entries(old_rd)
    busybox_path = None
    bb = entries.get('bin/busybox.static')
    if bb and (bb[0] & 0o170000) == 0o100000 and bb[1]:
        busybox_path = os.path.join(out_dir, 'busybox.static.from-boot_b')
        with open(busybox_path, 'wb') as f:
            f.write(bb[1])
        os.chmod(busybox_path, 0o755)
    deps = critical_deps(old_rd)
    lib_items = []
    for name in sorted(deps | set(KEPT_PROGRAMS)):
        if name not in KEPT_PROGRAMS and (not name.startswith(LIBDIRS) or critical(name)):
            continue
        ent = entries.get(name)
        if not ent:
            continue
        ftype = ent[0] & 0o170000
        if ftype in (0o100000, 0o120000):
            lib_items.append((name, ent[0], ent[1]))
    libs_cpio = None
    if lib_items:
        libs_cpio = os.path.join(out_dir, 'libs.from-boot_b.cpio')
        with open(libs_cpio, 'wb') as f:
            f.write(write_cpio(lib_items))
    return busybox_path, libs_cpio, len(lib_items)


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
    """What the new ramdisk lost, changed or added against the old one, beyond MAY_DIFFER
    and lost PACKAGE_NOTES: lines to print, with the full old and new contents hashes: 'changed: NAME OLD NEW', 'added: NAME NEW', 'missing: NAME OLD'."""
    out = []
    for name in sorted(old):
        if name not in new:
            if not PACKAGE_NOTES.fullmatch(name):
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


def _follow_in(entries, name):
    """Resolve symlinks starting at name inside a cpio_entries dict.
    Returns (final_name, chain_set) if final_name is a regular file in entries, else (None, set())."""
    if name not in entries:
        return None, set()
    chain = {name}
    cur = name
    hops = 0
    while cur in entries and (entries[cur][0] & 0o170000) == 0o120000:
        hops += 1
        if hops > 16:
            return None, set()
        cur = resolve_link(cur, entries[cur][1])
        if cur not in entries:
            return None, set()
        chain.add(cur)
    if (entries[cur][0] & 0o170000) != 0o100000:
        return None, set()
    return cur, chain


def _resolve_lib_in(entries, soname, preferred=None):
    """Find the regular library file backing soname in LIBDIRS of entries, preferring preferred path."""
    candidates = []
    if preferred:
        candidates.append(preferred)
    for d in LIBDIRS:
        p = d + soname
        if p not in candidates:
            candidates.append(p)
    for p in candidates:
        final, _ = _follow_in(entries, p)
        if final and final.startswith(LIBDIRS):
            return final
    return None


def _all_needed_present(entries, start_file):
    """True when every transitive DT_NEEDED of start_file resolves to a regular file in LIBDIRS."""
    todo = [start_file]
    seen = set()
    while todo:
        cur = todo.pop()
        if cur in seen:
            continue
        seen.add(cur)
        for lib in elf_needed(entries[cur][1]):
            dep = _resolve_lib_in(entries, lib)
            if dep is None:
                return False
            if dep not in seen:
                todo.append(dep)
    return True


def _critical_direct_needed(entries):
    """Set of DT_NEEDED basenames referenced by BINARIES and their transitive libraries in entries."""
    needed = set()
    todo = []
    seen = set()
    for b in BINARIES:
        final, _ = _follow_in(entries, b)
        if final:
            todo.append(final)
    while todo:
        cur = todo.pop()
        if cur in seen:
            continue
        seen.add(cur)
        for lib in elf_needed(entries[cur][1]):
            needed.add(lib)
            dep = _resolve_lib_in(entries, lib)
            if dep and dep not in seen:
                todo.append(dep)
    return needed


def replaced_libraries(old_ramdisk, new_ramdisk):
    """Library entries missing from new_ramdisk that are replaced by another file providing the
    same soname in new_ramdisk (e.g. libdbus-1.so.3.38.3 -> libdbus-1.so.3.38.5 behind
    libdbus-1.so.3). Returns a set of entry names from old_ramdisk safe to treat as an accepted
    change rather than a critical loss."""
    if not old_ramdisk or not new_ramdisk:
        return set()
    old_e = cpio_entries(old_ramdisk)
    new_e = cpio_entries(new_ramdisk)
    missing = set(old_e) - set(new_e)
    if not missing:
        return set()

    providers = {}
    for name, (mode, _) in old_e.items():
        if not name.startswith(LIBDIRS) or (mode & 0o170000) != 0o120000:
            continue
        final, chain = _follow_in(old_e, name)
        if not final or not final.startswith(LIBDIRS):
            continue
        for member in chain:
            if member != name and member.startswith(LIBDIRS):
                providers.setdefault(member, []).append((name, final))

    direct_needed = _critical_direct_needed(old_e) | _critical_direct_needed(new_e)
    replaced = set()
    for member in missing:
        if not member.startswith(LIBDIRS) or critical(member):
            continue
        if member.startswith('lib/ld-musl'):
            continue
        base = posixpath.basename(member)
        if base in direct_needed and _resolve_lib_in(new_e, base) is None:
            continue
        for sym_path, old_final in providers.get(member, ()):
            soname = posixpath.basename(sym_path)
            new_final = _resolve_lib_in(new_e, soname, preferred=sym_path)
            if not new_final:
                continue
            old_body = old_e[old_final][1]
            new_body = new_e[new_final][1]
            if not new_body:
                continue
            if old_body[:4] == b'\x7fELF':
                if len(new_body) < 6 or new_body[:4] != b'\x7fELF' or new_body[4] != 1 or new_body[5] != 1:
                    continue
                old_so = elf_soname(old_body)
                new_so = elf_soname(new_body)
                if old_so is not None:
                    if new_so != old_so:
                        continue
                elif new_so is not None and new_so != soname:
                    continue
                if not _all_needed_present(new_e, new_final):
                    continue
            replaced.add(member)
            break
    return replaced


def split_problems(problems, extra=(), replaced=(), may_add=()):
    """(critical lines, other lines): the first always stop an update, the second only until accepted.
    may_add names critical files that may be added (never changed or removed), as other lines."""
    crit = [p for p in problems
            if (critical(line_name(p)) and not (p.startswith('added: ') and line_name(p) in may_add))
            or (p.startswith('missing: ') and library(line_name(p), extra) and line_name(p) not in replaced)]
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


def _probe_stage_unit(remote, tail='nothing was written'):
    """Run STAGE_PROBE on the unit and verify store layout, booted slot and space readings."""
    rc, out = remote(STAGE_PROBE)
    if rc != 0 or not out:
        fail('could not inspect the store on the unit (%s); %s' % (out or 'no output', tail))
    info = {}
    for line in out.splitlines():
        if '=' in line:
            k, v = line.split('=', 1)
            info[k.strip()] = v.strip()
    if info.get('store') != 'ok':
        fail('%s is not a TECHO5 store on the unit; %s' % (STORE, tail))
    if info.get('pending') == '1':
        fail('an in-place install is already staged on the unit (%s exists; run slotctl inplace-cancel '
             'on the unit first to drop it); %s' % (INPLACE_MARK, tail))
    if info.get('slot_volumes') == '1':
        fail('this unit has slot volumes (%s/slot-volumes, TECHO5 only): updates go A/B from Home '
             'Assistant, not in place; %s' % (STORE, tail))
    ds, da, db = info.get('dev_store', ''), info.get('dev_a', ''), info.get('dev_b', '')
    ma, mb = info.get('mnt_a', ''), info.get('mnt_b', '')
    if not ds or da != ds or db != ds or ma != '0' or mb != '0':
        fail('the store and slots are not on one volume (a slot has a volume of its own, as on a '
             'TECHO5-only unit): updates go A/B from Home Assistant, not in place; %s' % tail)
    booted = info.get('booted', '')
    if booted not in ('a', 'b'):
        fail('the unit is not booted from a root filesystem slot (booted=%r); %s' % (booted, tail))
    state = info.get('state', '')
    if state != 'good':
        fail('slot %s is %s, not good: wait for a healthy boot (90 s up) before staging an in-place '
             'update; %s' % (booted, state or 'unknown', tail))
    free_kb = info.get('free_kb', '')
    running_s = info.get('running_bytes', '')
    if not free_kb.isdigit() or not running_s.isdigit():
        fail('could not read store free space or running slot size (%s); %s' % (out, tail))
    active = info.get('active', '')
    spare = info.get('spare', '')
    if spare not in ('a', 'b'):
        spare = 'b' if booted == 'a' else 'a'
    spare_state = info.get('spare_state', '')
    spare_bytes = int(info['spare_bytes']) if info.get('spare_bytes', '').isdigit() else 0
    shared_s = info.get('shared_files', '')
    if not shared_s.isdigit():
        fail('could not tell whether the spare slot shares files with the running one (%s); %s' % (out, tail))
    return {
        'shared': int(shared_s),
        'booted': booted,
        'active': active,
        'spare': spare,
        'spare_state': spare_state,
        'spare_bytes': spare_bytes,
        'free': int(free_kb) * 1024,
        'running': int(running_s),
        'prev_bytes': int(info['prev_bytes']) if info.get('prev_bytes', '').isdigit() else 0,
    }


# POSIX/BusyBox awk mount-table check for remove_spare_slot: decodes /proc/mounts octal escapes
# (\040 space, \011 tab, \012 newline, \134 backslash, etc.) in a single left-to-right pass and
# exits 10 if any mount target equals T5_ROOT or is a descendant under T5_ROOT + "/". Exits 11
# on any read error, malformed line or empty mount table (fail closed); exits 0 only when the
# mount table was read cleanly and no matching mount was found.
_MOUNT_CHECK_AWK = (
    'BEGIN { '
    'root = ENVIRON["T5_ROOT"]; mf = ENVIRON["T5_MOUNTS"]; '
    'gsub("/+", "/", root); '
    'while (length(root) > 1 && substr(root, length(root), 1) == "/") '
    'root = substr(root, 1, length(root) - 1); '
    'if (root == "" || root == "/") exit 11; '
    'seen = 0; '
    'while ((rc = (getline line < mf)) > 0) { '
    'n = split(line, f, " "); if (n < 2) { close(mf); exit 11; } '
    'seen++; raw = f[2]; mp = ""; i = 1; L = length(raw); '
    'while (i <= L) { '
    'c = substr(raw, i, 1); '
    'if (c == "\\\\" && i + 3 <= L) { '
    'o = substr(raw, i + 1, 3); '
    'if (o ~ /^[0-3][0-7][0-7]$/) { '
    'v = substr(o, 1, 1) * 64 + substr(o, 2, 1) * 8 + substr(o, 3, 1); '
    'if (v == 0) { close(mf); exit 11; } '
    'mp = mp sprintf("%c", v); i += 4; continue; '
    '} '
    '} '
    'mp = mp c; i++; '
    '} '
    'gsub("/+", "/", mp); '
    'while (length(mp) > 1 && substr(mp, length(mp), 1) == "/") '
    'mp = substr(mp, 1, length(mp) - 1); '
    'if (mp == root || substr(mp, 1, length(root) + 1) == root "/") { '
    'print raw; close(mf); exit 10; '
    '} '
    '} '
    'if (rc < 0) exit 11; '
    'close(mf); '
    'if (seen == 0) exit 11; '
    'exit 0; '
    '}'
)


def _remove_spare_slot_cmd(expected_spare, store=STORE, mark=INPLACE_MARK,
                           slot_file=BOOTED_SLOT_FILE, mounts_file=PROC_MOUNTS):
    """Build the on-unit POSIX sh command that validates invariants and removes the spare slot.

    The unit runs Alpine minirootfs / BusyBox without GNU coreutils, so rm does not support
    --one-file-system. As a second guard after the fail-closed /proc/mounts check (which catches
    both cross-device mounts and same-filesystem bind mounts), deletion uses two-pass find -xdev
    (already relied on in STAGE_PROBE and slotctl) so it never crosses onto another filesystem.
    """
    return (
        'S=' + shlex.quote(store) + '; '
        't=' + shlex.quote(expected_spare) + '; '
        'K=' + shlex.quote(mark) + '; '
        'B=' + shlex.quote(slot_file) + '; '
        'M=' + shlex.quote(mounts_file) + '; '
        '[ -e "$S/.techo5-store" ] || { echo "refused: missing .techo5-store"; exit 1; }; '
        '[ ! -e "$K" ] && [ ! -L "$K" ] || { echo "refused: inplace.pending exists"; exit 1; }; '
        '[ ! -e "$S/slot-volumes" ] && [ ! -L "$S/slot-volumes" ] || { echo "refused: slot-volumes exists"; exit 1; }; '
        'b=$(cat "$B" 2>/dev/null); '
        '[ "$b" = a ] || [ "$b" = b ] || { echo "refused: booted=$b"; exit 1; }; '
        'a=$(cat "$S/active" 2>/dev/null); '
        '[ "$a" = "$b" ] || { echo "refused: active=$a booted=$b"; exit 1; }; '
        '[ "$t" != "$b" ] && [ "$t" != "$a" ] || { echo "refused: target=$t booted=$b active=$a"; exit 1; }; '
        'st=$(cat "$S/slots/$b.state" 2>/dev/null); '
        '[ "$st" = good ] || { echo "refused: booted state=$st"; exit 1; }; '
        # The daemon marks a slot it is building a delta update in (TECHO5 echod, slots/<x>.building):
        # removing it under the build would only waste the update. Wait for the build to finish or fail.
        '[ ! -e "$S/slots/$t.building" ] && [ ! -L "$S/slots/$t.building" ] || '
        '{ echo "refused: the unit is building an update in slot $t ($S/slots/$t.building); wait for it to finish, then run again"; exit 1; }; '
        'devof() { p=$1; while [ ! -e "$p" ] && [ "$p" != / ] && [ "$p" != . ]; do p=$(dirname "$p"); done; '
        'stat -c %d "$p" 2>/dev/null; }; '
        'ds=$(devof "$S"); dt=$(devof "$S/slots/$t"); '
        '[ -n "$ds" ] && [ "$dt" = "$ds" ] || { echo "refused: dev_store=$ds dev_target=$dt"; exit 1; }; '
        '[ -r "$M" ] && [ -f "$M" ] || { echo "refused: cannot read $M"; exit 1; }; '
        'mnt=$(LC_ALL=C T5_ROOT="$S/slots/$t" T5_MOUNTS="$M" awk \'' + _MOUNT_CHECK_AWK + '\' 2>/dev/null); '
        'rc=$?; '
        'if [ "$rc" -eq 10 ]; then echo "refused: mount point under $S/slots/$t ($mnt)"; exit 1; fi; '
        'if [ "$rc" -ne 0 ]; then echo "refused: cannot read $M"; exit 1; fi; '
        '[ -d "$S/slots/$t" ] && [ ! -L "$S/slots/$t" ] || { echo "refused: $S/slots/$t is not a directory"; exit 1; }; '
        # The state file goes first, and is synced, so a power cut mid-delete leaves a slot slotctl
        # sees as never installed rather than a half-emptied one still marked good (as echod does).
        'rm -f "$S/slots/$t.state" && sync && '
        'find "$S/slots/$t" -xdev ! -type d -exec rm -f {} + && '
        'find "$S/slots/$t" -xdev -depth -type d -exec rmdir {} + && '
        'sync && echo "dropped $t"'
    )


def remove_spare_slot(remote, expected_spare):
    """Remove only the non-booted, non-active spare slot on a one-volume store, re-checking every
    invariant over SSH on the unit right before deleting."""
    if expected_spare not in ('a', 'b'):
        fail('invalid spare slot %r; nothing was removed' % (expected_spare,))
    step('removing spare slot %s from %s' % (expected_spare, STORE))
    cmd = _remove_spare_slot_cmd(
        expected_spare, store=STORE, mark=INPLACE_MARK,
        slot_file=BOOTED_SLOT_FILE, mounts_file=PROC_MOUNTS,
    )
    rc, out = remote(cmd)
    if rc != 0 or out.strip() != 'dropped ' + expected_spare:
        fail('could not remove spare slot %s on the unit (%s); nothing else was written'
             % (expected_spare, out.strip() or 'exit %d' % rc))
    note('removed spare slot %s (%s/slots/%s); re-checking free space' % (expected_spare, STORE, expected_spare))


def check_stage_unit(remote, tar_info, reserve_prev=0, drop_spare_slot=False, dry=False):
    """Verify the unit's store is one volume (not TECHO5 only), has a good booted slot, has no
    pending in-place install, and has room for the tarball and unpacked tree.

    When the store is short and a spare slot exists that is neither active nor booted, refuse with
    a message offering --drop-spare-slot; with drop_spare_slot=True (never in --dry-run), remove
    only that slot after re-checking over SSH, then re-probe and re-check free space.
    """
    if drop_spare_slot and dry:
        fail('--drop-spare-slot removes a slot on the unit and cannot be a dry run; nothing was written')
    u = _probe_stage_unit(remote)

    def room_err(probe):
        extra_prev = max(0, reserve_prev - probe['prev_bytes'])
        eff_free = probe['free'] - extra_prev
        return extra_prev, eff_free, in_place_room(eff_free, probe['running'], tar_info['size'], tar_info['unpacked'])

    dropped_spare = None
    if u['shared'] > 0:
        # A spare slot built by a delta update shares inodes with the running slot: the room check below
        # and the ramdisk would both count them as freed when the running slot is emptied, and they are
        # not. slotctl inplace refuses it too. So it goes first, or nothing is staged.
        spare = u['spare']
        if not (u['active'] == u['booted'] and spare in ('a', 'b') and spare != u['booted']):
            fail('spare slot %s shares %d files with the running slot (it was built by a delta update), and '
                 'active slot is %r while booted is %r, so it cannot be dropped; nothing was written'
                 % (spare, u['shared'], u['active'], u['booted']))
        if not drop_spare_slot:
            fail('spare slot %s shares %d files with the running slot %s (it was built by a delta update), so '
                 'an in-place update needs it empty: re-run with --drop-spare-slot to remove only slot %s; '
                 'nothing was written' % (spare, u['shared'], u['booted'], spare))
        remove_spare_slot(remote, spare)
        dropped_spare = spare
        u = _probe_stage_unit(remote, tail='spare slot %s was removed; nothing else was written' % spare)
    extra_prev, eff_free, err = room_err(u)
    if err and dropped_spare is None:
        spare = u['spare']
        spare_droppable = (u['active'] == u['booted'] and spare in ('a', 'b')
                           and spare != u['booted'] and spare != u['active'] and u['spare_bytes'] > 0)
        if spare_droppable:
            if not drop_spare_slot:
                fail('%s; spare slot %s (%s, neither active nor booted) holds %d bytes in %s/slots/%s '
                     '(re-run with --drop-spare-slot to remove only slot %s and re-check free space); '
                     'nothing was written'
                     % (err, spare, u['spare_state'] or 'unknown', u['spare_bytes'], STORE, spare, spare))
            remove_spare_slot(remote, spare)
            dropped_spare = spare
            u = _probe_stage_unit(remote, tail='spare slot %s was removed; nothing else was written' % spare)
            extra_prev, eff_free, err = room_err(u)
        elif drop_spare_slot and u['spare_bytes'] > 0 and u['active'] != u['booted']:
            fail('%s; slot %s holds %d bytes, but active slot is %r while booted is %r, so slot %s '
                 'cannot be dropped; nothing was written'
                 % (err, spare, u['spare_bytes'], u['active'], u['booted'], spare))
    elif drop_spare_slot and dropped_spare is None:
        note('store already has room; spare slot was kept')

    if err:
        tail = ('spare slot %s was removed; nothing else was written' % dropped_spare
                if dropped_spare else 'nothing was written')
        if extra_prev > 0 and in_place_room(u['free'], u['running'], tar_info['size'], tar_info['unpacked']) is None:
            fail('%s (boot_b-prev.img takes %d bytes; update boot_b alone first, reboot, run '
                 '--forget-previous to free it, then run --stage with --stage-only); %s'
                 % (err, extra_prev, tail))
        if extra_prev == 0 and u['prev_bytes'] > 0 and in_place_room(
                u['free'] + u['prev_bytes'], u['running'], tar_info['size'], tar_info['unpacked']) is None:
            fail('%s (run --forget-previous to free the %d bytes boot_b-prev.img holds); %s'
                 % (err, u['prev_bytes'], tail))
        fail('%s; %s' % (err, tail))
    return {
        'booted': u['booted'],
        'free': u['free'],
        'eff_free': eff_free,
        'running': u['running'],
        'prev_bytes': u['prev_bytes'],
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
    # An attempt-owned name: a second run's upload, hash and cleanup can never touch this one's file (and the
    # other way round). Files of earlier or concurrent attempts are never removed here.
    stage_tar = stage_name()
    stage_ctl = '%s.%d.%s' % (STAGE_SLOTCTL, os.getpid(), secrets.token_hex(6))
    step('staging %s for in-place unpack at the next boot' % os.path.basename(tar_info['path']))
    # Leftovers of runs that were cut off go first: they may be what fills the store.
    rc, out = remote(locked('mkdir -p %s' % INCOMING_DIR))
    if rc == 0:
        sweep_stale(remote, INCOMING_DIR, STAGE_RX, stage_tar)
    if rc != 0:
        fail('could not prepare %s on the unit (%s); %s' % (INCOMING_DIR, out or 'no output', tail))
    if recheck_room:
        rc, out = remote("df -Pk %s | tail -n 1 | awk '{print $4}'" % STORE)
        if rc != 0 or not out.strip().isdigit():
            fail('could not read free space on %s (%s); %s' % (STORE, out.strip() or 'no output', tail))
        live_free = int(out.strip()) * 1024
        err = in_place_room(live_free, unit_info['running'], tar_info['size'], tar_info['unpacked'])
        if err:
            fail('%s; %s' % (err, tail))

    cleaned = False
    inplace_sent = False
    try:
        with open(tar_info['path'], 'rb') as f:
            r = subprocess.run(ssh + [locked('cat > %s' % stage_tar)], stdin=f, stderr=subprocess.PIPE)
        if r.returncode != 0:
            why = refusal(r, '')
            cleanup(remote, [stage_tar])
            cleaned = True
            fail('%s; %s' % (why, tail) if why else
                 'copying %s to the unit failed; %s' % (os.path.basename(tar_info['path']), tail))

        rc, out = remote('sha256sum < %s' % stage_tar)
        if rc != 0 or out.split()[:1] != [tar_info['sha256']]:
            cleanup(remote, [stage_tar])
            cleaned = True
            fail('the copied tarball on the unit does not match sha256 %s (got %s); partial copy removed; %s'
                 % (tar_info['sha256'], (out.split()[:1] or ['none'])[0], tail))

        rc, out = remote('mkdir -p -m 700 %s' % STAGE)
        if rc != 0:
            cleanup(remote, [stage_tar])
            cleaned = True
            fail('could not prepare %s on the unit (%s); %s' % (STAGE, out or 'no output', tail))

        r = subprocess.run(ssh + ['cat > %s' % stage_ctl], input=slotctl_bytes)
        if r.returncode != 0:
            cleanup(remote, [stage_tar]); remote('rm -f %s' % stage_ctl)
            cleaned = True
            fail('copying slotctl to the unit failed; %s' % tail)

        slotctl_sha = hashlib.sha256(slotctl_bytes).hexdigest()
        rc, out = remote('sha256sum < %s' % stage_ctl)
        if rc != 0 or out.split()[:1] != [slotctl_sha]:
            cleanup(remote, [stage_tar]); remote('rm -f %s' % stage_ctl)
            cleaned = True
            fail('the copied slotctl on the unit does not match sha256 %s; %s' % (slotctl_sha, tail))

        rc, out = remote('chmod 700 %s' % stage_ctl)
        if rc != 0:
            cleanup(remote, [stage_tar]); remote('rm -f %s' % stage_ctl)
            cleaned = True
            fail('could not make %s executable (%s); %s' % (stage_ctl, out or 'no output', tail))

        # Once `slotctl inplace` is sent, an interrupt or SSH drop may leave a valid staged update on
        # the unit: do not delete it, and tell the operator how to check or cancel it.
        inplace_sent = True
        rc, out = remote('%s -s %s inplace %s' % (stage_ctl, STORE, stage_tar))
        if rc == 255:
            fail('lost SSH connection during slotctl inplace (%s)' % (out or 'exit 255'))
        if rc != 0:
            # slotctl owns its inplace.pending / inplace.tar.gz (it removes its own on failure): not touched here.
            remote('rm -f %s' % stage_ctl)
            if cleanup(remote, [stage_tar]):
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
            # slotctl owns its inplace.pending / inplace.tar.gz (it removes its own on failure): not touched here.
            remote('rm -f %s' % stage_ctl)
            if cleanup(remote, [stage_tar]):
                cleaned = True
                fail('the in-place marker (%s) did not verify (%s); the marker was left: check slotctl status, and slotctl inplace-cancel drops it%s'
                     % (INPLACE_MARK, mark_out.replace('\n', '; ') or 'empty', '; boot_b was updated' if boot_b_written else ''))
            fail('the in-place marker (%s) did not verify (%s); cleanup could not be confirmed'
                 % (INPLACE_MARK, mark_out.replace('\n', '; ') or 'empty'))

        remote('rm -f %s' % stage_ctl)
        cleaned = True
    finally:
        if not cleaned:
            if inplace_sent:
                note('the update may be staged on the unit: check with `slotctl status` there, '
                     'and `slotctl inplace-cancel` drops it')
            else:
                cleanup(remote, [stage_tar]); remote('rm -f %s' % stage_ctl)

    if boot_b_written:
        note('after the new release boots healthy, run --forget-previous to free %s (~12 MB) from the store' % PREV)
    print('Done: %s staged (%s, slot %s). Restart the Dot; it unpacks the new release at the next boot, '
          'then updates come from Home Assistant.'
          % (os.path.basename(tar_info['path']), tar_info['release'], unit_info['booted']))


def live_volume_sha256(volumes, name, remote):
    """Sha256 of the unit's current volume <name> (data_bytes bytes), or None if unreadable."""
    found = [(n, b) for n, nm, b in volumes if nm == name]
    if len(found) != 1:
        return None
    n, room = found[0]
    rc, out = remote('head -c %d /dev/ubi0_%d | sha256sum' % (room, n))
    have = out.split()[0] if out.split() else ''
    return have if rc == 0 and re.fullmatch(r'[0-9a-f]{64}', have) else None


def manifest_file(m0, volume, installer='install-cannoli.py', optional=False,
                  live_sha256=None, bundle_hint=False):
    """The backup file of a volume, from m0's ubi-sha256.txt, whose hash is checked.
    With optional=True, returns None if the manifest or a row for volume is absent (tampered or
    duplicate rows still fail). When several copies of volume exist (e.g. a time-stamped copy
    kept beside an earlier one after a Fire OS upgrade) and live_sha256 is given (a callable or
    64-hex string for the unit's current volume), picks the copy whose sha256 matches it."""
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
    if len(rows) == 1:
        file = os.path.join(m0, rows[0][0] + '.bin')
        if not os.path.exists(file) or hash_file(file) != rows[0][3]:
            fail('%s does not match the manifest; nothing was written' % file)
        return file
    live = None
    if len(rows) > 1 and live_sha256 is not None:
        live = live_sha256() if callable(live_sha256) else live_sha256
        if live:
            matched = [r for r in rows if r[3] == live]
            if matched:
                for r in matched:
                    cand = os.path.join(m0, r[0] + '.bin')
                    if os.path.exists(cand):
                        if hash_file(cand) != r[3]:
                            fail('%s does not match the manifest; nothing was written' % cand)
                        note('%s: picked %s from %d copies in %s (matches the unit\'s current volume, sha256 %s)'
                             % (volume, os.path.basename(cand), len(rows), m0, live[:12]))
                        return cand
                fail('none of the matching %s backup files in %s exist on disk; nothing was written' % (volume, m0))
    mismatch = ' and none matches the unit\'s current volume' if len(rows) > 1 and live else ''
    hint = ' (or pass --bundle <firebreak bundle>)' if bundle_hint else ''
    fail('the backup in %s has %d copies of %s (a changed one is kept beside the first, with a time stamp)%s; '
         'sort out which is the unit\'s stock one first%s; nothing was written'
         % (m0, len(rows), volume, mismatch, hint))


def check_unit_serial(a, remote, unit):
    """Confirm the reachable unit's serial matches --serial so a backup is never mixed across units."""
    rc, out = remote(SERIAL)
    if rc != 0 or not out.strip():
        fail('could not read the unit\'s serial over SSH (%s); nothing was written' % (out or 'no output'))
    if out.strip().upper() != a.serial.upper():
        fail('%s is not %s: the backup in %s is another unit\'s; nothing was written' % (a.address, a.serial, unit))


def check_write_lock(remote):
    """Refuse to start while another boot_b write is running or its lock directory is still held."""
    rc, out = remote("ps w 2>/dev/null | grep -c '[b]oot_b-write.sh'; [ -d %s ] && echo held; "
                     "{ [ -e %s ] || [ -L %s ]; } && echo gated" % (LOCK, GATE, GATE))
    if 'gated' in out:
        fail('a move to Linux 6.18 is in progress (%s on the unit); nothing was changed' % GATE)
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


def check_ramdisk_diff(a, old_idx, new_idx, old_rd, new_rd, dry, may_add=()):
    """Enforce the critical-file guard and the --accept-ramdisk-changes digest against the old ramdisk.
    may_add: critical files the caller allows to be added, which then need the digest like any other change."""
    extra = critical_deps(old_rd) | critical_deps(new_rd)
    replaced = replaced_libraries(old_rd, new_rd)
    crit, other = split_problems(ramdisk_problems(old_idx, new_idx), extra, replaced, may_add)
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
    # Fixed order: the update lock (and the gate under it) first, then LOCK, the boot_b write lock.
    rc, out = remote(locked('mkdir -p -m 700 %s; mkdir %s' % (STAGE, LOCK)))
    if 'REFUSED:' in out:
        fail(out.strip())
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
    prev_tmp = '%s.tmp.%d.%s' % (PREV, os.getpid(), secrets.token_hex(6))
    step('keeping the old image on the unit and staging the new one')
    sweep_stale(remote, STORE, r'^boot_b-prev\.img\.tmp\.[0-9]+\.[0-9a-f]{12}$', prev_tmp)
    rc, out = remote("df -Pk %s | tail -n 1 | awk '{print $4}'" % STORE)
    if rc != 0 or not out.strip().isdigit() or int(out.strip()) * 1024 < len(cur) + MARGIN:
        fail('the store has no room for a copy of the old image (%s KB free); nothing was written' % out.strip())
    with open(prev_local, 'rb') as f:
        r = subprocess.run(ssh + [locked('cat > %s' % prev_tmp)], stdin=f, stderr=subprocess.PIPE)
        if r.returncode != 0:
            why = refusal(r, '')
            cleanup(remote, [prev_tmp])
            fail(why or 'sending the old image to the store failed; nothing was written')
    rc, out = remote('sha256sum < %s' % prev_tmp)
    if rc != 0 or out.split()[:1] != [hashlib.sha256(cur).hexdigest()]:
        cleanup(remote, [prev_tmp])
        fail('the old image in the store does not match; nothing was written')
    rc, out = remote(locked('mv -f %s %s && sync' % (prev_tmp, PREV)))
    if rc != 0:
        cleanup(remote, [prev_tmp])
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
        'refuse() { echo "REFUSED: $1; nothing was written" > %(res)s; exit 1; }\n'
        'umask 077; ( : >> %(ulock)s ) || refuse "cannot create the update lock"\n'
        'exec 7>> %(ulock)s\n'
        't=0; while ! flock -x -n 7; do t=$((t+1)); [ $t -le %(wait)d ] || '
        'refuse "the update lock is held by another update or flock is missing"; sleep 1; done\n'
        '{ [ -e %(gate)s ] || [ -L %(gate)s ]; } && refuse "a move to Linux 6.18 is in progress (migrating-618)"\n'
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
                       'sync': sync_line, 'ulock': UPDATE_LOCK, 'gate': GATE, 'wait': LOCK_WAIT}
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
    if result.startswith('REFUSED:'):
        fail('the unit refused the write: %s. boot_b was not touched and is as it was; the previous image is %s on '
             'the unit and %s here.' % (result[len('REFUSED:'):].strip(), PREV, prev_local))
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
    rec = os.path.join(a.backups, folder_name(a.serial), 'boot_b-written.json')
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
    rc, out = remote(locked('rm -f %s' % PREV))
    if rc != 0:
        fail('could not remove %s from the unit (%s); it was left in place; nothing else was changed'
             % (PREV, out.strip() or 'ssh exit %d' % rc))
    note('removed %s from the unit; the copy on this computer stays' % PREV)
