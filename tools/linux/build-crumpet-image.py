#!/usr/bin/env python3
"""Build the boot image of the Echo Dot 3rd gen, 2019 (crumpet): the unit's own kernel with our initramfs
(tools/linux/init-crumpet), for boot_b.

    python3 tools/linux/build-crumpet-image.py --boot <boot_a> -o build/techo5-crumpet-boot_b.img

--boot is the unit's own boot_a, as echo-mt8167-installer (Devily0204) backs it up or its root step leaves
it. The other inputs are techo5-dot's usual ones (docs/building.md): the Alpine armv7 minirootfs,
busybox.static and apks-dot/ in TECHO5_INPUTS (default inputs/).

How the image is made. The loader echo-mt8167-installer puts on the unit boots an Android boot image from
slot A or B and hands the kernel a command line of its own, Fire OS's: skip_initramfs, root= and dm= on it
make the kernel ignore a ramdisk. That project's slot-entry stub, a page in front of the kernel, blanks the
three before the kernel starts. A unit it has rooted has the stub in boot_a already, and it is kept as it is;
for a stock boot_a, --slot-entry names the stub (assets/root-adb/slot-entry.bin there).

What the loader refuses is refused here, before anything is written, since it does not fall back to the other
slot: other load addresses or page size, a second stage, a ramdisk over 4 MiB, an image larger than the
partition. The ramdisk is therefore only what the rescue environment runs, each program with the libraries it
needs (elfdeps.py), rather than Alpine's whole base as on the other Dots. wpa_supplicant and OpenSSL alone would
take it over: rescue runs the copy a slot's boot.sh keeps in the store (rescue-net/), beside the Wi-Fi driver it
needs from there anyway.

The image is the unit's own kernel: never redistributable. Build it from the backup of the unit it will run
on. Windows, Linux and macOS; needs Python 3.
"""
import argparse
import glob
import gzip
import hashlib
import importlib.util
import os
import posixpath
import struct
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))

# What the loader checks (echo-mt8167-installer tools/slot_loader.py).
KERNEL_ADDR, RAMDISK_ADDR, TAGS_ADDR, PAGE = 0x40008000, 0x44000000, 0x4E000000, 2048
RAMDISK_MAX = 0x400000
BOOT_MAX = 0xF40000
MTK_MAGIC, MTK_HDR = 0x58881688, 512
ZIMAGE_MAGIC, ZIMAGE_MAGIC_AT, ZIMAGE_END_AT = 0x016F2818, 0x24, 0x2C
KERNEL_MAX = 0x1000000

# The stub in front of the kernel: a page, with the image's own length written at ZIMAGE_END_AT. Known by
# the sha256 of its code with that field zero, as that project ships it (assets/root-adb/manifest.json).
STUB_PAGE = 4096
STUBS = {'16e13fcb79d43b941d1d1fcee87b6f2c23c5e7f673fd3021c80dc024ac65c299': 'echo-mt8167-installer slot-entry'}

# The programs the rescue environment runs, and what they load by name: the matches techo5-firewall uses.
PROGRAMS = ['usr/sbin/dropbear', 'usr/bin/dropbearkey',
            'usr/sbin/xtables-legacy-multi', 'usr/sbin/iptables-legacy', 'usr/sbin/ip6tables-legacy']
XTABLES = ['libxt_standard', 'libxt_tcp', 'libxt_udp', 'libxt_state', 'libxt_conntrack', 'libxt_recent',
           'libipt_icmp', 'libip6t_icmp6']
BASE_FILES = ['etc/passwd', 'etc/group', 'etc/shells', 'etc/protocols', 'etc/services']
# Where rescue finds wpa_supplicant and its libraries (rootfs-donut/etc/techo5/boot.sh copies them there).
RESCUE_NET = '/data/techo5-store/techo5/rescue-net'
SCRIPTS = ['techo5-net', 'techo5-firewall', 'techo5-wlan-mac', 'wifi-set', 'slotctl']


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read(path):
    with open(path, 'rb') as f:
        return f.read()


def lf(path):
    return read(path).replace(b'\r\n', b'\n')


def pad(b, size=PAGE):
    return b + b'\0' * (-len(b) % size)


def parse_boot(image, what):
    """(header page, kernel section) of an Android boot image the loader takes; exits saying why otherwise."""
    if len(image) < PAGE or image[:8] != b'ANDROID!':
        sys.exit('%s: not an Android boot image' % what)
    ks, ka, _rs, ra, ss, _sa, ta, page, dt = struct.unpack_from('<9I', image, 8)
    if (ka, ra, ta, page, ss, dt) != (KERNEL_ADDR, RAMDISK_ADDR, TAGS_ADDR, PAGE, 0, 0):
        sys.exit('%s: not laid out as this loader boots it (kernel %#x, ramdisk %#x, tags %#x, page %d, second %d, dt %d)'
                 % (what, ka, ra, ta, page, ss, dt))
    if not MTK_HDR < ks <= KERNEL_MAX or PAGE + ks > len(image):
        sys.exit('%s: bad kernel size %d' % (what, ks))
    kernel = image[PAGE:PAGE + ks]
    magic, size = struct.unpack_from('<2I', kernel)
    if magic != MTK_MAGIC or size != ks - MTK_HDR:
        sys.exit("%s: the kernel has no MediaTek header, or one of another size" % what)
    if struct.unpack_from('<I', kernel, MTK_HDR + ZIMAGE_MAGIC_AT)[0] != ZIMAGE_MAGIC:
        sys.exit('%s: the kernel is not an ARM zImage' % what)
    return image[:PAGE], kernel


