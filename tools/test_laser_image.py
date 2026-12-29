"""Tests for the Echo 4th gen's (laser) boot image pieces: build-brownie-image.py's board table and
init-laser. Nothing here touches a device or needs Amazon's images.
Run: python3 -m unittest tools/test_laser_image.py"""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
INIT = os.path.join(HERE, 'linux', 'init-laser')


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bbi = _load('build_brownie_image', os.path.join(HERE, 'linux', 'build-brownie-image.py'))


class Boards(unittest.TestCase):
    def test_laser(self):
        b = bbi.BOARDS['laser']
        self.assertEqual(b['config'], 'laser-mt8512-recovery')
        # U-Boot reads 0x6000 blocks of 512 bytes of the boot image (firebreak's docs/laser.md).
        self.assertEqual(b['boot_volume'], 12 << 20)
        self.assertEqual(b['init'], 'init-laser')
        self.assertTrue(os.path.exists(os.path.join(HERE, 'linux', b['init'])))

    def test_brownie_unchanged(self):
        # update_boot_brownie.py reads these two by name.
        self.assertEqual(bbi.STOCK_BOOT_SHA256, '32d150fe98eccdfbab264aea94c7c8963c9f0aa1b351dcb55aa6c951c273b69a')
        self.assertEqual(bbi.BOOT_VOLUME, 0xC1C000)
        self.assertEqual(bbi.BOARDS['brownie']['config'], 'brownie-mt8512-nand-recovery')
        self.assertEqual(bbi.BOARDS['brownie']['init'], 'init-brownie')


