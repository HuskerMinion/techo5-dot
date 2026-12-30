#!/usr/bin/env python3
"""Whether a kernel module fits an Echo Dot 5th gen's own stock kernel, checked before slot B is written.

    python3 tools/cannoli_module.py <module.ko> <stock boot.img> <stock module>...

The release carries one cannoli_hwfixup.ko for every Fire OS build TECHO5 takes, on both Echo Dot 5th gen
models. The kernel has MODVERSIONS, so it refuses a module whose vermagic or import CRCs are not its own,
and slot B would then come up with no sound and no LED ring. These are the checks the module's build makes
(tools/linux/cannoli-kernel.sh, cannoli_check_vermagic and cannoli_check_imports), in Python alone, so that
the installer makes them on Windows and macOS too, against the backup of the unit it is about to write.
"""
import os
import re
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
KCRC = os.path.join(HERE, 'linux', 'kcrc.py')

# As cannoli-kernel.sh has them: the release our modules are built with (8349's), and the stock releases they
# are checked against (8349's and 8888's). With MODVERSIONS the kernel compares vermagic past the release.
KERNEL = '5.4.86'
RELEASE = '-ab0013323246848'
STOCK_RELEASES = ('-ab0013323246848', '-ab0013759592448')

NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_.]*')
EM_ARM, ET_REL = 40, 1


class Mismatch(Exception):
    """Why a module does not fit the kernel, in words for the person installing."""


class Module:
    """The parts of a 32-bit ARM .ko the kernel checks: .modinfo, __versions and the symbols it imports."""

    def __init__(self, path):
        self.path = path
        try:
            with open(path, 'rb') as f:
                data = f.read()
        except OSError as e:
            raise Mismatch('%s cannot be read (%s)' % (path, e))
        if data[:4] != b'\x7fELF':
            raise Mismatch('%s is not a kernel module (no ELF header)' % path)
        try:
            self._parse(data)
        except (struct.error, ValueError, IndexError):
            raise Mismatch('%s is damaged or cut short' % path)

    def _parse(self, data):
        if len(data) < 52:
            raise ValueError('short')
        kind, machine = struct.unpack_from('<HH', data, 16)
        if data[4:6] != b'\x01\x01' or kind != ET_REL or machine != EM_ARM:
            raise Mismatch('%s is not a 32-bit ARM kernel module' % self.path)
        shoff, = struct.unpack_from('<I', data, 32)
        shentsize, shnum, shstrndx = struct.unpack_from('<HHH', data, 46)
        if shentsize != 40 or not shnum or shstrndx >= shnum:
            raise ValueError('section headers')
        heads = [struct.unpack_from('<10I', data, shoff + 40 * i) for i in range(shnum)]

        def body(head):
            if head[1] == 8:  # SHT_NOBITS: nothing in the file
                return b''
            if head[4] + head[5] > len(data):
                raise ValueError('a section past the end')
            return data[head[4]:head[4] + head[5]]

        def text(table, at):
            return table[at:table.index(b'\0', at)].decode('ascii')

        bodies = [body(h) for h in heads]
        names = [text(bodies[shstrndx], h[0]) for h in heads]

        def one(name):
            if names.count(name) != 1:
                raise Mismatch('%s has no %s section: not a module built for this kernel' % (self.path, name))
            return bodies[names.index(name)]

        self.info = {}
        for entry in one('.modinfo').split(b'\0'):
            key, eq, value = entry.decode('ascii').partition('=')
            if eq:
                self.info.setdefault(key, value)
        # struct modversion_info: unsigned long crc; char name[60].
        versions = one('__versions')
        if not versions or len(versions) % 64:
            raise ValueError('__versions')
        self.versions = {}
        for at in range(0, len(versions), 64):
            name = text(versions[at + 4:at + 64], 0)
            if not NAME.fullmatch(name):
                raise ValueError('a symbol name')
            self.versions[name], = struct.unpack_from('<I', versions, at)
        symtab = one('.symtab')
        strtab = bodies[heads[names.index('.symtab')][6]]
        self.imports = set()
        for at in range(0, len(symtab), 16):
            name, _, _, _, _, section = struct.unpack_from('<IIIBBH', symtab, at)
            if at and section == 0:  # SHN_UNDEF; the first entry is always empty
                self.imports.add(text(strtab, name))

    @property
    def vermagic(self):
        return self.info.get('vermagic', '')


