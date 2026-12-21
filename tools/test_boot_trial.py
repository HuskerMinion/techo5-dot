#!/usr/bin/env python3
"""Offline tests for what a slot on trial does before it is ready, on the boards with a store on userdata (the
Echo Dot 4th and 5th gen and the Echo 4th gen: rootfs-brownie, rootfs-cannoli and rootfs-laser): its boot log
kept on userdata, and the deadline that restarts a trial that never gets to ready (techo5-dot#140). The pieces
are taken out of each boot.sh and run against a stand-in for busybox and temporary folders. No root, no device.

    python3 tools/test_boot_trial.py
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
LINUX = os.path.join(HERE, 'linux')
BOARDS = ('brownie', 'cannoli', 'laser')
NET = os.path.join(LINUX, 'rootfs', 'usr', 'local', 'sbin', 'techo5-net')


def boot_sh(board):
    with open(os.path.join(LINUX, 'rootfs-%s' % board, 'etc', 'techo5', 'boot.sh'), encoding='utf-8') as f:
        return f.read()


def between(src, start, end):
    """src from the line starting with start through the first end after it."""
    i = src.index(start)
    j = src.index(end, i) + len(end)
    return src[i:j]


# A stand-in for /bin/busybox.static: sleep does not wait, reboot and sync are written down, the rest runs
# the host's own.
FAKE_BB = r'''#!/bin/sh
cmd=$1; shift
case "$cmd" in
sleep) exit 0 ;;
sync) echo sync >> "$CALLS"; exit 0 ;;
reboot) echo "reboot $*" >> "$CALLS"; exit 0 ;;
*) exec "$cmd" "$@" ;;
esac
'''


class TrialBoot(unittest.TestCase):
    shell = ['sh']

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.data = os.path.join(t, 'data', 'techo5-linux')
        self.run_dir = os.path.join(t, 'run', 'techo5')
        self.store = os.path.join(t, 'store', 'techo5')
        for d in (self.data, self.run_dir, os.path.join(self.store, 'slots')):
            os.makedirs(d)
        self.calls = os.path.join(t, 'calls')
        self.bb = os.path.join(t, 'busybox')
        with open(self.bb, 'w') as f:
            f.write(FAKE_BB)
        os.chmod(self.bb, 0o755)

    def tearDown(self):
        self.tmp.cleanup()

    def paths(self, src):
        return (src.replace('/data/techo5-linux', self.data).replace('/run/techo5', self.run_dir)
                .replace('/proc/uptime', os.path.join(self.tmp.name, 'uptime')))

    def run_boot(self, board, state, extra=''):
        """say, the trial check and the deadline out of board's boot.sh, with the slot in state."""
        src = boot_sh(board)
        say = between(src, 'BOOTLOG=\n', '\n}\n')
        trial = between(src, 'TRIAL=\n', '\nfi\n')
        deadline = between(src, 'READY_DEADLINE=', ') < /dev/null &\nfi\n')
        mark = between(src, 'mark_recovery() {', '\n}\n')
        with open(os.path.join(self.tmp.name, 'uptime'), 'w') as f:
            f.write('12.34 20.00\n')
        if state is not None:
            with open(os.path.join(self.store, 'slots', 'a.state'), 'w') as f:
                f.write(state + '\n')
        script = '\n'.join(['BB=%s' % self.bb, 'S=%s' % self.store, 'SLOT=a', self.paths(say), self.paths(mark), extra,
                            self.paths(trial), 'say "before the network"', self.paths(deadline), 'wait',
                            'echo "trial=[$TRIAL] bootlog=[$BOOTLOG]"'])
        r = subprocess.run(self.shell + ['-c', script], env=dict(os.environ, CALLS=self.calls),
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def read(self, path):
        try:
            with open(path) as f:
                return f.read()
        except FileNotFoundError:
            return ''

    def log(self):
        return self.read(os.path.join(self.data, 'first-boot.log'))

    def test_a_trial_keeps_its_lines_on_userdata(self):
        for board in BOARDS:
            with self.subTest(board=board):
                out = self.run_boot(board, 'trial 1', extra=': > %s/ready' % self.run_dir)
                self.assertIn('trial=[1]', out)
                self.assertIn('techo5-%s boot: before the network' % board, out)
                log = self.log()
                self.assertIn('12.34 slot a: on trial (trial 1)', log)
                self.assertIn('12.34 slot a: before the network', log)
                os.remove(os.path.join(self.data, 'first-boot.log'))

    def test_the_log_keeps_times_and_drops_every_ipv6_form(self):
        line = ('say "ready at 2026-12-19 12:34:56; v6 2001:db8:0:0:0:0:0:7 2001:db8::7 fe80::1%wlan0 '
                '::1 2001:db8::/32 ::ffff:192.0.2.9 2001:db8:1234:56:78:9a:bc:de '
                '2001:db8:aa:bb:cc:dd:ee:ff%eth0 fe80::ffff:198.51.100.9%eth0 v4 192.0.2.9"')
        for board in BOARDS:
            with self.subTest(board=board):
                self.run_boot(board, 'trial 1', extra='BOOTLOG=%s/first-boot.log\n' % self.data + line)
                log = self.log()
                self.assertIn('ready at 2026-12-19 12:34:56;', log)
                self.assertNotRegex(log, r'[0-9A-Fa-f]*:[0-9A-Fa-f]*:[0-9A-Fa-f]*:[0-9A-Fa-f]*:|::|wlan0|eth0|<mac>|192\.0\.2|198\.51')
                self.assertEqual(log.count('<ipv6>'), 9, log)
                self.assertIn('<ipv6> <ipv6> <ipv6> v4 <ipv4>', log)
                os.remove(os.path.join(self.data, 'first-boot.log'))

    def test_the_restart_reason_never_follows_a_link(self):
        # Both restarts that leave a trial (the deadline and the never-healthy check) mark it through
        # mark_recovery, which removes a symlink first and writes nothing if it can't.
        for board in BOARDS:
            with self.subTest(board=board):
                src = boot_sh(board)
                self.assertEqual(src.count('mark_recovery\n'), 2, 'both restart paths use mark_recovery')
                self.assertNotIn('echo recovery > /data/techo5-linux/restart-reason\n\t\t\t', src)
                outside = os.path.join(self.tmp.name, 'outside')
                with open(outside, 'w') as f:
                    f.write('kept\n')
                reason = os.path.join(self.data, 'restart-reason')
                os.symlink(outside, reason)
                mark = self.paths(between(src, 'mark_recovery() {', '\n}\n'))
                r = subprocess.run(self.shell + ['-c', 'BB=%s\n%s\nmark_recovery' % (self.bb, mark)],
                                   env=dict(os.environ, CALLS=self.calls), capture_output=True, text=True, timeout=30)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.read(outside), 'kept\n')
                self.assertFalse(os.path.islink(reason))
                self.assertEqual(self.read(reason), 'recovery\n')
                os.remove(reason)

    def test_a_committed_slot_writes_nothing_there(self):
        for board in BOARDS:
            for state in ('good', None):
                with self.subTest(board=board, state=state):
                    out = self.run_boot(board, state)
                    self.assertIn('trial=[] bootlog=[]', out)
                    self.assertEqual(self.log(), '')
                    self.assertEqual(self.read(self.calls), '', 'a good slot was restarted')

    def test_a_trial_that_never_gets_to_ready_restarts(self):
        for board in BOARDS:
            with self.subTest(board=board):
                self.run_boot(board, 'trial 0')
                # Straight to the kernel: busybox init holds a plain reboot back while boot.sh runs.
                self.assertEqual(self.read(self.calls), 'sync\nreboot -f\n')
                self.assertEqual(self.read(os.path.join(self.data, 'restart-reason')), 'recovery\n')
                self.assertIn('not ready after 600s; restarting to leave it', self.log())
                for p in (self.calls, os.path.join(self.data, 'restart-reason'),
                          os.path.join(self.data, 'first-boot.log')):
                    os.remove(p)

    def test_a_trial_that_got_to_ready_is_left_alone(self):
        for board in BOARDS:
            with self.subTest(board=board):
                self.run_boot(board, 'trial 2', extra=': > %s/ready' % self.run_dir)
                self.assertEqual(self.read(self.calls), '')
                self.assertNotIn('restarting', self.log())
                os.remove(os.path.join(self.run_dir, 'ready'))
                os.remove(os.path.join(self.data, 'first-boot.log'))

    def test_held_for_maintenance_is_not_restarted(self):
        for board in BOARDS:
            with self.subTest(board=board):
                self.run_boot(board, 'trial 1', extra=': > %s/hold' % self.run_dir)
                self.assertEqual(self.read(self.calls), '')
                self.assertIn('held for maintenance, not restarting', self.log())
                os.remove(os.path.join(self.run_dir, 'hold'))
                os.remove(os.path.join(self.data, 'first-boot.log'))


