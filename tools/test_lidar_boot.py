"""Tests for the Echo Plus 2nd gen's boot.sh: parts of it, run in a temporary directory with stand-ins for what
needs a device. Run: python3 tools/test_lidar_boot.py"""
import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
LIDAR = os.path.join(HERE, 'linux', 'rootfs-lidar')
BOOT = open(os.path.join(LIDAR, 'etc', 'techo5', 'boot.sh')).read()


def part(start, end):
    i = BOOT.index(start)
    return BOOT[i:BOOT.index(end, i)]


class Boot(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='lidar-boot-test')
        self.addCleanup(shutil.rmtree, self.d)
        for p in ('bin', 'run/techo5', 'data/techo5-linux', 'sys/fs/pstore', 'sys/module/ramoops', 'dev', 'usr/local/sbin'):
            os.makedirs(os.path.join(self.d, p))
        for name in ('mount', 'umount', 'sleep', 'sync', 'mdev', 'reboot', 'pidof', 'slotctl', 'echod', 'dropbear'):
            self.stub(name, 'echo "%s $*" >> "$D/calls"' % name)

    def stub(self, name, text):
        path = os.path.join(self.d, 'bin', name)
        with open(path, 'w') as f:
            f.write('#!/bin/sh\n%s\n' % text)
        os.chmod(path, 0o755)

    def put(self, path, text=''):
        path = os.path.join(self.d, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write(text)

    def get(self, path):
        try:
            with open(os.path.join(self.d, path)) as f:
                return f.read()
        except OSError:
            return ''

    def run_part(self, text, before=''):
        for p in ('/sys/', '/data', '/run/', '/bootpart', '/proc/', '/lib/', '/dev/kmsg', '/dev/mmc'):
            text = text.replace(p, self.d + p)
        text = text.replace('/usr/local/sbin/', '').replace('/usr/local/bin/', '').replace('/usr/sbin/', '')
        head = 'BB=env\nmounted() { [ -e "$D/mounted$1" ]; }\nsay() { echo "$*"; }\n' + before + '\n'
        env = dict(os.environ, D=self.d, PATH=self.d + '/bin:' + os.environ['PATH'])
        r = subprocess.run(['sh', '-c', head + text], env=env, capture_output=True, text=True, timeout=60)
        self.assertNotIn('not found', r.stderr)
        return r.stdout

    # --- /data

    DATA = part('part() {', '[ ! -L /data/techo5-linux ] && $BB chmod 700')

    def test_no_settings_in_memory(self):
        self.put('proc/cmdline', 'lidar.slot=b quiet')
        shutil.rmtree(self.d + '/data')
        out = self.run_part(self.DATA)
        self.assertIn('NO USERDATA', out)
        self.assertTrue(os.path.exists(self.d + '/run/techo5/hold'))
        self.assertFalse(os.path.exists(self.d + '/data'))

    def test_only_system_b_is_mounted(self):
        self.put('sys/class/block/mmcblk0p13/uevent', 'PARTNAME=system_b\n')
        self.put('sys/class/block/mmcblk0p12/uevent', 'PARTNAME=system_a\n')
        for cmdline, mounted in ('lidar.slot=b', True), ('', True), ('lidar.slot=${lidar_slot}', True), ('lidar.slot=a', False):
            self.put('proc/cmdline', cmdline)
            self.put('calls')
            self.run_part(self.DATA)
            self.assertEqual('mmcblk0p13' in self.get('calls'), mounted, cmdline)
            self.assertNotIn('mmcblk0p12', self.get('calls'))

    def test_the_check_comes_before_the_mount(self):
        self.assertLess(BOOT.index('t5_fsck_dev "$DATADEV"\n'), BOOT.index('if ! mount_data'))

    # --- why it started, and what a crash left

    CRASH = part('t5_boot_reason() {', 'if [ -d /usr/share/techo5/models ]')

    def start(self, *records, reason=''):
        for f in records:
            self.put('sys/fs/pstore/' + f, f)
        self.put('data/techo5-linux/restart-reason', reason)
        self.run_part(self.CRASH)
        self.assertEqual(os.listdir(self.d + '/sys/fs/pstore'), [])
        return self.get('run/techo5/boot-reason').strip()

    def kept(self):
        d = self.d + '/data/techo5-linux/crash'
        return sorted(os.listdir(d)) if os.path.isdir(d) else []

    def test_reasons(self):
        self.assertEqual(self.start(), 'power')
        self.assertEqual(self.start('console-ramoops-0', reason='restart'), 'restart')
        self.assertEqual(self.kept(), [])
        self.assertEqual(self.start('console-ramoops-0'), 'watchdog')
        self.assertEqual(self.start('console-ramoops-0', 'dmesg-ramoops-0'), 'panic')
        self.assertEqual(len(self.kept()), 3)

    def test_only_the_newest_eight_are_kept(self):
        self.put('data/techo5-linux/crash/19700101-000012-old', 'x')
        for _ in range(12):
            self.start('dmesg-ramoops-0')
        self.assertEqual(self.kept(), ['%d-dmesg-ramoops-0' % n for n in range(19700106, 19700114)])

    # --- Amazon's wake engine, from Fire OS

    WAKE = part('adopt_vendor_wake() {', '# --- From Fire OS on system_a')

    def wake(self, *files):
        self.put('calls')
        self.stub('timeout', 'shift 3; exec "$@"')
        for f in files:
            self.put(f, 'en-US\n\nen-GB\n')
        # run_part puts the folder in front of every /lib/; this one is inside Fire OS.
        wake = self.WAKE.replace('$sys/lib/', '$sys/$LIB/')
        out = self.run_part(wake + 'adopt_vendor_wake /run/fireos/system',
                            'LIB=lib\nS="$D/store"\nlock_store() { echo locked; }')
        return out, self.get('calls')

    def test_the_wake_engine_is_kept_current_only_where_it_was_chosen(self):
        self.assertEqual(self.wake('run/fireos/system/lib/libpryon.so'), ('', ''))
        out, calls = self.wake('store/vendor-wake.on', 'store/vendor-wake/want')
        self.assertIn('echod tools vendor-wake-adopt --system %s/run/fireos/system --store %s/store --locales en-US,en-GB'
                      % (self.d, self.d), calls)
        self.assertIn('locked', out)

    def test_a_fire_os_without_the_engine_leaves_the_copy(self):
        out, calls = self.wake('store/vendor-wake.on')
        self.assertIn('no lib/libpryon.so', out)
        self.assertEqual(calls, '')

    def test_a_failed_copy_is_said(self):
        self.stub('echod', 'echo no room; exit 3')
        out, _ = self.wake('store/vendor-wake.on', 'run/fireos/system/lib/libpryon.so')
        self.assertIn('adopt failed (rc=3): no room', out)

    def test_the_wake_engine_is_taken_while_fire_os_is_mounted(self):
        mount = BOOT.index('"$a" /run/fireos; then')
        self.assertLess(mount, BOOT.index('adopt_vendor_wake /run/fireos/system'))
        self.assertLess(BOOT.index('adopt_vendor_wake /run/fireos/system'), BOOT.index('umount /run/fireos\n'))

    # --- the firewall, and the slot on trial

    def test_a_failed_firewall_is_noted(self):
        self.stub('techo5-firewall', 'echo no such rule >&2; exit 1')
        out = self.run_part(part('if ! /usr/local/sbin/techo5-firewall', '# --- USB'))
        self.assertIn('FIREWALL FAILED', out)
        self.assertIn('no such rule', out)
        self.assertTrue(os.path.exists(self.d + '/run/techo5/firewall-failed'))

    HEALTH = part('(\n	$BB sleep 60', '\n) &\n\n# Anything of the owner') + '\n)'

    def health(self, pid, trial, hold=False):
        self.put('calls')
        self.stub('pidof', pid)
        if hold:
            self.put('run/techo5/hold')
        self.run_part(self.HEALTH, 'KEYS=/none HOSTKEYS=/none SLOT=b DATADEV=/dev/x TRIAL=%s' % trial)
        return self.get('calls')

    def test_a_daemon_that_stays_up_ends_the_trial(self):
        self.assertIn('slotctl commit', self.health('echo 100', 'trial'))

    def test_a_daemon_that_keeps_ending_does_not(self):
        calls = self.health('echo $$', 'trial')
        self.assertNotIn('commit', calls)
        self.assertIn('reboot', calls)
        self.assertNotIn('reboot', self.health('echo $$', ''))
        self.assertNotIn('reboot', self.health('echo $$', 'trial', hold=True))

    # --- what the image must not have

    def test_no_network_over_usb(self):
        self.assertNotIn('ncm.', BOOT)

    def test_a_panic_restarts(self):
        for f in ('extlinux.conf', 'slot.conf'):
            with open(os.path.join(LIDAR, 'usr', 'share', 'techo5', 'lidar-boot', f)) as c:
                appends = [x for x in c if x.strip().startswith('append')]
            self.assertTrue(appends)
            for a in appends:
                self.assertIn(' panic=10', a)
                self.assertNotIn('earlycon', a)


if __name__ == '__main__':
    unittest.main()