class InitLaser(unittest.TestCase):
    def setUp(self):
        with open(INIT) as f:
            self.text = f.read()

    @unittest.skipUnless(shutil.which('sh'), 'no sh')
    def test_parses(self):
        r = subprocess.run(['sh', '-n', INIT], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_emmc_not_ubi(self):
        # Storage is eMMC: no UBI volume lookups or UBIFS mounts are left from init-brownie.
        for word in ('ubivol', 'ubifs', '/sys/class/ubi', 'ubiblock'):
            self.assertNotIn(word, self.text)
        self.assertIn('PARTNAME=$1', self.text)
        self.assertIn('vol=$(part userdata)', self.text)
        self.assertIn('mount -t ext4 -o noatime,commit=60 $vol /data', self.text)
        self.assertIn('dev=$(part system_b)', self.text)

    def test_no_dd_and_no_misc(self):
        # A tripwire: no dd anywhere in the rescue, and misc is never looked up.
        self.assertNotIn(' dd ', self.text)
        self.assertNotIn('part misc', self.text)


ROOTFS = os.path.join(HERE, 'linux', 'rootfs-laser')
bdr = _load('build_dot_rootfs', os.path.join(HERE, 'linux', 'build-dot-rootfs.py'))


class Rootfs(unittest.TestCase):
    """rootfs-laser, laid over rootfs and rootfs-brownie by build-dot-rootfs.py --board laser."""

    def read(self, *rel):
        with open(os.path.join(ROOTFS, *rel)) as f:
            return f.read()

    def test_scripts_parse_and_use_no_ubi(self):
        for rel in (('etc', 'techo5', 'boot.sh'), ('usr', 'local', 'sbin', 'to-fireos'),
                    ('usr', 'local', 'sbin', 'techo5-vendor-wake-adopt'),
                    ('usr', 'local', 'sbin', 'techo5-rcp')):
            path = os.path.join(ROOTFS, *rel)
            r = subprocess.run(['sh', '-n', path], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, '%s: %s' % (path, r.stderr))
            text = self.read(*rel)
            for word in ('ubi', 'init-brownie', 'install-brownie', 'Dot 4 Linux', ' dd ', 'bootslot mark-good'):
                self.assertNotIn(word, text, '%s has %r' % (path, word))

    def test_boot_sh(self):
        s = self.read('etc', 'techo5', 'boot.sh')
        self.assertIn('d=$(part userdata)', s)
        self.assertIn('mount -t ext4 -o noatime,commit=60 $d /data', s)
        # Fire OS's system is read without replaying its journal, so it is never written.
        self.assertIn('blk=$(part system_a)', s)
        self.assertIn('mount -t ext4 -o ro,noload $blk /run/techo5/system_a', s)

    def test_vendor_wake_adopt_mounts_system_a_read_only(self):
        s = self.read('usr', 'local', 'sbin', 'techo5-vendor-wake-adopt')
        self.assertIn('blk=$(part system_a)', s)
        self.assertIn('mount -t ext4 -o ro,noload,nosuid,nodev,noexec "$blk" "$MNT"', s)

    def test_builder(self):
        # No UBI tools (packages-brownie.txt) in an eMMC board's image.
        self.assertEqual(bdr.package_dirs('laser'), bdr.PACKAGE_DIRS)


push = _load('push_brownie_rootfs', os.path.join(HERE, 'linux', 'push-brownie-rootfs.py'))


class Push(unittest.TestCase):
    def tarball(self, d, release):
        import io
        import tarfile
        path = os.path.join(d, 'rootfs.tar.gz')
        with tarfile.open(path, 'w:gz') as t:
            data = (release + '\n').encode()
            info = tarfile.TarInfo('etc/techo5-release')
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
        return path

    def test_board_error(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            laser = self.tarball(d, 'techo5-laser v0.0.1 (abc)')
            self.assertIsNone(push.board_error(laser, 'laser'))
            # The default stays the Echo Dot 4th gen's, for install-brownie.py.
            self.assertIn('--board brownie', push.board_error(laser))
            brownie = self.tarball(d, 'techo5-brownie v1.0.0 (abc)')
            self.assertIsNone(push.board_error(brownie))
            self.assertIn('not an Echo 4th gen root filesystem', push.board_error(brownie, 'laser'))


class LightSensor(unittest.TestCase):
    """boot.sh's check of the light sensor's interrupt, taken out of it and run with sh against a stand-in
    /proc/interrupts and driver folder: a line that is stuck has the driver unbound, any other keeps it."""

    def check(self, per_sleep, bound=True):
        with open(os.path.join(ROOTFS, 'etc', 'techo5', 'boot.sh'), encoding='utf-8') as f:
            src = f.read()
        body = src[src.index('light_irqs() {'):src.index('\nlight_sensor_check\n')]
        with tempfile.TemporaryDirectory() as d:
            irqs, drv, bb = os.path.join(d, 'interrupts'), os.path.join(d, 'tsl2x7x'), os.path.join(d, 'bb')
            os.mkdir(drv)
            if bound:
                open(os.path.join(drv, '2-0039'), 'w').close()
            with open(irqs, 'w') as f:
                f.write(' 22:  5  0  GICv2 thing\n139:   1000          0   mt-eint 111 Level     TSL2X7X_event\n')
            # busybox: awk is awk, and a sleep is the time the interrupt has to fire in.
            with open(bb, 'w') as f:
                f.write('#!/bin/sh\ncase "$1" in\nawk) shift; exec awk "$@";;\n'
                        'sleep) echo "139: %d 0 mt-eint 111 Level TSL2X7X_event" > %s;;\nesac\n'
                        % (1000 + per_sleep, irqs))
            os.chmod(bb, 0o755)
            script = ('BB=%s\nLIGHT_IRQS=%s\nLIGHT_DRIVER=%s\nsay() { echo "$*"; }\n%s\nlight_sensor_check\n'
                      % (bb, irqs, drv, body))
            r = subprocess.run(['sh', '-c', script], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            unbind = os.path.join(drv, 'unbind')
            wrote = None
            if os.path.exists(unbind):
                with open(unbind) as f:
                    wrote = f.read().strip()
            return wrote, r.stdout

    def test_a_stuck_line_unbinds_the_driver(self):
        wrote, out = self.check(1900)
        self.assertEqual(wrote, '2-0039')
        self.assertIn('fired 1900 times in 2 s', out)
        self.assertIn('no room brightness', out)

    def test_the_sensor_s_own_rate_keeps_it(self):
        for per_sleep in (0, 2, 200):
            wrote, out = self.check(per_sleep)
            self.assertIsNone(wrote, per_sleep)
            self.assertEqual(out, '')

    def test_no_driver_bound_does_nothing(self):
        self.assertEqual(self.check(1900, bound=False), (None, ''))



# A stand-in for busybox.static: what needs root or an Echo is faked and written to $T/calls, the rest is the
# computer's own tools. Mounts: system_a is the folder $T/fos, a bind mount is a link.
RCP_BUSYBOX = r"""#!/bin/sh
T='@T@'
tool=$1
shift
case "$tool" in
id) echo 0 ;;
uname) cat "$T/kernel" ;;
unshare) echo "unshare $*" >> "$T/calls"; shift 3; exec "$@" ;;
sh) exec sh "$@" ;;
mdev | sync | chown) ;;
sleep) exec sleep 0.01 ;;
stat) echo 0x5 ;;
mknod) shift 2; echo "mknod ${1##*/} $2 $3 $4" >> "$T/calls"; : > "$1" ;;
insmod)
	echo "insmod $1" >> "$T/calls"
	[ ! -e "$T/refuse" ] || { echo "insmod: can't insert: unknown symbol"; exit 1; }
	case "$1" in
	*osal.ko) echo "OsalDriver_Laser 1 0" ;;
	*osaloem.ko) echo "OsalOemDriver_GPxxx_Laser_DT 1 0" ;;
	*) ln -sf /dev/null "$T/gp"; echo "DrvMacKernel_GP712_QPF4230A_FEM_COEX_P1102_Laser 1 0" ;;
	esac >> "$T/modules" ;;
mount)
	echo "mount $*" >> "$T/calls"
	case "$*" in
	*ext4*) for d; do :; done; [ -d "$T/fos/system" ] || exit 1; rmdir "$d" && ln -s "$T/fos" "$d" ;;
	*remount*) ;;
	*bind*) rmdir "$4" && ln -s "$3" "$4" ;;
	*tmpfs*) rm -rf "$T/run/rcp-root"; mkdir "$T/run/rcp-root" ;;
	esac ;;
umount) echo "umount $*" >> "$T/calls"; rm "$1"; mkdir "$1" ;;
*) exec "$tool" "$@" ;;
esac
"""


# The made-up ot-rcp: it echoes the stream, and names libraries as the real one's string table does.
OT_RCP = 'exec cat\n\0libown.so\0libpwrsvc.so\0libgone.so\0'


@unittest.skipUnless(sys.platform.startswith('linux') and shutil.which('flock'), 'needs Linux')
class Radio(unittest.TestCase):
    """rootfs-laser's techo5-rcp, run against made-up files and a made-up ot-rcp in a temporary folder."""

    MODULES = ('gp712_osal', 'gp712_osaloem', 'gp712_mac')

    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t, ignore_errors=True)
        for d in ('run', 'store', 'helpers', 'block/p13'):
            os.makedirs(self.path(d))
        self.write('kernel', '4.9.77+\n')
        self.write('modules', '')
        self.write('calls', '')
        self.write('block/p13/uevent', 'DEVNAME=mmcblk0p13\nPARTNAME=system_a\n')
        self.write('helpers/libpwrsvc.so', 'stand-in')
        self.write('helpers/libpwr_timer.so', 'stand-in')
        # What it becomes: a shell that says which root it was given, then echoes the stream.
        self.write('helpers/rcp-exec', '#!/bin/sh\necho "log" >&2\nexec sh "$1/system/bin/ot-rcp"\n', 0o755)
        self.write('bb', RCP_BUSYBOX.replace('@T@', self.t), 0o755)
        for m in self.MODULES:
            self.write('fos/system/lib/modules/%s.ko' % m, 'x\0vermagic=4.9.77+ SMP preempt mod_unload \0' + 'y' * 99)
        self.write('fos/system/bin/ot-rcp', OT_RCP)
        self.write('fos/system/bin/linker', 'linker')
        libs = {'libc++': 'libextra.so', 'libdl': '', 'libm': 'libgone.so', 'liblog': '', 'libextra': 'libdeep.so',
                'libc': 'libnetd_client.so\0libc_malloc_debug.so', 'libdeep': 'libc.so', 'libnetd_client': '',
                'libc_malloc_debug': '', 'libunused': '', 'libown': '', 'libpwrsvc': ''}
        for name, needs in libs.items():
            self.write('fos/system/lib/%s.so' % name, 'ELF\0%s\0%s.so\0' % (needs, name))
        with open(os.path.join(ROOTFS, 'usr', 'local', 'sbin', 'techo5-rcp'), encoding='utf-8') as f:
            s = f.read()
        for name, value in (('BB', 'bb'), ('STORE', 'store'), ('RUN', 'run'), ('HELPERS', 'helpers'), ('GP', 'gp'),
                            ('PROC_MODULES', 'modules')):
            s, n = re.subn('(?m)^%s=.*$' % name, lambda _: '%s=%s' % (name, self.path(value)), s)
            self.assertEqual(n, 1, name)
        self.assertEqual(s.count('/sys/class/block/'), 1)
        self.write('techo5-rcp', s.replace('/sys/class/block/', self.path('block/')))

    def path(self, rel):
        return os.path.join(self.t, rel)

    def write(self, rel, text, mode=0o644):
        os.makedirs(os.path.dirname(self.path(rel)), exist_ok=True)
        with open(self.path(rel), 'w') as f:
            f.write(text)
        os.chmod(self.path(rel), mode)

    def calls(self, word):
        with open(self.path('calls')) as f:
            return [l.strip() for l in f if l.startswith(word)]

    def rcp(self, *args, stdin=''):
        r = subprocess.run(['sh', self.path('techo5-rcp')] + list(args), input=stdin, capture_output=True, text=True,
                           timeout=60)
        # The namespace, and the mounts with it, end with the program.
        if os.path.islink(self.path('run/rcp-system')):
            os.remove(self.path('run/rcp-system'))
        return r

    def test_parses_and_never_forces_or_writes_system_a(self):
        with open(os.path.join(ROOTFS, 'usr', 'local', 'sbin', 'techo5-rcp'), encoding='utf-8') as f:
            s = f.read()
        r = subprocess.run(['sh', '-n', self.path('techo5-rcp')], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('mount -t ext4 -o ro,noload,nosuid,nodev,noexec "$blk" "$SYSA"', s)
        self.assertEqual(s.count('mount -t ext4'), 1)
        for word in ('insmod -f', 'modprobe', 'rmmod', '/dev/mmcblk0p13'):
            self.assertNotIn(word, s)
        # The user rcp-exec becomes is the group the radio's node is given to.
        with open(os.path.join(HERE, 'linux', 'rcp', 'rcp-exec.c'), encoding='utf-8') as f:
            uid = re.search(r'#define RCP_ID (\d+)', f.read()).group(1)
        self.assertIn('\nGROUP=%s ' % uid, s)

    def test_usage(self):
        for args in ((), ('start',), ('check', 'x'), ('inside', 'x')):
            r = self.rcp(*args)
            self.assertEqual((r.returncode, r.stdout), (2, ''), args)
            self.assertIn('usage', r.stderr)

    def test_check_loads_the_driver_and_changes_nothing_else(self):
        r = self.rcp('check')
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, '', ''))
        self.assertEqual([os.path.basename(c) for c in self.calls('insmod')], [m + '.ko' for m in self.MODULES])
        self.assertEqual(os.listdir(self.path('store')), [])
        self.assertEqual(len(self.calls('unshare -m --propagation private ')), 1)
        # Again, with the driver loaded: nothing more to do.
        self.assertEqual(self.rcp('check').returncode, 0)
        self.assertEqual(len(self.calls('insmod')), 3)

    def test_run_is_the_stream_and_copies_once(self):
        r = self.rcp('run', stdin='~frame~')
        self.assertEqual((r.returncode, r.stdout), (0, '~frame~'), r.stderr)
        self.assertIn('log', r.stderr)
        got = sorted(os.path.relpath(os.path.join(d, f), self.path('store/radio'))
                     for d, _, files in os.walk(self.path('store/radio')) for f in files)
        self.assertEqual(got, ['modules/gp712_mac.ko', 'modules/gp712_osal.ko', 'modules/gp712_osaloem.ko',
                               'system/bin/linker', 'system/bin/ot-rcp', 'system/lib/libc++.so', 'system/lib/libc.so',
                               'system/lib/libdeep.so', 'system/lib/libdl.so', 'system/lib/libextra.so',
                               'system/lib/liblog.so', 'system/lib/libm.so', 'system/lib/libown.so'])
        self.assertIn('mknod gp c 5 5', self.calls('mknod'))
        root = self.path('run/rcp-root')
        self.assertIn('mount -o remount,bind,ro,nosuid,nodev %s/system' % root, self.calls('mount'))
        self.assertIn('mount -o remount,ro,nosuid %s' % root, self.calls('mount'))
        self.assertEqual(os.readlink(root + '/proc/self/exe'), '/system/bin/ot-rcp')
        # From now on the store is enough, also after a restart with Fire OS gone.
        shutil.rmtree(self.path('fos'))
        self.write('modules', '')
        r = self.rcp('run', stdin='~2~')
        self.assertEqual((r.returncode, r.stdout), (0, '~2~'), r.stderr)
        self.assertNotIn('copied', r.stderr)
        self.assertEqual(len([c for c in self.calls('mount') if 'ext4' in c]), 1)
        self.assertEqual(self.rcp('check').returncode, 0)

    def test_a_copy_cut_short_is_made_again(self):
        self.write('store/radio.new/system/bin/ot-rcp', 'half')
        r = self.rcp('run', stdin='x')
        self.assertEqual((r.returncode, r.stdout), (0, 'x'), r.stderr)
        self.assertEqual(os.listdir(self.path('store')), ['radio'])
        # And one that lost a file.
        os.remove(self.path('store/radio/system/lib/libm.so'))
        r = self.rcp('run', stdin='x')
        self.assertEqual((r.returncode, r.stdout), (0, 'x'), r.stderr)
        self.assertTrue(os.path.exists(self.path('store/radio/system/lib/libm.so')))

    def test_missing_files_are_3(self):
        os.remove(self.path('fos/system/bin/ot-rcp'))
        for action in ('check', 'run'):
            r = self.rcp(action)
            self.assertEqual((r.returncode, r.stdout), (3, ''), r.stderr)
            self.assertEqual(len(r.stderr.splitlines()), 1)
        shutil.rmtree(self.path('fos'))
        self.assertEqual(self.rcp('check').returncode, 3)
        shutil.rmtree(self.path('block/p13'))
        self.assertEqual(self.rcp('check').returncode, 3)
        self.assertEqual(self.calls('insmod'), [])

    def test_a_link_out_of_system_a_is_not_followed(self):
        # As /vendor -> /system/vendor is on some Fire OS systems: that would be this system's own folder.
        shutil.move(self.path('fos/system/lib/modules'), self.path('ours/lib/modules'))
        os.symlink(self.path('ours'), self.path('fos/system/vendor'))
        r = self.rcp('check')
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertEqual(self.calls('insmod'), [])
        # A link that stays on the partition is fine.
        shutil.move(self.path('ours'), self.path('fos/really'))
        os.remove(self.path('fos/system/vendor'))
        os.symlink('../really', self.path('fos/system/vendor'))
        r = self.rcp('check')
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_lock_is_read_only_in_ot_rcp(self):
        self.write('run/rcp.lock', 'kept')
        self.write('fos/system/bin/ot-rcp', 'if echo x 2>/dev/null >&9; then echo written; else echo refused; fi\n')
        r = self.rcp('run')
        self.assertEqual((r.returncode, r.stdout), (0, 'refused\n'), r.stderr)
        with open(self.path('run/rcp.lock')) as f:
            self.assertEqual(f.read(), 'kept')

    def test_a_driver_for_another_kernel_is_4_and_never_tried(self):
        self.write('kernel', '4.9.99\n')
        r = self.rcp('check')
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn('another kernel', r.stderr)
        self.assertEqual(self.calls('insmod'), [])
        # A copy in the store that no longer fits, with system_a gone, is the driver's fault, not missing files.
        self.write('kernel', '4.9.77+\n')
        self.assertEqual(self.rcp('run').returncode, 0)
        self.write('kernel', '4.9.99\n')
        self.write('modules', '')
        shutil.rmtree(self.path('fos'))
        self.assertEqual(self.rcp('check').returncode, 4)

    def test_a_driver_the_kernel_refuses_is_4(self):
        self.write('refuse', '')
        r = self.rcp('run')
        self.assertEqual((r.returncode, r.stdout), (4, ''))
        self.assertIn('gp712_osal.ko did not load: insmod', r.stderr)
        self.assertEqual(len(r.stderr.splitlines()), 1)
        self.assertEqual(os.listdir(self.path('store')), [])

    def test_one_run_at_a_time(self):
        first = subprocess.Popen(['sh', self.path('techo5-rcp'), 'run'], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            first.stdin.write(b'here')
            first.stdin.flush()
            self.assertEqual(first.stdout.read(4), b'here')
            r = self.rcp('run')
            self.assertEqual((r.returncode, r.stdout), (5, ''), r.stderr)
            self.assertEqual(self.rcp('check').returncode, 0)  # a check does not disturb it
            first.kill()  # and SIGKILL leaves nothing the next one trips over
        finally:
            first.kill()
            first.communicate()
        self.assertEqual(self.rcp('run', stdin='next').stdout, 'next')


class RadioPrograms(unittest.TestCase):
    """The three small programs of tools/linux/rcp and how the image gets them."""

    def test_only_the_echo_4th_gens_image_has_them(self):
        with open(os.path.join(HERE, 'linux', 'build-dot-rootfs.py'), encoding='utf-8') as f:
            src = f.read()
        self.assertIn('    if laser:\n        radio = ', src)
        self.assertEqual(src.count('radio_programs('), 2)
        for board in os.listdir(os.path.join(HERE, 'linux')):
            script = os.path.join(HERE, 'linux', board, 'usr', 'local', 'sbin', 'techo5-rcp')
            self.assertEqual(os.path.exists(script), board == 'rootfs-laser', board)
        with open(os.path.join(HERE, 'release-dot.ps1'), encoding='utf-8') as f:
            self.assertIn('--board laser --bt-modules $BrownieBtModules --ndk $Ndk ', f.read())

    def test_no_ndk_stops_the_build(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SystemExit) as e:
                bdr.radio_programs(d, os.path.join(d, 'none'))
        self.assertIn('NDK', str(e.exception.code))

    def test_built_with_the_ndk(self):
        try:
            bdr.ndk_clang()
        except SystemExit:
            self.skipTest('no Android NDK')
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            args = bdr.radio_programs(a)
            bdr.radio_programs(b)
            self.assertEqual(len(args), 6)
            for name, _, kind, _ in bdr.RADIO_PROGRAMS:
                with open(os.path.join(a, name), 'rb') as f, open(os.path.join(b, name), 'rb') as g:
                    data = f.read()
                    self.assertEqual(data, g.read(), name)  # the same file every time
                self.assertEqual(data[:6] + data[18:20], b'\x7fELF\x01\x01\x28\x00', name)  # 32-bit ARM
                self.assertLess(len(data), 4096, name)
                self.assertIn('%s=/usr/local/lib/techo5/rcp/%s' % (os.path.join(a, name), name), args)

    @unittest.skipUnless(sys.platform.startswith('linux') and shutil.which('gcc'), 'no gcc')
    def test_rcp_exec(self):
        with tempfile.TemporaryDirectory() as d:
            prog = os.path.join(d, 'rcp-exec')
            r = subprocess.run(['gcc', '-Wall', '-Wextra', '-Werror', '-o', prog,
                                os.path.join(HERE, 'linux', 'rcp', 'rcp-exec.c')], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(subprocess.run([prog], capture_output=True).returncode, 2)
            # It gives up at the first step that fails, and starts nothing.
            r = subprocess.run([prog, os.path.join(d, 'none')], capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn('rcp-exec: chroot failed (error 00', r.stderr)


    @unittest.skipUnless(sys.platform.startswith('linux') and shutil.which('gcc') and hasattr(os, 'geteuid')
                         and os.geteuid() == 0, 'needs root')
    def test_rcp_exec_locks_in(self):
        """What a program started by rcp-exec is left with. Needs root for the chroot."""
        with tempfile.TemporaryDirectory() as d:
            root = os.path.join(d, 'root')
            os.makedirs(os.path.join(root, 'system', 'bin'))
            os.chmod(d, 0o755)
            probe = os.path.join(d, 'probe.c')
            with open(probe, 'w') as f:
                f.write(RCP_PROBE)
            prog = os.path.join(d, 'rcp-exec')
            for cmd in (['-static', '-o', os.path.join(root, 'system', 'bin', 'ot-rcp'), probe],
                        ['-o', prog, os.path.join(HERE, 'linux', 'rcp', 'rcp-exec.c')]):
                r = subprocess.run(['gcc'] + cmd, capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
            # A descriptor above 1023, and the lock on 9.
            script = ('import os, resource, sys\nresource.setrlimit(resource.RLIMIT_NOFILE, (4096, 4096))\n'
                      'n = os.open("/dev/null", 0)\nos.dup2(n, 9)\nos.dup2(n, 3000)\n'
                      'os.execv(sys.argv[1], sys.argv[1:])\n')
            r = subprocess.run([sys.executable, '-c', script, prog, root], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.split('\n'), [
                'uid 1992 1992 gid 1992 1992 groups 0', 'nnp 1 seccomp 2', 'fds 9',
                'limits 1:0 4:0 6:32 7:64 8:0 12:0 13:0 14:0', 'open:',
                'personality -1 1 1 1', ''])


# Prints what it has: ids, descriptors, limits, and which refused calls went through.
RCP_PROBE = r"""
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/syscall.h>
#include <unistd.h>
int main(void) {
	static const int limits[] = {1, 4, 6, 7, 8, 12, 13, 14};
	static const int calls[] = {SYS_socket, SYS_socketpair, SYS_ptrace, SYS_bpf, SYS_perf_event_open, SYS_add_key,
		SYS_request_key, SYS_keyctl, SYS_userfaultfd, SYS_unshare, SYS_setns, SYS_process_vm_readv,
		SYS_process_vm_writev, SYS_kcmp, SYS_shmget, SYS_shmat, SYS_msgget, SYS_semget};
	unsigned i;
	printf("uid %d %d gid %d %d groups %d\n", getuid(), geteuid(), getgid(), getegid(), getgroups(0, 0));
	printf("nnp %d seccomp %d\nfds", prctl(PR_GET_NO_NEW_PRIVS, 0, 0, 0, 0), prctl(PR_GET_SECCOMP));
	for (i = 3; i < 65536; i++)
		if (fcntl(i, F_GETFD) >= 0)
			printf(" %u", i);
	printf("\nlimits");
	for (i = 0; i < sizeof(limits) / sizeof(limits[0]); i++) {
		struct rlimit l;
		getrlimit(limits[i], &l);
		printf(" %d:%ld", limits[i], (long)l.rlim_max);
	}
	printf("\nopen:");
	/* An unused first argument is refused as such by most (EINVAL and so on), and by the filter with EPERM. */
	for (i = 0; i < sizeof(calls) / sizeof(calls[0]); i++)
		if (syscall(calls[i], 0xffffffffL, 0L, 0L, 0L, 0L, 0L) >= 0 || errno != EPERM)
			printf(" %d", calls[i]);
	/* Not the one without address randomization; those that Android's libc and linker use, the last on a
	 * 32-bit ARM kernel. */
	printf("\npersonality %ld", syscall(SYS_personality, 0x40000L));
	printf(" %d", syscall(SYS_personality, 0xffffffffL) >= 0);
	printf(" %d", syscall(SYS_personality, 8L) >= 0);
	printf(" %d\n", syscall(SYS_personality, 0x00800008L) >= 0);
	return 0;
}
"""


if __name__ == '__main__':
    unittest.main()
