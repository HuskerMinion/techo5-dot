"""The installers refuse to run from inside Windows' own folder, before anything else (techo5#1287)."""
import contextlib, io, os, sys, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import techo5lib


class WindowsFolder(unittest.TestCase):
    def test_what_is_inside(self):
        for path, want in ((r'C:\Windows\System32\techo5', True), (r'c:\WINDOWS\system32\techo5\tools', True),
                           (r'C:\Windows', True), ('C:/Windows/SysWOW64/techo5', True), (r'C:\techo5', False),
                           (r'C:\WindowsApps\techo5', False), (r'D:\Windows\techo5', False), (r'C:\Users\me\techo5', False)):
            for windows in (r'C:\Windows', 'C:\\WINDOWS\\'):
                self.assertEqual(techo5lib.in_windows_folder(path, windows), want, (path, windows))

    def test_it_says_where_to_move_it(self):
        with self.assertRaises(techo5lib.Fail) as e:
            techo5lib.check_folder(r'C:\Windows\System32\techo5', r'C:\Windows')
        self.assertIn('move "C:\\Windows\\System32\\techo5" "C:\\techo5"', str(e.exception))
        self.assertIn('cd "C:\\techo5"', str(e.exception))
        self.assertIn('This run has changed nothing. Move the whole folder', str(e.exception))
        techo5lib.check_folder(r'C:\techo5', r'C:\Windows')

    def test_it_never_says_to_move_a_folder_of_windows(self):
        for folder in (r'C:\Windows', r'C:\Windows\System32', r'C:\Windows\Temp', 'C:\\Windows\\System32\\'):
            with self.subTest(folder), self.assertRaises(techo5lib.Fail) as e:
                techo5lib.check_folder(folder, r'C:\Windows')
            self.assertNotIn('move', str(e.exception).lower())
            self.assertIn("copy only TECHO5's own files", str(e.exception))

    def test_nothing_runs_there(self):
        ran, err = [], io.StringIO()
        with mock.patch.object(techo5lib, 'check_folder', lambda: techo5lib.fail('inside')), \
                contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as e:
            techo5lib.run_main(lambda: ran.append(1))
        self.assertEqual((ran, e.exception.code), ([], 1))
        self.assertIn('inside', err.getvalue())

    def test_elsewhere_it_asks_nothing(self):
        techo5lib.check_folder()
        ran = []
        techo5lib.run_main(lambda: ran.append(1))
        self.assertEqual(ran, [1])


if __name__ == '__main__':
    unittest.main()
