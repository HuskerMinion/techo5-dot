"""Offline tests for --wifi-from: which network and key are read from a device's wpa_supplicant, and that the key is
never printed."""
import argparse
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import techo5lib as t5  # noqa: E402

KEY = '0123456789abcdef' * 4
HOME = b'Home net'


def answer(status, *nets):
    return status + '==conf\nctrl_interface=/run/wpa\nupdate_config=0\n' + ''.join(
        'network={\n%s}\n' % ''.join('\t%s\n' % l for l in n) for n in nets)


class Parse(unittest.TestCase):
    want = 'ssid=%s\npsk=%s\n' % (HOME.hex(), KEY)

    def test_hex_and_quoted_names(self):
        for ssid in (HOME.hex(), '"Home net"', 'P"Home\\x20net"'):
            text = answer('ssid=Home net\n', ['ssid=' + ssid, 'scan_ssid=1', 'psk=' + KEY])
            self.assertEqual(t5.parse_wifi_from(text), (HOME, self.want))

    def test_the_network_it_is_on(self):
        nets = (['ssid="Other"', 'psk=' + 'f' * 64], ['ssid="Home net"', 'psk=' + KEY])
        self.assertEqual(t5.parse_wifi_from(answer('ssid=Home net\n', *nets)), (HOME, self.want))
        self.assertEqual(t5.parse_wifi_from(answer('', *nets)), (None, None))
        self.assertEqual(t5.parse_wifi_from(answer('', nets[1])), (HOME, self.want))

    def test_a_name_beyond_ascii(self):
        name = 'Café "5"\\'.encode()
        status = 'ssid=Caf\\xc3\\xa9 \\"5\\"\\\\\n'
        self.assertEqual(t5.parse_wifi_from(answer(status, ['ssid=' + name.hex(), 'psk=' + KEY]))[0], name)
        self.assertIsNotNone(t5.parse_wifi_from(answer(status, ['ssid=' + name.hex(), 'psk=' + KEY]))[1])

    def test_a_passphrase_becomes_the_key(self):
        got = t5.parse_wifi_from(answer('', ['ssid="Home net"', 'psk="correct horse"']))
        self.assertEqual(got[1], t5.wifi_conf('Home net', 'correct horse'))

    def test_no_key_to_copy(self):
        for extra in (['key_mgmt=NONE'], ['key_mgmt=SAE', 'sae_password="secret pass"'], ['key_mgmt=WPA-EAP'],
                      ['key_mgmt=SAE', 'psk="correct horse"'], ['key_mgmt=NONE', 'psk=' + KEY]):
            self.assertEqual(t5.parse_wifi_from(answer('', ['ssid="Home net"'] + extra)), (HOME, None))
        for mgmt in ('WPA-PSK', 'WPA-PSK SAE', 'SAE WPA-PSK-SHA256'):
            self.assertEqual(t5.parse_wifi_from(answer('', ['ssid="Home net"', 'key_mgmt=' + mgmt, 'psk=' + KEY])),
                             (HOME, self.want), mgmt)

    def test_a_name_that_ends_like_the_marker(self):
        net = ['ssid="Home==conf"', 'psk=' + KEY]
        self.assertEqual(t5.parse_wifi_from(answer('ssid=Home==conf\n', net))[0], b'Home==conf')
        self.assertIsNotNone(t5.parse_wifi_from(answer('ssid=Home==conf\n', net))[1])

    def test_not_its_own_hotspot(self):
        ap = ['ssid="TECHO5-0000"', 'mode=2', 'psk="hotspot pass"']
        self.assertEqual(t5.parse_wifi_from(answer('', ap)), (None, None))
        self.assertEqual(t5.parse_wifi_from(answer('', ap, ['ssid="Home net"', 'psk=' + KEY])), (HOME, self.want))

    def test_a_name_is_1_to_32_bytes(self):
        net = ['ssid="Home net"', 'psk=' + KEY]
        self.assertEqual(t5.parse_wifi_from(answer('ssid=\n', net)), (HOME, self.want))
        self.assertEqual(t5.parse_wifi_from(answer('', ['ssid=""', 'psk=' + KEY])), (None, None))
        self.assertEqual(t5.parse_wifi_from(answer('', ['ssid="%s"' % ('x' * 33), 'psk=' + KEY])), (None, None))
        self.assertEqual(t5.parse_wifi_from(answer('ssid=' + 'x' * 33 + '\n', net)), (None, None))


