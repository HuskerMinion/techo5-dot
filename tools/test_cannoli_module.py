"""Tests for tools/cannoli_module.py, the check that a module loads on an Echo Dot 5th gen's own kernel, on
made-up kernels and modules. Run: python3 -m unittest tools/test_cannoli_module.py"""
import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cannoli_module as cm  # noqa: E402

PAST = 'SMP preempt mod_unload modversions ARMv7 p2v8 '
VERMAGIC = {8349: '5.4.86-ab0013323246848 ' + PAST, 8888: '5.4.86-ab0013759592448 ' + PAST}

# The made-up kernel's exports: __ksymtab, then __ksymtab_gpl, each sorted by name.
PLAIN = sorted(['kfree', 'memcpy', 'module_layout', 'printk', 'strcmp', 'usleep_range'] + ['fill_%02d' % i for i in range(20)])
GPL = sorted(['gpio_request_one', 'i2c_smbus_xfer', 'of_find_property', 'platform_device_add', 'regulator_put'] +
             ['g_fill_%02d' % i for i in range(20)])
CRCS = {n: struct.unpack('<I', hashlib.sha256(n.encode()).digest()[:4])[0] for n in PLAIN + GPL}
STOCK_IMPORTS = ['module_layout', 'printk', 'kfree', 'fill_03', 'of_find_property', 'g_fill_01', 'g_fill_17']
IMPORTS = ['module_layout', 'printk', 'memcpy', 'usleep_range', 'regulator_put', 'i2c_smbus_xfer']


def make_kernel(crcs=None, release='-ab0013323246848'):
    """A bare 5.4 ARM Image with what kcrc.py reads: names, export tables and their CRCs."""
    crcs, base = crcs or CRCS, 0xc0008000
    img = bytearray(b'Linux version 5.4.86' + release.encode() + b' (test)\n\0')
    at = {}
    for n in PLAIN + GPL:
        at[n] = base + len(img)
        img += n.encode() + b'\0'
    img += b'\0' * (-len(img) % 4 + 16)
    for n in PLAIN + GPL:  # value, name, namespace
        img += struct.pack('<3I', 0xc0800000, at[n], 0)
    img += b'\0' * 32
    for table in (PLAIN, GPL):
        img += b''.join(struct.pack('<I', crcs[n]) for n in table) + b'\0' * 32
    return bytes(img)


def make_fit(kernel):
    """A FIT with one image of type kernel, as the Dot 5's boot.img has it."""
    strings = b'type\0data\0'

    def prop(name, data):
        return struct.pack('>3I', 3, len(data), strings.index(name)) + data + b'\0' * (-len(data) % 4)
    tree = (struct.pack('>I', 1) + b'\0' * 4 + struct.pack('>I', 1) + b'kernel\0\0' + prop(b'type', b'kernel\0') +
            prop(b'data', kernel) + struct.pack('>3I', 2, 2, 9))
    head = 40
    total = head + len(tree) + len(strings)
    return struct.pack('>10I', 0xd00dfeed, total, head, head + len(tree), head, 17, 16, 0, len(strings), len(tree)) + tree + strings


