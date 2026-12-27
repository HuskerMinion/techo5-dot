"""Tests for techo5-wlan-mac (tools/linux/rootfs): the address wlan0 gets, run in the host's busybox with the unit's
paths moved to a folder. Run: python3 -m unittest tools/test_wlan_mac.py"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, 'linux', 'rootfs', 'usr', 'local', 'sbin', 'techo5-wlan-mac')
POP_BOOT = os.path.join(HERE, 'linux', 'rootfs-churro', 'etc', 'techo5', 'boot.sh')


@unittest.skipUnless(shutil.which('busybox'), 'needs busybox on the host')
class WlanMac(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.put('sys/class/net/wlan0/address', '00:0c:43:29:50:00\n')
        os.makedirs(self.d + '/data/techo5-linux')
        os.makedirs(self.d + '/run/techo5')
        os.makedirs(self.d + '/dev')
        # busybox, but for ip: that writes the address where the kernel would show it.
        self.put('bb', '#!/bin/sh\nif [ "$1" = ip ]; then\n\t[ "$5" = address ] && echo "$6" > %s/sys/class/net/wlan0/address\n'
                       '\texit 0\nfi\nexec busybox "$@"\n' % self.d)
        os.chmod(self.d + '/bb', 0o755)
        with open(SCRIPT, encoding='utf-8') as f:
            src = f.read()
        src = src.replace('/bin/busybox.static', self.d + '/bb')
        src = re.sub(r'(?<![\w.])/(proc|sys|data|run|dev/kmsg)(?=[/ ;])', lambda m: '%s/%s' % (self.d, m[1]), src)
        self.put('script', src)

    def put(self, name, text):
        path = os.path.join(self.d, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)

    def address(self):
        r = subprocess.run(['busybox', 'sh', self.d + '/script'], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.d + '/sys/class/net/wlan0/address') as f:
            return f.read().strip()

    def kept(self):
        path = self.d + '/data/techo5-linux/wlan-mac'
        if not os.path.exists(path):
            return None
        with open(path) as f:
            return f.read().strip()

    def test_the_pop_gets_its_factory_address_made_local(self):
        # The same pair is in TECHO5's tools/test_churro_rescue.py: the rescue has to get the same address.
        self.put('proc/device-tree/idme/mac_addr/value', '00005E00530A\0')
        self.assertEqual(self.address(), '02:00:5e:00:53:0a')
        self.assertIsNone(self.kept())   # nothing to keep: worked out again at every start

    def test_a_kept_address_stays(self):
        self.put('proc/device-tree/idme/mac_addr/value', '00005e00530a\0')
        self.put('data/techo5-linux/wlan-mac', '02aabbccddee\n')
        self.assertEqual(self.address(), '02:aa:bb:cc:dd:ee')

    def test_with_proc_idme_nothing_changes(self):
        self.put('proc/device-tree/idme/mac_addr/value', '00005e00530a\0')
        self.put('proc/idme/mac_addr', '00005E005301\0')
        self.assertEqual(self.address(), '00:00:5e:00:53:01')
        self.put('proc/idme/mac_addr', '000000000000\0')
        first = self.address()
        self.assertNotEqual(first, '02:00:5e:00:53:0a')
        self.assertEqual(self.kept(), first.replace(':', ''))
        self.assertEqual(self.address(), first)

    def test_no_factory_address_makes_one_and_keeps_it(self):
        for value in (None, '000000000000\0', 'FFFFFFFFFFFF\0', 'junk\0'):
            with self.subTest(value=value):
                if value:
                    self.put('proc/device-tree/idme/mac_addr/value', value)
                first = self.address()
                self.assertRegex(first, r'^02(:[0-9a-f]{2}){5}$')
                self.assertEqual(self.kept(), first.replace(':', ''))
                self.assertEqual(self.address(), first)
                os.remove(self.d + '/data/techo5-linux/wlan-mac')

    def test_the_pops_boot_sets_it_before_the_network(self):
        with open(POP_BOOT, encoding='utf-8') as f:
            boot = f.read()
        there = boot.index('say "wlan0 $(')
        mac = boot.index('/usr/local/sbin/techo5-wlan-mac > /dev/null')
        self.assertLess(there, mac)
        self.assertLess(mac, boot.index('/usr/local/sbin/techo5-net)'))


if __name__ == '__main__':
    unittest.main()
