#!/usr/bin/env python3
"""lidar/check-image.py: a file from Fire OS, or from anywhere the build doesn't name, stops the Echo Plus 2nd
gen's image. On a small made-up build."""
import gzip
import hashlib
import importlib.util
import io
import os
import shutil
import tarfile
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('check_image', os.path.join(HERE, 'linux', 'lidar', 'check-image.py'))
chk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chk)

INIT = b'#!/bin/busybox.static sh\nexec init\n'
WLAN = 'lib/modules/7.3.0/extra/wlan_mt76x8_sdio.ko'


def cpio(files):
    out = b''
    for i, (name, body) in enumerate(list(files.items()) + [('TRAILER!!!', b'')]):
        mode = 0o120777 if isinstance(body, str) else 0o100644
        body = body.encode() if isinstance(body, str) else body
        head = [i + 1, mode, 0, 0, 1, 0, len(body), 0, 0, 0, 0, len(name) + 1, 0]
        out += b'070701' + b''.join(b'%08x' % n for n in head) + name.encode() + b'\0'
        out += b'\0' * (-len(out) % 4) + body
        out += b'\0' * (-len(out) % 4)
    return gzip.compress(out)


def targz(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as t:
        for name, body in files.items():
            m = tarfile.TarInfo(name)
            m.size = len(body)
            t.addfile(m, io.BytesIO(body))
    return buf.getvalue()


class CheckImage(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        for name in ('OUT', 'BUILD', 'REPO', 'INPUTS'):
            setattr(chk, name, os.path.join(self.d, name))
        chk.problems.clear()
        lic = 'usr/share/licenses/'
        firmware = {f: f.encode() for f in chk.FIRMWARE}
        kernel = dict(firmware, **{WLAN: b'wlan', lic + 'linux-firmware/LICENCE.mediatek': b'mediatek'})
        repo = {'NOTICE': b'notice', 'bin/lidar-ot-rcp.gbl': b'thread', 'bin/techo5-librespot': b'l',
                'bin/techo5-shairport-sync-arm64': b's', 'bin/techo5-nqptp-arm64': b'n', 'bin/pryon_stream': b'p',
                'bin/vendorwake-exec': b'v', 'bin/vendorwake.wasm.gz': b'w', 'bin/wasm_exec.js': b'j',
                'tools/linux/rootfs-lidar/usr/local/sbin/techo5-vendor-wake-adopt': b'adopt',
                'tools/linux/lidar/hardening-baseline.json': b'{}', 'tools/linux/build-lidar-image.sh': b'cat\n' + INIT,
                'tools/linux/rootfs/etc/profile': b'profile', 'tools/linux/licenses/linux/GPL-2.0': b'gpl',
                'tools/linux/licenses/wireless-regdb/LICENSE': b'isc',
                'tools/linux/licenses/thread-rcp/newlib-COPYING.NEWLIB': b'newlib'}
        inputs = {'busybox.static': b'busybox', 'apks-dot/e2fsprogs-1-r0.apk': targz({'sbin/e2fsck': b'e2fsck'})}
        repo['tools/linux/lidar/inputs.sha256'] = ''.join(
            '%s  %s\n' % (hashlib.sha256(b).hexdigest(), n) for n, b in inputs.items()).encode()
        self.write('REPO', repo)
        self.write('INPUTS', inputs)
        self.write('BUILD', dict({'firmware/' + n: b for n, b in firmware.items()}, daemon=b'echod'))
        self.write('OUT', {'Image.gz': b'kernel', 'mt8516-amazon-lidar.dtb': b'dtb', 'lidar-modules.cpio.gz': cpio(kernel)})
        self.root = dict(kernel, **{
            'init': INIT, 'bin/busybox.static': b'busybox', 'sbin/e2fsck': b'e2fsck', 'etc/profile': b'profile',
            'etc/techo5-release': b'techo5-lidar v1.0.0 (abc1234)\n', 'usr/local/bin/echod': b'echod',
            'usr/local/sbin/techo5-vendor-wake-adopt': b'adopt', 'usr/local/lib/techo5/pryon_stream': b'p',
            'usr/local/lib/techo5/vendorwake-exec': b'v', 'usr/local/lib/techo5/vendorwake.wasm.gz': b'w',
            'usr/local/lib/techo5/wasm_exec.js': b'j',
            'usr/share/techo5/radio/thread.gbl': b'thread', lic + 'techo5/NOTICE': b'notice', lic + 'linux/GPL-2.0': b'gpl',
            lic + 'wireless-regdb/LICENSE': b'isc', lic + 'thread-rcp/newlib-COPYING.NEWLIB': b'newlib',
            'lib/firmware/mt7668_patch_e2_hdr.bin': 'mediatek/mt7668pr2h.bin'})

    def write(self, top, files):
        for name, body in files.items():
            path = os.path.join(self.d, top, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'wb') as f:
                f.write(body)

    def check(self, root=(), slot=()):
        files = {'Image.gz': b'kernel', 'mt8516-amazon-lidar.dtb': b'dtb', 'extlinux.conf': b'label a\n',
                 'initramfs.gz': cpio(dict(self.root, **dict(root)))}
        self.write('OUT', {'slot.tar.gz': targz(dict(files, **dict(slot)))})
        chk.problems.clear()
        chk.check_system([os.path.join(chk.OUT, 'slot.tar.gz')])
        return '\n'.join(chk.problems)

    def test_the_build_passes(self):
        self.assertEqual(self.check(), '')

    def test_a_file_from_elsewhere_stops_it(self):
        self.assertIn('usr/lib/libx.so comes from none', self.check({'usr/lib/libx.so': b'who knows'}))
        self.assertIn('usr/local/bin/echod comes from none', self.check({'usr/local/bin/echod': b'another'}))
        self.assertIn('Image.gz is not this build', self.check(slot={'Image.gz': b'another'}))
        self.assertIn('unexpected file extra.bin', self.check(slot={'extra.bin': b'x'}))

    def test_fire_os_files_stop_it(self):
        self.assertIn('firmware that is not on the list', self.check({'lib/firmware/WIFI_RAM_CODE_MT7668.bin': b'x'}))
        self.assertIn('is not the pinned file', self.check({'lib/firmware/mediatek/mt7668pr2h.bin': b'amazon'}))
        # Even one whose content is known: an empty file, or one named like Amazon's.
        for name in ('lib/firmware/EEPROM_MT7668.bin', 'usr/lib/libasp.so', 'usr/share/techo5/radio/ncp-uart-sw.gbl'):
            self.assertIn('has the name of a Fire OS file', self.check({name: b''}), name)

    def test_another_wake_engine_helper_stops_it(self):
        self.assertIn('vendorwake-exec comes from none', self.check({'usr/local/lib/techo5/vendorwake-exec': b'other'}))
        self.assertIn('has the name of a Fire OS file', self.check({'usr/local/lib/techo5/libpryon.so': b'v'}))

    def test_a_missing_license_stops_it(self):
        del self.root['usr/share/licenses/linux-firmware/LICENCE.mediatek']
        self.assertIn('has no usr/share/licenses/linux-firmware/LICENCE.mediatek', self.check())

    def test_inputs_other_than_the_pinned_stop_it(self):
        self.write('INPUTS', {'busybox.static': b'newer'})
        self.assertIn('busybox.static is not the file', self.check())


class CheckRelease(unittest.TestCase):
    """lidar/check-release.py: what release-dot.ps1 publishes is one whole build of the version, around CI's daemon."""
    V = 'v1.0.0'

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        s = importlib.util.spec_from_file_location('check_release', os.path.join(HERE, 'linux', 'lidar', 'check-release.py'))
        self.rel = importlib.util.module_from_spec(s)
        s.loader.exec_module(self.rel)
        self.daemon = os.path.join(self.d, 'echod-arm64-lidar')
        with open(self.daemon, 'wb') as f:
            f.write(b'echod')

    def make(self, version=V, echod=b'echod', system=None):
        slot = {'etc/techo5-release': b'techo5-lidar %s (abc1234)\n' % version.encode(), 'SHA256SUMS': b'the sums\n',
                'initramfs.gz': cpio({'usr/local/bin/echod': echod})}
        files = {'techo5-lidar-uboot-%s.img' % self.V: b'ANDROID!u-boot', 'techo5-lidar-source.tar.xz': b'source',
                 'techo5-lidar-rootfs-%s.tar.gz' % self.V: targz(slot), 'techo5-lidar-inputs-%s.tar' % self.V: b'apks',
                 'techo5-lidar-system-%s.ext4.gz' % self.V: gzip.compress(system or b'\0' * 4096 + slot['SHA256SUMS'])}
        files['SHA256SUMS'] = ''.join('%s  %s\n' % (hashlib.sha256(b).hexdigest(), n) for n, b in files.items()).encode()
        for n, b in files.items():
            with open(os.path.join(self.d, n), 'wb') as f:
                f.write(b)
        return '\n'.join(self.rel.check(self.d, self.V, self.daemon))

    def test_a_whole_build_passes(self):
        self.assertEqual(self.make(), '')

    def test_other_files_stop_it(self):
        self.assertIn('not v1.0.0', self.make(version='v0.9.0'))
        self.assertIn('the daemon in', self.make(echod=b'built here'))
        self.assertIn('holds another slot', self.make(system=b'another build'))
        self.make()
        with open(os.path.join(self.d, 'techo5-lidar-uboot-v1.0.0.img'), 'ab') as f:
            f.write(b'x')
        self.assertIn('is not the file SHA256SUMS names', '\n'.join(self.rel.check(self.d, self.V, self.daemon)))

    def test_the_release_names_them_all(self):
        with open(os.path.join(HERE, 'release-dot.ps1'), encoding='utf-8') as f:
            src = f.read()
        part = src[src.index("== the Echo Plus 2nd gen's files"):src.index('== delta packs')]
        # The installer takes these two only from the signed manifest.
        for n in ('system-$Version.ext4.gz', 'uboot-$Version.img'):
            self.assertIn("'-asset', (Join-Path $out \"techo5-lidar-%s\")" % n, part)
        for n in ('rootfs-$Version.tar.gz', 'system-$Version.ext4.gz', 'uboot-$Version.img', 'source.tar.xz', 'inputs-$Version.tar'):
            self.assertIn('techo5-lidar-' + n, part[part.index('$lidarNames = @('):part.index('foreach')])
        manifest = src[src.index('run ./cmd/mkmanifest'):src.index('-sign-key $SignKey\n')]
        self.assertIn('@lidarArgs', manifest)
        self.assertIn('$names += $lidarNames', src)


if __name__ == '__main__':
    unittest.main()
