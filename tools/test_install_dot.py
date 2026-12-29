"""Tests for the parts of install-dot.py that need no device. Run: python3 -m unittest tools/test_install_dot.py"""
import contextlib
import errno
import hashlib
import http.client
import importlib.util
import io
import os
import socket
import ssl
import tempfile
import unittest
import urllib.error
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
import sys
sys.path.insert(0, HERE)
spec = importlib.util.spec_from_file_location('install_dot', os.path.join(HERE, 'install-dot.py'))
install_dot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(install_dot)
import dotimage  # noqa: E402
import techo5lib as lib  # noqa: E402


class NodeSlug(unittest.TestCase):
    """The installer looks a unit up by the mDNS name the daemon makes of its name (layout.Slug)."""

    def test_like_the_daemon(self):
        self.assertEqual(install_dot.node_slug('Living Room'), 'living-room')
        self.assertEqual(install_dot.node_slug('  Extra Dot 2 '), 'extra-dot-2')
        self.assertEqual(install_dot.node_slug("Kid's  Room!"), 'kid-s-room')
        self.assertEqual(install_dot.node_slug('--Den--'), 'den')
        self.assertEqual(install_dot.node_slug('Küche'), 'k-che')
        self.assertEqual(install_dot.node_slug('Ελλάδα'), '')
        self.assertEqual(len(install_dot.node_slug('a' * 80)), 63)


class MdnsAnswer(unittest.TestCase):
    """The address is read from the extra records of a service answer, names compressed."""

    def answer(self):
        lab = lambda *ps: b''.join(bytes([len(p)]) + p for p in ps)
        svc = lab(b'_esphomelib', b'_tcp', b'local') + b'\0'          # at offset 12
        msg = b'\0\0\x84\0\0\0\0\x01\0\0\0\x01'
        inst = lab(b'den') + b'\xc0\x0c'                               # den._esphomelib._tcp.local
        msg += svc + b'\0\x0c\0\x01\0\0\x11\x94' + len(inst).to_bytes(2, 'big') + inst
        host = lab(b'den') + b'\xc0' + bytes([12 + 1 + 11 + 1 + 4])    # den.local, "local" from svc
        return msg + host + b'\0\x01\x80\x01\0\0\0\x78\0\x04' + bytes([10, 0, 0, 7])

    def test_reads_the_address(self):
        self.assertEqual(install_dot.a_record(self.answer(), 'den.local'), '10.0.0.7')

    def test_other_names_and_queries_are_not_it(self):
        self.assertIsNone(install_dot.a_record(self.answer(), 'kitchen.local'))
        q = bytearray(self.answer())
        q[2] = 0  # a question, not an answer
        self.assertIsNone(install_dot.a_record(bytes(q), 'den.local'))
        self.assertIsNone(install_dot.a_record(b'\0\0\x84', 'den.local'))


class RescueDetection(unittest.TestCase):
    def test_rescue_when_no_slot_and_five_tries(self):
        self.assertTrue(install_dot.in_rescue({'slot': '', 'tries': 'TECHO5-TRIES 5 unhealthy'}))
        self.assertTrue(install_dot.in_rescue({'tries': 'TECHO5-TRIES 7 x'}))

    def test_not_rescue_with_a_slot(self):
        self.assertFalse(install_dot.in_rescue({'slot': 'a', 'tries': 'TECHO5-TRIES 5 x'}))

    def test_not_rescue_below_five_or_unknown(self):
        self.assertFalse(install_dot.in_rescue({'slot': '', 'tries': 'TECHO5-TRIES 2 booting'}))
        self.assertFalse(install_dot.in_rescue({'slot': '', 'tries': ''}))
        self.assertFalse(install_dot.in_rescue({}))
        self.assertFalse(install_dot.in_rescue({'slot': '', 'tries': 'TECHO5-TRIES 0 healthy'}))