class Script(unittest.TestCase):
    """The shell part, on made-up processes: only wlan0's supplicant counts."""
    def test_wlan0s_supplicant(self):
        with tempfile.TemporaryDirectory() as d:
            for pid, (iface, name) in {'1': ('p2p0', 'ap'), '2': ('wlan0', 'home')}.items():
                os.mkdir(os.path.join(d, pid))
                conf = os.path.join(d, name)
                with open(conf, 'w') as f:
                    f.write('ctrl_interface=/run/wpa\n# %s\n' % name)
                with open(os.path.join(d, pid, 'cmdline'), 'w') as f:
                    f.write('\0'.join(['wpa_supplicant', '-B', '-i', iface, '-c', conf, '']))
            sh = 'pidof() { echo 1 2; }\nwpa_cli() { echo ssid=x; }\n' + t5.WIFI_FROM_SCRIPT.replace('/proc/', d + '/')
            out = subprocess.run(['sh'], input=sh.encode(), stdout=subprocess.PIPE).stdout.decode()
        self.assertIn('# home', out)
        self.assertNotIn('# ap', out)


class Rescue(unittest.TestCase):
    def test_a_caller_without_the_switch(self):
        # install-brownie618.py --usb-reinstall hands its own arguments to install-brownie.py's rescue_setup.
        for p in ('install-brownie.py', 'install-ganache.py'):
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), p), encoding='utf-8') as f:
                self.assertNotIn('a.wifi_copied', f.read(), p)


class Take(unittest.TestCase):
    def take(self, out=b'', rc=0, err=b'', tty=True, **a):
        ns = argparse.Namespace(**{**dict(wifi_from='198.51.100.7', wifi=None, wifi_passphrase_file=None, ssh_key=None), **a})
        said = io.StringIO()
        done = subprocess.CompletedProcess([], rc, out, err)
        with mock.patch.object(t5.subprocess, 'run', return_value=done) as run, contextlib.redirect_stdout(said), \
                mock.patch.object(t5.sys.stdin, 'isatty', return_value=tty, create=True):
            try:
                t5.take_wifi_from(ns, **({'--no-wifi': True} if a.get('no_wifi') else {}))
            except (t5.Fail, SystemExit) as e:
                return ns, said.getvalue() + str(e), run, True
        return ns, said.getvalue(), run, False

    def test_copies_and_never_prints_the_key(self):
        ns, said, run, failed = self.take(answer('ssid=Home net\n', ['ssid="Home net"', 'psk=' + KEY]).encode())
        self.assertFalse(failed)
        self.assertEqual((ns.wifi, ns.wifi_copied), ('Home net', Parse.want))
        self.assertIn('Home net', said)
        self.assertNotIn(KEY, said)
        self.assertNotIn(KEY, repr(run.call_args))

    def test_off_does_nothing(self):
        ns, _, run, failed = self.take(wifi_from=None)
        self.assertFalse(failed or run.called)
        self.assertIsNone(ns.wifi_copied)

    def test_refused(self):
        for a in (dict(wifi='x'), dict(wifi_passphrase_file='x'), dict(no_wifi=True), dict(wifi_from='-oProxyCommand=x'),
                  dict(wifi_from='a b')):
            _, _, run, failed = self.take(**a)
            self.assertTrue(failed, a)
            self.assertFalse(run.called, a)

    def test_ssh_error_shows_ssh_words_only(self):
        _, said, _, failed = self.take(KEY.encode(), 255, b'Permission denied (publickey).\n')
        self.assertTrue(failed)
        self.assertIn('Permission denied', said)
        self.assertNotIn(KEY, said)

    def test_no_key_stops(self):
        # Before anything is written: some installers would ask for a passphrase only after they flashed.
        for extra in (['key_mgmt=SAE', 'sae_password="secret pass"'], ['key_mgmt=NONE'], ['key_mgmt=WPA-EAP']):
            _, said, _, failed = self.take(answer('', ['ssid="Home net"'] + extra).encode())
            self.assertTrue(failed)
            self.assertIn('--wifi', said)
            self.assertNotIn('secret pass', said)

    def test_control_characters_are_not_printed(self):
        _, said, _, failed = self.take(answer('', ['ssid=' + b'a\x1b]0;x'.hex(), 'psk=' + KEY]).encode())
        self.assertFalse(failed)
        self.assertNotIn('\x1b', said)


if __name__ == '__main__':
    unittest.main()
