"""Host tests for how the Echo Dot 2nd gen and Echo 2nd gen take Fire OS's files from the unit's own system
partitions (techo5-dot#178): the shared root filesystem's boot.sh, the rescue's init and
techo5-vendor-wake-adopt. The real script blocks run against made-up partitions, which are folders here; mount
and umount are fakes that log. Nothing here mounts anything. Run: python3 tools/test_adopt_system.py"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BOOT = os.path.join(HERE, 'linux', 'rootfs', 'etc', 'techo5', 'boot.sh')
INIT = os.path.join(HERE, 'linux', 'init')
WAKE = os.path.join(HERE, 'linux', 'rootfs', 'usr', 'local', 'sbin', 'techo5-vendor-wake-adopt')
RAM = 'WIFI_RAM_CODE_8163'
FIRMWARE = (RAM, 'WMT_SOC.cfg', 'ROMv2_lm_patch_1_0_hdr.bin', 'ROMv2_lm_patch_1_1_hdr.bin')

# A partition is $T/parts/p<n>; mounting it puts a link at the mount point's place. A copy to a name in
# $T/cp-fails comes out empty, as on a full store.
FAKE_BB = r'''#!/bin/sh
cmd=$1; shift
case "$cmd" in
mount)
	for a in "$@"; do dev=$prev; prev=$a; done
	echo "mount $*" >> "$T/calls"
	[ -d "$T/parts/${dev##*mmcblk0}" ] || exit 1
	[ -L "$prev" ] && { echo "mounted over a mount" >> "$T/faults"; exit 1; }
	rmdir "$prev" && ln -s "$T/parts/${dev##*mmcblk0}" "$prev" ;;
umount)
	[ -L "$1" ] || { echo "umount of nothing" >> "$T/faults"; exit 1; }
	[ -e "$T/umount-fails" ] && exit 1
	rm "$1" && mkdir "$1" ;;
cp)
	cp "$@" 2>/dev/null || exit 1
	for d in "$@"; do :; done
	[ -e "$T/cp-fails" ] && for f in $(cat "$T/cp-fails"); do [ "${d##*/}" = "$f" ] && : > "$d"; done
	exit 0 ;;
timeout) shift 3; exec "$@" ;;
id) echo 0 ;;
mknod | sync | flock | mdev) exit 0 ;;
*) exec "$cmd" "$@" ;;
esac
'''


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


class Unit(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        for sub in ('parts', 'android', 'store/techo5', 'etc', 'run', 'dev'):
            os.makedirs(self.p(sub))
        self.write('bb', FAKE_BB)
        os.chmod(self.p('bb'), 0o755)

    def p(self, *parts):
        return os.path.join(self.d, *parts)

    def write(self, name, text='made up'):
        os.makedirs(os.path.dirname(self.p(name)), exist_ok=True)
        with open(self.p(name), 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)

    def partition(self, n, *files):
        os.makedirs(self.p('parts', 'p%d' % n), exist_ok=True)
        for f in files:
            self.write('parts/p%d/%s' % (n, f), 'p%d %s' % (n, f))

    def fire_os(self, n):
        self.partition(n, *['system/vendor/firmware/' + f for f in FIRMWARE],
                       'system/vendor/etc/audio-algorithms/MBCL.cfg', 'system/vendor/etc/audio-algorithms/AFE.cfg',
                       'system/etc/audio_device.xml', 'system/etc/VolumeCurves.xml', 'system/lib/libpryon.so')

    def flat(self, n):
        """The reporter's system_b: no system/ folder, the firmware in etc/firmware."""
        self.partition(n, *['etc/firmware/' + f for f in FIRMWARE])

    def run_sh(self, script):
        r = subprocess.run(['sh', '-c', script], capture_output=True, text=True, timeout=30,
                           env=dict(os.environ, T=self.d))
        self.assertEqual(r.stderr, '')
        self.assertFalse(os.path.exists(self.p('faults')) and read(self.p('faults')))
        return r.stdout

    def store(self, name):
        return read(self.p('store/techo5', name))

    def in_store(self, name):
        return os.path.exists(self.p('store/techo5', name))


