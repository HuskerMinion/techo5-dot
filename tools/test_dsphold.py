#!/usr/bin/env python3
"""Offline tests for t5_dsphold, the restart fix for the Echo Dot 4th gen with clock (ganache) and the Echo 4th gen
(laser): which models boot.sh loads it on and when, that a failed load stops nothing, which images carry it, and
that the release cannot ship without it or its source. boot.sh's piece runs against a stand-in for busybox. No
root, no device.

    python3 tools/test_dsphold.py
"""
import contextlib
import importlib.util
import io
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
LINUX = os.path.join(HERE, 'linux')
KO = '/usr/lib/techo5/modules/t5_dsphold.ko'

spec = importlib.util.spec_from_file_location('build_dot_rootfs', os.path.join(LINUX, 'build-dot-rootfs.py'))
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


def read(*rel):
    with open(os.path.join(HERE, *rel), encoding='utf-8') as f:
        return f.read()


BOOT = read('linux', 'rootfs-brownie', 'etc', 'techo5', 'boot.sh')
LASER = read('linux', 'rootfs-laser', 'etc', 'techo5', 'boot.sh')

# insmod is written down and does as INSMOD says; everything else is the host's own.
FAKE_BB = r'''#!/bin/sh
cmd=$1; shift
case "$cmd" in
insmod)
	echo "insmod $*" >> "$CALLS"
	[ -z "$INSMOD" ] && exit 0
	printf 'insmod: can'"'"'t insert\n%s\n' "$INSMOD" >&2; exit 1 ;;
*) exec "$cmd" "$@" ;;
esac
'''


@unittest.skipUnless(shutil.which('sh'), 'no sh')
class Load(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.bb = os.path.join(self.d, 'bb')
        with open(self.bb, 'w') as f:
            f.write(FAKE_BB)
        os.chmod(self.bb, 0o755)
        self.calls = os.path.join(self.d, 'calls')

    def boot(self, type_id=None, compatible=None, insmod=''):
        """boot.sh's piece on a unit with these ids (None: the file is not there): (what it says, insmod calls)."""
        if os.path.exists(self.calls):
            os.remove(self.calls)
        paths = {}
        for name, data in (('type', type_id), ('compatible', compatible)):
            paths[name] = os.path.join(self.d, name)
            if os.path.exists(paths[name]):
                os.remove(paths[name])
            if data is not None:
                with open(paths[name], 'wb') as f:
                    f.write(data)
        i = BOOT.index('clock_model() {')
        end = '\nfi\n'
        piece = BOOT[i:BOOT.index(end, i) + len(end)]
        for real, name in (('/proc/idme/device_type_id', 'type'), ('/proc/device-tree/compatible', 'compatible')):
            self.assertIn(real, piece)
            piece = piece.replace(real, paths[name])
        script = 'BB=%s\nsay() { echo "say: $*"; }\n%s\necho went on\n' % (self.bb, piece)
        r = subprocess.run(['sh', '-c', script], capture_output=True, text=True, timeout=30,
                           env=dict(os.environ, CALLS=self.calls, INSMOD=insmod))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, '')
        self.assertTrue(r.stdout.endswith('went on\n'), r.stdout)
        calls = ''
        if os.path.exists(self.calls):
            with open(self.calls) as f:
                calls = f.read()
        return r.stdout[:-len('went on\n')], calls

    def test_the_clock_model_loads_it(self):
        dt = b'amzn,ganache-mt8512-nand-pvt\0mediatek,mt8512\0'
        for type_id, compatible in ((b'A2H4LV5GIZ1JFT\0', None), (b'A2H4LV5GIZ1JFT\n', dt), (None, dt),
                                    (b'ANOTHERID\0', dt)):
            with self.subTest(type_id=type_id, compatible=compatible):
                self.assertEqual(self.boot(type_id, compatible), ('', 'insmod %s\n' % KO))

    def test_no_other_model_does(self):
        dotimage = read('dotimage.py')
        brownie = re.findall(r"'(\w+)'", re.search(r'^BROWNIE_TYPE_IDS = \((.*?)\)', dotimage, re.M | re.S).group(1))
        self.assertTrue(brownie)
        for type_id in brownie:
            with self.subTest(type_id=type_id):
                self.assertEqual(self.boot(type_id.encode() + b'\0', b'amzn,brownie-mt8512-nand-pvt\0mediatek,mt8512\0'), ('', ''))
        self.assertEqual(self.boot(), ('', ''))
        self.assertEqual(self.boot(b'', b'amzn,laser\0not-amzn,ganache-x\0'), ('', ''))

    def test_the_id_is_the_one_the_tools_know(self):
        self.assertIn("GANACHE_TYPE_IDS = ('A2H4LV5GIZ1JFT',)", read('dotimage.py'))

    def test_a_failed_load_is_one_line_and_the_start_goes_on(self):
        out, calls = self.boot(b'A2H4LV5GIZ1JFT\0', insmod='invalid module format')
        self.assertEqual(calls, 'insmod %s\n' % KO)
        self.assertEqual(out.count('\n'), 1, out)
        self.assertIn('say: restart hold did not load, starting without it: ', out)
        self.assertIn('invalid module format', out)

    def test_early_and_once(self):
        load = BOOT.index('insmod ' + KO)
        self.assertEqual(BOOT.count('t5_dsphold.ko'), 1)
        self.assertLess(BOOT.index('mount -t tmpfs -o mode=0755 tmpfs /run'), load)
        self.assertLess(BOOT.index('\nsay() {'), load)
        for later in ('# --- Userdata and the store', 'usb_console\n', '# --- Wi-Fi:', '# --- Bluetooth:',
                      'touch /run/techo5/ready', '$BB reboot'):
            self.assertLess(load, BOOT.index(later), later)

    def test_no_other_boards_boot_script_names_it(self):
        for name in sorted(os.listdir(LINUX)):
            path = os.path.join(LINUX, name, 'etc', 'techo5', 'boot.sh')
            if os.path.isfile(path) and name not in ('rootfs-brownie', 'rootfs-laser'):
                with self.subTest(name), open(path, encoding='utf-8') as f:
                    self.assertNotIn('dsphold', f.read())


