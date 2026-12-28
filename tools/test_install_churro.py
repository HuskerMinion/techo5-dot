"""Offline unit tests for tools/install-churro.py (no Echo Pop attached, no network).

Run: python3 -m unittest tools/test_install_churro.py
"""
import contextlib
import hashlib
import importlib.util
import io
import lzma
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
spec = importlib.util.spec_from_file_location('install_churro', os.path.join(HERE, 'install-churro.py'))
ic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ic)
import techo5lib  # noqa: E402

ic.check_ssh_identity = lambda identity, pub: None  # the keys here are placeholders; test_install_brownie.py tests it

SERIAL = 'G0000CHURROTEST1'
SERIAL_TWO = 'G0000CHURROTEST2'
TEST_IP = '198.51.100.42'
TEST_IP_NEW = '198.51.100.77'
TEST_PUBKEY = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAILM+f5z7H9fF0b1xK2mN3pQ4rS5tU6vW7xY8zA9bC0dE test@host'


def _align4(data):
    return data + b'\0' * (-len(data) % 4)


def make_newc_cpio(entries, xz=False):
    """Build a valid SVR4 newc cpio archive from {name: bytes}."""
    out = bytearray()
    ino = 1
    for name, payload in list(entries.items()) + [('TRAILER!!!', b'')]:
        nb = name.encode('ascii') + b'\0'
        mode = 0 if name == 'TRAILER!!!' else 0o100755
        hdr = (
            '070701'
            f'{ino:08x}{mode:08x}{0:08x}{0:08x}{1:08x}{0:08x}'
            f'{len(payload):08x}{0:08x}{0:08x}{0:08x}{0:08x}'
            f'{len(nb):08x}{0:08x}'
        ).encode('ascii')
        ino += 1
        out.extend(hdr)
        out.extend(nb)
        out.extend(b'\0' * (-len(out) % 4))
        out.extend(payload)
        out.extend(b'\0' * (-len(out) % 4))
    raw = bytes(out)
    return lzma.compress(raw) if xz else raw


class MiniFitBuilder:
    """Build valid FDT/FIT binaries in memory for unit tests."""

    def __init__(self):
        self.strings = bytearray()
        self.str_off = {}

    def _name_off(self, name):
        b = name.encode('ascii') + b'\0'
        if b not in self.str_off:
            self.str_off[b] = len(self.strings)
            self.strings.extend(b)
        return self.str_off[b]

    def _encode_node(self, name, tree):
        out = bytearray()
        out.extend(struct.pack('>I', 1))
        out.extend(_align4(name.encode('ascii') + b'\0'))
        for k, v in tree.get('_props', []):
            val = v if isinstance(v, (bytes, bytearray)) else str(v).encode('ascii') + b'\0'
            out.extend(struct.pack('>III', 3, len(val), self._name_off(k)))
            out.extend(_align4(bytes(val)))
        for child_name, child_tree in tree.get('_children', []):
            out.extend(self._encode_node(child_name, child_tree))
        out.extend(struct.pack('>I', 2))
        return bytes(out)

    @classmethod
    def build(cls, root):
        b = cls()
        struct_bytes = b._encode_node('', root) + struct.pack('>I', 9)
        off_rsv = 40
        rsv = b'\0' * 16
        off_struct = off_rsv + len(rsv)
        off_strings = off_struct + len(struct_bytes)
        total = off_strings + len(b.strings)
        hdr = struct.pack(
            '>10I',
            0xD00DFEED, total, off_struct, off_strings, off_rsv,
            17, 16, 0, len(b.strings), len(struct_bytes),
        )
        return hdr + rsv + struct_bytes + bytes(b.strings)


class FakeFit:
    """Drop-in stand-in matching laser_os.fit.Fit's interface used by install-churro.py."""

    def __init__(self, data):
        if len(data) < 40 or data[:4] != b'\xd0\x0d\xfe\xed':
            raise ValueError('not FDT')
        (magic, self.total, self.so, self.st, rsv, ver, lver,
         cpuid, self.sz_str, self.sz) = struct.unpack('>10I', data[:40])
        if self.total > len(data) or self.so + self.sz > self.total or self.st + self.sz_str > self.total:
            raise ValueError('truncated FDT')
        self.data = bytes(data)
        self.struct = self.data[self.so:self.so + self.sz]
        self.strings = self.data[self.st:self.st + self.sz_str]
        self.nodes = {}
        self.props = {}
        self._tokens = []
        self._parse()

    def _parse(self):
        p = 0
        stack = []
        starts = []
        while p + 4 <= len(self.struct):
            t0 = p
            tag = struct.unpack('>I', self.struct[p:p + 4])[0]
            p += 4
            if tag == 1:
                end = self.struct.index(b'\0', p)
                nm = self.struct[p:end].decode('ascii')
                p = (end + 4) & ~3
                stack.append(nm)
                path = '/' + '/'.join(stack[1:]) if len(stack) > 1 else '/'
                starts.append((path, t0))
                self._tokens.append(('B', t0, p, path, nm))
            elif tag == 2:
                path, nstart = starts.pop()
                stack.pop()
                self.nodes[path] = (nstart, p)
                self._tokens.append(('E', t0, p, path, ''))
            elif tag == 3:
                ln, noff = struct.unpack('>II', self.struct[p:p + 8])
                p += 8
                nend = self.strings.index(b'\0', noff)
                pnm = self.strings[noff:nend].decode('ascii')
                v0 = p
                p = (p + ln + 3) & ~3
                path = '/' + '/'.join(stack[1:]) if len(stack) > 1 else '/'
                self.props[(path, pnm)] = (t0, p, v0, ln)
                self._tokens.append(('P', t0, p, path, pnm))
            elif tag == 4:
                self._tokens.append(('N', t0, p, None, None))
            elif tag == 9:
                break
            else:
                raise ValueError('bad FDT tag %d' % tag)

    def prop(self, node, name):
        _, _, v0, ln = self.props[(node, name)]
        return self.struct[v0:v0 + ln]

    def prop_replace(self, node, name, value):
        t0, t1, _, _ = self.props[(node, name)]
        noff = struct.unpack('>I', self.struct[t0 + 8:t0 + 12])[0]
        raw = struct.pack('>III', 3, len(value), noff) + _align4(value)
        return raw, (t0, t1)

    def signed_stream(self, sig_node):
        hn = [s.decode('ascii') for s in self.prop(sig_node, 'hashed-nodes').split(b'\0') if s]
        hs_off, hs_len = struct.unpack('>2I', self.prop(sig_node, 'hashed-strings'))
        inc_set = set(hn)
        out = bytearray()
        for kind, a, b, path, nm in self._tokens:
            if kind in ('B', 'E') and path in inc_set:
                out.extend(self.struct[a:b])
            elif kind == 'P' and path in inc_set and nm != 'data':
                out.extend(self.struct[a:b])
        out.extend(struct.pack('>I', 9))
        out.extend(self.strings[hs_off:hs_off + hs_len])
        return bytes(out)


