#!/usr/bin/env python3
"""Offline tests for techo5-net's IPv6 address settings (ipv6_private, ipv6_secret, techo5#1063), against a
stand-in for /proc/sys/net/ipv6/conf, and for the name its DHCP client sends (t5_dhcp_name, #130). No
root, no network.

    python3 tools/test_ipv6_private.py
"""
import glob
import os
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NET = os.path.join(HERE, 'linux', 'rootfs', 'usr', 'local', 'sbin', 'techo5-net')
SECRET = re.compile(r'^[0-9a-f]{4}(:[0-9a-f]{4}){7}$')


def functions():
    """The two functions out of techo5-net, which joins Wi-Fi when it is run whole."""
    with open(NET, encoding='utf-8') as f:
        src = f.read()
    start = src.index('ipv6_secret() {')
    end = src.index('\nipv6_private\n')
    return src[start:end]


class Ipv6Private(unittest.TestCase):
    shell = ['sh']

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.conf = os.path.join(self.d, 'conf')
        self.data = os.path.join(self.d, 'data', 'techo5-linux')
        os.makedirs(self.data)
        self.secret = os.path.join(self.d, 'data', 'misc', 'echolocal', 'ipv6-secret')
        self.lib = os.path.join(self.d, 'lib.sh')
        with open(self.lib, 'w', encoding='utf-8') as f:
            f.write('say() { echo "say: $*"; }\ntrace() { :; }\n' + functions() + '\n')

    def tearDown(self):
        self.tmp.cleanup()

    def kernel(self, *, secret=True, gen_mode=True):
        for w in ('default', 'wlan0'):
            p = os.path.join(self.conf, w)
            os.makedirs(p, exist_ok=True)
            self.write(p, 'use_tempaddr', '0')
            if gen_mode:
                self.write(p, 'addr_gen_mode', '0')
            if secret:
                self.write(p, 'stable_secret', '')

    @staticmethod
    def write(d, name, v):
        with open(os.path.join(d, name), 'w') as f:
            f.write(v + '\n')

    def read(self, w, name):
        with open(os.path.join(self.conf, w, name)) as f:
            return f.read().strip()

    def run_net(self):
        env = dict(os.environ, LIB=self.lib, T5_IPV6_CONF=self.conf, T5_IPV6_SECRET=self.secret,
                   T5_IPV6_DATA=self.data)
        r = subprocess.run(self.shell + ['-c', '. "$LIB"; ipv6_private'], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def test_secret_made_once_and_kept(self):
        self.kernel()
        out = self.run_net()
        self.assertIn('a stable secret made', out)
        self.assertIn('stable private addresses', out)
        with open(self.secret) as f:
            first = f.read().strip()
        self.assertRegex(first, SECRET)
        self.assertEqual(os.stat(self.secret).st_mode & 0o777, 0o600)
        self.assertFalse(os.path.exists(self.secret + '.new'))
        for w in ('default', 'wlan0'):
            self.assertEqual(self.read(w, 'stable_secret'), first)
            self.assertEqual(self.read(w, 'addr_gen_mode'), '2')
            self.assertEqual(self.read(w, 'use_tempaddr'), '2')
        self.kernel()
        before = os.stat(self.secret).st_mtime_ns
        out = self.run_net()
        self.assertNotIn('a stable secret made', out)
        self.assertEqual(os.stat(self.secret).st_mtime_ns, before)
        self.assertEqual(self.read('wlan0', 'stable_secret'), first)

    def test_no_data_keeps_no_secret(self):
        # The rescue initramfs: no /data, so nothing is written and the identifier stays random.
        self.kernel()
        shutil.rmtree(self.data)
        out = self.run_net()
        self.assertIn('random identifier', out)
        self.assertFalse(os.path.exists(self.secret))
        self.assertEqual(self.read('wlan0', 'addr_gen_mode'), '3')

    def test_dot3_kernel_secret_without_gen_mode(self):
        # The Dot 3's 4.4: the secret alone switches the interface to stable addresses.
        self.kernel(gen_mode=False)
        out = self.run_net()
        self.assertIn('stable private addresses', out)
        self.assertRegex(self.read('wlan0', 'stable_secret'), SECRET)

    def test_dot2_kernel(self):
        # The Dot 2's 3.18: neither setting, nothing written to /data.
        self.kernel(secret=False, gen_mode=False)
        out = self.run_net()
        self.assertIn('no addr_gen_mode', out)
        self.assertFalse(os.path.exists(self.secret))
        self.assertEqual(self.read('wlan0', 'use_tempaddr'), '2')


@unittest.skipUnless(shutil.which('busybox'), 'needs busybox on the host')
class Ipv6PrivateBusybox(Ipv6Private):
    """The same, in the ash the units run."""
    shell = ['busybox', 'sh']


def wait_functions():
    """ipv6_up and lease_wait out of techo5-net."""
    with open(NET, encoding='utf-8') as f:
        src = f.read()
    return src[src.index('ipv6_up() {'):src.index('# lease asks for one')]


IF_INET6 = """fd00000000000000a1b2c3d4e5f60718 03 40 00 00     wlan0
20010db8000000010000000000000101 03 40 00 01     wlan0
fe80000000000000a1b2c3d4e5f60718 03 40 20 80     wlan0
"""
ROUTE6 = ("00000000000000000000000000000000 00 00000000000000000000000000000000 00 "
          "fe800000000000000000000000000001 00000400 00000001 00000000 00450003    wlan0\n")


class LeaseWait(unittest.TestCase):
    """The boot lease wait on a network with no IPv4 at all (techo5#1063): it stops early on IPv6 only,
    and a lease is taken as before. ifconfig and sleep are shell functions (busybox sh runs its own
    applets before anything on PATH)."""
    shell = ['sh']

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.net = os.path.join(self.tmp.name, 'net')
        os.makedirs(self.net)
        self.lib = os.path.join(self.tmp.name, 'lib.sh')
        with open(self.lib, 'w', encoding='utf-8') as f:
            f.write(wait_functions())

    def tearDown(self):
        self.tmp.cleanup()

    def proc(self, addrs=IF_INET6, route=ROUTE6):
        for name, body in (('if_inet6', addrs), ('ipv6_route', route)):
            path = os.path.join(self.net, name)
            if body is None:
                if os.path.exists(path):
                    os.remove(path)
            else:
                with open(path, 'w') as f:
                    f.write(body)

    def wait(self, ip4='', lease_after=0, early=True, seconds=30):
        script = r'''
            . "$LIB"
            SLEPT=0
            sleep() { SLEPT=$((SLEPT+1)); }
            ifconfig() {
                echo "wlan0     Link encap:Ethernet"
                if [ -n "$IP4" ] && [ $SLEPT -ge "$LEASE_AFTER" ]; then
                    echo "          inet addr:$IP4  Bcast:198.51.100.255  Mask:255.255.255.0"
                fi
            }
            T5_V6_GRACE=5 lease_wait "$WAIT_SECONDS"; echo "rc=$? ip=$IP slept=$SLEPT"
        '''
        env = dict(os.environ, LIB=self.lib, T5_PROC_NET=self.net, IP4=ip4, LEASE_AFTER=str(lease_after),
                   WAIT_SECONDS=str(seconds))
        env.pop('T5_V6_EARLY', None)
        if early:
            env['T5_V6_EARLY'] = '1'
        r = subprocess.run(self.shell + ['-c', script], env=env, capture_output=True, text=True)
        m = re.search(r'rc=(\d) ip=(\S*) slept=(\d+)', r.stdout)
        self.assertIsNotNone(m, r.stdout + r.stderr)
        return int(m.group(1)), m.group(2), int(m.group(3))

    def test_stops_early_on_ipv6_only(self):
        self.proc()
        self.assertEqual(self.wait(), (2, '', 5))

    def test_without_ipv6_waits_it_all(self):
        self.proc(addrs=None, route=None)
        self.assertEqual(self.wait(), (1, '', 30))
        self.proc(route=None)
        self.assertEqual(self.wait(), (1, '', 30))
        self.proc(addrs='20010db8000000010000000000000101 03 40 00 01     wlan0\n')
        self.assertEqual(self.wait(), (1, '', 30))

    def test_a_lease_is_taken_as_before(self):
        self.proc(addrs=None, route=None)
        self.assertEqual(self.wait(ip4='198.51.100.7', lease_after=12), (0, '198.51.100.7', 12))
        self.proc()
        self.assertEqual(self.wait(ip4='198.51.100.7', lease_after=4), (0, '198.51.100.7', 4))
        self.assertEqual(self.wait(ip4='198.51.100.7'), (0, '198.51.100.7', 0))


    def test_rescue_and_wifi_set_still_wait_for_ipv4(self):
        # Without T5_V6_EARLY (the rescue, wifi-set) IPv6 does not end the wait: rescue SSH needs the
        # IPv4 address, and a lease that comes late is still taken ([review] on fdbed06).
        self.proc()
        self.assertEqual(self.wait(early=False), (1, '', 30))
        self.assertEqual(self.wait(ip4='198.51.100.7', lease_after=35, early=False, seconds=54),
                         (0, '198.51.100.7', 35))


def lease_function():
    """lease out of techo5-net."""
    with open(NET, encoding='utf-8') as f:
        src = f.read()
    return src[src.index('lease() {'):src.index('if [ "$1" = restart ]')]


LEASE_SCRIPT = r'''
    . "$LIB"
    LOG="$TMPD"; from=test
    say() { echo "techo5-net: $*" >&2; }
    trace() { :; }
    wpa_cli() { :; }
    SLEPT=0
    sleep() { SLEPT=$((SLEPT+1)); }
    ifconfig() { echo "wlan0     Link encap:Ethernet"; }
    # A client still on its tries, holding whatever output it was given for 20 s.
    udhcpc() { echo started > "$TMPD/udhcpc.started"; /bin/sleep 20; }
    start=$(date +%s)
    OUT=$(lease); rc=$?
    echo "rc=$rc out=[$OUT] secs=$(( $(date +%s) - start ))"
'''


class LeasePath(unittest.TestCase):
    """The whole lease path: the client starts beside the wait, not before it, so a client still on its
    tries (udhcpc's 8 of 3 s) neither holds the wait back nor keeps $(techo5-net) open; and the early
    stop on IPv6 only comes when asked for ([review] on fdbed06)."""
    shell = ['sh']

    def run_lease(self, early):
        with tempfile.TemporaryDirectory() as tmp:
            net = os.path.join(tmp, 'net')
            os.makedirs(net)
            with open(os.path.join(net, 'if_inet6'), 'w') as f:
                f.write(IF_INET6)
            with open(os.path.join(net, 'ipv6_route'), 'w') as f:
                f.write(ROUTE6)
            lib = os.path.join(tmp, 'lib.sh')
            with open(lib, 'w', encoding='utf-8') as f:
                f.write(wait_functions() + lease_function().replace('/run/techo5', tmp + '/run'))
            env = dict(os.environ, LIB=lib, TMPD=tmp, T5_PROC_NET=net, T5_V6_GRACE='5')
            env.pop('T5_V6_EARLY', None)
            if early:
                env['T5_V6_EARLY'] = '1'
            r = subprocess.run(self.shell + ['-c', LEASE_SCRIPT], env=env, capture_output=True, text=True,
                               timeout=60)
            m = re.search(r'rc=(\d+) out=\[(.*)\] secs=(\d+)', r.stdout)
            self.assertIsNotNone(m, r.stdout + r.stderr)
            self.assertTrue(os.path.exists(os.path.join(tmp, 'udhcpc.started')), r.stderr)
            return int(m.group(1)), m.group(2), int(m.group(3)), r.stderr

    def test_ipv6_only_boot_does_not_wait_for_the_client(self):
        rc, out, secs, err = self.run_lease(early=True)
        self.assertEqual((rc, out), (1, ''))
        self.assertLess(secs, 10, 'the client held the lease path back')
        self.assertIn('but on IPv6', err)

    def test_without_asking_it_waits_the_full_time_for_ipv4(self):
        rc, out, secs, err = self.run_lease(early=False)
        self.assertEqual((rc, out), (1, ''))
        self.assertLess(secs, 10, 'the client held the lease path back')
        self.assertIn('associated but no lease', err)


class EveryBoot(unittest.TestCase):
    """Every board's normal boot asks techo5-net for the early stop on an IPv6-only network; the Dot 5's
    own boot.sh was missed once (techo5#1063)."""

    def test_every_boot_script_asks_for_the_early_stop(self):
        linux = os.path.join(os.path.dirname(NET), '..', '..', '..', '..')
        boots = sorted(glob.glob(os.path.join(linux, 'rootfs*', 'etc', 'techo5', 'boot.sh')))
        self.assertGreaterEqual(len(boots), 4, boots)
        for b in boots:
            with open(b, encoding='utf-8') as f:
                calls = [l for l in f if re.search(r'^[^#]*\$\(.*techo5-net', l)]
            self.assertTrue(calls, b + ' does not run techo5-net')
            for l in calls:
                self.assertIn('T5_V6_EARLY=1 /usr/local/sbin/techo5-net', l, b)


@unittest.skipUnless(shutil.which('busybox'), 'needs busybox on the host')
class LeasePathBusybox(LeasePath):
    shell = ['busybox', 'sh']


@unittest.skipUnless(shutil.which('busybox'), 'needs busybox on the host')
class LeaseWaitBusybox(LeaseWait):
    shell = ['busybox', 'sh']


# The names TECHO5's lib/wifi dhcp_name_test.go gives the daemon's own dhcpLabel, with what both send.
DHCP_NAMES = [
    ('Kitchen\n', 'kitchen'),
    ("Anna's room\n", 'anna-s-room'),
    ('Küche\n', 'k-che'),
    ('厨房\n', 'techo5'),
    ('living_room\n', 'living-room'),
    ('--Bad--Name--\n', 'bad-name'),
    ('', 'techo5'),
    ('Living Room 2\n', 'living-room-2'),
    ('x; reboot\n', 'x-reboot'),
    ('$(reboot)\n', 'reboot'),
    ('`id` -F evil\n', 'id-f-evil'),
    ('Hall\r\n', 'hall'),
    ('Kitchen\nsecond line\n', 'kitchen'),
    # Cut to 63 before the end's "-" goes: 62 letters, "-" and b, cut to the 62 letters and the "-".
    ('a' * 62 + ' b\n', 'a' * 62),
    ('a' * 70 + '\n', 'a' * 63),
]


def dhcp_functions():
    """t5_dhcp_name and t5_dhcp_args out of techo5-net."""
    with open(NET, encoding='utf-8') as f:
        src = f.read()
    start = src.index('t5_dhcp_name() {')
    end = src.index('\n}\n', src.index('t5_dhcp_args() {')) + 3
    return src[start:end]


class DhcpName(unittest.TestCase):
    """The Dot's name as the DNS label its DHCP client sends (#130), in a UTF-8 locale so LC_ALL=C is
    what makes it byte by byte, and lease()'s client is started with it."""
    shell = ['sh']

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.name = os.path.join(self.tmp.name, 'name')

    def tearDown(self):
        self.tmp.cleanup()

    def run_sh(self, call):
        env = dict(os.environ, T5_NAME_FILE=self.name, LANG='C.UTF-8', LC_ALL='C.UTF-8')
        r = subprocess.run(self.shell + ['-c', dhcp_functions() + '\n' + call], env=env, capture_output=True,
                           cwd=self.tmp.name)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.decode()

    def test_names(self):
        self.assertEqual(len(DHCP_NAMES), 15)
        for body, want in DHCP_NAMES:
            with open(self.name, 'wb') as f:
                f.write(body.encode('utf-8'))
            self.assertEqual(self.run_sh('t5_dhcp_name'), want + '\n', repr(body))
        # Windows-1252, as an installer run on Windows wrote it.
        with open(self.name, 'wb') as f:
            f.write('Küche\n'.encode('cp1252'))
        self.assertEqual(self.run_sh('t5_dhcp_name'), 'k-che\n')
        os.remove(self.name)
        self.assertEqual(self.run_sh('t5_dhcp_name'), 'techo5\n')

    def test_args_are_four_words_and_run_nothing(self):
        with open(self.name, 'w') as f:
            f.write('$(touch pwned) x\n')
        self.assertEqual(self.run_sh('set -- $(t5_dhcp_args); echo $#; echo "$@"'),
                         '4\n-x hostname:touch-pwned-x -F touch-pwned-x\n')
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, 'pwned')))

    def test_lease_client_sends_it(self):
        lines = [l for l in lease_function().splitlines() if re.search(r'^\s*[^#]*udhcpc -i', l)]
        self.assertEqual(len(lines), 1, lines)
        self.assertIn('$(t5_dhcp_args)', lines[0])


@unittest.skipUnless(shutil.which('busybox'), 'needs busybox on the host')
class DhcpNameBusybox(DhcpName):
    shell = ['busybox', 'sh']


if __name__ == '__main__':
    unittest.main()
