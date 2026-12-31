#!/usr/bin/env python3
"""Build the boot image of the Echo Dot 3rd gen with clock (doebrite): the unit's own kernel with our initramfs
(tools/linux/init-crumpet), in the container its unlock boots, for boot_b.

    python3 tools/linux/build-doebrite-image.py --boot <boot_a> --lk <lk_a> --mt8167 <folder> -o build/techo5-doebrite-boot_b.img

--boot and --lk are the unit's own, as echo-mt8167-installer (Devily0204) backs them up. --mt8167 is that project's
folder, from its release zip. Run this with a Python that has keystone, which that project's own (.venv) does.

The board is the 2019 Echo Dot 3rd gen's (crumpet) with a clock, and the image inside is made as that one's is, by
build-crumpet-image.py: the slot-entry stub, the unit's kernel, our ramdisk. What differs is the way in. On the
crumpet the unlock changes the loader; here the loader is Amazon's own, and each boot image carries what gets it
started. That part is that project's (tools/doebrite_bootchain.py, wrap_boot_image) and is used as it is.

A boot_a that is in such a container already (Fire OS with that project's update blocker) is taken out of it first.

The image has the unit's own kernel and a piece of its loader: never redistributable. Build it from the backup of
the unit it will run on. Windows, Linux and macOS; needs Python 3.
"""
import argparse
import hashlib
import importlib.util
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
spec = importlib.util.spec_from_file_location('build_crumpet_image', os.path.join(HERE, 'build-crumpet-image.py'))
crumpet = importlib.util.module_from_spec(spec)
spec.loader.exec_module(crumpet)

# The container (doebrite_bootchain.py): the page size its header claims, where what it boots starts in it, and where
# the loader has that in memory, which is what the initrd= on its command line counts from.
WRAPPED_PAGE, PAYLOAD_AT, STAGING = 0x03293368, 0x100000, 0x45000000


def bootchain(folder):
    """That project's doebrite_bootchain module."""
    tools = os.path.join(os.path.abspath(os.path.expanduser(folder)), 'tools')
    if not os.path.exists(os.path.join(tools, 'doebrite_bootchain.py')):
        sys.exit('%s is not an echo-mt8167-installer that knows the Dot with clock: it has no tools/doebrite_bootchain.py' % folder)
    sys.path.insert(0, tools)
    try:
        import doebrite_bootchain
    finally:
        sys.path.remove(tools)
    if (doebrite_bootchain.PAGE_SIZE, doebrite_bootchain.PAYLOAD_OFFSET, doebrite_bootchain.STAGING,
            doebrite_bootchain.BOOT_SLOT_PHYSICAL_SIZE) != (WRAPPED_PAGE, PAYLOAD_AT, STAGING, crumpet.BOOT_MAX):
        sys.exit('this echo-mt8167-installer makes boot images another way than this script knows; use v1.0.4')
    return doebrite_bootchain


def is_wrapped(image):
    return image[:8] == b'ANDROID!' and len(image) >= PAYLOAD_AT and struct.unpack_from('<I', image, 36)[0] == WRAPPED_PAGE


def wrapped_ramdisk(image):
    """(where the ramdisk starts in a container, its bytes), or None when the container does not say."""
    m = re.search(rb'(?:^| )initrd=0x([0-9a-f]+),0x([0-9a-f]+)(?: |$)', image[64:576].split(b'\0')[0])
    if not m:
        return None
    at, size = int(m[1], 16) - STAGING + PAYLOAD_AT, int(m[2], 16)
    if at <= PAYLOAD_AT or not size or at + size > len(image) or image[at:at + 2] != b'\x1f\x8b':
        return None
    return at, image[at:at + size]