class Boot(Unit):
    def boot(self):
        """system_with, adopt_audio and adopt_system_etc as they are, then the Wi-Fi firmware block."""
        s = read(BOOT)
        fns = [re.search(r'(?ms)^%s\(\) \{\n.*?\n\}\n' % n, s).group(0)
               for n in ('system_with', 'on_system', 'copy_system', 'adopt_audio', 'adopt_system_etc')]
        block = re.search(r'(?ms)^FW=\$S/firmware\n.*?^adopt_system_etc VolumeCurves.xml\n', s).group(0)
        systems = re.search(r'(?m)^SYSTEMS="[^"]*"', s).group(0)
        code = '\n'.join(fns) + block + 'adopt_audio\n'
        code = re.sub(r'(?<![\w$/.}])/android', self.p('android'), code)
        code = code.replace(' /etc/audio-algorithms', ' ' + self.p('etc/audio-algorithms'))
        code = re.sub(r' /etc/firmware(?=[/ ])', ' ' + self.p('etc/firmware'), code)
        out = self.run_sh('BB=%s\nS=%s\n%s\nsay() { echo "say: $*"; }\n%s' % (
            self.p('bb'), self.p('store/techo5'), systems, code))
        if not os.path.exists(self.p('umount-fails')):
            self.assertFalse(os.path.islink(self.p('android')), 'left mounted')
        return out

    def test_both_partitions_are_named(self):
        self.assertIn('SYSTEMS="/dev/mmcblk0p14 /dev/mmcblk0p13"', read(BOOT))

    def test_fire_os_on_system_b_as_before(self):
        self.fire_os(14)
        self.fire_os(13)
        self.assertIn('firmware adopted from /dev/mmcblk0p14', self.boot())
        for f in FIRMWARE:
            self.assertEqual(self.store('firmware/' + f), 'p14 system/vendor/firmware/' + f)
        self.assertEqual(self.store('audio_device.xml'), 'p14 system/etc/audio_device.xml')
        self.assertEqual(self.store('VolumeCurves.xml'), 'p14 system/etc/VolumeCurves.xml')
        self.assertTrue(self.in_store('audio-algorithms/AFE.cfg'))

    def test_a_flat_system_b_takes_the_whole_fire_os_on_system_a(self):
        self.flat(14)
        self.fire_os(13)
        self.boot()
        self.assertEqual(self.store('firmware/' + RAM), 'p13 system/vendor/firmware/' + RAM)
        self.assertEqual(self.store('audio_device.xml'), 'p13 system/etc/audio_device.xml')
        self.assertTrue(self.in_store('audio-algorithms/MBCL.cfg'))

    def test_a_flat_partition_alone_gives_wifi(self):
        self.flat(14)
        out = self.boot()
        for f in FIRMWARE:
            self.assertEqual(self.store('firmware/' + f), 'p14 etc/firmware/' + f)
        self.assertIn('no audio_device.xml on the system partitions', out)
        self.assertIn('no audio coefficients to adopt', out)

    def test_flat_with_vendor_firmware(self):
        self.partition(14, 'vendor/firmware/' + RAM, 'vendor/firmware/WMT_SOC.cfg')
        self.boot()
        self.assertEqual(self.store('firmware/' + RAM), 'p14 vendor/firmware/' + RAM)

    def test_no_firmware_is_said_and_never_called_adopted(self):
        self.partition(14, 'system/vendor/firmware/WMT_SOC.cfg')
        out = self.boot()
        self.assertIn('no WIFI_RAM_CODE_8163 with WMT_SOC.cfg on the system partitions', out)
        self.assertNotIn('firmware adopted', out)

    def test_partitions_that_do_not_mount(self):
        out = self.boot()
        self.assertIn('could not be read', out)
        self.assertIn('no system partition to adopt audio_device.xml from', out)
        self.assertFalse(self.in_store('audio_device.xml.missing2'))

    def test_a_cut_copy_is_not_kept(self):
        self.fire_os(14)
        self.write('cp-fails', 'wifi.new')
        out = self.boot()
        self.assertIn('could not be copied', out)
        self.assertNotIn('firmware adopted', out)
        self.assertFalse(self.in_store('firmware/' + RAM))
        os.remove(self.p('cp-fails'))
        self.assertIn('firmware adopted', self.boot())

    def test_an_older_releases_missing_mark_is_looked_past_once(self):
        self.flat(14)
        self.write('store/techo5/audio_device.xml.missing', '')
        self.write('store/techo5/VolumeCurves.xml.missing', '')
        self.fire_os(13)
        self.boot()
        self.assertTrue(self.in_store('audio_device.xml'))
        self.assertTrue(self.in_store('VolumeCurves.xml'))
        self.assertFalse(self.in_store('audio_device.xml.missing'))

    def test_what_is_nowhere_is_looked_for_once(self):
        self.partition(14, 'system/vendor/firmware/' + RAM, 'system/vendor/firmware/WMT_SOC.cfg',
                       'system/vendor/etc/audio-algorithms/MBCL.cfg')
        self.write('store/techo5/audio_device.xml.missing', '')
        self.boot()
        self.assertTrue(self.in_store('audio_device.xml.missing2'))
        self.assertFalse(self.in_store('audio_device.xml.missing'))
        os.remove(self.p('calls'))
        self.assertEqual(self.boot(), '')
        self.assertFalse(os.path.exists(self.p('calls')), 'mounted again')

    def test_a_link_out_of_the_partition_is_no_match(self):
        """vendor -> /system/vendor at a partition's root leads to the running slot, which has files there."""
        for f in FIRMWARE:
            self.write('live/vendor/firmware/' + f, 'this slot')
            self.write('live/etc/' + f, 'this slot')
        self.write('live/vendor/etc/audio-algorithms/MBCL.cfg', 'this slot')
        self.write('live/etc/audio_device.xml', 'this slot')
        self.partition(14, 'build.prop')
        os.symlink(self.p('live/vendor'), self.p('parts/p14/vendor'))
        os.symlink(self.p('live/etc'), self.p('parts/p14/etc'))
        out = self.boot()
        self.assertIn('nothing to adopt', out)
        self.assertFalse(self.in_store('firmware/' + RAM))
        self.assertFalse(self.in_store('audio_device.xml'))
        self.assertFalse(self.in_store('audio-algorithms/MBCL.cfg'))

    def test_a_linked_file_in_the_folder_is_left_out(self):
        self.fire_os(14)
        self.write('live/secret', 'this slot')
        os.symlink(self.p('live/secret'), self.p('parts/p14/system/vendor/firmware/other.cfg'))
        self.boot()
        self.assertTrue(self.in_store('firmware/' + RAM))
        self.assertFalse(self.in_store('firmware/other.cfg'))

    def test_a_link_inside_the_partition_is_followed(self):
        self.partition(14, *['system/fw/' + f for f in FIRMWARE])
        os.makedirs(self.p('parts/p14/system/vendor'))
        os.symlink('../fw', self.p('parts/p14/system/vendor/firmware'))
        self.boot()
        self.assertEqual(self.store('firmware/WMT_SOC.cfg'), 'p14 system/fw/WMT_SOC.cfg')

    def test_a_set_without_wmt_soc_cfg_is_passed_over(self):
        self.partition(14, 'system/vendor/firmware/' + RAM)
        self.fire_os(13)
        self.assertIn('firmware adopted from /dev/mmcblk0p13', self.boot())

    def test_a_partition_that_will_not_unmount_ends_the_look(self):
        self.flat(14)
        self.fire_os(13)
        self.write('umount-fails', '')
        out = self.boot_part('audio_device.xml')
        self.assertIn('will not unmount', out)
        self.assertEqual(read(self.p('calls')).count('mount '), 1, 'mounted over it')
        self.assertFalse(self.in_store('audio_device.xml.missing2'))

    def boot_part(self, name):
        s = read(BOOT)
        fns = [re.search(r'(?ms)^%s\(\) \{\n.*?\n\}\n' % n, s).group(0)
               for n in ('system_with', 'on_system', 'adopt_system_etc')]
        code = re.sub(r'(?<![\w$/.}])/android', self.p('android'), '\n'.join(fns))
        return self.run_sh('BB=%s\nS=%s\nSYSTEMS="/dev/mmcblk0p14 /dev/mmcblk0p13"\nsay() { echo "say: $*"; }\n%s\n'
                           'adopt_system_etc %s\n' % (self.p('bb'), self.p('store/techo5'), code, name))

    def test_the_wake_engine_from_system_a(self):
        self.flat(14)
        self.fire_os(13)
        self.write('store/techo5/vendor-wake.on', '')
        self.write('echod', '#!/bin/sh\necho "echod $*"\n')
        os.chmod(self.p('echod'), 0o755)
        s = read(BOOT)
        fns = [re.search(r'(?ms)^%s\(\) \{\n.*?\n\}\n' % n, s).group(0)
               for n in ('system_with', 'on_system', 'adopt_vendor_wake')]
        code = re.sub(r'(?<![\w$/.}])/android', self.p('android'), '\n'.join(fns))
        code = code.replace('/usr/local/bin/echod', self.p('echod'))
        out = self.run_sh('BB=%s\nS=%s\nSYSTEMS="/dev/mmcblk0p14 /dev/mmcblk0p13"\nsay() { echo "say: $*"; }\n'
                          'lock_store() { :; }\n%s\nadopt_vendor_wake\n' % (
                              self.p('bb'), self.p('store/techo5'), code))
        self.assertIn('--system %s/system ' % self.p('android'), out)
        self.assertFalse(os.path.islink(self.p('android')), 'left mounted')

    def test_always_read_only_without_journal_replay(self):
        self.flat(14)
        self.fire_os(13)
        self.boot()
        for line in read(self.p('calls')).splitlines():
            self.assertIn('-o ro,noatime,noload ', line)