def check_vermagic(module, stock):
    """cannoli_check_vermagic's rule: the stock module is 5.4.86 with one of the stock releases, and ours has
    RELEASE for its release and the stock one's vermagic, byte for byte, past it."""
    release, _, rest = stock.vermagic.partition(' ')
    if release not in [KERNEL + r for r in STOCK_RELEASES]:
        raise Mismatch("this Dot's own drivers are for kernel '%s', and TECHO5's are for %s with %s"
                       % (stock.vermagic, KERNEL, ' or '.join(STOCK_RELEASES)))
    want = '%s%s %s' % (KERNEL, RELEASE, rest)
    if module.vermagic != want:
        raise Mismatch("%s is built for kernel '%s', and this Dot needs '%s'" % (module.path, module.vermagic, want))


def stock_crcs(boot, stock, symbols):
    """{symbol: CRC} as the kernel in boot exports them, read by kcrc.py. It runs on its own: it stops the
    program it runs in when a kernel cannot be read."""
    cmd = [sys.executable, KCRC]
    for path in stock:
        cmd += ['--check', path]
    r = subprocess.run(cmd + [boot] + sorted(symbols), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE)
    if r.returncode != 0:
        said = [l for l in r.stderr.decode('utf-8', 'replace').splitlines() if l.strip() and not l.startswith('#')]
        raise Mismatch("this Dot's kernel (%s) does not give the symbols the module needs: %s"
                       % (boot, (said[-1] if len(said[-1]) < 200 else said[-1][:200] + '...') if said else 'kcrc.py failed'))
    crcs = {}
    for line in r.stdout.decode('ascii', 'replace').splitlines():
        crc, name = line.split('\t')[:2]
        crcs[name] = int(crc, 16)
    return crcs


def check(path, boot, stock, name=None):
    """Raises Mismatch unless the module at path loads on the kernel in boot, the unit's own stock boot image,
    whose stock modules are the files in stock. Returns the number of import CRCs compared, all equal."""
    module = Module(path)
    if name and module.info.get('name') != name:
        raise Mismatch('%s is the module %s, not %s' % (path, module.info.get('name') or 'of no name', name))
    if not stock:
        raise Mismatch("there are none of this Dot's own drivers to check %s against" % path)
    stock = sorted(stock)
    check_vermagic(module, Module(stock[0]))
    # module_layout is the kernel's struct module; an import with no CRC is one the kernel would refuse.
    missing = sorted((module.imports | {'module_layout'}) - set(module.versions))
    if missing:
        raise Mismatch('%s carries no CRC for %s' % (path, ', '.join(missing)))
    have = stock_crcs(boot, stock, module.versions)
    bad = ['%s (%08x, the kernel has %s)' % (n, crc, '%08x' % have[n] if n in have else 'none')
           for n, crc in sorted(module.versions.items()) if have.get(n) != crc]
    if bad:
        raise Mismatch('%s does not match this Dot\'s kernel in %d of %d symbols: %s'
                       % (path, len(bad), len(module.versions), ', '.join(bad[:4]) + (', ...' if len(bad) > 4 else '')))
    return len(module.versions)


def stock_modules(folder):
    """The unit's own drivers in its backup (m0/modules)."""
    if not os.path.isdir(folder):
        return []
    return sorted(os.path.join(folder, n) for n in os.listdir(folder) if n.endswith('.ko'))


def main():
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    try:
        n = check(sys.argv[1], sys.argv[2], sys.argv[3:])
    except Mismatch as e:
        sys.exit('does not fit: %s' % e)
    print("fits: the vermagic and %d of %d import CRCs are this kernel's" % (n, n))


if __name__ == '__main__':
    main()