class FakeSigMod:
    IMAGE = '/images/kernel-1'
    SIG = '/configurations/conf-1/signature-1'

    @staticmethod
    def _mgf1(seed, length):
        return b''.join(
            hashlib.sha256(seed + i.to_bytes(4, 'big')).digest()
            for i in range((length + 31) // 32)
        )[:length]

    @classmethod
    def sign_pss(cls, msg, n, d):
        klen = (n.bit_length() + 7) // 8
        mhash = hashlib.sha256(msg).digest()
        salt = b'\x42' * 32
        h = hashlib.sha256(b'\0' * 8 + mhash + salt).digest()
        ps = b'\0' * (klen - len(salt) - 32 - 2)
        db = bytearray(ps + b'\x01' + salt)
        masked = bytearray(a ^ b for a, b in zip(db, cls._mgf1(h, len(db))))
        masked[0] &= 0x7F
        em = bytes(masked) + h + b'\xbc'
        s = pow(int.from_bytes(em, 'big'), d, n)
        return s.to_bytes(klen, 'big')

    @classmethod
    def sign_pkcs1_v15_sha256(cls, msg, n, d):
        klen = (n.bit_length() + 7) // 8
        digest = hashlib.sha256(msg).digest()
        suffix = b'\x00' + ic.PKCS1_SHA256_DER + digest
        pad_len = klen - 2 - len(suffix)
        em = b'\x00\x01' + (b'\xff' * pad_len) + suffix
        return pow(int.from_bytes(em, 'big'), d, n).to_bytes(klen, 'big')

    @classmethod
    def verify_pss(cls, fit, key):
        sig = fit.prop(cls.SIG, 'value')
        mod = int.from_bytes(key.prop('/signature/key-fit', 'rsa,modulus'), 'big')
        exp = int.from_bytes(key.prop('/signature/key-fit', 'rsa,exponent'), 'big')
        klen = (mod.bit_length() + 7) // 8
        em = pow(int.from_bytes(sig, 'big'), exp, mod).to_bytes(klen, 'big')
        if em[-1] != 0xBC:
            return False
        h = em[-33:-1]
        masked = em[:-33]
        db = bytearray(a ^ b for a, b in zip(masked, cls._mgf1(h, len(masked))))
        db[0] &= 0x7F
        if 1 not in db:
            return False
        sep = db.index(1)
        if any(db[:sep]):
            return False
        digest = hashlib.sha256(fit.signed_stream(cls.SIG)).digest()
        return hashlib.sha256(b'\0' * 8 + digest + bytes(db[sep + 1:])).digest() == h


class FakeImgMod:
    @staticmethod
    def rebuild(fit, edits):
        structure = bytearray(fit.struct)
        for start, end, val in sorted(edits, reverse=True):
            structure[start:end] = val
        shift = len(structure) - fit.sz
        header = bytearray(fit.data[:fit.so])
        struct.pack_into('>I', header, 4, fit.total + shift)
        struct.pack_into('>I', header, 12, fit.st + shift)
        struct.pack_into('>I', header, 36, len(structure))
        return bytes(header) + bytes(structure) + fit.data[fit.st:fit.total]

    @classmethod
    def shadow(cls, stock, key, payload):
        start, end = stock.nodes[FakeSigMod.IMAGE]
        selected = bytearray(stock.struct[start:end])
        for node, prop, val in (
            (FakeSigMod.IMAGE, 'data', payload),
            (FakeSigMod.IMAGE + '/hash-1', 'value', hashlib.sha256(payload).digest()),
        ):
            off = stock.props[(node, prop)][2] - start
            selected[off:off + len(val)] = val
        a, b, _, _ = stock.props[(FakeSigMod.IMAGE, 'data')]
        archive = stock.struct[start:a] + stock.struct[b:end]
        rep = bytes(selected) + struct.pack('>I', 1) + b'archive\0' + archive + struct.pack('>II', 4, 2)
        sig_prop, (sa, sb) = stock.prop_replace(
            FakeSigMod.SIG, 'hashed-nodes',
            stock.prop(FakeSigMod.SIG, 'hashed-nodes').replace(b'/images/kernel-1', b'/images/archive/kernel-1'),
        )
        out = cls.rebuild(stock, [(start, end, rep), (sa, sb, sig_prop)])
        out += b'\0' * (-len(out) % 4096)
        return out


class FakeFitMod:
    Fit = FakeFit


def _next_prime(n):
    small = (3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59, 61, 67, 71, 73, 79, 83, 89, 97)
    n |= 1
    while any(n % q == 0 for q in small) or any(pow(a, n - 1, n) != 1 for a in (2, 3, 5)):
        n += 2
    return n


_P1 = _next_prime((3 << 1022) + 1)
_P2 = _next_prime(_P1 + 2)
_RSA_N = _P1 * _P2
_RSA_E = 65537
_RSA_D = pow(_RSA_E, -1, (_P1 - 1) * (_P2 - 1))


def make_test_bl2_and_uboot(build_id='2023', anti_rollback=2):
    key_fdt = MiniFitBuilder.build({
        '_children': [('signature', {
            '_children': [('key-fit', {
                '_props': [
                    ('rsa,modulus', _RSA_N.to_bytes(256, 'big')),
                    ('rsa,exponent', _RSA_E.to_bytes(4, 'big')),
                ],
            })],
        })],
    })
    bl2 = b'MMM\x01' + b'\0' * 256 + key_fdt + b'\xff' * 128

    spec_entry = ic.UBOOT_BUILDS[build_id]
    plen = spec_entry['payload_len']
    pay = bytearray(b'\x11' * plen)
    pay[ic.UNLOCK_OFF:ic.UNLOCK_OFF + 8] = bytes.fromhex(spec_entry['unlock_old'])
    pay[ic.EL3_OFF:ic.EL3_OFF + 4] = bytes.fromhex(ic.EL3_OLD)

    ver_bytes = (b'\x00U-Boot 2019.04-g566fab8\x00' if build_id == '2023'
                 else b'\x00U-Boot 2019.04-g71f44a240c\x00')
    pay[0x2000:0x2000 + len(ver_bytes)] = ver_bytes

    env_blob = b'\x00' + ic.ENV_BOOT_RD_OLD + ic.ENV_REC_RD_OLD + ic.ENV_MTK_BOOT_OLD
    pay[0xA678B:0xA678B + len(env_blob)] = env_blob

    # Embed key-fireos-production + 256B RSA-2048 modulus + 8B exponent + R_AARCH64_RELATIVE entries.
    kfp_off = 0xB8C60
    mod_off = 0xA8229
    exp_off = 0xA8330
    rela_off = 0xE0000
    struct_vma = ic.UBOOT_LOAD_VMA + 0xD3060
    pay[kfp_off:kfp_off + 22] = b'key-fireos-production\x00'
    pay[mod_off:mod_off + 256] = _RSA_N.to_bytes(256, 'big')
    pay[exp_off:exp_off + 8] = _RSA_E.to_bytes(8, 'big')
    rela_blob = (
        struct.pack('<3Q', struct_vma + 0, 0x403, ic.UBOOT_LOAD_VMA + kfp_off)
        + struct.pack('<3Q', struct_vma + 8, 0x403, ic.UBOOT_LOAD_VMA + kfp_off)
        + struct.pack('<3Q', struct_vma + 40, 0x403, ic.UBOOT_LOAD_VMA + mod_off)
        + struct.pack('<3Q', struct_vma + 64, 0x403, ic.UBOOT_LOAD_VMA + exp_off)
    )
    pay[rela_off:rela_off + len(rela_blob)] = rela_blob

    cave_body = bytearray(b' ' * ic.FDT_HELP_LEN)
    cave_body[:len(ic.FDT_HELP_HEAD)] = ic.FDT_HELP_HEAD
    cave_body[-len(ic.FDT_HELP_TAIL):] = ic.FDT_HELP_TAIL
    cave_off = 0xD3D70
    pay[cave_off - 1] = 0
    pay[cave_off:cave_off + ic.FDT_HELP_LEN] = cave_body
    pay[cave_off + ic.FDT_HELP_LEN] = 0
    pay_bytes = bytes(pay)

    hn = b'\0'.join([
        b'/', b'/configurations/conf-1', b'/images/kernel-1', b'/images/kernel-1/hash-1',
    ]) + b'\0'

    def make_fit(sig_val):
        tmp = MiniFitBuilder.build({
            '_props': [('description', 'U-Boot FIT')],
            '_children': [
                ('images', {'_children': [
                    ('kernel-1', {
                        '_props': [('data', pay_bytes)],
                        '_children': [('hash-1', {'_props': [
                            ('algo', 'sha256'),
                            ('value', hashlib.sha256(pay_bytes).digest()),
                        ]})],
                    }),
                ]}),
                ('configurations', {'_children': [
                    ('conf-1', {
                        '_props': [
                            ('kernel', 'kernel-1'),
                            ('anti-rollback-version', struct.pack('>I', anti_rollback)),
                        ],
                        '_children': [('signature-1', {'_props': [
                            ('hashed-nodes', hn),
                            ('hashed-strings', struct.pack('>2I', 0, 0)),
                            ('value', sig_val),
                        ]})],
                    }),
                ]}),
            ],
        })
        ff = FakeFit(tmp)
        hs_prop, (ha, hb) = ff.prop_replace(FakeSigMod.SIG, 'hashed-strings', struct.pack('>2I', 0, ff.sz_str))
        return FakeImgMod.rebuild(ff, [(ha, hb, hs_prop)])

    unsigned = FakeFit(make_fit(b'\0' * 256))
    sig = FakeSigMod.sign_pss(unsigned.signed_stream(FakeSigMod.SIG), _RSA_N, _RSA_D)
    signed_fit = make_fit(sig)
    assert FakeSigMod.verify_pss(FakeFit(signed_fit), FakeFit(key_fdt))
    return bl2, signed_fit, pay_bytes


def make_test_stock_tee_vol(vol_size=ic.VOLMAX['tee2']):
    """Build a synthetic BL2-key-fit RSA-PSS signed tee FIT matching Amazon's conf_1/signature_1 layout."""
    tee_data = b'MTK-BL31-TEE' * 16
    sig_path = '/configurations/conf_1/signature_1'
    hn = b'\0'.join([b'/', b'/configurations/conf_1', b'/images/tee_1', b'/images/tee_1/hash_1']) + b'\0'

    def build_raw(sig_val):
        tmp = MiniFitBuilder.build({
            '_props': [('description', 'TEE FIT')],
            '_children': [
                ('images', {'_children': [
                    ('tee_1', {
                        '_props': [('data', tee_data)],
                        '_children': [('hash_1', {'_props': [
                            ('algo', 'sha256'),
                            ('value', hashlib.sha256(tee_data).digest()),
                        ]})],
                    }),
                ]}),
                ('configurations', {'_children': [
                    ('conf_1', {
                        '_props': [
                            ('kernel', 'tee_1'),
                            ('anti-rollback-version', struct.pack('>I', 2)),
                        ],
                        '_children': [('signature_1', {'_props': [
                            ('hashed-nodes', hn),
                            ('hashed-strings', struct.pack('>2I', 0, 0)),
                            ('value', sig_val),
                        ]})],
                    }),
                ]}),
            ],
        })
        ff = FakeFit(tmp)
        hs_prop, (ha, hb) = ff.prop_replace(sig_path, 'hashed-strings', struct.pack('>2I', 0, ff.sz_str))
        return FakeImgMod.rebuild(ff, [(ha, hb, hs_prop)])

    unsigned = FakeFit(build_raw(b'\0' * 256))
    sig = FakeSigMod.sign_pss(unsigned.signed_stream(sig_path), _RSA_N, _RSA_D)
    raw_fit = build_raw(sig)
    return raw_fit + b'\xff' * (vol_size - len(raw_fit))


def make_test_stock_boot_vol(vol_size=ic.VOLMAX['boot_a'], tag=b'FIREOS'):
    """Build a synthetic Fire OS PKCS#1 v1.5 RSA-2048 signed boot FIT matching stock boot_a / boot_b."""
    kdata = tag * 32
    sig_path = '/configurations/conf-1/signature-1'
    hn = b'\0'.join([b'/', b'/configurations/conf-1', b'/images/kernel-1', b'/images/kernel-1/hash-1']) + b'\0'

    def build_raw(sig_val):
        tmp = MiniFitBuilder.build({
            '_props': [('description', 'Fire OS Boot FIT')],
            '_children': [
                ('images', {'_children': [
                    ('kernel-1', {
                        '_props': [('data', kdata)],
                        '_children': [('hash-1', {'_props': [
                            ('algo', 'sha256'),
                            ('value', hashlib.sha256(kdata).digest()),
                        ]})],
                    }),
                ]}),
                ('configurations', {'_children': [
                    ('conf-1', {
                        '_props': [('kernel', 'kernel-1')],
                        '_children': [('signature-1', {'_props': [
                            ('algo', 'sha256,rsa2048'),
                            ('key-name-hint', 'fireos-production'),
                            ('hashed-nodes', hn),
                            ('hashed-strings', struct.pack('>2I', 0, 0)),
                            ('value', sig_val),
                        ]})],
                    }),
                ]}),
            ],
        })
        ff = FakeFit(tmp)
        hs_prop, (ha, hb) = ff.prop_replace(sig_path, 'hashed-strings', struct.pack('>2I', 0, ff.sz_str))
        return FakeImgMod.rebuild(ff, [(ha, hb, hs_prop)])

    unsigned = FakeFit(build_raw(b'\0' * 256))
    sig = FakeSigMod.sign_pkcs1_v15_sha256(unsigned.signed_stream(sig_path), _RSA_N, _RSA_D)
    raw_fit = build_raw(sig)
    return raw_fit + b'\xff' * (vol_size - len(raw_fit))


def make_test_kernel_fit(ro_ubi=True, compat='amazon,churro', bad_hash=False, raw_rw=False, cpio_files=None):
    parts = []
    for idx, (_, name, _) in enumerate(ic.RAW_MTD_PARTITIONS):
        props = [('label', name)]
        if not (raw_rw and idx == 0):
            props.append(('read-only', b''))
        parts.append(('partition@%x' % idx, {'_props': props}))
    ubi_props = [('label', 'ubi0')]
    if ro_ubi:
        ubi_props.append(('read-only', b''))
    parts.append(('partition@7', {'_props': ubi_props}))

    dtb = MiniFitBuilder.build({
        '_props': [('compatible', compat.encode('ascii') + b'\0mediatek,mt8519\0')],
        '_children': [('spi', {'_children': [('partitions', {'_children': parts})]})],
    })
    if cpio_files is None:
        cpio_files = (
            {'init': b'#!/bin/sh\n', 'sbin/t5-ubiattach': b'ELF', 'bin/bench-net': b'sh'}
            if ro_ubi else
            {'init': b'#!/bin/sh\n', 'init.rescue': b'sh', 'sbin/t5-ubiattach': b'ELF', 'sbin/slotctl': b'ELF'}
        )
    rdata = make_newc_cpio(cpio_files, xz=True)
    kdata = b'KERNEL618' * 32
    khash = hashlib.sha256(b'tampered' if bad_hash else kdata).digest()
    dhash = hashlib.sha256(dtb).digest()
    rhash = hashlib.sha256(rdata).digest()
    return MiniFitBuilder.build({
        '_children': [('images', {'_children': [
            ('kernel-1', {
                '_props': [('data', kdata)],
                '_children': [('hash-1', {'_props': [('algo', 'sha256'), ('value', khash)]})],
            }),
            ('fdt-1', {
                '_props': [('data', dtb)],
                '_children': [('hash-1', {'_props': [('algo', 'sha256'), ('value', dhash)]})],
            }),
            ('ramdisk-1', {
                '_props': [('data', rdata)],
                '_children': [('hash-1', {'_props': [('algo', 'sha256'), ('value', rhash)]})],
            }),
        ]})],
    })


def make_test_rootfs(path, release='techo5-churro v0.0.0-test'):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tf:
        ti = tarfile.TarInfo('etc/techo5-release')
        data = (release + '\n').encode('utf-8')
        ti.size = len(data)
        tf.addfile(ti, io.BytesIO(data))
    with open(path, 'wb') as f:
        f.write(buf.getvalue())


class VolumeAndFastbootGuards(unittest.TestCase):
    def test_alternating_raw_mtd_order_matches_churro_dtb(self):
        self.assertEqual(
            [name for _, name, _ in ic.RAW_MTD_PARTITIONS],
            ['brhgptlk_0', 'reserve_0', 'brhgptlk_1', 'reserve_1', 'brhgptlk_2', 'reserve_2', 'brhgptlk_3'],
        )

    def test_writable_volumes_pass_within_limits(self):
        for vol in ('boot_b', 'tee2', 'uboot_b', 'misc'):
            ic.check_flash_volume(vol, 4096)
            ic.check_flash_volume(vol, ic.VOLMAX[vol])
            with self.assertRaises(techo5lib.Fail):
                ic.check_flash_volume(vol, ic.VOLMAX[vol] + 1)
            with self.assertRaises(techo5lib.Fail):
                ic.check_flash_volume(vol, 0)

    def test_raw_mtd_prefixes_special_and_slot_a_are_refused(self):
        forbidden = (
            '', 'b', 'm', 'br', 'brh', 'brhgptlk_', 'brhgptlk_0', 'brhgptlk_3',
            'ml', 'mlk', 'mlk1', 'mlk4', 'res', 'reserve_0', 'ubi', 'ubi0', 'ubi0_8',
            'unlock', 'otucert', 'otucode', 'format_ubi',
            'uboot_a', 'tee1', 'boot_a', 'system_a', 'system_b', 'userdata', 'idme_nand', 'persist',
            'boot_b/../uboot_a', 'BOOT_B',
        )
        for bad in forbidden:
            with self.assertRaises(techo5lib.Fail, msg=bad):
                ic.check_flash_volume(bad, 4096)

    def test_avb_footer_is_refused(self):
        ic.check_avb_absent(b'\0' * 128, 'clean')
        avb = b'\0' * 200 + b'AVBf' + b'\0' * 60
        with self.assertRaises(techo5lib.Fail):
            ic.check_avb_absent(avb, 'bad.img')

    def test_fastboot_version_gate(self):
        with mock.patch('subprocess.run') as mrun:
            mrun.return_value = subprocess.CompletedProcess(['fastboot'], 0, 'fastboot version 34.0.5-debian\n', '')
            self.assertIn('34.0.5', ic.check_fastboot_version())
            for bad_ver in ('fastboot version 33.0.3\n', 'fastboot version 35.0.2\n', 'unknown\n'):
                mrun.return_value = subprocess.CompletedProcess(['fastboot'], 0, bad_ver, '')
                with self.assertRaises(techo5lib.Fail):
                    ic.check_fastboot_version()

    def test_ram_loader_session_guards_and_serial_masking(self):
        replies = {
            ('devices',): (0, '%s\tfastboot\n' % SERIAL),
            ('getvar', 'version-bootloader'): (0, 'version-bootloader: U-Boot 2019.04-g566fab8\nFinished.'),
            ('getvar', 'product'): (0, 'product: churro\nFinished.'),
            ('getvar', 't5'): (1, "getvar:t5 FAILED (remote: 'Variable not implemented')"),
            ('getvar', 'bootimage_size'): (0, 'bootimage_size: c1c000\nFinished.'),
            ('getvar', 'has-slot:misc'): (1, "getvar:has-slot:misc FAILED (remote: 'Variable not implemented')"),
            ('getvar', 'max-download-size'): (0, 'max-download-size: 0x1e00000\nFinished.'),
        }
        flashed = []

        def fake_fb(args, timeout):
            key = tuple(args[:2]) if args[0] != 'flash' else ('flash', args[1])
            if args[0] == 'flash':
                flashed.append((args[1], os.stat(args[2]).st_mode & 0o777, os.path.getsize(args[2])))
                return 0, "Sending '%s'\nOKAY\nWriting '%s'\nOKAY\nFinished." % (args[1], args[1])
            return replies[key]

        rl = ic.RamLoader('fastboot')
        with mock.patch.object(ic, 'find_pop_fastboot_usb', return_value=[SERIAL]), \
                mock.patch.object(rl, '_run_fb', side_effect=fake_fb):
            with self.assertRaises(techo5lib.Fail):
                rl.getvar_raw('partition-size:boot_b')
            with self.assertRaises(techo5lib.Fail):
                rl.flash('misc', ic.build_misc_image('b'))

            rl.verify_session('U-Boot 2019.04-g566fab8')
            size, _ = rl.flash('misc', ic.build_misc_image('b'))
            self.assertEqual(size, ic.LEB_SIZE)
            self.assertEqual(flashed, [('misc', 0o600, ic.LEB_SIZE)])

            replies[('getvar', 't5')] = (0, 't5: 2cnf (%s)\nFinished.' % SERIAL)
            with self.assertRaises(techo5lib.Fail) as ctx:
                rl.verify_session('U-Boot 2019.04-g566fab8')
            self.assertNotIn(SERIAL, str(ctx.exception))
            self.assertIn('<serial>', str(ctx.exception))

            replies[('getvar', 't5')] = (1, "FAILED (remote: 'Variable not implemented')")
            replies[('devices',)] = (0, '%s\tfastboot\n' % SERIAL_TWO)
            with mock.patch.object(ic, 'find_pop_fastboot_usb', return_value=[SERIAL_TWO]):
                with self.assertRaises(techo5lib.Fail) as ctx2:
                    rl.verify_session('U-Boot 2019.04-g566fab8')
                self.assertIn('changed across phases', str(ctx2.exception))


class LoaderSynthesisAndToolchain(unittest.TestCase):
    def test_synthetic_2023_and_8349_loader_synthesis_and_anti_rollback(self):
        stub = b'\x1f\x20\x03\xd5' * 64 + bytes.fromhex('e0039fd6')
        # The 8349 RAM loader answers TECHO5's same-length version marker (see install-churro.py).
        for build_id, want_ver in (('2023', 'U-Boot 2019.04-g566fab8'), ('8349', 'U-Boot 2019.04-tffffffffff')):
            bl2, stock_ub, pay_bytes = make_test_bl2_and_uboot(build_id)
            patched_table = dict(ic.UBOOT_BUILDS[build_id],
                                 payload_sha256=ic.sha(pay_bytes),
                                 access_sha256=None, techo5b_sha256=None)
            with mock.patch.dict(ic.UBOOT_BUILDS, {build_id: patched_table}):
                got_id, got_ver, access_img, techo5b_img = ic.build_loaders_from_bytes(
                    FakeFitMod, FakeImgMod, FakeSigMod, stock_ub, bl2, stub
                )
                # Shadowed FIT is refused by identify_stock_uboot (prevents --restore from TECHO5 dump).
                with self.assertRaises(techo5lib.Fail):
                    ic.identify_stock_uboot(FakeFitMod, FakeSigMod, techo5b_img, bl2)
            self.assertEqual(got_id, build_id)
            self.assertEqual(got_ver, want_ver)
            self.assertEqual(len(access_img), ic.UBOOT_SLOT_SIZE)
            self.assertEqual(len(techo5b_img), ic.UBOOT_SLOT_SIZE)

        # Wrong anti-rollback version (e.g. 3 > 2, which would burn eFuse) is refused.
        bl2_ar3, stock_ar3, pay_ar3 = make_test_bl2_and_uboot('2023', anti_rollback=3)
        with mock.patch.dict(ic.UBOOT_BUILDS, {'2023': dict(ic.UBOOT_BUILDS['2023'], payload_sha256=ic.sha(pay_ar3))}):
            with self.assertRaises(techo5lib.Fail) as ctx:
                ic.identify_stock_uboot(FakeFitMod, FakeSigMod, stock_ar3, bl2_ar3)
            self.assertIn('anti-rollback-version', str(ctx.exception))

    def test_pad_env_refuses_bare_dollar_and_trailing_semicolon(self):
        with self.assertRaises(techo5lib.Fail):
            ic._pad_env(b'mtk_boot=ubi read $loadaddr boot_b;bootm $loadaddr', 60)
        with self.assertRaises(techo5lib.Fail):
            ic._pad_env(b'mtk_boot=run b;fastboot usb 0;', 60)

    @unittest.skipUnless(
        shutil.which('aarch64-linux-gnu-as') and shutil.which('aarch64-linux-gnu-objcopy')
        and shutil.which('aarch64-linux-gnu-gcc'),
        'AArch64 GNU cross-toolchain not installed',
    )
    def test_assemble_el3_stub_and_compile_ubiwipe(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, 'scripts'))
            with open(os.path.join(d, 'scripts', 'uboot-el3-handoff.S'), 'w') as f:
                f.write('.text\n.rept 64\nnop\n.endr\neret\n')
            stub = ic.assemble_el3_stub(d)
            self.assertEqual(len(stub), 260)
            self.assertEqual(stub[-4:], bytes.fromhex('e0039fd6'))

            out_bin = ic.build_ubiwipe(os.path.join(d, 'churro-ubiwipe'))
            self.assertTrue(os.path.isfile(out_bin))
            if shutil.which('qemu-aarch64'):
                r = subprocess.run(['qemu-aarch64', out_bin], capture_output=True, text=True)
                self.assertEqual(r.returncode, 2)
                self.assertIn('usage: churro-ubiwipe', r.stderr)