class GiftInstall(unittest.TestCase):
    """--for-someone-else: nothing about Wi-Fi, name or key is asked or written; first run is marked."""

    def run_main(self, *argv):
        old = sys.argv
        sys.argv = ['install-dot.py'] + list(argv)
        try:
            install_dot.main()
        except sys.modules['techo5lib'].Fail as e:
            return str(e)
        finally:
            sys.argv = old
        return None

    def test_cannot_be_combined_with_name_wifi_or_key(self):
        for extra in (['--name', 'Kitchen'], ['--wifi', 'Net'], ['--wifi-passphrase-file', 'p.txt'],
                      ['--key-file', 'k.key'], ['--ssh-key', 'k.pub']):
            err = self.run_main('--for-someone-else', *extra)
            self.assertIn('--for-someone-else', err or '', extra)
            self.assertIn(extra[0], err, extra)

    def test_a_missing_ssh_key_file_is_said_plainly(self):
        self.assertEqual(self.run_main('--adb', sys.executable, '--ssh-key', '/no/such/key.pub'),
                         'nothing at /no/such/key.pub')

    def test_marker_is_in_the_state_directory(self):
        # echod's layout.StateDir on the Dot (echod/internal/layout/device_dot.go)
        self.assertEqual(install_dot.FIRSTRUN_MARKER, '/data/misc/echolocal/firstrun')

    def test_gift_branches_skip_wifi_name_and_key(self):
        with open(os.path.join(HERE, 'install-dot.py'), encoding='utf-8') as f:
            src = f.read()
        self.assertRegex(src, r"if a\.for_someone_else:\n\s+note\('gift install: no Wi-Fi network")
        self.assertRegex(src, r"if a\.for_someone_else:\n\s+note\('gift install: no name or Home Assistant key")
        self.assertIn("push_text('', FIRSTRUN_MARKER)", src)
        # an earlier name, key and network are removed, and a configuration with no network is kept, so
        # techo5-net does not fall back to Fire OS's saved one
        self.assertIn("rm -f /data/misc/echolocal/name /data/misc/echolocal/psk /data/techo5-linux/wifi.conf", src)
        self.assertIn("push_text(EMPTY_WIFI_CONF, '/data/techo5-linux/wpa_supplicant.conf')", src)

    def test_empty_conf_has_no_network(self):
        self.assertNotIn('network', install_dot.EMPTY_WIFI_CONF)
        self.assertIn('ctrl_interface', install_dot.EMPTY_WIFI_CONF)



class EchoInput(unittest.TestCase):
    """The Echo Input (cupcake) is the Dot 3's platform: told by its build props and its idme id, given the
    Dot 3's root filesystem, and its partitions checked against the numbers the Dot 3's boot scripts use."""

    def test_named_by_its_build_props(self):
        self.assertEqual(dotimage.board_from_product('cupcake\ncupcake'), 'cupcake')
        self.assertEqual(dotimage.board_from_product('donut_puffin\ndonut_puffin'), 'donut')
        self.assertEqual(dotimage.board_from_product('radar_puffin'), 'radar')
        self.assertEqual(dotimage.board_from_product('biscuit_puffin'), 'biscuit')
        self.assertIsNone(dotimage.board_from_product('crumpet\ncrumpet'))

    def test_the_dot_3s_platform_and_release_files(self):
        self.assertEqual(dotimage.BOARD_TYPE_IDS['A1JJ0KFC4ZPNJ3'], 'cupcake')
        self.assertTrue(dotimage.donut_platform('cupcake'))
        self.assertTrue(dotimage.donut_platform('donut'))
        self.assertFalse(dotimage.donut_platform('biscuit'))
        self.assertEqual(dotimage.ROOTFS_KEYS['cupcake'], dotimage.ROOTFS_KEYS['donut'])
        for board in dotimage.BOARD_TYPE_IDS.values():
            self.assertIn(board, dotimage.ROOTFS_KEYS)
            self.assertIn(board, dotimage.BOARD_NAMES)

    def test_partitions_where_the_boot_scripts_look(self):
        good = {'misc': '/dev/block/mmcblk0p8', 'swdl': '/dev/block/mmcblk0p12', 'system_a': '/dev/block/mmcblk0p13',
                'system_b': '/dev/block/mmcblk0p14', 'userdata': '/dev/mmcblk0p16'}
        self.assertEqual(dotimage.donut_partition_mismatches(good), [])
        moved = dict(good, misc='/dev/block/mmcblk0p9')
        self.assertEqual(dotimage.donut_partition_mismatches(moved), ['misc is /dev/block/mmcblk0p9, not mmcblk0p8'])
        # mmcblk0p1 must not pass for mmcblk0p16, nor a missing link for anything.
        short = dict(good, userdata='/dev/block/mmcblk0p1')
        self.assertEqual(len(dotimage.donut_partition_mismatches(short)), 1)
        missing = dict(good)
        del missing['swdl']
        self.assertEqual(dotimage.donut_partition_mismatches(missing), ['swdl is missing, not mmcblk0p12'])


