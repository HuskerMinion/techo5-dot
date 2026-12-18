#!/usr/bin/env python3
"""What the ELF files in a root filesystem tree need from each other: each one's DT_NEEDED and DT_SONAME,
read from its dynamic section with nothing but the standard library (no readelf, no pyelftools), and the
shared libraries no program in the tree reaches through DT_NEEDED.

    python3 tools/linux/elfdeps.py <unpacked rootfs>          the libraries nothing loads through DT_NEEDED
    python3 tools/linux/elfdeps.py --tar <rootfs.tar.gz>      the same, from the tarball

A library only ever dlopen()ed (an ALSA or GIO module, a BlueZ plugin) shows up as unreached here too: what
this lists is a candidate to check, not proof on its own. build-dot-rootfs.py's DROP_UNUSED says, for each
file it leaves out, why nothing on the board opens it, and its check_image() uses this to check that every
library a program in the built image needs is in it.
"""
import argparse
import os
import struct
import sys
import tarfile

PT_DYNAMIC, PT_INTERP = 2, 3
DT_NULL, DT_NEEDED, DT_STRTAB, DT_SONAME = 0, 1, 5, 14


class ELF:
    """The parts of one ELF file this needs: its type, interpreter, DT_NEEDED and DT_SONAME."""

    def __init__(self, data):
        if data[:4] != b'\x7fELF':
            raise ValueError('not an ELF file')
        cls, enc = data[4], data[5]
        if cls not in (1, 2) or enc not in (1, 2):
            raise ValueError('unknown ELF class or byte order')
        e = '<' if enc == 1 else '>'
        self.bits = 32 if cls == 1 else 64
        if self.bits == 32:
            (self.type, self.machine, _, _, phoff, _, _, _, phentsize, phnum) = struct.unpack_from(e + 'HHIIIIIHHH', data, 16)
        else:
            (self.type, self.machine, _, _, phoff, _, _, _, phentsize, phnum) = struct.unpack_from(e + 'HHIQQQIHHH', data, 16)
        segs = []
        for i in range(phnum):
            off = phoff + i * phentsize
            if self.bits == 32:
                p_type, p_offset, p_vaddr, _, p_filesz, _, _, _ = struct.unpack_from(e + 'IIIIIIII', data, off)
            else:
                p_type, _, p_offset, p_vaddr, _, p_filesz, _, _ = struct.unpack_from(e + 'IIQQQQQQ', data, off)
            segs.append((p_type, p_offset, p_vaddr, p_filesz))
        self.interp = None
        for p_type, p_offset, _, p_filesz in segs:
            if p_type == PT_INTERP:
                self.interp = data[p_offset:p_offset + p_filesz].split(b'\0', 1)[0].decode()
        self.needed, self.soname = [], None
        dyn = [s for s in segs if s[0] == PT_DYNAMIC]
        if not dyn:
            return
        _, off, _, size = dyn[0]
        fmt, step = (e + 'iI', 8) if self.bits == 32 else (e + 'qQ', 16)
        entries = []
        for pos in range(off, off + size - step + 1, step):
            tag, val = struct.unpack_from(fmt, data, pos)
            if tag == DT_NULL:
                break
            entries.append((tag, val))
        strtab = [v for t, v in entries if t == DT_STRTAB]
        if not strtab:
            return
        # DT_STRTAB is an address: the file offset is found through the PT_LOAD that holds it.
        stroff = None
        for p_type, p_offset, p_vaddr, p_filesz in segs:
            if p_type == 1 and p_vaddr <= strtab[0] < p_vaddr + p_filesz:
                stroff = strtab[0] - p_vaddr + p_offset
        if stroff is None:
            return

        def string(i):
            end = data.index(b'\0', stroff + i)
            return data[stroff + i:end].decode()
        self.needed = [string(v) for t, v in entries if t == DT_NEEDED]
        sonames = [string(v) for t, v in entries if t == DT_SONAME]
        self.soname = sonames[0] if sonames else None


def read_tree(root):
    """{path in the tree: bytes or a symlink target} for an unpacked tree: files read, symlinks kept."""
    out = {}
    for d, _, files in os.walk(root):
        for f in files:
            full = os.path.join(d, f)
            rel = os.path.relpath(full, root).replace(os.sep, '/')
            if os.path.islink(full):
                out[rel] = ('link', os.readlink(full))
            elif os.path.isfile(full):
                with open(full, 'rb') as fh:
                    out[rel] = ('file', fh.read())
    return out