class ConfigBlobFitsAndPrivacy(unittest.TestCase):
    def test_dropbear_host_key_and_t5conf_validation(self):
        priv, pub = ic.make_dropbear_ed25519_host_key(b'\x33' * 32)
        self.assertEqual(len(priv), 83)
        self.assertEqual(ic.dropbear_pubkey_line(priv), pub)
        self.assertRegex(pub, ic.HOSTKEY)
        self.assertIsNotNone(techo5lib._point_decompress(priv[51:83]))

        wconf = ic.wpa_network_block(techo5lib.wifi_conf('OfficeIoT', 'correct-horse-battery'))
        self.assertNotIn('OfficeIoT', wconf)
        self.assertNotIn('correct-horse-battery', wconf)
        blob = ic.build_t5conf(wconf, TEST_PUBKEY + '\n', priv, 'churro')
        self.assertEqual(len(blob), ic.LEB_SIZE)
        self.assertEqual(ic.check_t5conf(blob),
                         {'authorized_keys', 'dropbear_ed25519_host_key', 'hostname', 'wpa.conf'})

        bad_tail = bytearray(blob)
        bad_tail[-1] = 0x00
        with self.assertRaises(techo5lib.Fail):
            ic.check_t5conf(bytes(bad_tail))

    def test_kernel_fit_checks_dtb_and_cpio_ramdisk_entries(self):
        with tempfile.TemporaryDirectory() as d:
            ro = os.path.join(d, 'ro.fit')
            rw = os.path.join(d, 'boot.fit')
            plain_bench = os.path.join(d, 'plain-bench.fit')
            ram_only_rw = os.path.join(d, 'ram-only-rw.fit')
            pathlib.Path(ro).write_bytes(make_test_kernel_fit(ro_ubi=True))
            pathlib.Path(rw).write_bytes(make_test_kernel_fit(ro_ubi=False))
            # Plain boot-churro.fit lacks sbin/t5-ubiattach: rejected offline for --ro-fit!
            pathlib.Path(plain_bench).write_bytes(
                make_test_kernel_fit(ro_ubi=True, cpio_files={'init': b'sh', 'bin/bench-net': b'sh'})
            )
            # Single-CPU RAM-only RW FIT lacks sbin/slotctl: rejected offline for --boot-fit!
            pathlib.Path(ram_only_rw).write_bytes(
                make_test_kernel_fit(ro_ubi=False, cpio_files={'init': b'sh', 'sbin/t5-ubiattach': b'ELF'})
            )

            ic.check_kernel_fit(FakeFitMod, ro, want_ro=True, flag_name='--ro-fit')
            ic.check_kernel_fit(FakeFitMod, rw, want_ro=False, flag_name='--boot-fit')
            with self.assertRaises(techo5lib.Fail):
                ic.check_kernel_fit(FakeFitMod, plain_bench, want_ro=True, flag_name='--ro-fit')
            with self.assertRaises(techo5lib.Fail):
                ic.check_kernel_fit(FakeFitMod, ram_only_rw, want_ro=False, flag_name='--boot-fit')
            with self.assertRaises(techo5lib.Fail):
                ic.check_kernel_fit(FakeFitMod, rw, want_ro=True, flag_name='--ro-fit')
            with self.assertRaises(techo5lib.Fail):
                ic.check_kernel_fit(FakeFitMod, ro, want_ro=False, flag_name='--boot-fit')

    def test_per_unit_private_dir_isolation_and_gitignore(self):
        with tempfile.TemporaryDirectory() as d:
            work = os.path.join(d, 'churro-work')
            p1 = ic.unit_private_dir(work, SERIAL)
            p2 = ic.unit_private_dir(work, SERIAL_TWO)
            self.assertNotEqual(p1, p2)
            self.assertNotIn(SERIAL, p1)
            self.assertNotIn(SERIAL_TWO, p2)
            self.assertEqual(os.stat(work).st_mode & 0o777, 0o700)
            self.assertEqual(os.stat(p1).st_mode & 0o777, 0o700)
        repo = ic.repo_root()
        r = subprocess.run(
            ['git', '-C', repo, 'check-ignore', '-q', 'churro-work/private/x/assistant.key'],
            capture_output=True,
        )
        self.assertEqual(r.returncode, 0, 'churro-work/ must be ignored by .gitignore')


