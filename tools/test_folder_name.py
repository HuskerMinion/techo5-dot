"""The folder a unit's backups go in, by its adb name."""
import glob
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import techo5lib  # noqa: E402


class FolderName(unittest.TestCase):
    def test_an_address_is_a_folder_windows_takes(self):
        self.assertEqual(techo5lib.folder_name('198.51.100.7:5555', windows=True), '198.51.100.7_5555')

    def test_elsewhere_and_for_a_serial_it_stays(self):
        self.assertEqual(techo5lib.folder_name('198.51.100.7:5555', windows=False), '198.51.100.7:5555')
        for windows in (True, False):
            self.assertEqual(techo5lib.folder_name('G0000TEST0000001', windows=windows), 'G0000TEST0000001')

    def test_no_tool_uses_the_adb_name_in_a_path(self):
        for path in glob.glob(os.path.join(HERE, '*.py')):
            if os.path.basename(path).startswith('test_'):
                continue
            with open(path, encoding='utf-8') as f:
                for n, line in enumerate(f, 1):
                    self.assertIsNone(re.search(r"(path\.join\([^()]*, |'(provision|cannoli)-' \+ )a\.serial", line),
                                      '%s:%d: %s' % (os.path.basename(path), n, line.strip()))


if __name__ == '__main__':
    unittest.main()