def read_tar(path):
    """The same from a tarball; a hard link is read as the file it names."""
    out = {}
    with tarfile.open(path, 'r:*') as tf:
        for m in tf:
            name = m.name[2:] if m.name.startswith('./') else m.name
            name = name.strip('/')
            if m.issym():
                out[name] = ('link', m.linkname)
            elif m.isfile():
                f = tf.extractfile(m)
                out[name] = ('file', f.read() if f else b'')
            elif m.islnk():
                target = m.linkname[2:] if m.linkname.startswith('./') else m.linkname
                out[name] = out.get(target.strip('/'), ('file', b''))
    return out


def resolve(tree, path, depth=0):
    """Follow symlinks inside the tree; the final path, or None when it leads out of it or nowhere."""
    if depth > 40:
        return None
    kind = tree.get(path)
    if kind is None:
        return None
    if kind[0] == 'link':
        target = kind[1]
        if target.startswith('/'):
            nxt = target.lstrip('/')
        else:
            nxt = os.path.normpath(os.path.join(os.path.dirname(path), target)).replace(os.sep, '/')
        return resolve(tree, nxt, depth + 1)
    return path


LIBDIRS = ('lib', 'usr/lib', 'usr/local/lib')

# Names musl's dynamic linker answers itself, with libc: a program linked against them needs no file.
MUSL_BUILTIN = frozenset(('libc.so', 'libdl.so', 'libm.so', 'libpthread.so', 'librt.so', 'libutil.so',
                          'libxnet.so', 'libresolv.so', 'libcrypt.so'))
ET_REL = 1


def is_program(path, e):
    """A program rather than a shared object: it has an interpreter, or is a plain executable, or is a
    static position-independent one (ET_DYN with neither interpreter nor SONAME, not named .so, such as
    Alpine's busybox.static)."""
    if e.interp or e.type == 2:
        return True
    return e.type == 3 and e.soname is None and '.so' not in os.path.basename(path)


def closure(tree):
    """(elfs, reached, unreached): every ELF file in the tree by path, the files some program reaches through
    DT_NEEDED (programs included), and the shared libraries none does."""
    elfs = {}
    for p, (kind, data) in tree.items():
        if kind == 'file' and data[:4] == b'\x7fELF':
            try:
                e = ELF(data)
            except (ValueError, struct.error):
                continue
            if e.type != ET_REL:  # kernel modules: the kernel loads those
                elfs[p] = e
    by_name = {}
    for d in LIBDIRS:
        for p in tree:
            if os.path.dirname(p) == d:
                real = resolve(tree, p)
                if real in elfs:
                    by_name.setdefault(os.path.basename(p), real)
    roots = [p for p, e in elfs.items() if is_program(p, e)]
    reached, todo = set(), list(roots)
    while todo:
        p = todo.pop()
        if p in reached:
            continue
        reached.add(p)
        interp = elfs[p].interp
        if interp:
            real = resolve(tree, interp.lstrip('/'))
            if real in elfs:
                todo.append(real)
        for n in elfs[p].needed:
            real = by_name.get(n)
            if real:
                todo.append(real)
    unreached = sorted(p for p, e in elfs.items() if p not in reached and not is_program(p, e))
    return elfs, reached, unreached


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('path', help='an unpacked tree, or with --tar a tarball')
    ap.add_argument('--tar', action='store_true')
    a = ap.parse_args()
    tree = read_tar(a.path) if a.tar else read_tree(a.path)
    elfs, reached, unreached = closure(tree)
    missing = sorted({n for p in reached for n in elfs[p].needed
                      if n not in MUSL_BUILTIN and not any(resolve(tree, d + '/' + n) for d in LIBDIRS)})
    for p in unreached:
        print('%9d %s' % (len(tree[p][1]), p))
    if missing:
        print('needed but not in the tree: %s' % ' '.join(missing), file=sys.stderr)
    print('%d ELF files, %d reached, %d libraries unreached (%d bytes)' % (
        len(elfs), len(reached), len(unreached), sum(len(tree[p][1]) for p in unreached)), file=sys.stderr)


if __name__ == '__main__':
    main()