class ProductionShellAndConsoleTests(unittest.TestCase):
    """Directly execute install-churro.py's own RO_PRECHECK_SH, RO_VERIFY_SH, UNIT_SERIAL_SH,
    pop_console_run, back_up_unit_ro, verify_stock_restore_set, and provision_rescue_and_slots."""

    def _build_ro_sysfs(self, root, flags='0x800', ecc='0', upd='0', corr='0', vol_bytes=b'ABCD' + b'\xff' * 8):
        sys_dir = os.path.join(root, 'sys')
        dev_dir = os.path.join(root, 'dev')
        os.makedirs(dev_dir, exist_ok=True)
        names = [n for _, n, _ in ic.RAW_MTD_PARTITIONS] + ['ubi0']
        for i, nm in enumerate(names):
            md = os.path.join(sys_dir, 'class', 'mtd', f'mtd{i}')
            os.makedirs(md, exist_ok=True)
            pathlib.Path(os.path.join(md, 'name')).write_text(nm + '\n')
            pathlib.Path(os.path.join(md, 'flags')).write_text((flags if i == 7 else '0x800') + '\n')
            pathlib.Path(os.path.join(md, 'ecc_failures')).write_text((ecc if i == 7 else '0') + '\n')
        ud = os.path.join(sys_dir, 'class', 'ubi', 'ubi0')
        vd = os.path.join(ud, 'ubi0_0')
        os.makedirs(vd, exist_ok=True)
        pathlib.Path(os.path.join(ud, 'ro_mode')).write_text('1\n')
        pathlib.Path(os.path.join(vd, 'name')).write_text('boot_b\n')
        pathlib.Path(os.path.join(vd, 'usable_eb_size')).write_text('4\n')
        pathlib.Path(os.path.join(vd, 'reserved_ebs')).write_text('3\n')
        pathlib.Path(os.path.join(vd, 'upd_marker')).write_text(upd + '\n')
        pathlib.Path(os.path.join(vd, 'corrupted')).write_text(corr + '\n')
        pathlib.Path(os.path.join(dev_dir, 'ubi0_0')).write_bytes(vol_bytes)
        dmesg_bin = os.path.join(root, 'fake-dmesg')
        pathlib.Path(dmesg_bin).write_text('#!/bin/sh\necho "UBI: attached mtd7, corrupted PEBs: 0"\n')
        os.chmod(dmesg_bin, 0o755)
        return {'T5_SYS': sys_dir, 'T5_DEV': dev_dir, 'T5_DMESG': dmesg_bin, 'PATH': os.environ.get('PATH', '')}

    def test_production_ro_verify_sh_on_fixtures(self):
        payload = b'ABCD'
        psha = ic.sha(payload)
        call = f'{ic.RO_VERIFY_SH}\nvol_check boot_b 4 {psha}\n'
        with tempfile.TemporaryDirectory() as d:
            env = self._build_ro_sysfs(d, vol_bytes=payload + b'\xff' * 8)
            r = subprocess.run(['sh', '-c', call], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('OK boot_b (4 bytes, tail 8 FF)', r.stdout)

            # Short read (4 of 12 bytes) fails closed in production RO_VERIFY_SH.
            env = self._build_ro_sysfs(d, vol_bytes=payload)
            r = subprocess.run(['sh', '-c', call], env=env, capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('short read (4 of 12)', r.stderr)

            # Non-0xFF byte in tail fails closed.
            env = self._build_ro_sysfs(d, vol_bytes=payload + b'\xff' * 7 + b'\xfe')
            r = subprocess.run(['sh', '-c', call], env=env, capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('non-0xFF tail', r.stderr)

            # Padded decimal 01024, writable 0x400, upd_marker=1, corrupted=1, ecc=1, and UBI dmesg error fail closed.
            for kw in (
                {'flags': '01024'}, {'flags': '0x400'}, {'flags': '0xc00'},
                {'ecc': '1'}, {'upd': '1'}, {'corr': '1'},
            ):
                env = self._build_ro_sysfs(d, **kw)
                self.assertNotEqual(subprocess.run(['sh', '-c', call], env=env, capture_output=True).returncode, 0, kw)

            env = self._build_ro_sysfs(d)
            pathlib.Path(env['T5_DMESG']).write_text('#!/bin/sh\necho "ubi0 error: ubi_io_read: error -74"\n')
            self.assertNotEqual(subprocess.run(['sh', '-c', call], env=env, capture_output=True).returncode, 0)

    def test_unit_serial_sh_and_pop_console_single_open(self):
        with tempfile.TemporaryDirectory() as d:
            idme = os.path.join(d, 'device-tree', 'idme', 'serial')
            os.makedirs(idme)
            pathlib.Path(os.path.join(idme, 'value')).write_bytes(SERIAL.encode('ascii') + b'\x00')

            calls = []

            def fake_exchange(port, guarded, wait):
                calls.append(port)
                r = subprocess.run(['sh', '-c', guarded], env=dict(os.environ, T5_PROC=d),
                                   capture_output=True, text=True)
                return r.stdout.strip()

            with mock.patch.object(techo5lib, 'list_consoles', return_value=[('/dev/ttyACM0', '')]), \
                    mock.patch.object(techo5lib, 'console_exchange', side_effect=fake_exchange):
                out = ic.pop_console_run(SERIAL, 'echo HELLO-POP', 5)
                self.assertEqual(out, 'HELLO-POP')
                # Exactly ONE serial open/close (4-CPU ttyGS0 requirement).
                self.assertEqual(calls, ['/dev/ttyACM0'])

                # Wrong unit on USB fails closed immediately.
                with self.assertRaises(techo5lib.Fail) as ctx:
                    ic.pop_console_run(SERIAL_TWO, 'echo SHOULD-NOT-RUN', 5)
                self.assertIn('different Echo unit', str(ctx.exception))

            # Multiple Pop USB consoles fail closed without opening any port.
            with mock.patch.object(techo5lib, 'list_consoles',
                                   return_value=[('/dev/ttyACM0', ''), ('/dev/ttyACM1', '')]):
                with self.assertRaises(techo5lib.Fail):
                    ic.pop_console_run(SERIAL, 'echo NO', 5)

    def test_backup_non_clobber_restore_validation_and_protected_drift_refusal(self):
        with tempfile.TemporaryDirectory() as d:
            bl2, ub_fit, pay = make_test_bl2_and_uboot('2023')
            ub_vol = ub_fit + b'\xff' * (ic.UBOOT_SLOT_SIZE - len(ub_fit))
            ub_table = {'2023': dict(ic.UBOOT_BUILDS['2023'], payload_sha256=ic.sha(pay),
                                     access_sha256=None, techo5b_sha256=None)}
            stub = b'\x1f\x20\x03\xd5' * 64 + bytes.fromhex('e0039fd6')
            with mock.patch.dict(ic.UBOOT_BUILDS, ub_table):
                _, _, _, t5b_vol = ic.build_loaders_from_bytes(
                    FakeFitMod, FakeImgMod, FakeSigMod, ub_fit, bl2, stub
                )

            dev_bytes = {}
            for mtd, name, sz in ic.RAW_MTD_PARTITIONS:
                dev_bytes['/dev/' + mtd] = bl2.ljust(sz, b'\xff') if name == 'brhgptlk_0' else (b'\xff' * sz)
            ubi_list_lines = []
            for idx, v in enumerate(ic.BACKUP_UBI_VOLUMES):
                sz = ic.VOLMAX[v]
                dev = f'/dev/ubi0_{idx}'
                if v in ('uboot_a', 'uboot_b'):
                    dev_bytes[dev] = ub_vol
                elif v == 'misc':
                    dev_bytes[dev] = ic.build_misc_image('a')
                elif v in ('tee1', 'tee2'):
                    dev_bytes[dev] = make_test_stock_tee_vol(sz)
                elif v in ('boot_a', 'boot_b'):
                    dev_bytes[dev] = make_test_stock_boot_vol(sz, tag=v.encode('ascii'))
                else:
                    dev_bytes[dev] = bytes([idx]) * 64 + b'\xff' * (sz - 64)
                ubi_list_lines.append(f'ubi0_{idx} {v} {sz}')

            mtd_list = '\n'.join(f'{m} {n} {sz}' for m, n, sz in ic.RAW_MTD_PARTITIONS) + '\n'
            ubi_list = '\n'.join(ubi_list_lines) + '\n'

            def fake_ssh_run(host, ident, kh, script, **kw):
                if 't5_serial' in script:
                    return SERIAL + '\n'
                if 'RO_PRECHECK' in kw.get('what', '') or 'pre-backup' in kw.get('what', '') or 'post-backup' in kw.get('what', ''):
                    return ''
                if 'listing UBI' in kw.get('what', ''):
                    return ubi_list
                if 'listing raw MTD' in kw.get('what', ''):
                    return mtd_list
                if 'misc boot record' in kw.get('what', ''):
                    return dev_bytes['/dev/ubi0_4'][0x360:0x368].hex() + '\n'
                for k, val in sorted(dev_bytes.items(), key=lambda kv: -len(kv[0])):
                    if k in script:
                        return ic.sha(val) + '\n'
                return ''

            def fake_subproc_run(cmd, stdout=None, **kw):
                for arg in cmd:
                    if arg.startswith('cat '):
                        dev = arg.split()[1].strip("'")
                        stdout.write(dev_bytes[dev])
                        return subprocess.CompletedProcess(cmd, 0, b'', b'')
                return subprocess.CompletedProcess(cmd, 0, b'', b'')

            backups_root = os.path.join(d, 'backups')
            kh = os.path.join(d, 'kh')

            with mock.patch.object(ic, 'ssh_run', side_effect=fake_ssh_run), \
                    mock.patch('subprocess.run', side_effect=fake_subproc_run):
                # 1. --restore without preexisting backup MUST fail closed before creating any files.
                with self.assertRaises(techo5lib.Fail) as ctx:
                    ic.back_up_unit_ro(TEST_IP, 'id', kh, SERIAL, backups_root, require_existing_stock=True)
                self.assertIn('complete preexisting stock backup', str(ctx.exception))
                self.assertFalse(os.path.exists(os.path.join(backups_root, SERIAL)))

                # 2. Partial existing backup directory without valid SHA256SUMS MUST NOT be clobbered.
                partial_dir = os.path.join(backups_root, SERIAL)
                os.makedirs(partial_dir)
                pathlib.Path(os.path.join(partial_dir, 'uboot_a.img')).write_bytes(b' precious ')
                with self.assertRaises(techo5lib.Fail) as ctx2:
                    ic.back_up_unit_ro(TEST_IP, 'id', kh, SERIAL, backups_root)
                self.assertIn('incomplete', str(ctx2.exception))
                self.assertEqual(pathlib.Path(os.path.join(partial_dir, 'uboot_a.img')).read_bytes(), b' precious ')
                shutil.rmtree(partial_dir)

                # 3. Clean initial backup succeeds and passes verify_stock_restore_set.
                bdir, sums, rec = ic.back_up_unit_ro(TEST_IP, 'id', kh, SERIAL, backups_root)
                self.assertEqual(len(sums), 20)
                self.assertEqual(rec, ic.MISC_RECORD_A_DEFAULT.hex())
                with mock.patch.dict(ic.UBOOT_BUILDS, ub_table):
                    ic.verify_stock_restore_set(FakeFitMod, FakeSigMod, bdir, SERIAL)

                # 4. Protected drift (uboot_a changed on unit) is refused BEFORE writes!
                orig_uboot_a = dev_bytes['/dev/ubi0_0']
                dev_bytes['/dev/ubi0_0'] = b'DRIFTED!' + orig_uboot_a[8:]
                with self.assertRaises(techo5lib.Fail) as ctx3:
                    ic.back_up_unit_ro(TEST_IP, 'id', kh, SERIAL, backups_root)
                self.assertIn('protected partition(s) uboot_a', str(ctx3.exception))
                dev_bytes['/dev/ubi0_0'] = orig_uboot_a

            # 5. verify_stock_restore_set refuses T5CONF01 tee2 or shadowed uboot_b!
            priv, _ = ic.make_dropbear_ed25519_host_key(b'\x44' * 32)
            t5conf = ic.build_t5conf(ic.wpa_network_block(techo5lib.wifi_conf('Net', 'password123')),
                                     TEST_PUBKEY, priv)
            bad_bdir = os.path.join(d, 'bad-backup')
            shutil.copytree(bdir, bad_bdir)
            pathlib.Path(os.path.join(bad_bdir, 'tee2.img')).write_bytes(t5conf + b'\xff' * (ic.VOLMAX['tee2'] - len(t5conf)))
            bad_sums = dict(sums, **{'tee2.img': ic.sha_file(os.path.join(bad_bdir, 'tee2.img'))})
            ic.write_private_exclusive(bad_bdir, 'SHA256SUMS',
                                       ''.join(f'{bad_sums[k]}  {k}\n' for k in sorted(bad_sums)))
            with mock.patch.dict(ic.UBOOT_BUILDS, ub_table):
                with self.assertRaises(techo5lib.Fail) as ctx4:
                    ic.verify_stock_restore_set(FakeFitMod, FakeSigMod, bad_bdir, SERIAL)
                self.assertIn('not a stock signed FIT', str(ctx4.exception))

            bad_bdir2 = os.path.join(d, 'bad-backup2')
            shutil.copytree(bdir, bad_bdir2)
            pathlib.Path(os.path.join(bad_bdir2, 'uboot_b.img')).write_bytes(t5b_vol)
            bad_sums2 = dict(sums, **{'uboot_b.img': ic.sha(t5b_vol)})
            ic.write_private_exclusive(bad_bdir2, 'SHA256SUMS',
                                       ''.join(f'{bad_sums2[k]}  {k}\n' for k in sorted(bad_sums2)))
            with mock.patch.dict(ic.UBOOT_BUILDS, ub_table):
                with self.assertRaises(techo5lib.Fail) as ctx5:
                    ic.verify_stock_restore_set(FakeFitMod, FakeSigMod, bad_bdir2, SERIAL)
                self.assertIn('archive shadow node', str(ctx5.exception))

            # 6. Interrupted install (unsigned TECHO5 boot_b backed up in a fresh dir) MUST be refused!
            techo5_boot_fit = make_test_kernel_fit(ro_ubi=False)
            techo5_boot_vol = techo5_boot_fit + b'\xff' * (ic.VOLMAX['boot_b'] - len(techo5_boot_fit))
            bad_bdir3 = os.path.join(d, 'bad-backup-techo5-bootb')
            shutil.copytree(bdir, bad_bdir3)
            pathlib.Path(os.path.join(bad_bdir3, 'boot_b.img')).write_bytes(techo5_boot_vol)
            bad_sums3 = dict(sums, **{'boot_b.img': ic.sha(techo5_boot_vol)})
            ic.write_private_exclusive(bad_bdir3, 'SHA256SUMS',
                                       ''.join(f'{bad_sums3[k]}  {k}\n' for k in sorted(bad_sums3)))
            with mock.patch.dict(ic.UBOOT_BUILDS, ub_table):
                with self.assertRaises(techo5lib.Fail) as ctx6:
                    ic.verify_stock_restore_set(FakeFitMod, FakeSigMod, bad_bdir3, SERIAL)
                self.assertIn('not signed by Fire OS', str(ctx6.exception))

            # 7. Factory unpopulated slot B (erased all-0xFF boot_b.img) with valid signed boot_a.img PASSES.
            erased_b = b'\xff' * ic.VOLMAX['boot_b']
            ok_bdir_ff = os.path.join(d, 'ok-backup-erased-bootb')
            shutil.copytree(bdir, ok_bdir_ff)
            pathlib.Path(os.path.join(ok_bdir_ff, 'boot_b.img')).write_bytes(erased_b)
            ok_sums_ff = dict(sums, **{'boot_b.img': ic.sha(erased_b)})
            ic.write_private_exclusive(ok_bdir_ff, 'SHA256SUMS',
                                       ''.join(f'{ok_sums_ff[k]}  {k}\n' for k in sorted(ok_sums_ff)))
            with mock.patch.dict(ic.UBOOT_BUILDS, ub_table):
                ic.verify_stock_restore_set(FakeFitMod, FakeSigMod, ok_bdir_ff, SERIAL)

            # 8. Truncated backup file whose SHA256SUMS matches truncated bytes is refused by backup_complete.
            trunc_bdir = os.path.join(d, 'bad-backup-truncated')
            shutil.copytree(bdir, trunc_bdir)
            pathlib.Path(os.path.join(trunc_bdir, 'persist.img')).write_bytes(b'\xff' * 4096)
            trunc_sums = dict(sums, **{'persist.img': ic.sha(b'\xff' * 4096)})
            ic.write_private_exclusive(trunc_bdir, 'SHA256SUMS',
                                       ''.join(f'{trunc_sums[k]}  {k}\n' for k in sorted(trunc_sums)))
            self.assertIsNone(ic.backup_complete(trunc_bdir))

    def test_unmount_for_wipe_and_system_b_under_sh_e(self):
        with tempfile.TemporaryDirectory() as d:
            proc_dir = os.path.join(d, 'proc')
            sys_dir = os.path.join(d, 'sys')
            os.makedirs(proc_dir)
            for idx, vname in ((8, 'system_b'), (9, 'userdata')):
                vd = os.path.join(sys_dir, 'class', 'ubi', 'ubi0', f'ubi0_{idx}')
                os.makedirs(vd)
                pathlib.Path(os.path.join(vd, 'name')).write_text(vname + '\n')

            mounts_file = os.path.join(proc_dir, 'mounts')
            nop_umount = '/bin/true'
            base_env = {
                'T5_PROC': proc_dir, 'T5_SYS': sys_dir,
                'T5_UMOUNT': nop_umount, 'PATH': os.environ.get('PATH', ''),
            }

            # 1. Missing or empty /proc/mounts fails closed under sh -e!
            r = subprocess.run(['sh', '-e', '-c', ic.UNMOUNT_FOR_WIPE_SH + '\necho WIPE_RAN\n'],
                               env=base_env, capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertNotIn('WIPE_RAN', r.stdout)

            pathlib.Path(mounts_file).write_text('')
            r = subprocess.run(['sh', '-e', '-c', ic.UNMOUNT_FOR_WIPE_SH + '\necho WIPE_RAN\n'],
                               env=base_env, capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertNotIn('WIPE_RAN', r.stdout)

            # 2. Stubborn mount (including /dev/ubi0_9 or /dev/ubi0_8 alias or /store) MUST fail under sh -e!
            for active_line in (
                'ubi0:userdata /data ubifs rw,relatime 0 0\n',
                '/dev/ubi0_9 /mnt/custom ubifs rw,relatime 0 0\n',
                'ubi0:system_b /data/techo5-store/techo5/slots/b ubifs rw,relatime 0 0\n',
                '/dev/ubi0_8 /mnt/slotb-alias ubifs rw,relatime 0 0\n',
                'tmpfs /store tmpfs rw 0 0\n',
            ):
                pathlib.Path(mounts_file).write_text('rootfs / rootfs rw 0 0\n' + active_line)
                r = subprocess.run(['sh', '-e', '-c', ic.UNMOUNT_FOR_WIPE_SH + '\necho WIPE_RAN\n'],
                                   env=base_env, capture_output=True, text=True)
                self.assertNotEqual(r.returncode, 0, active_line)
                self.assertNotIn('WIPE_RAN', r.stdout)

            # 3. Working umount helper that removes target mount entries succeeds under sh -e.
            fake_umount = os.path.join(d, 'fake-umount')
            pathlib.Path(fake_umount).write_text(
                '#!/bin/sh\n'
                'mp="$1"\n'
                'awk -v target="$mp" \'$2 != target { print }\' "$T5_MOUNT_FILE" > "$T5_MOUNT_FILE.tmp" && '
                'mv "$T5_MOUNT_FILE.tmp" "$T5_MOUNT_FILE"\n'
            )
            os.chmod(fake_umount, 0o755)
            pathlib.Path(mounts_file).write_text(
                'rootfs / rootfs rw 0 0\n'
                'ubi0:userdata /data ubifs rw,relatime 0 0\n'
                '/dev/ubi0_8 /mnt/slotb-alias ubifs rw,relatime 0 0\n'
            )
            ok_env = dict(base_env, T5_UMOUNT=fake_umount, T5_MOUNT_FILE=mounts_file)
            r = subprocess.run(['sh', '-e', '-c', ic.UNMOUNT_FOR_WIPE_SH + '\necho WIPE_RAN\n'],
                               env=ok_env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('WIPE_RAN', r.stdout)

            # 4. UNMOUNT_SYSTEM_B_SH keeps /data mounted while proving system_b + aliases are unmounted.
            pathlib.Path(mounts_file).write_text(
                'rootfs / rootfs rw 0 0\n'
                'ubi0:userdata /data ubifs rw,relatime 0 0\n'
                '/dev/ubi0_8 /data/techo5-store/techo5/slots/b ubifs rw,relatime 0 0\n'
            )
            r = subprocess.run(['sh', '-e', '-c', ic.UNMOUNT_SYSTEM_B_SH + '\necho SB_CLEAR\n'],
                               env=ok_env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('SB_CLEAR', r.stdout)
            self.assertIn('ubi0:userdata /data', pathlib.Path(mounts_file).read_text())

    def test_verify_ssh_unit_serial_never_leaks_foreign_serial(self):
        foreign = 'G099FOREIGNUNIT99'
        with mock.patch.object(ic, 'ssh_run', return_value=foreign + '\n'):
            with self.assertRaises(techo5lib.Fail) as ctx:
                ic.verify_ssh_unit_serial(TEST_IP, '/tmp/id', '/tmp/kh', SERIAL)
            self.assertNotIn(foreign, str(ctx.exception))
            self.assertNotIn(SERIAL, str(ctx.exception))

    def test_ro_stop_t5flash_sh_matches_both_t5_flash_and_bench_net(self):
        with tempfile.TemporaryDirectory() as d:
            p1 = subprocess.Popen(['sleep', '30'])
            p2 = subprocess.Popen(['sleep', '30'])
            try:
                proc_dir = os.path.join(d, 'proc')
                for pid, comm in ((p1.pid, 't5-flash'), (p2.pid, 'bench-net')):
                    pd = os.path.join(proc_dir, str(pid))
                    os.makedirs(pd)
                    pathlib.Path(os.path.join(pd, 'comm')).write_text(comm + '\n')
                stub_bin = os.path.join(d, 'bin')
                os.makedirs(stub_bin)
                pathlib.Path(os.path.join(stub_bin, 'bench-net')).write_text('#!/bin/sh\nexit 0\n')
                os.chmod(os.path.join(stub_bin, 'bench-net'), 0o755)
                # Remove simulated proc/<pid> entry right after kill loop by letting p1/p2 terminate.
                env = {'T5_PROC': proc_dir, 'PATH': stub_bin + ':' + os.environ.get('PATH', '')}
                subprocess.run(['sh', '-c', ic.RO_STOP_T5FLASH_SH], env=env, timeout=10, check=True)
                self.assertIsNotNone(p1.wait(timeout=3))
                self.assertIsNotNone(p2.wait(timeout=3))
            finally:
                for p in (p1, p2):
                    if p.poll() is None:
                        p.kill()
                        p.wait()

    def test_unmounted_userdata_and_malformed_probe_refuse_wipe(self):
        with tempfile.TemporaryDirectory() as d:
            priv_dir = ic.ensure_private_dir(os.path.join(d, 'priv'))
            wipe_bin = os.path.join(d, 'ubiwipe')
            pathlib.Path(wipe_bin).write_bytes(b'ELF')
            host_priv, _ = ic.make_dropbear_ed25519_host_key(b'\x55' * 32)
            wpa = ic.wpa_network_block(techo5lib.wifi_conf('Net', 'password123'))
            args = type('A', (), {
                'identity': os.path.join(d, 'id'), 'wipe_userdata': False,
                'key_file': None, 'rootfs': os.path.join(d, 'r.tar.gz'), 'host': None,
            })()

            probe_reply = ['MOUNTED=0\nSTORE=no\nPSK=\nPROBE_OK=1\n']

            def fake_ssh(host, ident, kh, script, **kw):
                if 't5_serial' in script:
                    return SERIAL + '\n'
                if 'MOUNTED=' in script:
                    return probe_reply[0]
                raise AssertionError('unexpected destructive SSH command: ' + script)

            with mock.patch.object(ic, 'ssh_run', side_effect=fake_ssh):
                with self.assertRaises(techo5lib.Fail) as ctx:
                    ic.provision_rescue_and_slots(
                        args, SERIAL, priv_dir, TEST_IP, os.path.join(d, 'kh'),
                        wipe_bin, wpa, TEST_PUBKEY, host_priv, 'Office Pop',
                    )
                self.assertIn('--wipe-userdata', str(ctx.exception))

                # Missing STORE, malformed STORE, missing PROBE_OK, bad MOUNTED, or MOUNTED=0+STORE=yes fail closed!
                for bad_probe in (
                    'MOUNTED=rw\nPSK=\nPROBE_OK=1\n',
                    'MOUNTED=rw\nSTORE=maybe\nPSK=\nPROBE_OK=1\n',
                    'MOUNTED=rw\nSTORE=no\nPSK=\n',
                    'MOUNTED=weird\nSTORE=no\nPSK=\nPROBE_OK=1\n',
                    'MOUNTED=0\nSTORE=yes\nPSK=\nPROBE_OK=1\n',
                ):
                    probe_reply[0] = bad_probe
                    with self.assertRaises(techo5lib.Fail, msg=bad_probe) as bad_ctx:
                        ic.provision_rescue_and_slots(
                            args, SERIAL, priv_dir, TEST_IP, os.path.join(d, 'kh'),
                            wipe_bin, wpa, TEST_PUBKEY, host_priv, 'Office Pop',
                        )
                    self.assertIn('malformed userdata probe', str(bad_ctx.exception))

    def test_reinstall_keeping_the_store_builds_its_system_b_script(self):
        """A reinstall that keeps an existing TECHO5 store reaches 'preparing system_b', whose script holds
        a literal shell { ...; } group inside a str.format template."""
        with tempfile.TemporaryDirectory() as d:
            priv_dir = ic.ensure_private_dir(os.path.join(d, 'priv'))
            wipe_bin = os.path.join(d, 'ubiwipe')
            pathlib.Path(wipe_bin).write_bytes(b'ELF')
            host_priv, _ = ic.make_dropbear_ed25519_host_key(b'\x56' * 32)
            wpa = ic.wpa_network_block(techo5lib.wifi_conf('Net', 'password123'))
            args = type('A', (), {
                'identity': os.path.join(d, 'id'), 'wipe_userdata': False,
                'key_file': None, 'rootfs': os.path.join(d, 'r.tar.gz'), 'host': None,
            })()
            seen = []

            class Stop(Exception):
                pass

            def fake_ssh(host, ident, kh, script, **kw):
                if 't5_serial' in script:
                    return SERIAL + '\n'
                if 'MOUNTED=' in script:
                    return 'MOUNTED=rw\nSTORE=yes\nPSK=\nPROBE_OK=1\n'
                if kw.get('what') == 'uploading churro-ubiwipe':
                    return ''
                seen.append((kw.get('what'), script))
                raise Stop()

            with mock.patch.object(ic, 'ssh_run', side_effect=fake_ssh):
                with self.assertRaises(Stop):
                    ic.provision_rescue_and_slots(
                        args, SERIAL, priv_dir, TEST_IP, os.path.join(d, 'kh'),
                        wipe_bin, wpa, TEST_PUBKEY, host_priv, 'Office Pop',
                    )
            self.assertEqual(seen[0][0], 'preparing system_b')
            self.assertIn('|| { umount /data 2>/dev/null || true; mount -t ubifs', seen[0][1])
            self.assertIn('mkdir -p %s/slots/b' % ic.STORE, seen[0][1])

    def test_wait_healthy_requires_positive_console_commit_evidence(self):
        class FakeConn:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        clock = [1000.0]

        def fake_mono():
            return clock[0]

        def fake_sleep(sec):
            clock[0] += sec

        def console(verdict):
            return lambda ser, cmd, wait=10: TEST_IP + '\n' if cmd == ic.CONSOLE_ADDRESS_SH else verdict

        # TCP 6053 responsive, but the console gives no verdict, or nothing at all -> must FAIL (never report
        # unconfirmed healthy). With no address said, whatever answers 6053 is not even tried.
        for answer, why, tries in ((console(None), 'did not answer to confirm slot b commit', True),
                                   (lambda *_a: None, 'did not say a network address', False)):
            with mock.patch('socket.create_connection', return_value=FakeConn()) as tcp, \
                    mock.patch('time.monotonic', side_effect=fake_mono), \
                    mock.patch('time.sleep', side_effect=fake_sleep), \
                    mock.patch.object(ic, 'pop_console_run', side_effect=answer):
                with self.assertRaises(techo5lib.Fail) as ctx:
                    ic.wait_healthy_production(SERIAL, TEST_IP, 'techo5-churro v0.0.0-test', '/tmp/k')
                self.assertIn(why, str(ctx.exception))
                self.assertEqual(tcp.called, tries)

        # Positive console evidence for slot b + good + 0 healthy + matching release -> PASS.
        clock[0] = 2000.0
        good_out = 'SLOT=b\nBSTATE=good\nTRIES=0 healthy\nREL=techo5-churro v0.0.0-test\n'
        with mock.patch('socket.create_connection', return_value=FakeConn()), \
                mock.patch('time.monotonic', side_effect=fake_mono), \
                mock.patch('time.sleep', side_effect=fake_sleep), \
                mock.patch.object(ic, 'pop_console_run', side_effect=console(good_out)):
            ic.wait_healthy_production(SERIAL, TEST_IP, 'techo5-churro v0.0.0-test', '/tmp/k')

    def test_wait_healthy_production_follows_the_pop_to_a_new_address(self):
        """The rescue's address answers too (another Pop has it): this unit's own, from its console, counts."""
        class FakeConn:
            def __enter__(self): return self
            def __exit__(self, *_exc): return False

        good_out = 'SLOT=b\nBSTATE=good\nTRIES=0 healthy\nREL=techo5-churro v0.0.0-test\n'
        clock, tried, asked = [100.0], [], []

        def console(ser, cmd, wait=10):
            if cmd != ic.CONSOLE_ADDRESS_SH:
                return good_out
            asked.append(clock[0])
            # Not up yet the first time; then a lease it had for a moment; then the one it keeps.
            return [None, TEST_IP + '\n', TEST_IP_NEW + '\n'][min(len(asked), 3) - 1]

        def connect(addr, timeout=None):
            tried.append(addr[0])
            self.assertGreater(len(asked), 1, 'another Pop on the old address was taken for this one')
            if addr[0] == TEST_IP:
                raise OSError('refused')
            return FakeConn()

        with mock.patch('socket.create_connection', side_effect=connect), \
                mock.patch('time.monotonic', side_effect=lambda: clock[0]), \
                mock.patch('time.sleep', side_effect=lambda s: clock.__setitem__(0, clock[0] + s)), \
                mock.patch.object(ic, 'pop_console_run', side_effect=console):
            got = ic.wait_healthy_production(SERIAL, TEST_IP, 'techo5-churro v0.0.0-test', '/tmp/k')
        self.assertEqual(got, TEST_IP_NEW)
        self.assertEqual(tried[-1], TEST_IP_NEW)
        self.assertEqual(len(asked), 3)   # not asked again while it answers there
        self.assertIn('/run/techo5/slot', ic.CONSOLE_ADDRESS_SH)

    def test_wait_flash_rescue_restarts_installed_slot_and_discovers_changed_dhcp_ip(self):
        with tempfile.TemporaryDirectory() as d:
            priv_dir = ic.ensure_private_dir(os.path.join(d, 'priv'))
            _, host_pub = ic.make_dropbear_ed25519_host_key(b'\x66' * 32)
            clock = [100.0]
            console_calls = []

            def fake_console(ser, cmd, wait=10):
                console_calls.append(cmd)
                return 'T5-REBOOTING-TO-RESCUE\n' if len(console_calls) == 1 else (TEST_IP_NEW + '\n')

            def fake_ssh_probe(cmd, **kw):
                host_arg = next(x for x in cmd if x.startswith('root@'))
                if host_arg == 'root@' + TEST_IP_NEW and len(console_calls) >= 2:
                    return subprocess.CompletedProcess(cmd, 0, f'SER={SERIAL}\nSLOT=\n', '')
                return subprocess.CompletedProcess(cmd, 255, '', 'Connection refused')

            with mock.patch('time.monotonic', side_effect=lambda: clock[0]), \
                    mock.patch('time.sleep', side_effect=lambda s: clock.__setitem__(0, clock[0] + s)), \
                    mock.patch.object(techo5lib, 'list_consoles', return_value=[('/dev/ttyACM0', '')]), \
                    mock.patch('os.access', return_value=True), \
                    mock.patch.object(ic, 'pop_console_run', side_effect=fake_console), \
                    mock.patch('subprocess.run', side_effect=fake_ssh_probe):
                got_ip, _ = ic.wait_flash_rescue_ssh(
                    SERIAL, priv_dir, '/tmp/id', host_pub, explicit_host=None, fallback_ip=TEST_IP
                )
            self.assertEqual(got_ip, TEST_IP_NEW)
            self.assertEqual(len(console_calls), 2)


class EndToEndMockedFlows(unittest.TestCase):
    """Exercise dry-run, backup-only, install, update-kernel, select-a, and restore through main()."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.work = os.path.join(self.d, 'work')
        self.backups = os.path.join(self.d, 'backups')
        self.fb_dir = os.path.join(self.d, 'firebreak')
        self.lob_dir = os.path.join(self.d, 'laser-os-builder')
        self.e64_dir = os.path.join(self.d, 'echo64')
        os.makedirs(self.fb_dir)
        os.makedirs(self.lob_dir)
        os.makedirs(self.e64_dir)

        self.ro_fit = os.path.join(self.d, 'ro.fit')
        self.boot_fit = os.path.join(self.d, 'boot.fit')
        self.rootfs = os.path.join(self.d, 'rootfs.tar.gz')
        self.ota = os.path.join(self.d, ic.OTA_NAME)
        self.ssh_pub = os.path.join(self.d, 'id_ed25519.pub')
        self.ssh_priv = os.path.join(self.d, 'id_ed25519')
        self.pw_file = os.path.join(self.d, 'wifi.pw')

        pathlib.Path(self.ro_fit).write_bytes(make_test_kernel_fit(ro_ubi=True))
        pathlib.Path(self.boot_fit).write_bytes(make_test_kernel_fit(ro_ubi=False))
        make_test_rootfs(self.rootfs)
        pathlib.Path(self.ota).write_bytes(b'PK-synthetic-ota')
        pathlib.Path(self.ssh_pub).write_text(TEST_PUBKEY + '\n')
        pathlib.Path(self.ssh_priv).write_text('PRIVATE-PLACEHOLDER\n')
        os.chmod(self.ssh_priv, 0o600)
        pathlib.Path(self.pw_file).write_text('test-passphrase-123\n')

        self.bl2_8349, self.ub_8349, self.pay_8349 = make_test_bl2_and_uboot('8349')
        self.bl2_2023, self.ub_2023_fit, self.pay_2023 = make_test_bl2_and_uboot('2023')
        self.ub_2023_vol = self.ub_2023_fit + b'\xff' * (ic.UBOOT_SLOT_SIZE - len(self.ub_2023_fit))
        self.stub = b'\x1f\x20\x03\xd5' * 64 + bytes.fromhex('e0039fd6')

    def _base_args(self):
        return [
            '--firebreak', self.fb_dir,
            '--laser-os-builder', self.lob_dir,
            '--echo64', self.e64_dir,
            '--ota', self.ota,
            '--work', self.work,
            '--backups', self.backups,
        ]

    def _seed_backup_dir(self, misc_record=ic.MISC_RECORD_A_DEFAULT):
        bdir = os.path.join(self.backups, SERIAL)
        os.makedirs(bdir, mode=0o700, exist_ok=True)
        sums = {}
        for _, name, sz in ic.RAW_MTD_PARTITIONS:
            # The factory layout: two populated BL2 copies, brhgptlk_2/3 erased.
            data = self.bl2_2023.ljust(sz, b'\xff') if name in ('brhgptlk_0', 'brhgptlk_1') else (b'\xff' * sz)
            pathlib.Path(os.path.join(bdir, name + '.img')).write_bytes(data)
            sums[name + '.img'] = ic.sha(data)
        for v in ic.BACKUP_UBI_VOLUMES:
            sz = ic.VOLMAX[v]
            if v in ('uboot_a', 'uboot_b'):
                data = self.ub_2023_vol
            elif v == 'misc':
                m = bytearray(b'\0' * 0x400 + b'\xff' * (sz - 0x400))
                m[0x360:0x368] = misc_record
                data = bytes(m)
            elif v in ('tee1', 'tee2'):
                data = make_test_stock_tee_vol(sz)
            elif v in ('boot_a', 'boot_b'):
                data = make_test_stock_boot_vol(sz, tag=v.encode('ascii'))
            else:
                data = bytes([len(v)]) * 64 + b'\xff' * (sz - 64)
            pathlib.Path(os.path.join(bdir, v + '.img')).write_bytes(data)
            sums[v + '.img'] = ic.sha(data)
        ic.write_private_exclusive(
            bdir, 'SHA256SUMS',
            ''.join('%s  %s\n' % (sums[k], k) for k in sorted(sums)),
        )
        return bdir, sums

    @contextlib.contextmanager
    def _patched_env(self, live_misc_rec=None):
        fake_firebreak = type('FB', (), {})()
        ub_table = {
            '2023': dict(ic.UBOOT_BUILDS['2023'], payload_sha256=ic.sha(self.pay_2023),
                         access_sha256=None, techo5b_sha256=None),
            '8349': dict(ic.UBOOT_BUILDS['8349'], payload_sha256=ic.sha(self.pay_8349),
                         access_sha256=None, techo5b_sha256=None),
        }

        def fake_extract(ota_mod, work, img_dir, given_ota=None):
            os.makedirs(img_dir, exist_ok=True)
            pathlib.Path(os.path.join(img_dir, 'uboot.img')).write_bytes(self.ub_8349)
            pathlib.Path(os.path.join(img_dir, 'brhgptlk_0.img')).write_bytes(self.bl2_8349)

        def fake_build_ubiwipe(out_path, cc_exe='aarch64-linux-gnu-gcc'):
            pathlib.Path(out_path).write_bytes(b'\x7fELF-ubiwipe')
            return out_path

        bdir, sums = self._seed_backup_dir()
        rec_hex = (live_misc_rec or ic.MISC_RECORD_A_DEFAULT).hex()

        flashed_seq = []
        verified_calls = []
        push_calls = []
        wiped_calls = []
        reboot_log = []
        self.rebooted = reboot_log
        self.verified_flash = []
        load_detects = self.load_detects = []
        loads = self.loads = []

        class StandInLoader:
            def __init__(self, exe='fastboot', expected_serial=None):
                self.serial = expected_serial or SERIAL

            def load(self, access_bytes, expected_version, detect=False):
                self.serial = SERIAL
                load_detects.append(detect)
                loads.append((expected_version, ic.sha(access_bytes)))
                return 'access-loader'

            def boot_ram_fit(self, fit_path):
                pass

            def var(self, name):
                if name == 'current-slot':
                    return 'a'
                return ''

            def reboot(self):
                reboot_log.append('reboot')

            def flash(self, vol, src):
                ic.check_flash_volume(vol, 4096)
                raw = pathlib.Path(src).read_bytes() if isinstance(src, str) else bytes(src)
                flashed_seq.append((vol, len(raw), ic.sha(raw)))
                return len(raw), ic.sha(raw)

        def fake_verify(host, identity, known_hosts, serial, backup_sums, misc_record_hex, expected_volumes):
            verified_calls.append((host, serial, misc_record_hex, dict(expected_volumes)))

        def fake_verify_flash(host, identity, known_hosts, serial, backup_sums, misc_record_hex, expected_volumes):
            self.verified_flash.append((host, serial, misc_record_hex, dict(expected_volumes)))

        def fake_provision(a, serial, priv_dir, host, known, ubiwipe_bin, wpa_block, pubkey, host_priv, name):
            push_calls.append(('slot_a_and_b', host, name))
            keep = a.key_file or os.path.join(priv_dir, 'assistant.key')
            ic.write_private(keep, techo5lib.new_api_key() + '\n')
            return host, keep

        def fake_wipe(host, identity, known_hosts, serial, ubiwipe_bin):
            wiped_calls.append((host, serial))

        old_env = dict(os.environ)
        os.environ['TECHO5_CHURRO_NO_REEXEC'] = '1'
        os.environ['TECHO5_SKIP_SERIAL_CHECK'] = '1'
        os.environ['TECHO5_NO_PROMPT'] = '1'
        try:
            with mock.patch.dict(sys.modules, {'firebreak': fake_firebreak}), \
                    mock.patch.dict(ic.UBOOT_BUILDS, ub_table), \
                    mock.patch.object(ic, 'load_os_builder', return_value=(FakeFitMod, FakeImgMod, FakeSigMod, object())), \
                    mock.patch.object(ic, 'assemble_el3_stub', return_value=self.stub), \
                    mock.patch.object(ic, 'build_ubiwipe', side_effect=fake_build_ubiwipe), \
                    mock.patch.object(ic, 'extract_8349', side_effect=fake_extract), \
                    mock.patch.object(ic, 'check_fastboot_version', return_value='fastboot version 34.0.5'), \
                    mock.patch.object(shutil, 'which', return_value='/usr/bin/true'), \
                    mock.patch.object(ic, 'RamLoader', StandInLoader), \
                    mock.patch.object(ic, 'probe_unit', return_value=ic.detection('none')), \
                    mock.patch.object(ic, 'start_ro_bench_ssh', return_value=(TEST_IP, os.path.join(self.d, 'kh'))), \
                    mock.patch.object(ic, 'back_up_unit_ro', return_value=(bdir, sums, rec_hex)), \
                    mock.patch.object(ic, 'ssh_run', side_effect=self._flash_maker_answer), \
                    mock.patch.object(ic, 'verify_written_ro', side_effect=fake_verify), \
                    mock.patch.object(ic, 'verify_written_flash', side_effect=fake_verify_flash), \
                    mock.patch.object(ic, 'wait_flash_rescue_ssh', return_value=(TEST_IP, os.path.join(self.d, 'kh2'))), \
                    mock.patch.object(ic, 'provision_rescue_and_slots', side_effect=fake_provision), \
                    mock.patch.object(ic, 'wipe_userdata_and_system_b_over_ssh', side_effect=fake_wipe), \
                    mock.patch.object(ic, 'wait_healthy_production', side_effect=lambda s, ip, *_: ip):
                yield flashed_seq, verified_calls, push_calls, wiped_calls
        finally:
            os.environ.clear()
            os.environ.update(old_env)

    def test_dry_run_builds_8349_loaders_and_touches_no_unit(self):
        with self._patched_env() as (flashed, verified, pushed, _):
            ic.main(self._base_args() + [
                '--ro-fit', self.ro_fit, '--boot-fit', self.boot_fit, '--rootfs', self.rootfs, '--dry-run',
            ])
        self.assertEqual(flashed, [])
        self.assertEqual(verified, [])
        self.assertEqual(pushed, [])
        self.assertTrue(os.path.isfile(os.path.join(self.work, 'out', 'access-8349.img')))
        self.assertTrue(os.path.isfile(os.path.join(self.work, 'out', 'techo5b-8349.img')))

    flash_maker = 'Toshiba'

    def _flash_maker_answer(self, host, identity, known_hosts, script, **kw):
        self.assertEqual(script, ic.FLASH_MAKER_SH)
        return self.flash_maker + '\n'

    def test_a_macronix_chip_stops_a_new_install_before_any_write(self):
        self.flash_maker = 'Macronix'
        with self._patched_env() as (flashed, verified, pushed, _):
            with self.assertRaisesRegex(techo5lib.Fail, 'Nothing was written'):
                ic.main(self._base_args() + [
                    '--ro-fit', self.ro_fit, '--boot-fit', self.boot_fit, '--rootfs', self.rootfs,
                    '--wifi', 'TestNet', '--wifi-passphrase-file', self.pw_file,
                    '--ssh-key', self.ssh_pub, '--name', 'Office Pop', '--force',
                ])
        self.assertEqual((flashed, verified, pushed), ([], [], []))
        self.assertIn(ic._OUTCOME[0], ic.RESULTS)
        self.assertEqual(ic._OUTCOME[0], 'macronix-flash')

    def _flash_boot_install(self):
        return self._base_args() + [
            '--ro-fit', self.ro_fit, '--boot-fit', self.boot_fit, '--rootfs', self.rootfs,
            '--wifi', 'TestNet', '--wifi-passphrase-file', self.pw_file,
            '--ssh-key', self.ssh_pub, '--name', 'Office Pop', '--force', '--flash-boot',
        ]

    def test_a_macronix_chip_after_staging_says_what_was_written_and_the_way_back(self):
        self.flash_maker = 'Macronix'
        with self._patched_env() as (flashed, _, pushed, _):
            with self.assertRaises(techo5lib.Fail) as ctx:
                ic.main(self._flash_boot_install())
        self.assertEqual([v for v, _, _ in flashed], ['boot_b', 'uboot_b', 'misc'])
        self.assertEqual(pushed, [])
        self.assertNotIn('Nothing was written', str(ctx.exception))
        self.assertIn('--select-a --flash-boot', str(ctx.exception))
        self.assertEqual(ic._OUTCOME[0], 'macronix-flash-staged')
        self.assertNotIn('nothing written', ic.RESULTS[ic._OUTCOME[0]])

    def test_the_way_back_after_a_staged_backup_takes_only_our_own_loader(self):
        # detect=True would hand back another fastboot's state instead of stopping, with no version checked.
        with self._patched_env() as (flashed, _, _, _):
            ic.main(self._base_args() + [
                '--ro-fit', self.ro_fit, '--wifi', 'TestNet', '--wifi-passphrase-file', self.pw_file,
                '--ssh-key', self.ssh_pub, '--backup-only', '--flash-boot', '--force',
            ])
        self.assertEqual([v for v, _, _ in flashed], ['boot_b', 'uboot_b', 'misc', 'misc'])
        self.assertEqual(self.load_detects, [True, False])
        self.assertFalse(ic._STAGED[0])

    def test_a_refusal_before_the_first_staged_write_is_not_called_staged(self):
        loader = mock.MagicMock()
        loader.var.return_value = '_a'
        ic._STAGED[0] = False
        self.addCleanup(ic._STAGED.__setitem__, 0, False)
        loader.flash.side_effect = techo5lib.Fail('max-download-size is smaller than boot_b')
        with self.assertRaises(techo5lib.Fail):
            ic.stage_ro_kernel_in_slot_b(loader, self.ro_fit, self.ro_fit)
        self.assertFalse(ic._STAGED[0])
        loader.flash.side_effect = [(1, '0' * 64), techo5lib.Fail('uboot_b')]
        with self.assertRaises(techo5lib.Fail):
            ic.stage_ro_kernel_in_slot_b(loader, self.ro_fit, self.ro_fit)
        self.assertTrue(ic._STAGED[0])

    def test_any_stop_after_staging_names_the_way_back_and_none_before_it_does(self):
        for err in (techo5lib.Fail('the chip check broke'), TypeError('pyserial'), KeyboardInterrupt()):
            with self._patched_env(), mock.patch.object(ic, 'check_flash_maker', side_effect=err), \
                    mock.patch('sys.stdout', new_callable=io.StringIO) as out:
                with self.assertRaises(type(err)):
                    ic.main(self._flash_boot_install())
            self.assertIn('--select-a --flash-boot', out.getvalue(), err)
        with self._patched_env() as (flashed, _, _, _), \
                mock.patch.object(ic, 'stage_ro_kernel_in_slot_b', side_effect=techo5lib.Fail('refused')), \
                mock.patch('sys.stdout', new_callable=io.StringIO) as out:
            with self.assertRaises(techo5lib.Fail):
                ic.main(self._flash_boot_install())
        self.assertEqual(flashed, [])
        self.assertNotIn('--select-a --flash-boot', out.getvalue())

    def test_a_macronix_chip_does_not_stop_the_way_back(self):
        self.flash_maker = 'Macronix'
        with self._patched_env() as (flashed, _, _, _):
            ic.main(self._base_args() + [
                '--ro-fit', self.ro_fit, '--wifi', 'TestNet', '--wifi-passphrase-file', self.pw_file,
                '--ssh-key', self.ssh_pub, '--select-a', '--force',
            ])
        self.assertEqual([v for v, _, _ in flashed], ['misc'])

    def test_the_flash_maker_is_read_from_the_kernel_log(self):
        for line, want in (
                ('[    0.227554] spi-nand spi0.0: Toshiba SPI NAND was found.', 'Toshiba'),
                ('[    0.227554] spi-nand spi0.0: Macronix SPI NAND was found.', 'Macronix'),
                ('[    0.227554] something else', '')):
            log = os.path.join(self.d, 'fake-dmesg')
            pathlib.Path(log).write_text("#!/bin/sh\necho '[ 0.1] first'\necho '%s'\n" % line)
            os.chmod(log, 0o755)
            r = subprocess.run(['sh', '-c', ic.FLASH_MAKER_SH], env=dict(os.environ, T5_DMESG=log),
                               capture_output=True, text=True)
            self.assertEqual((r.returncode, r.stdout.strip()), (0, want))

    def test_backup_only_writes_nothing(self):
        with self._patched_env() as (flashed, verified, _, _):
            ic.main(self._base_args() + [
                '--ro-fit', self.ro_fit, '--wifi', 'TestNet',
                '--wifi-passphrase-file', self.pw_file, '--ssh-key', self.ssh_pub,
                '--backup-only',
            ])
        self.assertEqual(flashed, [])
        self.assertEqual(verified, [])

    def test_full_install_writes_misc_last_removes_temp_t5conf_and_provisions_both_slots(self):
        with self._patched_env() as (flashed, verified, pushed, _):
            ic.main(self._base_args() + [
                '--ro-fit', self.ro_fit, '--boot-fit', self.boot_fit, '--rootfs', self.rootfs,
                '--wifi', 'TestNet', '--wifi-passphrase-file', self.pw_file,
                '--ssh-key', self.ssh_pub, '--name', 'Office Pop', '--force',
            ])
        self.assertEqual([v for v, _, _ in flashed], ['boot_b', 'tee2', 'uboot_b', 'misc'])
        self.assertEqual(len(verified), 1)
        self.assertEqual(verified[0][2], ic.MISC_RECORD_B.hex())
        self.assertEqual(pushed, [('slot_a_and_b', TEST_IP, 'Office Pop')])
        pdir = ic.unit_private_dir(self.work, SERIAL)
        self.assertFalse(os.path.exists(os.path.join(pdir, 'tee2-t5conf.img')))
        self.assertTrue(os.path.isfile(os.path.join(pdir, 'assistant.key')))

    def test_update_kernel_checks_live_misc_not_stale_stock_backup(self):
        with self._patched_env(live_misc_rec=ic.MISC_RECORD_B) as (flashed, verified, pushed, _):
            ic.main(self._base_args() + [
                '--ro-fit', self.ro_fit, '--boot-fit', self.boot_fit,
                '--wifi', 'TestNet', '--wifi-passphrase-file', self.pw_file,
                '--ssh-key', self.ssh_pub, '--update-kernel',
            ])
        self.assertEqual([v for v, _, _ in flashed], ['boot_b'])
        self.assertEqual(verified[0][2], ic.MISC_RECORD_B.hex())
        self.assertEqual(pushed, [])

        with self._patched_env(live_misc_rec=ic.MISC_RECORD_A_DEFAULT) as (flashed2, _, _, _):
            with self.assertRaises(techo5lib.Fail):
                ic.main(self._base_args() + [
                    '--ro-fit', self.ro_fit, '--boot-fit', self.boot_fit,
                    '--wifi', 'TestNet', '--wifi-passphrase-file', self.pw_file,
                    '--ssh-key', self.ssh_pub, '--update-kernel',
                ])
            self.assertEqual(flashed2, [])

    def test_select_a_and_restore_with_and_without_wipe_userdata(self):
        with self._patched_env(live_misc_rec=ic.MISC_RECORD_B) as (flashed, verified, _, _):
            ic.main(self._base_args() + [
                '--ro-fit', self.ro_fit, '--wifi', 'TestNet',
                '--wifi-passphrase-file', self.pw_file, '--ssh-key', self.ssh_pub,
                '--select-a',
            ])
        self.assertEqual([v for v, _, _ in flashed], ['misc'])
        self.assertEqual(verified[0][2], ic.MISC_RECORD_A_DEFAULT.hex())

        # Seed unit's saved host key so --restore --wipe-userdata can scrub userdata & system_b first.
        pdir = ic.unit_private_dir(self.work, SERIAL)
        priv_hk, _ = ic.make_dropbear_ed25519_host_key(b'\x77' * 32)
        ic.write_private_exclusive(pdir, 'dropbear_ed25519_host_key', priv_hk)

        with self._patched_env(live_misc_rec=ic.MISC_RECORD_B) as (flashed_r, verified_r, _, wiped_r):
            ic.main(self._base_args() + [
                '--ro-fit', self.ro_fit, '--wifi', 'TestNet',
                '--wifi-passphrase-file', self.pw_file, '--ssh-key', self.ssh_pub,
                '--restore', '--wipe-userdata', '--force',
            ])
        self.assertEqual(wiped_r, [(TEST_IP, SERIAL)])
        self.assertEqual([v for v, _, _ in flashed_r], ['misc', 'tee2', 'boot_b', 'uboot_b'])
        self.assertEqual(verified_r[0][2], ic.MISC_RECORD_A_DEFAULT.hex())

        # Also works from a fresh --work folder when <backups>/<serial>/tee2-<stamp>.img holds T5CONF01!
        os.remove(os.path.join(pdir, 'dropbear_ed25519_host_key'))
        t5conf_snap = ic.build_t5conf(
            ic.wpa_network_block(techo5lib.wifi_conf('TestNet', 'test-passphrase-123')),
            TEST_PUBKEY, priv_hk,
        )
        with self._patched_env(live_misc_rec=ic.MISC_RECORD_B) as (flashed_r2, _, _, wiped_r2):
            pathlib.Path(os.path.join(self.backups, SERIAL, 'tee2-20261218-010203.img')).write_bytes(
                t5conf_snap + b'\xff' * (ic.VOLMAX['tee2'] - len(t5conf_snap))
            )
            ic.main(self._base_args() + [
                '--ro-fit', self.ro_fit, '--wifi', 'TestNet',
                '--wifi-passphrase-file', self.pw_file, '--ssh-key', self.ssh_pub,
                '--restore', '--wipe-userdata', '--force',
            ])
        self.assertEqual(wiped_r2, [(TEST_IP, SERIAL)])
        self.assertEqual([v for v, _, _ in flashed_r2], ['misc', 'tee2', 'boot_b', 'uboot_b'])


    def test_flash_boot_stages_slot_b_then_verifies_from_the_flash_rescue(self):
        with self._patched_env() as (flashed, verified, pushed, _):
            ic.main(self._base_args() + [
                '--ro-fit', self.ro_fit, '--boot-fit', self.boot_fit, '--rootfs', self.rootfs,
                '--wifi', 'TestNet', '--wifi-passphrase-file', self.pw_file,
                '--ssh-key', self.ssh_pub, '--name', 'Office Pop', '--force', '--flash-boot',
            ])
        ro_bytes = pathlib.Path(self.ro_fit).read_bytes()
        boot_bytes = pathlib.Path(self.boot_fit).read_bytes()
        self.assertEqual([v for v, _, _ in flashed],
                         ['boot_b', 'uboot_b', 'misc', 'misc', 'boot_b', 'tee2', 'uboot_b', 'misc'])
        self.assertEqual(flashed[0][2], ic.sha(ro_bytes))
        self.assertEqual(flashed[3][2], ic.sha(ic.build_misc_image('a')))
        self.assertEqual(flashed[4][2], ic.sha(boot_bytes))
        self.assertEqual(flashed[7][2], ic.sha(ic.build_misc_image('b')))
        self.assertEqual(verified, [])
        self.assertEqual(len(self.verified_flash), 1)
        self.assertEqual(self.verified_flash[0][0], TEST_IP)
        self.assertEqual(self.verified_flash[0][2], ic.MISC_RECORD_B.hex())
        self.assertEqual(sorted(self.verified_flash[0][3]), ['boot_b', 'misc', 'tee2', 'uboot_b'])
        self.assertEqual(self.verified_flash[0][3]['misc'][1], flashed[7][2])
        self.assertEqual(self.rebooted, ['reboot', 'reboot'])
        self.assertEqual(pushed, [('slot_a_and_b', TEST_IP, 'Office Pop')])
        # techo5-dot#216: this Pop's uboot_a is the 2023 build, and what started slot B stays in use.
        self.assertEqual(len(self.loads), 2)
        self.assertEqual(self.loads[1], self.loads[0])
        self.assertTrue(self.loads[1][0].startswith('U-Boot 2019.04-t'))
        self.assertEqual(flashed[6][2], flashed[1][2])

    def test_a_factory_pop_without_flash_boot_keeps_its_own_loaders(self):
        with self._patched_env() as (flashed, _, _, _):
            ic.main(self._flash_boot_install()[:-1])
        self.assertEqual([v for v, _ in self.loads], ['U-Boot 2019.04-tffffffffff', 'U-Boot 2019.04-g566fab8'])
        self.assertNotEqual(self.loads[1][1], self.loads[0][1])
        techo5b_8349 = ic.sha(pathlib.Path(self.work, 'out', 'techo5b-8349.img').read_bytes())
        self.assertNotIn(techo5b_8349, [digest for vol, _, digest in flashed if vol == 'uboot_b'])
        self.assertIn('uboot_b', [vol for vol, _, _ in flashed])

    def test_flash_boot_is_limited_to_install_backup_only_and_select_a(self):
        for flag in ('--update-kernel', '--restore'):
            with self._patched_env(live_misc_rec=ic.MISC_RECORD_B):
                with self.assertRaises(techo5lib.Fail):
                    ic.main(self._base_args() + [
                        '--ro-fit', self.ro_fit, '--wifi', 'TestNet',
                        '--wifi-passphrase-file', self.pw_file, '--ssh-key', self.ssh_pub,
                        flag, '--flash-boot', '--force',
                    ])
        # --select-a --flash-boot requires typed SELECT_A confirmation without --force.
        with self._patched_env() as (flashed, _, _, _):
            with mock.patch.object(techo5lib, 'interactive', return_value=True), \
                    mock.patch('builtins.input', return_value='no') as m_in:
                with self.assertRaises(techo5lib.Fail) as ctx:
                    ic.main(self._base_args() + ['--select-a', '--flash-boot'])
            self.assertIn('stopped', str(ctx.exception))
            self.assertIn('SELECT_A', m_in.call_args[0][0])
            self.assertEqual(flashed, [])
        with self._patched_env() as (flashed, _, _, _):
            with mock.patch.object(techo5lib, 'interactive', return_value=True), \
                    mock.patch('builtins.input', return_value='SELECT_A') as m_in:
                ic.main(self._base_args() + ['--select-a', '--flash-boot'])
            self.assertIn('SELECT_A', m_in.call_args[0][0])
        self.assertEqual([v for v, _, _ in flashed], ['misc'])
        self.assertEqual(flashed[0][2], ic.sha(ic.build_misc_image('a')))

    def test_select_a_flash_boot_verifies_backup_misc_before_reusing(self):
        # Damaged misc.img in backup fails backup_complete() -> falls back to built slot-A misc.
        with self._patched_env() as (flashed, _, _, _):
            bdir = os.path.join(self.d, 'backups', SERIAL)
            pathlib.Path(os.path.join(bdir, 'misc.img')).write_bytes(b'corrupted')
            ic.main(self._base_args() + ['--select-a', '--flash-boot', '--force'])
        self.assertEqual([v for v, _, _ in flashed], ['misc'])
        self.assertEqual(flashed[0][2], ic.sha(ic.build_misc_image('a')))

        # Complete verified backup with custom bytes outside +0x360..+0x368 -> preserved on slot-A write.
        with self._patched_env() as (flashed, _, _, _):
            bdir = os.path.join(self.d, 'backups', SERIAL)
            custom_misc = bytearray(ic.build_misc_image('b'))
            custom_misc[0:16] = b'boot-recovery\x00\x00\x00'
            custom_misc_bytes = bytes(custom_misc)
            pathlib.Path(os.path.join(bdir, 'misc.img')).write_bytes(custom_misc_bytes)
            sums_path = os.path.join(bdir, 'SHA256SUMS')
            lines = []
            for line in pathlib.Path(sums_path).read_text().splitlines():
                h, name = line.split('  ', 1)
                if name == 'misc.img':
                    h = ic.sha(custom_misc_bytes)
                lines.append('%s  %s\n' % (h, name))
            pathlib.Path(sums_path).write_text(''.join(lines))
            ic.main(self._base_args() + ['--select-a', '--flash-boot', '--force'])
        self.assertEqual([v for v, _, _ in flashed], ['misc'])
        self.assertEqual(flashed[0][2], ic.sha(ic.build_misc_image('a', custom_misc_bytes)))

    def test_flash_boot_wifi_failure_after_staging_mentions_select_a_recovery(self):
        with self._patched_env() as (flashed, _, _, _):
            with mock.patch.object(ic, 'start_ro_bench_ssh',
                                   side_effect=techo5lib.Fail('Wi-Fi lease timed out')):
                with self.assertRaises(techo5lib.Fail) as ctx:
                    ic.main(self._base_args() + [
                        '--ro-fit', self.ro_fit, '--boot-fit', self.boot_fit, '--rootfs', self.rootfs,
                        '--wifi', 'TestNet', '--wifi-passphrase-file', self.pw_file,
                        '--ssh-key', self.ssh_pub, '--name', 'Office Pop', '--force', '--flash-boot',
                    ])
        self.assertEqual([v for v, _, _ in flashed], ['boot_b', 'uboot_b', 'misc'])
        self.assertIn('--select-a --flash-boot', str(ctx.exception))

    def test_flash_boot_backup_only_requires_confirmation_and_marks_staged(self):
        with self._patched_env() as (flashed, _, _, _):
            with mock.patch('builtins.input', return_value='no'):
                with self.assertRaises(techo5lib.Fail):
                    ic.main(self._base_args() + [
                        '--ro-fit', self.ro_fit, '--wifi', 'TestNet',
                        '--wifi-passphrase-file', self.pw_file, '--ssh-key', self.ssh_pub,
                        '--backup-only', '--flash-boot',
                    ])
            self.assertEqual(flashed, [])

        with self._patched_env() as (flashed, _, _, _):
            # Preexisting stock backup: must NOT be tagged STAGED.
            ic.main(self._base_args() + [
                '--ro-fit', self.ro_fit, '--wifi', 'TestNet',
                '--wifi-passphrase-file', self.pw_file, '--ssh-key', self.ssh_pub,
                '--backup-only', '--flash-boot', '--force',
            ])
        self.assertEqual([v for v, _, _ in flashed], ['boot_b', 'uboot_b', 'misc', 'misc'])
        self.assertEqual(flashed[3][2], ic.sha(ic.build_misc_image('a')))
        bdir = os.path.join(self.d, 'backups', SERIAL)
        self.assertFalse(os.path.exists(os.path.join(bdir, 'STAGED')))

        # Fresh backup created by --flash-boot: staged_meta is passed to back_up_unit_ro and
        # back_up_unit writes STAGED before SHA256SUMS (and refuses restore).
        seen_staged = []
        with self._patched_env() as (flashed, _, _, _):
            shutil.rmtree(bdir)
            def fresh_backup(ro_ip, identity, ro_known, ser, backups_root, **kw):
                seen_staged.append(kw.get('staged_meta'))
                os.makedirs(bdir, exist_ok=True)
                ic.write_private_exclusive(
                    bdir, 'STAGED',
                    b'boot_b, uboot_b, and misc are staged --flash-boot images, not stock slot B\n',
                )
                return bdir, {'uboot_a.img': '0' * 64}, ic.MISC_RECORD_B.hex()
            with mock.patch.object(ic, 'back_up_unit_ro', side_effect=fresh_backup):
                ic.main(self._base_args() + [
                    '--ro-fit', self.ro_fit, '--wifi', 'TestNet',
                    '--wifi-passphrase-file', self.pw_file, '--ssh-key', self.ssh_pub,
                    '--backup-only', '--flash-boot', '--force',
                ])
        self.assertEqual(len(seen_staged), 1)
        self.assertEqual(sorted(seen_staged[0]), ['boot_b', 'misc', 'uboot_b'])
        self.assertTrue(os.path.isfile(os.path.join(bdir, 'STAGED')))
        with self.assertRaises(techo5lib.Fail) as ctx:
            ic.verify_stock_restore_set(mock.MagicMock(), mock.MagicMock(), bdir, SERIAL)
        self.assertIn('STAGED', str(ctx.exception))

    def test_back_up_unit_writes_staged_before_sha256sums_and_never_marks_existing(self):
        with tempfile.TemporaryDirectory() as td:
            bdir = os.path.join(td, SERIAL)
            vol_list = '\n'.join(
                'ubi0_%d %s %d' % (i, v, ic.VOLMAX[v]) for i, v in enumerate(ic.BACKUP_UBI_VOLUMES)
            )
            mtd_list = '\n'.join('%s %s %d' % (m, n, sz) for m, n, sz in ic.RAW_MTD_PARTITIONS)
            boot_b_bytes = b'ROFIT' + b'\xff' * (ic.VOLMAX['boot_b'] - 5)
            uboot_b_bytes = b'TECHO5B' + b'\xff' * (ic.VOLMAX['uboot_b'] - 7)
            misc_b_bytes = ic.build_misc_image('b')
            staged_meta = {
                'boot_b': (5, ic.sha(b'ROFIT')),
                'uboot_b': (7, ic.sha(b'TECHO5B')),
                'misc': (len(misc_b_bytes), ic.sha(misc_b_bytes)),
            }

            class FakeSide:
                def __init__(self, bad_boot=False):
                    self.bad_boot = bad_boot
                def verify_serial(self):
                    pass
                def precheck(self, what):
                    pass
                def mtd_dev(self, m):
                    return '/dev/' + m
                def misc_record_script(self, dev):
                    return 'misc_rec'
                def run(self, script, what, timeout):
                    if 'ubi0_*' in script:
                        return vol_list
                    if 'mtd$i/name' in script:
                        return mtd_list
                    if script == 'misc_rec':
                        return ic.MISC_RECORD_B.hex()
                    if 'sha256sum' in script:
                        for _, name, _ in ic.RAW_MTD_PARTITIONS:
                            if '/dev/' + name in script:
                                return ic.sha(pathlib.Path(os.path.join(bdir, name + '.img')).read_bytes())
                        for i, v in enumerate(ic.BACKUP_UBI_VOLUMES):
                            if '/dev/ubi0_%d' % i in script:
                                return ic.sha(pathlib.Path(os.path.join(bdir, v + '.img')).read_bytes())
                        for m, name, _ in ic.RAW_MTD_PARTITIONS:
                            if '/dev/' + m in script:
                                return ic.sha(pathlib.Path(os.path.join(bdir, name + '.img')).read_bytes())
                    raise AssertionError('unexpected run: ' + script)
                def pull(self, dev, sz, dest, name):
                    if name == 'boot_b':
                        raw = (b'WRONG' + b'\xff' * (sz - 5)) if self.bad_boot else boot_b_bytes
                    elif name == 'uboot_b':
                        raw = uboot_b_bytes
                    elif name == 'misc':
                        raw = misc_b_bytes
                    else:
                        raw = b'\xaa' * sz
                    pathlib.Path(dest).write_bytes(raw)
                    return ic.sha(raw)

            # 1. Staged hash mismatch fails before STAGED or SHA256SUMS is written.
            with self.assertRaises(techo5lib.Fail) as ctx:
                ic.back_up_unit(FakeSide(bad_boot=True), SERIAL, td, staged_meta=staged_meta)
            self.assertIn('does not match staged boot_b', str(ctx.exception))
            self.assertFalse(os.path.exists(os.path.join(bdir, 'SHA256SUMS')))
            self.assertFalse(os.path.exists(os.path.join(bdir, 'STAGED')))
            shutil.rmtree(bdir)

            # 2. Clean staged backup writes STAGED strictly before SHA256SUMS.
            written_files = []
            orig_wpe = ic.write_private_exclusive
            def track_wpe(parent, name, data):
                written_files.append(name)
                return orig_wpe(parent, name, data)
            with mock.patch.object(ic, 'write_private_exclusive', side_effect=track_wpe):
                ic.back_up_unit(FakeSide(), SERIAL, td, staged_meta=staged_meta)
            self.assertEqual(written_files, ['STAGED', 'SHA256SUMS'])
            self.assertTrue(os.path.isfile(os.path.join(bdir, 'STAGED')))
            self.assertTrue(os.path.isfile(os.path.join(bdir, 'SHA256SUMS')))

            # 3. Preexisting stock backup (no STAGED) is NOT marked STAGED on a later --flash-boot run.
            os.remove(os.path.join(bdir, 'STAGED'))
            ic.back_up_unit(FakeSide(), SERIAL, td, staged_meta=staged_meta)
            self.assertFalse(os.path.exists(os.path.join(bdir, 'STAGED')))

    def test_flash_boot_refuses_non_a_slot_and_incomplete_backup_before_write(self):
        fake_loader = mock.MagicMock()
        fake_loader.var.return_value = 'b'
        with self.assertRaises(techo5lib.Fail) as ctx:
            ic.stage_ro_kernel_in_slot_b(fake_loader, self.ro_fit, self.ro_fit)
        self.assertIn('current-slot', str(ctx.exception))
        fake_loader.flash.assert_not_called()

        # Both 'a' and '_a' are accepted by stage_ro_kernel_in_slot_b (matching UnitFastboot._check_write).
        for slot_val in ('a', '_a'):
            ok_loader = mock.MagicMock()
            ok_loader.var.return_value = slot_val
            ok_loader.flash.side_effect = lambda vol, src: (1, '0' * 64)
            meta = ic.stage_ro_kernel_in_slot_b(ok_loader, self.ro_fit, self.ro_fit)
            self.assertEqual([c.args[0] for c in ok_loader.flash.call_args_list], ['boot_b', 'uboot_b', 'misc'])
            self.assertEqual(sorted(meta), ['boot_b', 'misc', 'uboot_b'])
            ok_loader.reboot.assert_called_once()

        with self._patched_env() as (flashed, _, _, _):
            bdir = os.path.join(self.d, 'backups', SERIAL)
            os.remove(os.path.join(bdir, 'SHA256SUMS'))
            with self.assertRaises(techo5lib.Fail) as ctx2:
                ic.main(self._base_args() + [
                    '--ro-fit', self.ro_fit, '--boot-fit', self.boot_fit, '--rootfs', self.rootfs,
                    '--wifi', 'TestNet', '--wifi-passphrase-file', self.pw_file,
                    '--ssh-key', self.ssh_pub, '--name', 'Office Pop', '--force', '--flash-boot',
                ])
            self.assertIn('incomplete', str(ctx2.exception))
            self.assertEqual(flashed, [])

    def test_allow_no_bis_only_applies_to_techo5_marker_version(self):
        replies = {
            ('getvar', 'version-bootloader'): (0, 'version-bootloader: U-Boot 2019.04-g0a0a16d\nFinished.'),
            ('getvar', 'product'): (0, 'product: churro\nFinished.'),
            ('getvar', 't5'): (1, "getvar:t5 FAILED (remote: 'Variable not implemented')"),
            ('getvar', 'bootimage_size'): (1, "getvar:bootimage_size FAILED (remote: 'Variable not implemented')"),
        }
        rl = ic.RamLoader('fastboot')
        rl.allow_no_bis = True
        with mock.patch.object(rl, '_run_fb', side_effect=lambda args, timeout=30: (0, SERIAL + '\tfastboot\n') if args == ['devices'] else replies.get(('getvar', args[1]), (1, 'FAILED'))):
            with mock.patch.object(ic, 'find_pop_fastboot_usb', return_value=None):
                with self.assertRaises(techo5lib.Fail):
                    rl.verify_session('U-Boot 2019.04-g0a0a16d')
                replies[('getvar', 'version-bootloader')] = (0, 'version-bootloader: U-Boot 2019.04-tffffffffff\nFinished.')
                rl.verify_session('U-Boot 2019.04-tffffffffff')

    def test_ro_stop_t5flash_keeps_idle_watchdog_feeder(self):
        with tempfile.TemporaryDirectory() as td:
            logf = os.path.join(td, 't5-flash.log')
            bindir = os.path.join(td, 'bin')
            os.makedirs(bindir)
            p_bn = os.path.join(bindir, 'bench-net')
            with open(p_bn, 'w') as f:
                f.write('#!/bin/sh\ntrue\n')
            os.chmod(p_bn, 0o755)
            proc = subprocess.Popen(['sleep', '30'])
            try:
                procdir = os.path.join(td, 'proc', str(proc.pid))
                os.makedirs(procdir)
                with open(os.path.join(procdir, 'comm'), 'w') as f:
                    f.write('t5-flash\n')
                env = dict(os.environ, PATH=bindir + ':' + os.environ['PATH'],
                           T5_PROC=os.path.join(td, 'proc'), T5_FLASH_LOG=logf)
                with open(logf, 'w') as f:
                    f.write('t5-flash: no usable config: no network\n')
                subprocess.run(['sh', '-e'], input=ic.RO_STOP_T5FLASH_SH, env=env, check=True, text=True)
                self.assertIsNone(proc.poll())
                with open(logf, 'w') as f:
                    f.write('t5-flash: network up\n')
                subprocess.run(['sh', '-e'], input=ic.RO_STOP_T5FLASH_SH, env=env, check=True, text=True)
                self.assertNotEqual(proc.wait(timeout=5), 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

    def test_flash_precheck_and_persist_sizes(self):
        self.assertNotIn('ro_mode', ic.FLASH_VERIFY_SH)
        self.assertNotIn('refusing non-RO kernel', ic.FLASH_VERIFY_SH)
        self.assertIn('vol_check', ic.FLASH_VERIFY_SH)
        self.assertIn('ecc_failures', ic.FLASH_VERIFY_SH)
        self.assertIn('error -(30|16)', ic.FLASH_VERIFY_SH)
        self.assertIn('no usable config', ic.RO_STOP_T5FLASH_SH)
        self.assertEqual(ic.VOL_ALLOWED_SIZES['persist'], (1032192, 5160960))
        for name, script in (('RO_VERIFY_SH', ic.RO_VERIFY_SH), ('FLASH_VERIFY_SH', ic.FLASH_VERIFY_SH)):
            r = subprocess.run(['sh', '-n'], input=script, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, '%s is not valid sh: %s' % (name, r.stderr))


if __name__ == '__main__':
    unittest.main()