def stub_of(payload):
    """The name of the slot-entry stub in front of this kernel, or None."""
    page = bytearray(payload[:STUB_PAGE])
    page[ZIMAGE_END_AT:ZIMAGE_END_AT + 4] = bytes(4)
    code = bytes(page).rstrip(b'\0')
    # The stub's length is not written anywhere: its code ends in the last word that is not zero, or in up to
    # a word of zeros that are its own.
    for n in range(len(code), min(len(code) + 64, STUB_PAGE) + 1):
        name = STUBS.get(hashlib.sha256(code + bytes(n - len(code))).hexdigest())
        if name:
            return name
    return None


def with_stub(kernel, slot_entry):
    """The kernel section with the stub in front: as it is when it has one, or with slot_entry's added."""
    payload = kernel[MTK_HDR:]
    if stub_of(payload):
        return kernel
    if not slot_entry:
        sys.exit("this boot_a's kernel has no slot-entry stub in front, so the kernel would never run our ramdisk: "
                 "name echo-mt8167-installer's assets/root-adb/slot-entry.bin with --slot-entry")
    stub = read(slot_entry)
    if hashlib.sha256(stub).hexdigest() not in STUBS:
        sys.exit('%s is not a slot-entry stub this script knows' % slot_entry)
    payload = bytearray(stub.ljust(STUB_PAGE, b'\0') + payload)
    struct.pack_into('<I', payload, ZIMAGE_END_AT, len(payload))
    header = bytearray(kernel[:MTK_HDR])
    struct.pack_into('<I', header, 4, len(payload))
    return bytes(header) + bytes(payload)


def tree_of(archives):
    """{path: (kind, data, mode)} of the files and links of the tarballs, the first of a name winning."""
    tree = {}
    for path in archives:
        with tarfile.open(path, 'r:*') as tf:
            for m in tf:
                name = posixpath.normpath(m.name).lstrip('/')
                if name.startswith('.') or name in tree:
                    continue
                if m.issym():
                    tree[name] = ('link', m.linkname, 0o777)
                elif m.isfile():
                    tree[name] = ('file', tf.extractfile(m).read(), m.mode & 0o7777)
                elif m.islnk():
                    src = tree[posixpath.normpath(m.linkname).lstrip('/')]
                    tree[name] = src
    return tree


def link_target(name, link):
    return posixpath.normpath(link.lstrip('/') if link.startswith('/') else
                              posixpath.join(posixpath.dirname(name), link))


def pick(tree, wanted):
    """wanted, what each links to, and every library they need, as paths in tree."""
    elfdeps = load_module('elfdeps', os.path.join(HERE, 'elfdeps.py'))
    out, todo = set(), list(wanted)
    while todo:
        name = todo.pop()
        if name in out:
            continue
        if name not in tree:
            sys.exit('the rescue environment needs /%s, and no package has it' % name)
        out.add(name)
        kind, data, _ = tree[name]
        if kind == 'link':
            todo.append(link_target(name, data))
            continue
        if data[:4] != b'\x7fELF':
            continue
        e = elfdeps.ELF(data)
        if e.interp:
            todo.append(e.interp.lstrip('/'))
        for n in e.needed:
            if n in elfdeps.MUSL_BUILTIN or n.startswith('libc.musl-'):
                continue
            found = [d + '/' + n for d in elfdeps.LIBDIRS if d + '/' + n in tree]
            if not found:
                sys.exit('/%s needs %s, and no package has it' % (name, n))
            todo.append(found[0])
    return out


