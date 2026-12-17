#!/usr/bin/env python3
"""Offline tests for techo5-net's IPv6 address settings (ipv6_private, ipv6_secret, techo5#1063), against a
stand-in for /proc/sys/net/ipv6/conf. No root, no network.

    python3 tools/test_ipv6_private.py
"""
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
            f.write('say() { echo "say: $*"; }\n' + functions() + '\n')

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

    def wait(self, ip4='', lease_after=0):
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
            T5_V6_GRACE=5 lease_wait 30; echo "rc=$? ip=$IP slept=$SLEPT"
        '''
        env = dict(os.environ, LIB=self.lib, T5_PROC_NET=self.net, IP4=ip4, LEASE_AFTER=str(lease_after))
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


@unittest.skipUnless(shutil.which('busybox'), 'needs busybox on the host')
class LeaseWaitBusybox(LeaseWait):
    shell = ['busybox', 'sh']


if __name__ == '__main__':
    unittest.main()
