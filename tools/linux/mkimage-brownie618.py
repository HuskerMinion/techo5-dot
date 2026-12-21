#!/usr/bin/env python3
"""Make the Echo Dot 4th gen's Linux 6.18 root filesystem IMAGE from build-dot-rootfs.py --board brownie618's tarball.

    python3 tools/linux/mkimage-brownie618.py build/brownie618-rootfs.tar.gz -o build/brownie618-rootfs.sqfs

On 6.18 both root filesystem slots are read-only SquashFS images (INSTALLER-618-DESIGN 10.1, 10.2): system_b through
ubiblock and slots/a.img through a loop device, each the lower layer of an overlay root. The boot ramdisk and slotctl
accept an image only if it passes their identity check (init-brownie identity_ok, slotctl's), so this adds what the
tarball does not carry and checks the rest before packing:
  - etc/techo5/device.conf with T5_ROOTFS_KEY=arm64-brownie618 and T5_MIN_KERNEL_ABI (--min-kernel-abi, default 1);
    a device.conf already in the tarball is kept and the two lines are put in place of any it had
  - the directories /.t5/lower and /.t5/upper, where the init moves the overlay's layers
and refuses a tarball without an AArch64 /bin/busybox.static and /usr/local/bin/echod, an executable /sbin/init and
/etc/techo5/boot.sh, or with /etc/techo5-payload (the 4.9 rescue payload's marker). The image is XZ with 128 KiB
blocks, a zero filesystem time and a root directory owned by root, mode 0755, built with sqfstar (squashfs-tools 4.6 or later) from the tar stream, so owners and
modes come from the tarball. It prints the image's size and sha256, the values the release manifest carries.
"""
import argparse
import gzip
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile

KEY = 'arm64-brownie618'
BLOCK = 131072
EM_AARCH64 = 183


def norm(name):
    name = name[2:] if name.startswith('./') else name
    return name.rstrip('/')


def is_aarch64(data):
    return len(data) >= 20 and data[:4] == b'\x7fELF' and data[4] == 2 and int.from_bytes(data[18:20], 'little') == EM_AARCH64


def resolve(seen, name, depth=0):
    """The member an unpacked tree shows at name, following symbolic and hard links inside the tarball (as the
    init's -f, -x and -e do), or None if it is missing, dangling or loops."""
    m = seen.get(name)
    if m is None or depth > 16:
        return None
    if m.issym():
        t = m.linkname
        base = '' if t.startswith('/') else os.path.dirname(name)
        return resolve(seen, os.path.normpath(os.path.join(base, t.lstrip('/'))) if t else '', depth + 1)
    if m.islnk():
        return resolve(seen, norm(m.linkname), depth + 1)
    return m


def executable(seen, name):
    m = resolve(seen, name)
    return m is not None and m.isfile() and bool(m.mode & 0o111)


def device_conf(old, min_abi):
    keep = [l for l in old.splitlines() if not l.startswith(('T5_ROOTFS_KEY=', 'T5_MIN_KERNEL_ABI='))]
    return ('\n'.join(keep + ['T5_ROOTFS_KEY=%s' % KEY, 'T5_MIN_KERNEL_ABI=%d' % min_abi]) + '\n').lstrip('\n').encode()


