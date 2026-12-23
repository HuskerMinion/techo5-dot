"""techo5-dhcp-retry (TECHO5 #1193): the Dot's lease client can be asked both ways, and its script runs the helper.

The helper itself is tested in techo5 (tools/test_dhcp_retry.py), against routers that answer only one way."""
import os, re, unittest

SBIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'linux', 'rootfs', 'usr', 'local', 'sbin')


def text(name):
    with open(os.path.join(SBIN, name), encoding='utf-8') as f:
        return f.read()


class Wiring(unittest.TestCase):
    def test_the_client_asks_the_kept_way(self):
        starts = re.findall(r'udhcpc -i \S+ .*', text('techo5-net'))
        self.assertEqual(len(starts), 1)
        self.assertIn('$(t5_dhcp_bcast)', starts[0])

    def test_the_script_runs_the_helper(self):
        self.assertIn('leasefail)', text('techo5-net'))
        self.assertIn('sh /usr/local/sbin/techo5-dhcp-retry $PPID', text('techo5-net'))
        self.assertTrue(text('techo5-dhcp-retry').startswith('#!/bin/sh\n'))


if __name__ == '__main__':
    unittest.main()