@unittest.skipUnless(shutil.which('busybox'), 'needs busybox on the host')
class TrialBootBusybox(TrialBoot):
    """The same, in the ash the units run."""
    shell = ['busybox', 'sh']


class Order(unittest.TestCase):
    """Where the pieces sit in each boot.sh."""

    def test_the_deadline_starts_before_the_network_and_ready(self):
        for board in BOARDS:
            with self.subTest(board=board):
                src = boot_sh(board)
                trial = src.index('\nTRIAL=\n')
                deadline = src.index('\nREADY_DEADLINE=')
                mac = src.index('/usr/local/sbin/techo5-wlan-mac > /dev/null')
                net = src.index('/usr/local/sbin/techo5-net)')
                ready = src.index('$BB touch /run/techo5/ready')
                self.assertLess(trial, deadline)
                self.assertLess(deadline, mac)
                self.assertLess(mac, net)
                self.assertLess(net, ready)
                # Its reboot is the kernel's, not init's (held back until boot.sh ends).
                block = between(src, 'READY_DEADLINE=', ') < /dev/null &\nfi\n')
                self.assertRegex(block, r'\$BB reboot -f\n')
                self.assertIn('if [ -n "$TRIAL" ]; then', src[deadline:deadline + 200])

    def test_techo5_net_is_given_the_trial_log(self):
        for board in BOARDS:
            with self.subTest(board=board):
                self.assertIn('IP=$(T5_BOOT_LOG="$BOOTLOG" T5_V6_EARLY=1 /usr/local/sbin/techo5-net)',
                              boot_sh(board))