def unwrap(image, what):
    """The Android boot image a container was made from. Its header is made again: the container does not keep it."""
    found = wrapped_ramdisk(image)
    if not found:
        sys.exit('%s: a boot image for the Dot with clock, but its ramdisk is not where it says' % what)
    at, ramdisk = found
    payload = image[PAYLOAD_AT:at]
    if not crumpet.stub_of(payload):
        sys.exit("%s: its kernel has no slot-entry stub, so where the kernel ends cannot be told; use the full backup's "
                 'boot_a from before the unlock' % what)
    size = struct.unpack_from('<I', payload, crumpet.ZIMAGE_END_AT)[0]
    if not crumpet.STUB_PAGE < size <= len(payload):
        sys.exit('%s: the kernel in it is cut short' % what)
    kernel = struct.pack('<2I', crumpet.MTK_MAGIC, size) + b'KERNEL'.ljust(32, b'\0')
    kernel = kernel.ljust(crumpet.MTK_HDR, b'\xff') + payload[:size]
    words = [w for w in image[64:576].split(b'\0')[0].split() if not w.startswith((b'initrd=', b'androidboot.slot_suffix='))]
    header = b'ANDROID!' + struct.pack('<9I', len(kernel), crumpet.KERNEL_ADDR, len(ramdisk), crumpet.RAMDISK_ADDR, 0,
                                       0x40F00000, crumpet.TAGS_ADDR, crumpet.PAGE, 0)
    header = header.ljust(64, b'\0') + b' '.join(words)
    return crumpet.boot_image(header.ljust(crumpet.PAGE, b'\0'), kernel, ramdisk)


def main():
    j = os.path.join
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--boot', required=True, help="the unit's own boot_a")
    ap.add_argument('--lk', required=True, help="the unit's own lk_a, its loader")
    ap.add_argument('--mt8167', required=True, metavar='FOLDER', help="echo-mt8167-installer's folder")
    ap.add_argument('--slot', choices=('a', 'b'), default='b', help='the boot slot the image is for')
    ap.add_argument('--slot-entry', help="that project's slot-entry.bin (default: the one in its folder)")
    ap.add_argument('--inputs', default=os.environ.get('TECHO5_INPUTS') or j(REPO, 'inputs'))
    ap.add_argument('--any-packages', action='store_true',
                    help='take the packages in <inputs>/apks-dot as they are, whatever versions the list names')
    ap.add_argument('--release', default='first', help='what /etc/techo5-release says')
    ap.add_argument('--ramdisk-out', help='also write the ramdisk here')
    ap.add_argument('-o', '--output', default=j(REPO, 'build', 'techo5-doebrite-boot_b.img'))
    a = ap.parse_args()
    chain = bootchain(a.mt8167)

    source = crumpet.read(a.boot)
    if is_wrapped(source):
        source = unwrap(source, a.boot)
    header, kernel = crumpet.parse_boot(source, a.boot)
    kernel = crumpet.with_stub(kernel, a.slot_entry or j(os.path.expanduser(a.mt8167), 'assets', 'root-adb', 'slot-entry.bin'))
    ramdisk, entries, raw = crumpet.initramfs(a)
    print('initramfs: %d entries, %d bytes raw, %d bytes gzip' % (entries, raw, len(ramdisk)))
    # The crumpet's limit is kept, though this loader has none of its own: it is what the ramdisk is made to fit.
    if len(ramdisk) > crumpet.RAMDISK_MAX:
        sys.exit('too large: the ramdisk may take %d bytes' % crumpet.RAMDISK_MAX)
    inner = crumpet.boot_image(header, kernel, ramdisk)
    try:
        image, about = chain.wrap_boot_image(inner, crumpet.read(a.lk), a.slot)
    except ImportError:
        sys.exit("this Python has no keystone, which the container is made with: use echo-mt8167-installer's own (.venv)")
    except ValueError as e:
        sys.exit('echo-mt8167-installer does not make a boot image of these: %s' % e)
    # Taken apart again: this kernel, byte for byte, and this ramdisk, in the slot asked for.
    if len(image) != crumpet.BOOT_MAX or not is_wrapped(image):
        sys.exit('the image is not one this loader boots')
    _, again = crumpet.parse_boot(unwrap(image, 'the image'), 'the image')
    if again[crumpet.MTK_HDR:] != kernel[crumpet.MTK_HDR:] or wrapped_ramdisk(image)[1] != ramdisk or \
            b'androidboot.slot_suffix=_' + a.slot.encode() not in image[64:576].split(b'\0')[0].split():
        sys.exit('the image does not read back as it was made')
    os.makedirs(os.path.dirname(os.path.abspath(a.output)), exist_ok=True)
    for path, data in ((a.ramdisk_out, ramdisk), (a.output, image)):
        if path:
            with open(path, 'wb') as f:
                f.write(data)
    print('image: %s, for slot %s, %s of %d bytes used (sha256 %s)'
          % (a.output, a.slot.upper(), int(about['payload_end'], 16), crumpet.BOOT_MAX, hashlib.sha256(image).hexdigest()))


if __name__ == '__main__':
    main()