def make_ko(imports=IMPORTS, vermagic=VERMAGIC[8349], name='cannoli_hwfixup', crcs=None, uncounted=(), machine=40):
    """A 32-bit ARM .ko with the sections the kernel checks. uncounted: symbols imported with no CRC."""
    crcs = crcs or CRCS
    strtab, symtab = b'\0', b'\0' * 16
    for n in [i for i in imports if i != 'module_layout'] + list(uncounted):
        symtab += struct.pack('<IIIBBH', len(strtab), 0, 0, 0x10, 0, 0)
        strtab += n.encode() + b'\0'
    sections = [
        ('', 0, b'', 0),
        ('.modinfo', 1, b'license=GPL\0name=' + name.encode() + b'\0vermagic=' + vermagic.encode() + b'\0', 0),
        ('__versions', 1, b''.join(struct.pack('<I60s', crcs[n], n.encode()) for n in imports), 0),
        ('.symtab', 2, symtab, 4),
        ('.strtab', 3, strtab, 0),
    ]
    shstr = b''.join(s[0].encode() + b'\0' for s in sections) + b'.shstrtab\0'
    sections.append(('.shstrtab', 3, shstr, 0))
    body, heads, at = b'', b'', 0
    for sname, kind, data, link in sections:
        heads += struct.pack('<10I', at, kind, 0, 0, 52 + len(body), len(data), link, 0, 1, 0)
        at += len(sname) + 1
        body += data + b'\0' * (-len(data) % 4)
    return (b'\x7fELF\x01\x01\x01' + b'\0' * 9 + struct.pack('<HHIIIIIHHHHHH', 1, machine, 1, 0, 0, 52 + len(body), 0, 52, 0, 0,
                                                            40, len(sections), len(sections) - 1) + body + heads)


def stock_ko(build=8349, name='mac80211'):
    return make_ko(STOCK_IMPORTS, VERMAGIC[build], name)