def initramfs(a):
    mk = load_module('mkimage', os.path.join(HERE, 'mkimage.py'))
    rootfs_build = load_module('build_dot_rootfs', os.path.join(HERE, 'build-dot-rootfs.py'))
    alpine = sorted(glob.glob(os.path.join(a.inputs, 'alpine-minirootfs-*-armv7.tar.gz')))
    if len(alpine) != 1:
        sys.exit('need exactly one Alpine armv7 minirootfs in %s (tools/fetch-inputs.py in TECHO5)' % a.inputs)
    lst, apkdir = os.path.join(HERE, 'packages-rescue.txt'), os.path.join(a.inputs, 'apks-dot')
    problem = rootfs_build.apkdir_problem(lst, apkdir)
    if problem and not a.any_packages:
        sys.exit(problem)
    names = rootfs_build.apk_list(lst) if not problem else sorted(os.listdir(apkdir))
    busybox = os.path.join(a.inputs, 'busybox.static')
    if not os.path.exists(busybox):
        sys.exit('missing %s (docs/building.md says how to fetch it)' % busybox)
    # The packages before the base: they are the newer of the two where both have a library.
    tree = tree_of([os.path.join(apkdir, f) for f in names if f.endswith('.apk')] + alpine)

    c = mk.Cpio()
    c.dir('dev')
    c.chardev('dev/console', 5, 1)
    c.chardev('dev/null', 1, 3, 0o666)
    c.chardev('dev/kmsg', 1, 11)
    for d in ('proc', 'sys', 'run', 'data', 'bin', 'sbin', 'etc', 'lib', 'usr', 'usr/bin', 'usr/sbin', 'usr/lib',
              'var', 'var/run'):
        c.dir(d)
    c.dir('root', 0o700)
    c.dir('tmp', 0o1777)
    c.file('init', lf(os.path.join(HERE, 'init-crumpet')), 0o755)
    c.file('bin/busybox.static', read(busybox), 0o755)
    # Absolute: `busybox --install -s` copies what this link says into every folder it makes links in.
    c.symlink('bin/busybox', '/bin/busybox.static')
    c.symlink('bin/sh', '/bin/busybox.static')
    ext = ['usr/lib/xtables/%s.so' % x for x in XTABLES]
    for name in sorted(pick(tree, PROGRAMS + [x for x in ext if x in tree] + BASE_FILES)):
        kind, data, mode = tree[name]
        c.add_parents(name)
        if kind == 'link':
            c.symlink(name, data)
        else:
            c.file(name, data, mode)
    for p in ('wpa_supplicant', 'wpa_cli'):
        c.symlink('sbin/' + p, RESCUE_NET + '/' + p)
    # musl's search path, with its own defaults first.
    c.file('etc/ld-musl-armhf.path', ('/lib:/usr/local/lib:/usr/lib:%s\n' % RESCUE_NET).encode())
    for s in SCRIPTS:
        c.add_parents('usr/local/sbin/' + s)
        c.file('usr/local/sbin/' + s, lf(os.path.join(HERE, 'rootfs', 'usr', 'local', 'sbin', s)), 0o755)
    c.file('etc/mdev.conf', lf(os.path.join(HERE, 'rootfs', 'etc', 'mdev.conf')), 0o644)
    c.file('etc/techo5-release', ('techo5-crumpet rescue %s\n' % a.release).encode())
    raw = c.finish()
    return gzip.compress(raw, 9, mtime=0), len(mk.verify_cpio(raw)), len(raw)


def boot_image(header, kernel, ramdisk):
    h = bytearray(header)
    struct.pack_into('<I', h, 8, len(kernel))
    struct.pack_into('<I', h, 16, len(ramdisk))
    digest = hashlib.sha1()
    for blob in (kernel, ramdisk, b'', b''):
        digest.update(blob)
        digest.update(struct.pack('<I', len(blob)))
    h[576:608] = digest.digest() + bytes(12)
    return bytes(h) + pad(kernel) + pad(ramdisk)


def main():
    j = os.path.join
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--boot', required=True, help="the unit's own boot_a")
    ap.add_argument('--slot-entry', help="echo-mt8167-installer's slot-entry.bin, for a boot_a without the stub")
    ap.add_argument('--inputs', default=os.environ.get('TECHO5_INPUTS') or j(REPO, 'inputs'))
    ap.add_argument('--any-packages', action='store_true',
                    help='take the packages in <inputs>/apks-dot as they are, whatever versions the list names')
    ap.add_argument('--release', default='first', help='what /etc/techo5-release says')
    ap.add_argument('--ramdisk-out', help='also write the ramdisk here')
    ap.add_argument('-o', '--output', default=j(REPO, 'build', 'techo5-crumpet-boot_b.img'))
    a = ap.parse_args()

    header, kernel = parse_boot(read(a.boot), a.boot)
    kernel = with_stub(kernel, a.slot_entry)
    ramdisk, entries, raw = initramfs(a)
    print('initramfs: %d entries, %d bytes raw, %d bytes gzip of the %d the loader takes'
          % (entries, raw, len(ramdisk), RAMDISK_MAX))
    if len(ramdisk) > RAMDISK_MAX:
        sys.exit('too large: the loader boots no ramdisk over %d bytes; take something out of it' % RAMDISK_MAX)
    image = boot_image(header, kernel, ramdisk)
    if len(image) > BOOT_MAX:
        sys.exit('too large: %d bytes, and boot_b has %d' % (len(image), BOOT_MAX))
    # Read back as the loader reads it, and the kernel is the unit's byte for byte.
    _, again = parse_boot(image, 'the image')
    if again != kernel or not stub_of(again[MTK_HDR:]):
        sys.exit('the image does not read back as it was made')
    os.makedirs(os.path.dirname(os.path.abspath(a.output)), exist_ok=True)
    for path, data in ((a.ramdisk_out, ramdisk), (a.output, image)):
        if path:
            with open(path, 'wb') as f:
                f.write(data)
    print('image: %s, %d bytes of %d (sha256 %s)' % (a.output, len(image), BOOT_MAX, hashlib.sha256(image).hexdigest()))


if __name__ == '__main__':
    main()
