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
import json
import importlib.util
import lzma
import os
import posixpath
import re
import shutil
import subprocess
import tempfile
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import techo5lib  # noqa: E402
from techo5lib import fail, hash_file, note, step  # noqa: E402

CANNOLI_TYPE_ID = 'A4ZXE0RM7LQ7A'
STORE = '/store/techo5'
STAGE = '/run/techo5'
PREV = STORE + '/boot_b-prev.img'
NEXT = STAGE + '/boot_b-next.img'
RESULT = STAGE + '/boot_b-write.result'
LOCK = STAGE + '/boot_b-write.lock'
SCRIPT = STAGE + '/boot_b-write.sh'
MARGIN = 4 << 20

VOLUMES = ('for d in /sys/class/ubi/ubi0_*; do [ -e $d/name ] && '
           'echo "${d##*/} $(cat $d/name) $(cat $d/data_bytes)"; done')
SERIAL = ("{ cat /proc/idme/serial || cat /proc/device-tree/idme/serial/value; } 2>/dev/null | tr -d '\\000\\r\\n'")


def load_image_tool():
    spec = importlib.util.spec_from_file_location('cannoli_image', os.path.join(HERE, 'linux', 'build-cannoli-image.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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


# What may differ between the ramdisk the unit boots and the new one: the init script, slotctl (the two
# this change is about) and the release label. Anything else changed or missing is refused.
MAY_DIFFER = ('init', 'usr/local/sbin/slotctl', 'etc/techo5-release', 'etc/techo5-version')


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


def ramdisk_index(tool, fit):
    return cpio_index(ramdisk_of(tool, fit) or b'')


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
    import struct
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


def is_techo5_fit(tool, fit):
    rd = ramdisk_of(tool, fit)
    return rd is not None and b'techo5-cannoli' in rd


def current_hwfixup(tool, fit):
    """(has the module, its arguments) of the image the unit boots now."""
    rd = ramdisk_of(tool, fit) or b''
    files = cpio_files(rd, ('lib/modules/techo5/cannoli_hwfixup.ko', 'lib/modules/techo5/cannoli_hwfixup.args'))
    args = files.get('lib/modules/techo5/cannoli_hwfixup.args', b'').decode('utf-8', 'replace').strip()
    return 'lib/modules/techo5/cannoli_hwfixup.ko' in files, args


def manifest_file(m0, volume):
    """The backup file of a volume, from m0's ubi-sha256.txt, whose hash is checked."""
    path = os.path.join(m0, 'ubi-sha256.txt')
    if not os.path.exists(path):
        fail('no backup manifest %s (the installer keeps one: python3 tools/install-cannoli.py)' % path)
    rows = []
    with open(path, encoding='utf-8') as f:
        for line in f:
            p = line.rstrip('\n').split('\t')
            if len(p) == 4 and p[1] == volume:
                rows.append(p)
    if len(rows) != 1:
        fail('the backup in %s has %d copies of %s (a changed one is kept beside the first, with a time stamp); '
             'sort out which is the unit\'s stock one first; nothing was written' % (m0, len(rows), volume))
    file = os.path.join(m0, rows[0][0] + '.bin')
    if not os.path.exists(file) or hash_file(file) != rows[0][3]:
        fail('%s does not match the manifest; nothing was written' % file)
    return file


def forget_previous(a, remote):
    """Removes boot_b-prev.img from the unit's store, once the unit has booted the image update() wrote:
    boot_b still reads back as what was written, the unit has rebooted since (its boot time is after the
    write, by its own clock) and the slot it booted is good (committed after 90 s up). Nothing else is removed."""
    rec = os.path.join(a.backups, a.serial, 'boot_b-written.json')
    if not os.path.exists(rec):
        fail('no record of a boot_b write for %s at %s; nothing was removed' % (a.serial, rec))
    with open(rec) as f:
        r = json.load(f)
    if not isinstance(r.get('unit_time'), int) or r['unit_time'] <= 0:
        fail('the record %s has no usable write time; the previous image stays' % rec)
    if getattr(a, 'dry_run', False):
        fail('--forget-previous removes a file and cannot be a dry run; nothing was removed')
    rc, out = remote(SERIAL)
    if out.strip().upper() != a.serial.upper():
        fail('%s is not %s; nothing was removed' % (a.address, a.serial))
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
    remote('rm -f %s' % PREV)
    note('removed %s from the unit; the copy on this computer stays' % PREV)


def update(a, ssh, remote, repo_root):
    """The whole update. ssh: the ssh command list up to the target; remote(cmd) -> (rc, output)."""
    tool = load_image_tool()
    unit = os.path.join(a.backups, a.serial)
    m0 = os.path.join(unit, 'm0')

    step('the unit')
    rc, out = remote(SERIAL)
    if rc != 0 or not out.strip():
        fail('could not read the unit\'s serial over SSH (%s); nothing was written' % (out or 'no output'))
    if out.strip().upper() != a.serial.upper():
        fail('%s is not %s: the backup in %s is another unit\'s; nothing was written' % (a.address, a.serial, unit))
    rc, vols_text = remote(VOLUMES)
    n, room = volume_named(parse_volumes(vols_text), 'boot_b')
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

    rc, out = remote("ps w 2>/dev/null | grep -c '[b]oot_b-write.sh'; [ -d %s ] && echo held" % LOCK)
    if 'held' in out or out.split()[:1] not in (['0'],):
        fail('another boot_b write is running or its lock is held on the unit (%s, %s); do not start another or '
             'reboot until %s appears; nothing was written' % (LOCK, SCRIPT, RESULT))
    dry = getattr(a, 'dry_run', False)
    scratch = tempfile.mkdtemp(prefix='update-boot-dry-') if dry else None
    out_dir = scratch or unit  # a dry run writes its local files under a temp folder only
    step('the image the unit boots now')
    os.makedirs(out_dir, exist_ok=True)
    rc, out = remote('head -c %d %s | sha256sum' % (room, dev))
    have = out.split()[0] if out.split() else ''
    if rc != 0 or not re.fullmatch(r'[0-9a-f]{64}', have):
        fail('could not hash %s (%s); nothing was written' % (dev, out))
    whole = os.path.join(out_dir, 'boot_b-before-%s.bin' % have[:12])
    with open(whole, 'wb') as f:
        r = subprocess.run(ssh + ['head -c %d %s' % (room, dev)], stdout=f, stderr=subprocess.PIPE)
    if r.returncode != 0 or os.path.getsize(whole) != room or hash_file(whole) != have:
        fail('the copy of boot_b made here (%s) does not match what the unit hashed; nothing was written' % whole)
    with open(whole, 'rb') as f:
        cur = tool.fit_image(f.read())
    if cur[:4] != b'\xd0\x0d\xfe\xed' or not is_techo5_fit(tool, cur):
        fail('boot_b does not hold a TECHO5 image (TWRP or something else); nothing was written. '
             'The installer writes the first one (tools/install-cannoli.py)')
    prev_local = os.path.join(out_dir, 'boot_b-prev.img')
    with open(prev_local, 'wb') as f:
        f.write(cur)
    note('kept on this computer: %s (sha256 %s)' % (prev_local, hashlib.sha256(cur).hexdigest()))
    has_hw, hw_args = current_hwfixup(tool, cur)

    step('the new image')
    image = os.path.join(out_dir, 'builds', 'techo5-cannoli-boot_b.img')
    os.makedirs(os.path.dirname(image), exist_ok=True)
    bundle = getattr(a, 'bundle', None)
    try:
        boot_a, uboot_b = manifest_file(m0, 'boot_a'), manifest_file(m0, 'uboot_b')
    except techo5lib.Fail:
        if not bundle:
            raise
        boot_a, uboot_b = os.path.join(bundle, 'boot_a.img'), os.path.join(bundle, 'uboot_b.img')
        if not (os.path.exists(boot_a) and os.path.exists(uboot_b)):
            fail('no boot_a.img and uboot_b.img in %s; nothing was written' % bundle)
    # U-Boot's read length comes from uboot_b; the copy here must be the unit's live one.
    un, uroom = volume_named(parse_volumes(vols_text), 'uboot_b')
    size_b = os.path.getsize(uboot_b)
    rc, out = remote('head -c %d /dev/ubi0_%d | sha256sum' % (size_b, un))
    if size_b > uroom or out.split()[:1] != [hash_file(uboot_b)]:
        fail('the unit\'s uboot_b volume is not the one in the backup (%s); nothing was written' % uboot_b)
    wpa = a.wpa_supplicant or os.path.join(repo_root, 'build', 'wpa_supplicant', 'wpa_supplicant')
    if not a.wpa_supplicant and not os.path.exists(wpa):
        # Without a build of its own, the new image carries the wpa_supplicant the unit's rescue joins Wi-Fi
        # with today, byte for byte: the one in the image it boots now (the ramdisk check then finds it
        # unchanged). Most people updating a unit have no build of it, and should not need one.
        old_wpa = cpio_files(ramdisk_of(tool, cur) or b'', {'sbin/wpa_supplicant'}).get('sbin/wpa_supplicant')
        if old_wpa:
            wpa = os.path.join(out_dir, 'wpa_supplicant.from-boot_b')
            with open(wpa, 'wb') as f:
                f.write(old_wpa)
            os.chmod(wpa, 0o755)
            note('wpa_supplicant: the one in the image the unit boots now (%s)' % hashlib.sha256(old_wpa).hexdigest()[:12])
    if not os.path.exists(wpa):
        fail('no patched wpa_supplicant at %s (tools/linux/build-wpa-supplicant.sh, or --wpa-supplicant), and none '
             'in the image the unit boots now: without it the rescue environment could not join Wi-Fi; nothing '
             'was written' % wpa)
    hwfixup = a.hwfixup
    if not hwfixup and has_hw:
        # Only when the unit's image has the module is one picked up from build/; never added to one without.
        for p in (os.path.join(repo_root, 'build', 'cannoli-hwfixup', 'cannoli_hwfixup.ko'),
                  os.path.join(unit, 'builds', 'cannoli_hwfixup.ko')):
            if os.path.exists(p):
                hwfixup = p
                break
    if not has_hw and not a.hwfixup:
        note('the image on the unit has no cannoli_hwfixup.ko: none is added (--hwfixup adds one)')
    if has_hw and not hwfixup:
        fail('the image on the unit carries cannoli_hwfixup.ko (ring, speaker, microphones) and there is none to '
             'build the new one with: build it (tools/linux/build-cannoli-hwfixup.sh) or pass --hwfixup; nothing was written')
    args = a.hwfixup_args if a.hwfixup_args is not None else hw_args
    cmd = [sys.executable, os.path.join(HERE, 'linux', 'build-cannoli-image.py'), '--unit', unit, '--inputs', a.inputs,
           '--boot', boot_a, '--uboot', uboot_b, '--wpa-supplicant', wpa, '-o', image]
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
    extra = critical_deps(ramdisk_of(tool, cur) or b'') | critical_deps(ramdisk_of(tool, new) or b'')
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
    want = hashlib.sha256(new).hexdigest()
    note('%d bytes of %d (volume) and %d (U-Boot), sha256 %s' % (len(new), room, limit, want))

    if dry:
        stock = [n for n in sorted(old_idx) if n in new_idx and old_idx[n] != new_idx[n] and n in MAY_DIFFER]
        step('dry run: nothing was written (unit or here)')
        note('old image %d bytes sha256 %s' % (len(cur), hashlib.sha256(cur).hexdigest()))
        note('new image %d bytes sha256 %s' % (len(new), want))
        note('limits: boot_b volume %d bytes, U-Boot reads %d bytes' % (room, limit))
        note('ramdisk files changed (allowed): %s' % (', '.join(stock) or 'none'))
        note('ramdisk files only in the new one: %s' % (', '.join(sorted(set(new_idx) - set(old_idx))) or 'none'))
        note('hwfixup module in the old image: %s, args %r' % (has_hw, hw_args))
        if getattr(a, 'keep', False):
            note('kept: the new image and the copies are in %s' % scratch)
        else:
            shutil.rmtree(scratch, ignore_errors=True)
            note('(the temporary folder with the built image is removed; --keep keeps it)')
        return
    rc, out = remote('mkdir -p -m 700 %s; mkdir %s' % (STAGE, LOCK))
    if rc != 0:
        fail('the unit holds %s: another boot_b write is running (or was cut off); nothing was written' % LOCK)
    launched = []
    try:
        return _stage_and_write(a, ssh, remote, tool, dev, writer, cur, new, want, image, prev_local, launched)
    finally:
        if not launched:
            remote('rmdir %s' % LOCK)


def _stage_and_write(a, ssh, remote, tool, dev, writer, cur, new, want, image, prev_local, launched):
    step('keeping the old image on the unit and staging the new one')
    rc, out = remote("df -Pk %s | tail -n 1 | awk '{print $4}'" % STORE)
    if rc != 0 or not out.strip().isdigit() or int(out.strip()) * 1024 < len(cur) + MARGIN:
        fail('the store has no room for a copy of the old image (%s KB free); nothing was written' % out.strip())
    with open(prev_local, 'rb') as f:
        if subprocess.run(ssh + ['cat > %s.tmp && mv -f %s.tmp %s && sync' % (PREV, PREV, PREV)], stdin=f).returncode != 0:
            remote('rm -f %s.tmp' % PREV)
            fail('sending the old image to the store failed; nothing was written')
    rc, out = remote('sha256sum < %s' % PREV)
    if out.split()[:1] != [hashlib.sha256(cur).hexdigest()]:
        fail('the old image in the store does not match; nothing was written')
    rc, out = remote("mkdir -p -m 700 %s; df -Pk %s | tail -n 1 | awk '{print $4}'" % (STAGE, STAGE))
    if rc != 0 or not out.strip().isdigit() or int(out.strip()) * 1024 < len(new) + MARGIN:
        fail('%s has no room for the new image (%s KB free); nothing was written' % (STAGE, out.strip()))
    with open(image, 'rb') as f:
        if subprocess.run(ssh + ['cat > %s' % NEXT], stdin=f).returncode != 0:
            fail('sending the new image failed; nothing was written')
    rc, out = remote('sha256sum < %s' % NEXT)
    if out.split()[:1] != [want]:
        remote('rm -f %s' % NEXT)
        fail('the new image on the unit differs from the one built here; nothing was written')

    step('writing boot_b')
    # A script on the unit, in a session of its own that a dropped connection does not end: write, read back
    # by sha256, and put the previous image back if the readback differs (and check that too).
    script = (
        'trap "" HUP INT TERM\n'
        'trap \'rmdir %(lock)s\' EXIT\n'
        'rm -f %(res)s\n'
        'rc=0\n'
        '%(w)s %(dev)s %(next)s || rc=1\n'
        'got=$(head -c %(n)d %(dev)s | sha256sum | cut -d" " -f1)\n'
        'if [ "$rc" = 0 ] && [ "$got" = %(want)s ]; then echo "ok $got" > %(res)s; rm -f %(next)s; exit 0; fi\n'
        '%(w)s %(dev)s %(prev)s\n'
        'back=$(head -c %(pn)d %(dev)s | sha256sum | cut -d" " -f1)\n'
        'if [ "$back" = %(pwant)s ]; then echo "restored: update rc $rc, read back $got, previous image put back" > %(res)s\n'
        'else echo "BROKEN: read back $got, and the previous image reads back $back" > %(res)s; fi\n'
        'exit 1\n') % {'lock': LOCK, 'res': RESULT, 'w': writer + ' update', 'dev': dev, 'next': NEXT, 'n': len(new), 'want': want,
                       'prev': PREV, 'pn': len(cur), 'pwant': hashlib.sha256(cur).hexdigest()}
    sh_path = SCRIPT
    if subprocess.run(ssh + ['cat > %s' % sh_path], input=script.encode()).returncode != 0:
        fail('could not send the write script; nothing was written')
    launched.append(1)
    remote('rm -f %s; nohup setsid sh %s >/dev/null 2>&1 </dev/null &' % (RESULT, sh_path))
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
    print('Done: boot_b holds the new image. The unit is not rebooted; the next boot uses it (the previous image is '
          '%s on the unit, %s here).' % (PREV, prev_local))