class Rescue(Unit):
    def test_a_link_out_of_the_partition_and_a_stuck_mount(self):
        self.write('live/firmware/' + RAM)
        self.write('live/firmware/WMT_SOC.cfg')
        self.partition(14, 'build.prop')
        os.symlink(self.p('live'), self.p('parts/p14/vendor'))
        self.assertIn('failed', self.look())
        self.write('umount-fails', '')
        self.assertIn('will not unmount', self.look())

    def look(self):
        s = read(INIT)
        block = re.search(r'(?ms)^\tlocal fw=/store/techo5/firmware\n.*?^\tfi\n', s).group(0)
        code = re.sub(r'/(android|store)\b', lambda m: self.p(m.group(1)), block)
        return self.run_sh('BB=%s\nSYSTEM=/dev/mmcblk0p14\nSYSTEM_A=/dev/mmcblk0p13\ncrumb() { echo "crumb: $*"; }\n'
                           'wifi() {\n%s\necho "fw=${fw#$T}"\n}\nwifi || echo failed\n' % (self.p('bb'), code))

    def test_the_stores_copy_first(self):
        self.write('store/techo5/firmware/' + RAM)
        self.fire_os(14)
        self.assertEqual(self.look(), 'fw=/store/techo5/firmware\n')

    def test_fire_os_on_either_partition_then_flat(self):
        self.flat(14)
        self.assertEqual(self.look(), 'fw=/parts/p14/etc/firmware\n')
        self.run_sh('"$T/bb" umount "$T/android"')
        self.fire_os(13)
        self.assertEqual(self.look(), 'fw=/parts/p13/system/vendor/firmware\n')
        self.assertTrue(os.readlink(self.p('android')).endswith('p13'))

    def test_none(self):
        self.partition(14, 'etc/hosts')
        self.assertIn('failed', self.look())
        self.assertFalse(os.path.islink(self.p('android')))

    def test_the_rescue_makes_both_nodes(self):
        s = read(INIT)
        self.assertIn('mknod -m 600 $SYSTEM_A b 179 $SYSTEM_A_DEV', s)
        self.assertIn('SYSTEM_A_DEV=13', s)