class TrustedRoots(unittest.TestCase):
    """GitHub's certificate passes beside an expired copy of its root (techo5-dot#215)."""

    # SHA-256 of ISRG Root X1 and X2, from letsencrypt.org/certificates.
    ROOTS = {'96bcec06264976f37460779acf28c5a7cfe8a3c0aae11a8ffcee05c0bddf08c6',
             '69729b8e15a86efc177a57afb7171dfc64add28c2fca8cf1507e34453ccb1470'}

    def test_downloads_trust_the_good_roots_and_still_check(self):
        with mock.patch.object(lib.ssl, 'create_default_context', lambda: ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)):
            context = lib._trust()  # a computer with no certificates of its own
        self.assertEqual({hashlib.sha256(c).hexdigest() for c in context.get_ca_certs(binary_form=True)}, self.ROOTS)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

    def test_a_download_uses_them(self):
        with mock.patch.object(lib.urllib.request, 'urlopen') as urlopen:
            lib._open('https://example.com/x')
        self.assertEqual(urlopen.call_args.kwargs['context'].verify_mode, ssl.CERT_REQUIRED)
        self.assertGreaterEqual(len(urlopen.call_args.kwargs['context'].get_ca_certs()), 2)


class DownloadRetries(unittest.TestCase):
    """A download that fails on the way is tried again, then ends with a plain message."""

    URL = 'https://example.invalid/model.tflite'

    def setUp(self):
        self.asked, self.waited = 0, []
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.out = os.path.join(self.dir.name, 'model.tflite')

    def serve(self, answers, call):
        """call() with each answer served in turn, the last one for good: bytes, or an error to raise."""
        def answer(url):
            a = answers[min(self.asked, len(answers) - 1)]
            self.asked += 1
            if isinstance(a, Exception):
                raise a
            return contextlib.closing(a if hasattr(a, 'read') else io.BytesIO(a))
        with mock.patch.object(lib, '_open', answer), mock.patch.object(lib.time, 'sleep', self.waited.append), \
                contextlib.redirect_stdout(io.StringIO()):
            return call()

    def http(self, code):
        e = urllib.error.HTTPError(self.URL, code, 'no', {}, io.BytesIO())
        self.addCleanup(e.close)
        return e

    def checked(self):
        lib.download_checked(self.URL, self.out, hashlib.sha256(b'model').hexdigest())

    def test_a_passing_failure_is_tried_again(self):
        for e in (self.http(503), self.http(429), TimeoutError('timed out'), socket.timeout('timed out'),
                  ConnectionResetError('reset'), http.client.IncompleteRead(b'mo'),
                  urllib.error.URLError(socket.gaierror('no name')),
                  urllib.error.URLError(OSError(errno.ENETUNREACH, 'Network is unreachable')),
                  urllib.error.URLError(OSError(errno.EHOSTUNREACH, 'No route to host'))):
            with self.subTest(e=repr(e)):
                self.asked, self.waited = 0, []
                self.assertEqual(self.serve([e, b'model'], lambda: lib.fetch(self.URL)), b'model')
                self.assertEqual((self.asked, self.waited), (2, [lib.DOWNLOAD_WAITS[0]]))

    def test_a_busy_server_ends_with_a_plain_message(self):
        for call in (lambda: lib.fetch(self.URL), lambda: lib.download(self.URL, self.out), self.checked):
            self.asked, self.waited = 0, []
            with self.assertRaises(lib.Fail) as e:
                self.serve([self.http(503)], call)
            self.assertIn('run this again', str(e.exception))
            self.assertIn('503', str(e.exception))
            self.assertEqual(e.exception.code, 503)
            self.assertEqual(self.waited, list(lib.DOWNLOAD_WAITS))
            self.assertEqual(self.asked, len(lib.DOWNLOAD_WAITS) + 1)
            self.assertFalse(os.path.exists(self.out))

    def test_a_missing_file_a_refused_certificate_or_a_wrong_address_is_not(self):
        for e in (self.http(404), self.http(403), urllib.error.URLError(ssl.SSLCertVerificationError('refused')),
                  urllib.error.URLError('unknown url type: htps')):
            self.asked = 0
            with self.assertRaises(type(e)):
                self.serve([e], lambda: lib.fetch(self.URL))
            self.assertEqual((self.asked, self.waited), (1, []))

    def test_a_connection_that_drops_partway_starts_the_file_over(self):
        class Drops(io.BytesIO):
            def read(self, n=-1):
                got = super().read(n)
                if not got:
                    raise ConnectionResetError('reset')
                return got
        self.serve([Drops(b'mod'), b'model'], self.checked)
        with open(self.out, 'rb') as f:
            self.assertEqual(f.read(), b'model')
        self.assertEqual(self.asked, 2)

    def test_a_full_disk_is_not_the_servers_fault(self):
        with mock.patch.object(lib.shutil, 'copyfileobj', side_effect=OSError(28, 'No space left on device')):
            with self.assertRaises(OSError):
                self.serve([b'model'], lambda: lib.download(self.URL, self.out))
        self.assertEqual((self.asked, self.waited), (1, []))


if __name__ == '__main__':
    unittest.main()
