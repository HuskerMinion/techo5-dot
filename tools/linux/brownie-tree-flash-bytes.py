#!/usr/bin/env python3
"""Print what a Dot 4 (brownie) root filesystem tarball takes on UBIFS flash, in bytes.

    brownie-tree-flash-bytes.py ROOTFS.tar.gz
    brownie-tree-flash-bytes.py --check         only that liblzo2 is there

The number goes to mkmanifest: -brownie-tree-flash-bytes for the 4.9 tarball, -brownie618-tree-flash-bytes for the
tarball made in the same build as the 6.18 image. Only the number is on stdout. Make it again for every tarball.

The model: each 4 KiB block is one data node (48-byte header, 8-byte aligned), compressed as the kernel does
(lzo1x_1), or raw when that saves less than 64 bytes. An inode node is 160 bytes, a directory entry 56 plus the name.
The index is 20 bytes a node, two thirds full. Needs liblzo2 (Debian/Ubuntu: liblzo2-2).
"""
import ctypes
import ctypes.util
import sys
import tarfile

BLOCK = 4096


def align(n):
    return (n + 7) & ~7


def compressor():
    lib = ctypes.CDLL(ctypes.util.find_library("lzo2") or "liblzo2.so.2")
    work = ctypes.create_string_buffer(1 << 18)  # lzo1x_1 needs 128 KiB on 64-bit
    out = ctypes.create_string_buffer(BLOCK + BLOCK // 16 + 67)

    def size(block):
        n = ctypes.c_size_t(len(out))
        if lib.lzo1x_1_compress(block, ctypes.c_size_t(len(block)), out, ctypes.byref(n), work) != 0:
            sys.exit("lzo1x_1_compress failed")
        return n.value

    return size


def tree_bytes(path):
    size = compressor()
    data = meta = nodes = files = 0
    with tarfile.open(path) as tar:
        for m in tar:
            meta += 160 + align(56 + len(m.name.rsplit("/", 1)[-1].encode()) + 1)
            nodes += 2
            if m.issym():
                meta += align(len(m.linkname.encode()))
            if not m.isfile():
                continue
            files += 1
            body = tar.extractfile(m).read()
            for i in range(0, len(body), BLOCK):
                block = body[i:i + BLOCK]
                n = size(block)
                if len(block) < 128 or len(block) - n < 64:
                    n = len(block)
                data += align(48 + n)
                nodes += 1
    if not files:
        sys.exit(f"{path}: no files in it")
    return data + meta + nodes * 20 * 3 // 2


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        compressor()
        sys.exit(0)
    if len(sys.argv) != 2 or sys.argv[1].startswith("-"):
        sys.exit(__doc__)
    print(tree_bytes(sys.argv[1]))
