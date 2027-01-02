#!/usr/bin/env python3
"""Build the boot image of the Echo 3rd gen (pascal): TECHO5's initramfs (tools/linux/init-crumpet) for boot_b.

    <python> tools/linux/build-pascal-image.py --mt8167 <folder> --lk <lk_b> -o build/techo5-pascal-boot_b.img

<python> is the one echo-mt8167-installer made for itself: its tools/doebrite_bootchain.py, which puts the image in the
form this Echo's loader starts, needs the keystone assembler. --lk is the unit's own lk_b. The ramdisk is the one the
2019 Echo Dot 3 has (build-crumpet-image.py), and the other inputs are the same.

The kernel is the one that project downloads from Amazon (donor-cache/zImage-dtb), known by its sha256: it is the only
one TECHO5 has run on here. An image has Amazon's kernel and the unit's own loader in it: never redistributable.
install-pascal.py runs this.
"""
import argparse
import hashlib
import importlib.util
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))

KERNEL_SHA256 = '9feec449569221dd7830ecc4b60b7bd0024730a1e29aac5f2405b6136a3ca9ef'
BOOT_BYTES = 15990784
# The kernel's options. The loader adds its own between the two, the UBI ones among them, without which the kernel finds
# no store. USB is kept at 12 Mbit/s: on pogo pins or thin wires the faster one fails (error -71), and the USB console is
# the way to see what a unit that does not start is doing.
HEADER = 'bootopt=64S3,32N2,32N2 initrd=@INITRD@ androidboot.selinux=permissive'
ROOT = 'rdinit=/init root=/dev/ram loglevel=7 musb_hdrc.speed=0'

# The loader does not read the device tree's options. It makes its own: the first 199 characters of the image header's,
# then two texts of its own, of which the second starts Fire OS. So ROOT goes over that one, in memory, by the code
# echo-mt8167-installer runs inside the loader. That code also turns the watchdog off, as its rescue system does.
HEADER_MAX = 199
ROOT_TEXT = 0x41E34591
STOCK_ROOT = (b'skip_initramfs ubi.block=1,%d root=/dev/dm-0 dm="system none ro,0 1 android-verity /dev/ubiblock1_%d"')
WATCHDOG_OFF = 0x41E12D1C


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def plain_image(crumpet, kernel, ramdisk):
    """An ordinary boot image, which wrap() takes apart again."""
    header = bytearray(crumpet.PAGE)
    header[:8] = b'ANDROID!'
    struct.pack_into('<8I', header, 8, len(kernel), crumpet.KERNEL_ADDR, len(ramdisk), crumpet.RAMDISK_ADDR, 0, 0x40F00000,
                     crumpet.TAGS_ADDR, crumpet.PAGE)
    return bytes(header) + crumpet.pad(kernel) + crumpet.pad(ramdisk)


def started_by(stage2):
    """stage2, the code run inside the loader, which then also writes ROOT and turns the watchdog off."""
    mark = '    ldr  r0, =msg_ok\n'
    if stage2.count(mark) != 1:
        raise ValueError('its start code has changed')
    extra = ('    ldr r0, =%#x\n    ldr r1, =techo5_root\ntecho5_copy:\n    ldrb r2, [r1]\n    strb r2, [r0]\n    adds r0, #1\n'
             '    adds r1, #1\n    cmp r2, #0\n    bne techo5_copy\n    bl #%#x\n' % (ROOT_TEXT, WATCHDOG_OFF))
    return stage2.replace(mark, extra + mark) + '\ntecho5_root:\n    .asciz "%s"\n' % ROOT


def wrap(chain, image, lk):
    """image in the form this Echo's loader starts from boot_b, with TECHO5's kernel options."""
    at = 0x200 + ROOT_TEXT - chain.LK_BASE_VA
    if lk[at:at + len(STOCK_ROOT) + 1] != STOCK_ROOT + b'\0' or len(ROOT) > len(STOCK_ROOT):
        raise ValueError("the loader's own options are not where they should be")

    def options(_, address, size, __):
        text = HEADER.replace('@INITRD@', '%#x,%#x' % (address, size))
        if len(text) > HEADER_MAX:
            raise ValueError('the kernel options are too long')
        return text.encode('ascii') + b'\0'

    stage2 = chain._stage2_source
    chain._build_cmdline, chain._stage2_source = options, lambda board: started_by(stage2(board))
    return chain.wrap_boot_image(image, lk, 'b', 'pascal')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--mt8167', required=True, help="echo-mt8167-installer's folder, a version that supports this Echo")
    ap.add_argument('--lk', required=True, help="the unit's own lk_b")
    ap.add_argument('--inputs', default=os.environ.get('TECHO5_INPUTS') or os.path.join(REPO, 'inputs'))
    ap.add_argument('--any-packages', action='store_true',
                    help='take the packages in <inputs>/apks-dot as they are, whatever versions the list names')
    ap.add_argument('--release', default='first', help='what /etc/techo5-release says')
    ap.add_argument('-o', '--output', default=os.path.join(REPO, 'build', 'techo5-pascal-boot_b.img'))
    a = ap.parse_args()

    crumpet = load_module('build_crumpet_image', os.path.join(HERE, 'build-crumpet-image.py'))
    folder = os.path.abspath(os.path.expanduser(a.mt8167))
    kernel = crumpet.read(os.path.join(folder, 'donor-cache', 'zImage-dtb'))
    if hashlib.sha256(kernel).hexdigest() != KERNEL_SHA256:
        sys.exit('%s/donor-cache/zImage-dtb is not the kernel TECHO5 was tried with on this Echo' % folder)
    sys.path.insert(0, os.path.join(folder, 'tools'))
    try:
        chain = load_module('doebrite_bootchain', os.path.join(folder, 'tools', 'doebrite_bootchain.py'))
    except ImportError as e:
        sys.exit("echo-mt8167-installer's tools do not load (%s): run this with that project's own Python" % e)

    if 'pascal' not in getattr(chain, 'BOARDS', ()):
        sys.exit('this echo-mt8167-installer does not support the Echo 3rd gen')

    ramdisk, entries, _ = crumpet.initramfs(a)
    if len(ramdisk) > crumpet.RAMDISK_MAX:
        sys.exit('the ramdisk is too large: %d bytes of %d' % (len(ramdisk), crumpet.RAMDISK_MAX))
    try:
        image, about = wrap(chain, plain_image(crumpet, kernel, ramdisk), crumpet.read(a.lk))
    except ValueError as e:
        sys.exit("echo-mt8167-installer cannot make a boot image for this Echo's loader: %s" % e)
    if len(image) != BOOT_BYTES or image[:8] != b'ANDROID!' or about.get('slot') != 'b':
        sys.exit('the image is not as it should be (%d bytes)' % len(image))
    os.makedirs(os.path.dirname(os.path.abspath(a.output)), exist_ok=True)
    with open(a.output, 'wb') as f:
        f.write(image)
    print('image: %s, %d files in its ramdisk (sha256 %s)' % (a.output, entries, hashlib.sha256(image).hexdigest()))


if __name__ == '__main__':
    main()