class Check(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.boot = self.put('boot_a.img', make_fit(make_kernel()))
        self.stock = [self.put('stock.ko', stock_ko())]

    def put(self, name, data):
        path = os.path.join(self.d, name)
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def check(self, data, **kw):
        return cm.check(self.put('cannoli_hwfixup.ko', data), self.boot, self.stock, **kw)

    def refused(self, data, *texts, **kw):
        with self.assertRaises(cm.Mismatch) as e:
            self.check(data, **kw)
        for text in texts:
            self.assertIn(text, str(e.exception))

    def test_a_module_that_fits(self):
        self.assertEqual(self.check(make_ko(), name='cannoli_hwfixup'), len(IMPORTS))

    def test_the_same_module_fits_8888s_kernel(self):
        # Its release word is another; the kernel, having MODVERSIONS, compares vermagic past it.
        self.boot = self.put('boot_a.img', make_fit(make_kernel(release='-ab0013759592448')))
        self.stock = [self.put('stock.ko', stock_ko(8888))]
        self.assertEqual(self.check(make_ko()), len(IMPORTS))

    def test_vermagic_is_compared_as_the_build_does(self):
        # cannoli_check_vermagic: ours has 8349's release word whichever kernel it is for.
        for build in VERMAGIC:
            self.stock = [self.put('stock.ko', stock_ko(build))]
            self.refused(make_ko(vermagic=VERMAGIC[8888]), 'is built for kernel')
            self.refused(make_ko(vermagic=VERMAGIC[8349].replace('preempt ', '')), 'is built for kernel')
            self.refused(make_ko(vermagic=VERMAGIC[8349].rstrip()), 'is built for kernel')
            self.refused(make_ko(vermagic=''), 'is built for kernel')

    def test_another_stock_kernel_is_refused(self):
        self.stock = [self.put('stock.ko', make_ko(STOCK_IMPORTS, '5.4.86-ab0099999999999 ' + PAST, 'mac80211'))]
        self.refused(make_ko(), "this Dot's own drivers are for kernel")

    def test_the_rule_is_cannoli_kernel_shs(self):
        with open(os.path.join(HERE, 'linux', 'cannoli-kernel.sh'), encoding='utf-8') as f:
            sh = f.read()
        self.assertEqual(re.search(r'^RELEASE=(\S+)$', sh, re.M).group(1), cm.RELEASE)
        self.assertEqual(tuple(re.search(r'^STOCK_RELEASES="(.*)"$', sh, re.M).group(1).split()), cm.STOCK_RELEASES)
        self.assertIn('want="%s$RELEASE ${stock#* }"' % cm.KERNEL, sh)

    def test_a_crc_that_differs_is_refused(self):
        for symbol in ('module_layout', 'regulator_put'):
            self.refused(make_ko(crcs=dict(CRCS, **{symbol: CRCS[symbol] ^ 1})), 'does not match', '1 of 6', symbol)

    def test_a_kernel_whose_struct_changed_is_refused(self):
        self.boot = self.put('boot_a.img', make_fit(make_kernel(dict(CRCS, i2c_smbus_xfer=0x12345678))))
        self.refused(make_ko(), 'i2c_smbus_xfer', 'the kernel has 12345678')

    def test_a_symbol_the_kernel_lacks_is_refused(self):
        self.refused(make_ko(IMPORTS + ['not_there'], crcs=dict(CRCS, not_there=1)), 'not found: not_there')

    def test_an_import_without_a_crc_is_refused(self):
        self.refused(make_ko(uncounted=['strcmp']), 'carries no CRC for strcmp')
        self.refused(make_ko(IMPORTS[1:]), 'carries no CRC for module_layout')

    def test_a_file_cut_short_is_refused_wherever_it_ends(self):
        whole = make_ko()
        for n in range(0, len(whole), 7):
            self.refused(whole[:n], 'no ELF header' if n < 4 else 'cut short')

    def test_a_damaged_file_never_crashes_the_check(self):
        whole = bytearray(make_ko())
        for at in list(range(4, 52)) + list(range(len(whole) - 240, len(whole))):
            bad = bytearray(whole)
            bad[at] ^= 0xff
            try:
                cm.Module(self.put('m.ko', bytes(bad)))
            except cm.Mismatch:
                pass

    def test_what_is_not_a_module_is_refused(self):
        self.refused(b'', 'not a kernel module')
        self.refused(b'<html>404</html>' * 100, 'not a kernel module')
        self.refused(make_ko(machine=183), 'not a 32-bit ARM kernel module')
        self.refused(make_ko().replace(b'__versions', b'__nothings'), 'no __versions section')
        with self.assertRaises(cm.Mismatch):
            cm.check(os.path.join(self.d, 'nothing.ko'), self.boot, self.stock)

    def test_another_module_is_refused(self):
        self.refused(make_ko(name='btmtksdio'), 'is the module btmtksdio, not cannoli_hwfixup', name='cannoli_hwfixup')

    def test_no_stock_drivers_or_no_kernel(self):
        self.stock = []
        self.refused(make_ko(), "none of this Dot's own drivers")
        self.stock = [self.put('stock.ko', stock_ko())]
        self.boot = self.put('boot_a.img', b'\0' * 4096)
        self.refused(make_ko(), 'no kernel found')
        self.assertEqual(cm.stock_modules(os.path.join(self.d, 'none')), [])

    def test_from_the_command_line(self):
        for data, code, text in ((make_ko(), 0, 'fits: the vermagic and 6 of 6'), (b'x', 1, 'does not fit')):
            r = subprocess.run([sys.executable, os.path.join(HERE, 'cannoli_module.py'), self.put('m.ko', data), self.boot] +
                               self.stock, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(r.returncode, code, r.stdout)
            self.assertIn(text, r.stdout.decode())


class Pin(unittest.TestCase):
    """tools/linux/cannoli-hwfixup/SHA256SUMS: the one module a release carries, and the source it was built from."""

    def test_the_source_is_the_one_the_pinned_module_was_built_from(self):
        folder = os.path.join(HERE, 'linux', 'cannoli-hwfixup')
        with open(os.path.join(folder, 'SHA256SUMS'), encoding='ascii') as f:
            pins = dict(reversed(line.rstrip('\n').split('  ')) for line in f)
        self.assertEqual(set(pins), {'cannoli_hwfixup.ko', 'cannoli_hwfixup.c', 'ring_id.h', 'Kbuild'})
        self.assertRegex(pins.pop('cannoli_hwfixup.ko'), r'^[0-9a-f]{64}$')
        for name, want in pins.items():
            with open(os.path.join(folder, name), 'rb') as f:
                got = hashlib.sha256(f.read().replace(b'\r\n', b'\n')).hexdigest()
            self.assertEqual(got, want, '%s changed: build the module again, check it against every stock kernel '
                                        '(docs/building.md) and pin the new one' % name)


if __name__ == '__main__':
    unittest.main()