class NetTrace(unittest.TestCase):
    """techo5-net's lines and steps go to T5_BOOT_LOG when boot.sh names one, and nowhere else otherwise."""
    shell = ['sh']

    def run_net(self, log):
        with open(NET, encoding='utf-8') as f:
            src = f.read()
        fns = between(src, 'say() {', '\n}\n') + between(src, 'trace() {', '\n}\n')
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'first-boot.log')
            env = dict(os.environ)
            env.pop('T5_BOOT_LOG', None)
            if log:
                env['T5_BOOT_LOG'] = path
            r = subprocess.run(self.shell + ['-c', fns + '\nsay "address 198.51.100.7"; trace "lease client started"'],
                               env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            got = None
            if os.path.exists(path):
                with open(path) as f:
                    got = f.read()
            return r.stderr, got

    def test_on_a_trial(self):
        err, got = self.run_net(True)
        self.assertEqual(err, 'techo5-net: address 198.51.100.7\n')
        # stderr keeps the address; the log on userdata, which may be shared, does not.
        self.assertRegex(got, r'^\S+ techo5-net: address <ipv4>\n\S+ techo5-net: lease client started\n$')

    def test_otherwise(self):
        err, got = self.run_net(False)
        self.assertEqual(err, 'techo5-net: address 198.51.100.7\n')
        self.assertIsNone(got)

    def test_no_network_identifiers_on_userdata(self):
        with open(NET, encoding='utf-8') as f:
            src = f.read()
        fns = between(src, 'trace() {', '\n}\n')
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'first-boot.log')
            env = dict(os.environ, T5_BOOT_LOG=path)
            r = subprocess.run(self.shell + ['-c', fns + '\ntrace "mac 02:00:5e:10:00:01 v6 2001:db8::7 fe80::1 v4 192.0.2.9"'],
                               env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(path) as f:
                got = f.read()
        self.assertRegex(got, r'^\S+ techo5-net: mac <mac> v6 <ipv6> <ipv6> v4 <ipv4>\n$')
        # A clock time is not an address: it stays, and every real form of an address still goes.
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'first-boot.log')
            env = dict(os.environ, T5_BOOT_LOG=path)
            r = subprocess.run(self.shell + ['-c', fns + '\ntrace "ready at 12:34:56 on 2026-12-19 v6 2001:db8:0:0:0:0:0:7 2001:db8::7 fe80::1%wlan0 ::1 2001:db8::/32"'],
                               env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(path) as f:
                got = f.read()
        self.assertRegex(got, r'^\S+ techo5-net: ready at 12:34:56 on 2026-12-19 v6 <ipv6> <ipv6> <ipv6> <ipv6> <ipv6>/32\n$')
        # An IPv6 address is replaced whole, never a MAC- or IPv4-shaped piece of it with the rest left
        # (techo5-dot#140): two-digit groups, a zone after the full form, an IPv4 tail with a zone.
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'first-boot.log')
            env = dict(os.environ, T5_BOOT_LOG=path)
            r = subprocess.run(self.shell + ['-c', fns + '\ntrace "a 2001:db8:1234:56:78:9a:bc:de b 2001:db8:aa:bb:cc:dd:ee:ff%eth0 c fe80::ffff:198.51.100.9%eth0 d 0:0:0:0:0:ffff:198.51.100.9 e 02:00:5e:10:00:01 f"'],
                               env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(path) as f:
                got = f.read()
        self.assertRegex(got, r'^\S+ techo5-net: a <ipv6> b <ipv6> c <ipv6> d <ipv6> e <mac> f\n$')
        # The network's name is never handed to the log at all.
        self.assertNotRegex(between(src, 'lease() {', '\n}\n'), r'trace "address[^"]*ssid')
        self.assertNotIn('say "address $IP on', src)

    def test_every_step_is_traced(self):
        with open(NET, encoding='utf-8') as f:
            src = f.read()
        for step in ('trace "ipv6: $w"', 'trace "starting wpa_supplicant', 'trace "associated after',
                     'trace "lease client started'):
            self.assertIn(step, src)


@unittest.skipUnless(shutil.which('busybox'), 'needs busybox on the host')
class NetTraceBusybox(NetTrace):
    shell = ['busybox', 'sh']


if __name__ == '__main__':
    unittest.main()