def rewrite(src, dst, min_abi):
    """Copy the tarball src to the plain tar dst with device.conf and the .t5 directories, checking the identity
    rules. Returns a list of problems (empty when the image may be made)."""
    seen, problems, conf_old, count = {}, [], '', {}
    with tarfile.open(src, 'r:gz') as t:
        members = t.getmembers()
        for m in members:  # the last entry of a name wins, as an unpack would leave it
            seen[norm(m.name)] = m
            count[norm(m.name)] = count.get(norm(m.name), 0) + 1
        # A hard link to a name this drops (an earlier duplicate, or the device.conf replaced below) would be written
        # before its target: refuse rather than make a broken image.
        for m in members:
            if m.islnk():
                tgt = norm(m.linkname)
                if tgt == 'etc/techo5/device.conf' or count.get(tgt, 0) > 1:
                    problems.append('/%s is a hard link to /%s, which this rewrites; unpack and repack the tarball without it'
                                    % (norm(m.name), tgt))
        def data(name):
            m = seen.get(name)
            if m is None or not m.isfile():
                return None
            return t.extractfile(m).read()
        for name in ('bin/busybox.static', 'usr/local/bin/echod'):
            if not is_aarch64(data(name) or b''):
                problems.append('/%s is missing or not an AArch64 program' % name)
        if not executable(seen, 'sbin/init'):
            problems.append('/sbin/init is missing or not executable')
        if resolve(seen, 'etc/techo5/boot.sh') is None:
            problems.append('/etc/techo5/boot.sh is missing')
        if any(n == 'etc/techo5-payload' or n.startswith('etc/techo5-payload/') for n in seen):
            problems.append('/etc/techo5-payload is there: this is the 4.9 rescue payload, not a 6.18 root filesystem')
        for d in ('etc', 'etc/techo5'):
            if d in seen and not seen[d].isdir():
                problems.append('/%s is not a directory' % d)
        for d in ('.t5', '.t5/lower', '.t5/upper'):
            if d in seen and not seen[d].isdir():
                problems.append('/%s is in the tarball and is not a directory' % d)
        conf_m = seen.get('etc/techo5/device.conf')
        if conf_m is not None:
            if not conf_m.isfile():
                problems.append('/etc/techo5/device.conf is not a regular file')
            else:
                conf_old = (data('etc/techo5/device.conf') or b'').decode('utf-8', 'replace')
        if problems:
            return problems
        with tarfile.open(dst, 'w', format=tarfile.PAX_FORMAT) as out:
            for m in members:
                n = norm(m.name)
                if not n or n == 'etc/techo5/device.conf' or seen.get(n) is not m:  # '' is the root entry ./
                    continue
                out.addfile(m, t.extractfile(m) if m.isfile() else None)
            for d in ('.t5', '.t5/lower', '.t5/upper'):
                if d not in seen:
                    ti = tarfile.TarInfo(d)
                    ti.type, ti.mode, ti.uid, ti.gid, ti.mtime = tarfile.DIRTYPE, 0o755, 0, 0, 0
                    out.addfile(ti)
            body = device_conf(conf_old, min_abi)
            ti = tarfile.TarInfo('etc/techo5/device.conf')
            ti.size, ti.mode, ti.uid, ti.gid, ti.mtime = len(body), 0o644, 0, 0, 0
            out.addfile(ti, io.BytesIO(body))
    return []


def sha_file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('rootfs', help="build-dot-rootfs.py --board brownie618's .tar.gz")
    ap.add_argument('-o', '--out', required=True, help='the SquashFS image to write')
    ap.add_argument('--min-kernel-abi', type=int, default=1, help='the lowest kernel ABI the image runs on')
    ap.add_argument('--sqfstar', default='sqfstar')
    a = ap.parse_args(argv)
    if a.min_kernel_abi < 1:
        sys.exit('--min-kernel-abi must be 1 or more')
    if not shutil.which(a.sqfstar):
        sys.exit('%s is not installed (squashfs-tools 4.6 or later)' % a.sqfstar)
    with tempfile.TemporaryDirectory() as tmp:
        tar = os.path.join(tmp, 'rootfs.tar')
        problems = rewrite(a.rootfs, tar, a.min_kernel_abi)
        if problems:
            sys.exit('not a brownie 6.18 root filesystem:\n  ' + '\n  '.join(problems))
        part = a.out + '.part'
        if os.path.exists(part):
            os.remove(part)
        with open(tar, 'rb') as f:
            r = subprocess.run([a.sqfstar, '-comp', 'xz', '-b', str(BLOCK), '-mkfs-time', '0', '-no-progress',
                                '-root-uid', '0', '-root-gid', '0', '-root-mode', '0755', '-root-time', '0',
                                '-quiet', part], stdin=f)
        if r.returncode != 0 or not os.path.exists(part):
            sys.exit('sqfstar failed (status %d)' % r.returncode)
        with open(part, 'rb') as f:
            if f.read(4) != b'hsqs':
                sys.exit('sqfstar did not write a SquashFS image')
        os.replace(part, a.out)
    print('image: %s, %d bytes, sha256 %s (key %s, min kernel ABI %d)'
          % (a.out, os.path.getsize(a.out), sha_file(a.out), KEY, a.min_kernel_abi))


if __name__ == '__main__':
    main()