class VendorWake(Unit):
    def adopt(self):
        s = read(WAKE)
        self.write('exec', '#!/bin/sh\necho "exec $*"\n')
        os.chmod(self.p('exec'), 0o755)
        for old, new in (('BB=/bin/busybox.static', 'BB=' + self.p('bb')),
                         ('S=/store/techo5', 'S=' + self.p('store/techo5')),
                         ('/run/techo5', self.p('run/techo5')),
                         ('[ -b "$dev" ] || continue', ':'),
                         ('/usr/local/lib/techo5/vendorwake-exec', self.p('exec'))):
            self.assertIn(old, s)
            s = s.replace(old, new)
        r = subprocess.run(['sh', '-c', s], capture_output=True, text=True, timeout=30,
                           env=dict(os.environ, T=self.d))
        self.assertFalse(os.path.exists(self.p('faults')))
        self.assertFalse(os.path.lexists(self.p('run/techo5/vw-system')), 'left mounted')
        return r

    def test_system_a_when_system_b_has_no_engine(self):
        self.flat(14)
        self.fire_os(13)
        r = self.adopt()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('--system %s/system ' % self.p('run/techo5/vw-system'), r.stdout)

    def test_an_engine_that_is_a_link_out_is_passed_over(self):
        self.write('live/libpryon.so')
        self.partition(14, 'system/build.prop')
        os.makedirs(self.p('parts/p14/system/lib'))
        os.symlink(self.p('live/libpryon.so'), self.p('parts/p14/system/lib/libpryon.so'))
        self.assertEqual(self.adopt().returncode, 6)
        self.fire_os(13)
        self.assertEqual(self.adopt().returncode, 0)

    def test_the_two_refusals_keep_their_codes(self):
        self.assertEqual(self.adopt().returncode, 5)
        self.flat(14)
        self.assertEqual(self.adopt().returncode, 6)


if __name__ == '__main__':
    unittest.main()
