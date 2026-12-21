"""Tests for the parts of install-dot.py that need no device. Run: python3 -m unittest tools/test_install_dot.py"""
import importlib.util
import os
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
import sys
sys.path.insert(0, HERE)
spec = importlib.util.spec_from_file_location('install_dot', os.path.join(HERE, 'install-dot.py'))
install_dot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(install_dot)
import dotimage  # noqa: E402


class ReinstallRecovery(unittest.TestCase):
    def test_failed_retries_keep_the_old_slot_until_replacement_is_valid(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            stage, store = base / "stage", base / "store"
            stage.mkdir()
            old = store / "slots/a"
            old.mkdir(parents=True)
            (old / "working").write_text("original")
            (stage / "busybox").symlink_to(shutil.which("env"))
            tar = stage / "rootfs.tar.gz"
            tar.write_bytes(b"incomplete")
            for _ in range(2):
                failed = subprocess.run(["sh", "-c", install_dot.SLOT_SCRIPT, "slot-script",
                                         str(stage), str(store)], capture_output=True, text=True)
                self.assertNotEqual(failed.returncode, 0)
                self.assertEqual((old / "working").read_text(), "original")

            # A previously interrupted legacy installer had already renamed the original.
            backup = store / "slots/a.old"
            old.rename(backup)
            old.mkdir()
            failed = subprocess.run(["sh", "-c", install_dot.SLOT_SCRIPT, "slot-script",
                                     str(stage), str(store)], capture_output=True, text=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertEqual((backup / "working").read_text(), "original")

            fixture = base / "rootfs"
            for directory in ("sbin", "etc/techo5", "bin", "usr/local/bin"):
                (fixture / directory).mkdir(parents=True, exist_ok=True)
            (fixture / "sbin/init").write_text("#!/bin/sh\n")
            (fixture / "sbin/init").chmod(0o755)
            (fixture / "etc/techo5-release").write_text("new")
            for name in ("usr/local/bin/echod", "etc/techo5/boot.sh", "etc/inittab"):
                (fixture / name).write_text("fixture")
            with tarfile.open(tar, "w:gz") as archive:
                for name in ("sbin", "etc", "bin", "usr"):
                    archive.add(fixture / name, arcname=name)
            result = subprocess.run(["sh", "-c", install_dot.SLOT_SCRIPT, "slot-script",
                                     str(stage), str(store)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((old / "etc/techo5-release").read_text(), "new")
            self.assertFalse(backup.exists())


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

if __name__ == '__main__':
    unittest.main()
