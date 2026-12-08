#!/usr/bin/env python3
"""The bootloader message the boot images write first thing (tools/linux/init, tools/linux/init-donut).

boot-fastboot only where the running kaeru is a build seen keeping it; boot-recovery everywhere else, an unknown kaeru included (#101). The message block is
cut out of each init and run with sh against a file standing in for misc and one for expdb.
"""

import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
INITS = [os.path.join(HERE, "linux", "init"), os.path.join(HERE, "linux", "init-donut")]

# The busybox the image runs, where the host has one; otherwise the host's own tools.
BUSYBOX = shutil.which("busybox") or ""


def message_block(path):
    """KAERU_KEEPS and the lines from reading the message to writing it back."""
    lines = open(path, encoding="utf-8").read().splitlines()
    keeps = next(l for l in lines if l.startswith("KAERU_KEEPS="))
    start = next(i for i, l in enumerate(lines) if l.startswith("msg=$($BB dd if=$MISC"))
    end = next(i for i in range(start, len(lines)) if lines[i] == "\t$BB sync") + 1
    assert lines[end] == "fi", path
    return keeps + "\n" + "\n".join(lines[start:end + 1]) + "\n"


# Stand-ins for expdb: the strings each loader carries, in a binary around them.
BENCH = b"\x00LK\x00kaeru\x00kaeru v%s\x002.0.0-g7673aa2-dirty\x00boot-fastboot\x00boot-bootloader\x00"
REPORTED = b"\x00LK\x00kaeru\x00kaeru v%s\x002.0.0\x00 => FASTBOOT mode...\x00boot-fastboot\x00"
INPUT = b"\x00LK\x00kaeru\x00kaeru v%s\x002.0.0-g1340281\x00boot-recovery\x00"
STOCK = b"\x00LK\x00boot-recovery\x00"


class MessageTests(unittest.TestCase):
    def run_block(self, init, expdb, msg):
        with tempfile.TemporaryDirectory() as d:
            misc = os.path.join(d, "misc")
            tail = b"TECHO5-DOT 01 crumb\n"
            with open(misc, "wb") as f:
                f.write(msg.encode().ljust(32, b"\x00") + tail.ljust(8192, b"\x00"))
            exp = os.path.join(d, "expdb")
            if expdb is not None:
                with open(exp, "wb") as f:
                    f.write(os.urandom(4096) + expdb + b"\x00" * 4096)
            script = "MISC=%s\nEXPDB=%s\nBB=%s\n" % (misc, exp, BUSYBOX) + message_block(init)
            subprocess.run(["sh", "-c", script], check=True)
            with open(misc, "rb") as f:
                b = f.read()
            self.assertEqual(b[32:32 + len(tail)], tail, "only the message's 32 bytes are written")
            return b[:32].rstrip(b"\x00").decode()

    def check(self, expdb, msg, want):
        for init in INITS:
            with self.subTest(init=os.path.basename(init), msg=msg):
                self.assertEqual(self.run_block(init, expdb, msg), want)

    def test_seen_build_gets_boot_fastboot(self):
        self.check(BENCH, "", "boot-fastboot")
        self.check(BENCH, "boot-recovery", "boot-fastboot")

    def test_unknown_build_with_the_string_gets_boot_recovery(self):
        # #101: kaeru 2.0.0 carries boot-fastboot but stops in fastboot for it.
        self.check(REPORTED, "", "boot-recovery")
        self.check(REPORTED, "boot-recovery", "boot-recovery")

    def test_an_unknown_loader_that_booted_with_boot_fastboot_gets_boot_recovery(self):
        # A loader may leave the message alone on one way in and still stop in fastboot for it (#101).
        self.check(REPORTED, "boot-fastboot", "boot-recovery")

    def test_other_loaders_get_boot_recovery(self):
        self.check(INPUT, "", "boot-recovery")
        self.check(STOCK, "", "boot-recovery")
        self.check(None, "", "boot-recovery")

    def test_both_inits_know_the_same_builds(self):
        keeps = {next(l for l in open(p, encoding="utf-8") if l.startswith("KAERU_KEEPS=")) for p in INITS}
        self.assertEqual(len(keeps), 1)


if __name__ == "__main__":
    unittest.main()