class LoadLaser(unittest.TestCase):
    """The Echo 4th gen's boot.sh loads it on every unit: its image runs on no other model."""

    def test_early_and_once(self):
        load = LASER.index('insmod ' + KO)
        self.assertEqual(LASER.count('t5_dsphold.ko'), 1)
        self.assertLess(LASER.index('\nsay() {'), load)
        for later in ('mount -t ext4', '# --- Wi-Fi', '# --- Bluetooth:', 'touch /run/techo5/ready', '$BB reboot'):
            self.assertLess(load, LASER.index(later), later)

    @unittest.skipUnless(shutil.which('sh'), 'no sh')
    def test_a_failed_load_is_one_line_and_the_start_goes_on(self):
        i = LASER.index('err=$($BB insmod ' + KO)
        end = "' ')\"\n"
        piece = LASER[i:LASER.index(end, i) + len(end)]
        with tempfile.TemporaryDirectory() as d:
            bb = os.path.join(d, 'bb')
            with open(bb, 'w') as f:
                f.write(FAKE_BB)
            os.chmod(bb, 0o755)
            for insmod, said in (('', ''), ('invalid module format', 'say: restart hold did not load, starting without it: ')):
                with self.subTest(insmod=insmod):
                    r = subprocess.run(['sh', '-c', 'BB=%s\nsay() { echo "say: $*"; }\n%s\necho went on\n' % (bb, piece)],
                                       capture_output=True, text=True, timeout=30,
                                       env=dict(os.environ, CALLS=os.path.join(d, 'calls'), INSMOD=insmod))
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertTrue(r.stdout.startswith(said) and r.stdout.endswith('went on\n'), r.stdout)
                    self.assertEqual(r.stdout.count('\n'), 2 if said else 1, r.stdout)


class Images(unittest.TestCase):
    """What build-dot-rootfs.py gives mkrootfs.py for each 32-bit board, from the same folder of modules."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.mods = os.path.join(self.d, 'mods')
        for f in ('echod', 'wpa', 'bluealsa', 'wmtup', 'inputs/busybox.static', 'inputs/models/a.tflite',
                  'inputs/alpine-minirootfs-3-armv7.tar.gz', 'mods/bluetooth.ko', 'mods/cmac.ko', 'mods/hci_vhci.ko',
                  'mods/rfcomm.ko', 'mods/t5_dsphold.ko'):
            self.put(f, '')
        self.put('mods/load-order', 'bluetooth\nhci_vhci\nrfcomm\n')

    def put(self, name, text):
        path = os.path.join(self.d, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write(text)

    def modules(self, board):
        ran = []

        def run(cmd, **kw):
            ran.append(cmd)
            return mock.Mock(returncode=0, stdout=b'abc')
        p = lambda n: os.path.join(self.d, n)
        out = io.StringIO()
        with mock.patch.multiple(build, apkdir_problem=mock.DEFAULT, resolve_vendorwake=mock.DEFAULT,
                                 vendorwake_adds=mock.DEFAULT, vendorwake_reader_data=mock.DEFAULT,
                                 multicall_links=mock.DEFAULT, btbridge_text=mock.DEFAULT,
                                 check_image=mock.DEFAULT, ndk_clang=mock.DEFAULT, radio_programs=mock.DEFAULT,
                                 check_has=mock.DEFAULT) as m, \
                mock.patch.object(build.subprocess, 'run', run), contextlib.redirect_stdout(out):
            m['apkdir_problem'].return_value = None
            m['resolve_vendorwake'].return_value = (None, None)
            for n in ('vendorwake_adds', 'vendorwake_reader_data', 'multicall_links', 'radio_programs'):
                m[n].return_value = []
            build.main(['--board', board, '--daemon', p('echod'), '--release', 'v0', '--inputs', p('inputs'),
                        '--bt-modules', self.mods, '--wpa-supplicant', p('wpa'), '--bluealsa', p('bluealsa'),
                        '--wmtup', p('wmtup'), '--out', p('out.tar.gz')])
        cmd = next(c for c in ran if any(str(x).endswith('mkrootfs.py') for x in c))
        return [x.split('=')[1] for x in cmd if '=/usr/lib/techo5/modules/' in x], out.getvalue()

    def test_only_the_dot_4s_and_the_echo_4s_images_carry_it(self):
        base = '/usr/lib/techo5/modules/'
        for board in ('brownie', 'laser'):
            with self.subTest(board):
                self.assertEqual(self.modules(board)[0], [base + n for n in ('bluetooth.ko', 'hci_vhci.ko', 'rfcomm.ko',
                                                                             'load-order', 't5_dsphold.ko')])
        for board in ('cannoli', 'donut', 'dot'):
            with self.subTest(board):
                self.assertNotIn(KO, self.modules(board)[0])

    def test_without_it_the_build_says_so(self):
        os.remove(os.path.join(self.mods, 't5_dsphold.ko'))
        mods, out = self.modules('brownie')
        self.assertNotIn(KO, mods)
        self.assertIn('the image has no restart hold', out)


class Release(unittest.TestCase):
    def setUp(self):
        self.ps = read('release-dot.ps1')

    def test_the_release_stops_without_the_module_or_its_source(self):
        self.assertIn("if (-not (Test-Path (Join-Path $BrownieBtModules 't5_dsphold.ko'))) { throw", self.ps)
        self.assertIn("$wantKo = @(($brownieBt + 't5_dsphold') | ForEach-Object", self.ps)
        self.assertIn('if (Compare-Object $wantKo $koInBrownie) { throw', self.ps)
        self.assertIn('if ($dspholdShipped -cne $dspholdHere) { throw', self.ps)
        # The checks come before the first build, so a release is not half made.
        self.assertLess(self.ps.index('$dspholdShipped -cne'), self.ps.index('== building echod-arm'))

    def test_the_echo_4_image_must_carry_it_and_the_6_18_one_may_not(self):
        self.assertIn("$wantKoLaser = @(($brownieBt + 't5_dsphold') | ForEach-Object", self.ps)
        self.assertIn('if (Compare-Object $wantKoLaser $koInLaser) { throw', self.ps)
        self.assertIn('if ($koInBrownie618.Count) { throw', self.ps)

    def test_the_build_checks_every_kernel_and_packs_the_source(self):
        sh = read('linux', 'build-brownie-bt-modules.sh')
        self.assertIn('for img in "$BOOTIMG" "$CLOCKIMG" "$LASERIMG"; do', sh)
        self.assertIn('cp -r "$HERE/dsphold" "$SRC/techo5-dsphold"', sh)
        self.assertIn("printf 'bluetooth\\nhci_vhci\\nrfcomm\\n' > \"$NEW/load-order\"", sh)

    def test_the_source(self):
        c = read('linux', 'dsphold', 't5_dsphold.c')
        self.assertTrue(c.startswith('// SPDX-License-Identifier: GPL-2.0\n'))
        self.assertIn('static int hold = 1;', c)
        self.assertIn('MODULE_LICENSE("GPL v2");', c)
        self.assertNotIn('park', c)
        # Before mtk_wdt's restart handler (128), which resets the chip.
        self.assertGreater(int(re.search(r'\.priority = (\d+)', c).group(1)), 128)


if __name__ == '__main__':
    unittest.main()
