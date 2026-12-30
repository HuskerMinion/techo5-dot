"""Tests for install-laser.py: what its RAM loader may write and checks first, misc's blocks, the order of
the install, and the Echo Dot 4th gen's installer, whose RAM loader and rescue steps it shares, given
each board. Nothing here touches a device. firebreak is stubbed, but for the tests of its real misc block,
which run where it imports (the installer's own environment) and are skipped elsewhere.
Run: python3 -m unittest tools/test_install_laser.py"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import types
import unittest
from types import SimpleNamespace
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import techo5lib  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


il = _load('install_laser', os.path.join(HERE, 'install-laser.py'))
il.check_ssh_identity = lambda identity, pub: None  # the keys here are placeholders; test_install_brownie.py tests it
ib = il.ib

try:
    import firebreak.laser  # noqa: F401
    HAVE_FIREBREAK = True
except ImportError:
    HAVE_FIREBREAK = False

ED25519 = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHk2mT1J7xv0s0nqvR8T0QeQ9b2lW6mQyR2l7bX0aYcD test'


def wrote(cmd, **_):
    return mock.Mock(stdout="Writing '%s'\nOKAY\nFinished." % cmd[2], stderr='', returncode=0)


def stub_firebreak():
    """firebreak's modules as RamLoader.load imports them: no fastboot device until the access loader goes
    through the window, then one."""
    up = []
    laser = types.ModuleType('firebreak.laser')
    laser.fastboot_devices = lambda: 'G0SERIAL\tfastboot\n' if up else ''
    laser.through_window = lambda data, fresh, seconds: up.append(data)
    ui = types.ModuleType('firebreak.ui')
    ui.FatalError = type('FatalError', (Exception,), {'message': ''})
    root = types.ModuleType('firebreak')
    root.laser, root.ui = laser, ui
    return {'firebreak': root, 'firebreak.laser': laser, 'firebreak.ui': ui}


class LoaderWrites(unittest.TestCase):
    """The Echo 4th gen's loader writes slot B's boot image and system and misc, never a U-Boot or slot A;
    the Echo Dot 4th gen's still writes uboot_b."""

    def test_laser(self):
        loader = ib.RamLoader(il.LASER)
        for part in ('boot_b', 'system_b', 'misc'):
            with mock.patch.object(ib.subprocess, 'run', side_effect=wrote) as run:
                loader.fastboot('flash', part, '/dev/null')
            run.assert_called_once()
        for part in ('uboot_b', 'uboot_a', 'boot_a', 'system_a', 'userdata'):
            with mock.patch.object(ib.subprocess, 'run') as run:
                with self.assertRaises(techo5lib.Fail) as e:
                    loader.fastboot('flash', part, '/dev/null')
            run.assert_not_called()
            self.assertIn('refusing to write ' + part, str(e.exception))

    def test_dot4_still_writes_uboot_b(self):
        loader = ib.RamLoader()
        self.assertIs(loader.board, ib.BROWNIE)
        self.assertIs(ib.BROWNIE.partitions, ib.PARTITIONS)
        self.assertIs(ib.BROWNIE.writable, ib.WRITABLE)
        with mock.patch.object(ib.subprocess, 'run', side_effect=wrote) as run:
            loader.fastboot('flash', 'uboot_b', '/dev/null')
        run.assert_called_once()

    def test_every_partition_written_is_measured_first(self):
        for board in (ib.BROWNIE, il.LASER):
            self.assertLessEqual(board.writable, set(board.partitions), board.product)


class LoaderChecks(unittest.TestCase):
    """RamLoader.load: the unit's product and every surveyed partition size, read before anything is
    written, for each board."""

    def setUp(self):
        fd, self.access = tempfile.mkstemp()
        os.close(fd)
        self.addCleanup(os.remove, self.access)

    def load(self, board, answers):
        loader = ib.RamLoader(board)
        sent = []

        def fastboot(*args):
            sent.append(args)
            return '%s: %s' % (args[1], answers[args[1]])
        with mock.patch.dict(sys.modules, stub_firebreak()), \
                mock.patch.object(ib, 'interactive', return_value=False), \
                mock.patch.object(ib, 'note'), \
                mock.patch.object(loader, 'fastboot', side_effect=fastboot):
            loader.load(self.access)
        self.assertTrue(all(a[0] == 'getvar' for a in sent), sent)
        return loader, [a[1] for a in sent]

    def surveyed(self, board):
        answers = {'partition-size:' + p: '0x%x' % n for p, n in board.partitions.items()}
        answers['product'] = board.product
        return answers

    def test_the_right_unit_passes(self):
        for board in (ib.BROWNIE, il.LASER):
            loader, asked = self.load(board, self.surveyed(board))
            self.assertEqual(loader.serial, 'G0SERIAL')
            self.assertEqual(set(asked), set(self.surveyed(board)))
        self.assertIn('partition-size:misc', asked)

    def test_another_product_stops(self):
        for board, other in ((il.LASER, 'brownie'), (ib.BROWNIE, 'laser')):
            answers = self.surveyed(board)
            answers['product'] = other
            with self.assertRaises(techo5lib.Fail) as e:
                self.load(board, answers)
            self.assertIn('not an ' + board.title, str(e.exception))

    def test_any_other_size_stops(self):
        for board in (ib.BROWNIE, il.LASER):
            for part in board.partitions:
                answers = self.surveyed(board)
                answers['partition-size:' + part] = '0x%x' % (board.partitions[part] + 0x1000)
                with self.assertRaises(techo5lib.Fail) as e:
                    self.load(board, answers)
                self.assertIn('%s is not the size surveyed' % part, str(e.exception))


class RescueRelease(unittest.TestCase):
    """wait_rescue takes only the board's own rescue."""

    def test_each_board_wants_its_own(self):
        for board, answer in ((ib.BROWNIE, 'techo5-laser rescue x\n'), (il.LASER, 'techo5-brownie rescue x\n')):
            console = mock.Mock()
            console.run.return_value = answer
            console.waiting_hint.return_value = None
            with mock.patch.object(ib.time, 'monotonic', side_effect=[0, 1e9]), mock.patch.object(ib, 'note'):
                with self.assertRaises(techo5lib.Fail) as e:
                    ib.wait_rescue(console, board)
            self.assertIn('the %s did not answer on USB' % board.short, str(e.exception))


class RebootWait(unittest.TestCase):
    """wait_healthy: the unit's name and progress while it waits, and when it gives up."""

    def run_wait(self, board, found_after):
        now = [0]
        polls = []

        def poll(cmd, timeout):
            polls.append(now[0])
            return '1' if len(polls) > found_after else '0'
        console = mock.Mock()
        console.run.side_effect = poll
        notes = []
        with mock.patch.object(ib.time, 'monotonic', side_effect=lambda: now[0]), \
                mock.patch.object(ib.time, 'sleep', side_effect=lambda s: now.__setitem__(0, now[0] + s)), \
                mock.patch.object(ib, 'note', side_effect=notes.append):
            got = ib.wait_healthy(console, board)
        return got, notes, polls

    def test_healthy(self):
        got, notes, _ = self.run_wait(il.LASER, 6)
        self.assertTrue(got)
        self.assertIn('the Echo', notes[0])
        self.assertTrue(any(n.startswith('still waiting (') for n in notes))
        self.assertTrue(notes[-1].startswith('healthy after '))

    def test_gives_up_after_five_minutes(self):
        got, notes, polls = self.run_wait(ib.BROWNIE, 10 ** 4)
        self.assertFalse(got)
        self.assertIn('the Dot', notes[0])
        self.assertGreaterEqual(polls[-1], 300)
        self.assertLess(polls[-1], 315)

    def test_both_boot_sh_print_the_line_it_waits_for(self):
        import inspect
        line = 'healthy; slot committed'
        self.assertIn(line, inspect.getsource(ib.wait_healthy))
        for board in ('rootfs-brownie', 'rootfs-laser'):
            with open(os.path.join(HERE, 'linux', board, 'etc', 'techo5', 'boot.sh')) as f:
                self.assertIn(line, f.read(), board)


def rootfs(path, release):
    with tarfile.open(path, 'w:gz') as t:
        data = (release + '\n').encode()
        info = tarfile.TarInfo('etc/techo5-release')
        info.size = len(data)
        t.addfile(info, io.BytesIO(data))
    return path


class PushHint(unittest.TestCase):
    """push-brownie-rootfs.py: the board's tarball only, and the reboot hint by hand, none from an installer."""

    def setUp(self):
        self.push = _load('push_brownie_rootfs', os.path.join(HERE, 'linux', 'push-brownie-rootfs.py'))
        self.tmp = tempfile.mkdtemp()
        self.laser = rootfs(os.path.join(self.tmp, 'laser.tar.gz'), 'techo5-laser v1 (abc)')
        self.brownie = rootfs(os.path.join(self.tmp, 'brownie.tar.gz'), 'techo5-brownie v1 (abc)')

    def tearDown(self):
        for f in os.listdir(self.tmp):
            os.remove(os.path.join(self.tmp, f))
        os.rmdir(self.tmp)

    def last_line(self, *args):
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['push', '--host', 'h'] + list(args)), \
                mock.patch.object(self.push.subprocess, 'run', return_value=mock.Mock(returncode=0)) as run, \
                contextlib.redirect_stdout(out):
            self.push.main()
        run.assert_called_once()
        return out.getvalue().strip().splitlines()[-1]

    def test_hint(self):
        self.assertIn('the Dot starts', self.last_line(self.brownie))
        self.assertIn('the Echo starts', self.last_line('--board', 'laser', self.laser))
        self.assertEqual(self.last_line('--board', 'laser', '--installer', self.laser), 'installed.')

    def test_another_board_is_not_sent(self):
        for args in ([self.laser], ['--board', 'laser', self.brownie]):
            with mock.patch.object(sys, 'argv', ['push', '--host', 'h'] + args), \
                    mock.patch.object(self.push.subprocess, 'run') as run:
                with self.assertRaises(SystemExit) as e:
                    self.push.main()
            run.assert_not_called()
            self.assertIn('nothing was sent', str(e.exception.code))


class KnownHostsPath(unittest.TestCase):
    """ssh splits UserKnownHostsFile at spaces unless it is quoted: a folder with a space in its name then
    gave "No ED25519 host key is known" (techo5-dot#112)."""

    # Two spaces: ssh prints the paths it understood with one between them, so a split one shows.
    PATH = '/tmp/my  folder/known_hosts'

    def understood(self, cmd):
        """The option as ssh itself reads it from cmd, without connecting."""
        opt = [a for a in cmd if a.startswith('UserKnownHostsFile=')]
        self.assertEqual(len(opt), 1)
        if not shutil.which('ssh'):
            self.assertEqual(opt[0], 'UserKnownHostsFile="%s"' % self.PATH)
            return self.PATH
        out = subprocess.run(['ssh', '-F', 'none', '-G', '-o', opt[0], 'h'], capture_output=True, text=True, check=True).stdout
        return [x.split(' ', 1)[1] for x in out.splitlines() if x.startswith('userknownhostsfile ')][0]

    def test_push(self):
        with tempfile.TemporaryDirectory() as tmp:
            for board in ('brownie', 'churro'):
                push = _load('push_%s_rootfs' % board, os.path.join(HERE, 'linux', 'push-%s-rootfs.py' % board))
                tar = rootfs(os.path.join(tmp, board + '.tar.gz'), 'techo5-%s v1 (abc)' % board)
                with self.subTest(board=board), \
                        mock.patch.object(sys, 'argv', ['push', '--host', 'h', '--known-hosts', self.PATH, tar]), \
                        mock.patch.object(push.subprocess, 'run', return_value=mock.Mock(returncode=0)) as run, \
                        contextlib.redirect_stdout(io.StringIO()):
                    push.main()
                self.assertEqual(self.understood(run.call_args[0][0]), self.PATH)

    def test_churro_installer(self):
        ic = _load('install_churro', os.path.join(HERE, 'install-churro.py'))
        self.assertEqual(self.understood(ic.ssh_base_cmd('h', '/k', self.PATH)), self.PATH)
        with mock.patch.object(ic.subprocess, 'run') as run:
            ic.reboot_remote_fire_and_forget('h', '/k', self.PATH)
        self.assertEqual(self.understood(run.call_args[0][0]), self.PATH)


def misc_block(slot, recovery=False):
    """firebreak's laser.misc_image, as its source writes it."""
    block = bytearray(0x80000)
    if recovery:
        block[:13] = b'boot-recovery'
    block[0x360:0x365] = bytes.fromhex('00414242') + b'\1'
    block[0x365], block[0x366] = (0xBE, 0xBF) if slot == 'b' else (0xBF, 0xBE)
    return bytes(block)


def unit_misc(slot):
    """A unit's misc selecting slot, from the fixture: its size, and the bytes of it that are not zero."""
    with open(os.path.join(HERE, 'fixtures', 'laser-misc.json')) as f:
        fixture = json.load(f)
    image = bytearray(fixture['size'])
    for at, data in fixture[slot].items():
        image[int(at, 16):int(at, 16) + len(data) // 2] = bytes.fromhex(data)
    return bytes(image)


class UnitMisc(unittest.TestCase):
    """What decides the slot that boots, held to a unit's own misc (fixtures/laser-misc.json): read while
    TECHO5 ran from slot B, and as written to return it to Fire OS. No firebreak is needed."""

    def test_the_blocks_are_the_unit_s(self):
        for slot in 'ab':
            self.assertEqual(il.misc_block(slot), unit_misc(slot), slot)
        self.assertEqual(len(unit_misc('b')), il.PARTITIONS['misc'])

    def test_what_a_misc_selects(self):
        self.assertEqual(il.misc_slot(unit_misc('b')), ('b', True))
        self.assertEqual(il.misc_slot(unit_misc('a')), ('a', False))
        b = unit_misc('b')
        for what, image in (('cut short', b[:0x400]), ('no magic', bytes(0x364) + b[0x364:]),
                            ('both selected', b[:0x366] + b'\xBE' + b[0x367:]),
                            ('an empty misc', bytes(len(b)))):
            self.assertIsNone(il.misc_slot(image), what)

    def test_selecting_changes_nothing_else(self):
        """A misc that holds more than the selection keeps all of it: only the recovery request and the
        slot record move, and selecting the same slot twice is the same misc."""
        was = bytearray(unit_misc('b'))
        was[0x40:0x48], was[0x800:0x804], was[-4:] = b'recovery', b'kept', b'tail'
        to_a = il.misc_select(bytes(was), 'a')
        self.assertEqual(il.misc_slot(to_a), ('a', False))
        changed = [i for i in range(len(was)) if was[i] != to_a[i]]
        self.assertEqual(changed, list(range(13)) + [0x365, 0x366])
        self.assertEqual(il.misc_select(to_a, 'a'), to_a)
        self.assertEqual(il.misc_select(to_a, 'b'), bytes(was))
        # Fire OS's own command to its recovery is not TECHO5's to take out.
        own = b'boot-fastboot\0' + bytes(was[14:])
        self.assertEqual(il.misc_select(own, 'a')[:14], b'boot-fastboot\0')


class SavedMisc(unittest.TestCase):
    """--select-a --misc: a saved copy of the unit's misc goes back with slot A selected in it."""

    def saved(self, image):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = os.path.join(d.name, 'misc.img')
        with open(path, 'wb') as f:
            f.write(image)
        return path

    def test_a_copy_goes_back_selecting_slot_a(self):
        was = bytearray(unit_misc('b'))
        was[0x1000:0x1004] = b'kept'
        image = il.saved_misc(self.saved(bytes(was)))
        self.assertEqual(il.misc_slot(image), ('a', False))
        self.assertEqual(image[0x1000:0x1004], b'kept')
        a = unit_misc('a')
        self.assertEqual(il.saved_misc(self.saved(a)), a)

    def test_what_is_not_this_misc_stops(self):
        b = unit_misc('b')
        for what, image in (('short', b[:1024]), ('long', b + b'\0'), ('no record', bytes(len(b))), ('empty', b'')):
            with self.assertRaises(techo5lib.Fail, msg=what):
                il.saved_misc(self.saved(image))
        with self.assertRaises(techo5lib.Fail):
            il.saved_misc(os.path.join(os.path.dirname(self.saved(b)), 'none'))


class MiscChecks(unittest.TestCase):
    """install-laser.py's check of firebreak's misc block against its own, which stops the install on any
    other."""

    def pins(self, make, **over):
        laser = SimpleNamespace(**dict(dict(MISC_SIZE=0x80000, SLOT_MAGIC=0x42424100, misc_image=make), **over))
        return mock.patch.object(il, 'firebreak_pins', return_value=(laser, None))

    def test_firebreak_s_block_passes(self):
        with self.pins(misc_block):
            self.assertEqual(il.misc_image('b'), unit_misc('b'))
            self.assertEqual(il.misc_image('a'), unit_misc('a'))

    def test_anything_else_stops(self):
        bad = [
            ('no recovery', 'b', lambda slot, recovery=False: misc_block(slot)),
            ('recovery', 'a', lambda slot, recovery=False: misc_block(slot, True)),
            ('slots swapped', 'ab', lambda slot, recovery=False: misc_block('a' if slot == 'b' else 'b', recovery)),
            ('cut short', 'ab', lambda slot, recovery=False: misc_block(slot, recovery)[:0x400]),
            ('no magic', 'ab', lambda slot, recovery=False: bytes(0x364) + misc_block(slot, recovery)[0x364:]),
            ('one more byte', 'ab', lambda slot, recovery=False: misc_block(slot, recovery)[:-1] + b'\1'),
        ]
        for what, slots, make in bad:
            for slot in slots:
                with self.pins(make), self.assertRaises(techo5lib.Fail, msg='%s, slot %s' % (what, slot)):
                    il.misc_image(slot)
        for over in ({'MISC_SIZE': 0x100000}, {'SLOT_MAGIC': 0x42424101}):
            with self.pins(misc_block, **over), self.assertRaises(techo5lib.Fail, msg=str(over)):
                il.misc_image('a')


@unittest.skipUnless(HAVE_FIREBREAK, 'needs firebreak (run under its environment)')
class Misc(unittest.TestCase):
    """firebreak's own misc block, where it is installed, is the unit's too."""

    def test_firebreak_writes_the_unit_s_blocks(self):
        for slot in 'ab':
            self.assertEqual(il.misc_image(slot), unit_misc(slot), slot)


class Install(unittest.TestCase):
    """main(): what is written, in which order, and for which board, with the unit and firebreak mocked."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(self.clean)
        self.rootfs = rootfs(os.path.join(self.tmp, 'laser.tar.gz'), 'techo5-laser v1 (abc)')
        self.key = os.path.join(self.tmp, 'id_ed25519')
        for path, text in ((self.key, 'private\n'), (self.key + '.pub', ED25519 + '\n')):
            with open(path, 'w') as f:
                f.write(text)
        self.images = {n: os.path.join(self.tmp, n + '.img')
                       for n in ('access', 'boot_b', 'payload', 'misc_a', 'misc_b')}

    def clean(self):
        for root, dirs, files in os.walk(self.tmp, topdown=False):
            for f in files:
                os.remove(os.path.join(root, f))
            for d in dirs:
                os.rmdir(os.path.join(root, d))
        os.rmdir(self.tmp)

    def run_main(self, *args):
        argv = ['install-laser.py', '--firebreak', self.tmp, '--laser-os-builder', self.tmp,
                '--work', os.path.join(self.tmp, 'work')] + list(args)
        stubs = dict(stub_firebreak(), laser_os=types.ModuleType('laser_os'))
        loader = mock.Mock(serial='G0SERIAL')
        loader.var.side_effect = {'current-slot': 'a', 'product': il.LASER.product}.get
        m = SimpleNamespace(loader=loader)
        with mock.patch.object(sys, 'argv', argv), \
                mock.patch.object(il.sys, 'prefix', os.path.join(self.tmp, '.venv')), \
                mock.patch.dict(sys.modules, stubs), \
                mock.patch.object(il, 'firebreak_pins', return_value=(None, None)), \
                mock.patch.object(il.shutil, 'which', return_value='/bin/true'), \
                mock.patch.object(il, 'build', return_value=self.images) as m.build, \
                mock.patch.object(il, 'ask_name', return_value='Echo'), \
                mock.patch.object(il, 'check_serial_access'), \
                mock.patch.object(il, 'Console') as m.console, \
                mock.patch.object(ib, 'RamLoader', return_value=loader) as m.ram_loader, \
                mock.patch.object(il, 'checked_rescue') as m.checked, \
                mock.patch.object(ib, 'rescue_setup', return_value=('192.0.2.1', 'k', 'known')) as m.rescue, \
                mock.patch.object(ib, 'wait_healthy', return_value=True) as m.healthy, \
                mock.patch.object(ib, 'say_done') as m.done, \
                mock.patch.object(il.subprocess, 'run', return_value=mock.Mock(returncode=0)) as m.run, \
                contextlib.redirect_stdout(io.StringIO()):
            il.main()
        return m

    def written(self, m):
        return [c.args for c in m.loader.flash.call_args_list]

    def test_install_writes_misc_last(self):
        m = self.run_main('--rootfs', self.rootfs, '--ssh-key', self.key + '.pub')
        m.ram_loader.assert_called_once_with(il.LASER)
        self.assertEqual(self.written(m), [('boot_b', self.images['boot_b']), ('system_b', self.images['payload']),
                                           ('misc', self.images['misc_b'])])
        m.checked.assert_called_once_with(m.loader, self.images, m.console.return_value)
        self.assertIs(m.rescue.call_args.args[-1], il.LASER)
        self.assertTrue(m.rescue.call_args.kwargs['waited'])
        self.assertIs(m.healthy.call_args.args[-1], il.LASER)
        self.assertEqual(m.done.call_args.args[-2:], ('Echo', 'Echo'))
        push = m.run.call_args.args[0]
        self.assertIn('push-brownie-rootfs.py', push[1])
        self.assertEqual(push[2:6], ['--board', 'laser', '--only', '--installer'])

    def test_replace_slot_b_reaches_the_check(self):
        for given in ([], ['--replace-slot-b']):
            with mock.patch.object(il, 'check_slot') as check:
                m = self.run_main('--rootfs', self.rootfs, '--ssh-key', self.key + '.pub', *given)
            check.assert_called_once_with(m.loader, bool(given))

    def test_select_a_writes_misc_only(self):
        m = self.run_main('--select-a')
        self.assertEqual(self.written(m), [('misc', self.images['misc_a'])])
        m.checked.assert_not_called()
        m.rescue.assert_not_called()

    def test_misc_goes_with_select_a_only(self):
        with self.assertRaises(techo5lib.Fail):
            self.run_main('--rootfs', self.rootfs, '--ssh-key', self.key + '.pub', '--misc', self.rootfs)

    def test_dry_run_touches_no_unit(self):
        m = self.run_main('--dry-run', '--rootfs', self.rootfs)
        m.build.assert_called_once()
        m.ram_loader.assert_not_called()

    def test_another_board_s_rootfs_stops_before_the_unit(self):
        brownie = rootfs(os.path.join(self.tmp, 'brownie.tar.gz'), 'techo5-brownie v1 (abc)')
        with self.assertRaises(techo5lib.Fail) as e:
            self.run_main('--rootfs', brownie, '--ssh-key', self.key + '.pub')
        self.assertIn('not an Echo 4th gen root filesystem', str(e.exception))


class SlotInUse(unittest.TestCase):
    """check_slot, before the first write: which slot the loader says is in use, and the question where it
    is the one the install replaces (#245)."""

    def check(self, said, answer=None, replace=False, product=il.LASER.product):
        """answer: what is typed, an exception input() raises, or None for nobody at the terminal."""
        loader = mock.Mock()

        def var(name):
            value = {'current-slot': said, 'product': product}[name]
            if isinstance(value, Exception):
                raise value
            return value
        loader.var.side_effect = var
        notes = []
        with mock.patch.object(il, 'note', side_effect=notes.append), \
                mock.patch.object(il, 'interactive', return_value=answer is not None), \
                mock.patch('builtins.input', side_effect=[answer]) as asked:
            try:
                il.check_slot(loader, replace)
            finally:
                loader.flash.assert_not_called()
        return ' '.join(notes), asked.called

    def test_slot_a_is_not_asked(self):
        for said in ('a', '_a'):
            notes, asked = self.check(said, '')
            self.assertIn('slot A is in use', notes)
            self.assertFalse(asked)

    def test_slot_b_is_asked(self):
        for said in ('b', '_b'):
            notes, asked = self.check(said, 'y')
            self.assertIn('slot B is the one in use', notes)
            self.assertIn('Slot A keeps the other Fire OS', notes)
            self.assertTrue(asked)
        for answer in ('', 'n', 'what', EOFError()):
            with self.assertRaises(techo5lib.Fail) as e:
                self.check('_b', answer)
            self.assertIn('nothing was written', str(e.exception))

    def test_nobody_to_ask_needs_the_switch(self):
        with self.assertRaises(techo5lib.Fail) as e:
            self.check('_b')
        self.assertIn('--replace-slot-b', str(e.exception))
        self.assertIn('nothing was written', str(e.exception))
        for answer in (None, ''):
            notes, asked = self.check('_b', answer, replace=True)
            self.assertIn('slot B is the one in use', notes)
            self.assertFalse(asked)
        self.assertFalse(self.check('_a')[1])  # slot A in use: nothing to confirm

    def test_an_echo_gone_while_asked_stops(self):
        for product in (techo5lib.Fail('no answer in 30 s'), 'other'):
            with self.assertRaises(techo5lib.Fail) as e:
                self.check('_b', 'y', product=product)
            self.assertIn('stopped answering', str(e.exception))

    def test_no_answer_or_an_odd_one_is_asked(self):
        for said in (techo5lib.Fail('no current-slot from the loader'), '', '_c', 'yes'):
            notes, asked = self.check(said, 'y')
            self.assertIn('did not say which slot', notes)
            self.assertTrue(asked)
            for answer in ('', None):
                with self.assertRaises(techo5lib.Fail) as e:
                    self.check(said, answer)
                self.assertIn('nothing was written', str(e.exception))
            self.assertFalse(self.check(said, None, replace=True)[1])


class Restarts(unittest.TestCase):
    """RestartWatch: an Echo that keeps restarting, told from one that starts, by its preloader's window."""

    def watch(self, windows, seconds, step=3):
        """Waits seconds with the window open for 1 s from each time in windows; when it said so, or None."""
        now = [0.0]
        with mock.patch.object(il.time, 'monotonic', side_effect=lambda: now[0]), \
                mock.patch.object(il.time, 'sleep', side_effect=lambda s: now.__setitem__(0, now[0] + s)):
            watch = il.RestartWatch(lambda: ['port'] if any(w <= now[0] < w + 1 for w in windows) else [])
            try:
                while now[0] < seconds:
                    watch.pause(step)
            except il.Restarting:
                return now[0]
        return None

    def test_a_loop(self):
        for every in (6.5, 7):  # #245 and #188
            said = self.watch([10 + every * n for n in range(40)], 240)
            self.assertIsNotNone(said, every)
            self.assertLess(said, 60)

    def test_what_is_not_a_loop(self):
        for what, windows in (('nothing plugged in', []), ('one good start', [10]),
                              ('its installed slot, then the rescue', [10, 60]),
                              ('power-cycled by hand', [10 + 15 * n for n in range(15)])):
            self.assertIsNone(self.watch(windows, 240), what)


    def test_ports_that_cannot_be_listed(self):
        now, looks = [0.0], [0]

        def preloader():
            looks[0] += 1
            if looks[0] % 2:
                raise OSError('usb')
            return ['port']  # there all along: listing errors in between are not restarts
        with mock.patch.object(il.time, 'monotonic', side_effect=lambda: now[0]), \
                mock.patch.object(il.time, 'sleep', side_effect=lambda s: now.__setitem__(0, now[0] + s)):
            il.RestartWatch(preloader).pause(30)
        self.assertGreater(looks[0], 100)


class LoadAgain(unittest.TestCase):
    """RamLoader.load after slot B was written: no message says that nothing was (the retry of a bad write)."""

    def stop(self, board, written, devices=None, refused=None, size=None):
        stubs = stub_firebreak()
        laser, error = stubs['firebreak.laser'], stubs['firebreak.ui'].FatalError
        up = []

        def window(data, fresh, seconds):
            if refused:
                e = error()
                e.message = refused
                raise e
            up.append(data)
        laser.through_window = window
        laser.fastboot_devices = lambda: devices if up else ''
        loader = ib.RamLoader(board)
        now = [0]
        with mock.patch.dict(sys.modules, stubs), mock.patch.object(ib, 'interactive', return_value=False), \
                mock.patch.object(ib, 'note'), \
                mock.patch.object(ib.time, 'monotonic', side_effect=lambda: now[0]), \
                mock.patch.object(ib.time, 'sleep', side_effect=lambda s: now.__setitem__(0, now[0] + 1)), \
                mock.patch.object(loader, 'var', side_effect=lambda n: board.product if n == 'product' else size), \
                self.assertRaises(techo5lib.Fail) as e:
            loader.load(os.devnull, **({'written': True} if written else {}))
        return str(e.exception)

    def test_messages(self):
        for board in (ib.BROWNIE, il.LASER):
            for case, first in ((dict(devices=''), '(nothing was written)'),
                                (dict(devices='A\tfastboot\nB\tfastboot\n'), '(nothing was written)'),
                                (dict(refused='No window in 180 s; nothing was written. Power-cycle'), 'nothing was written'),
                                (dict(devices='A\tfastboot\n', size='0x1'), 'stopping before any write')):
                self.assertIn(first, self.stop(board, False, **case))
                again = self.stop(board, True, **case)
                self.assertNotIn('nothing was written', again)
                self.assertNotIn('before any write', again)


class CheckedRescue(unittest.TestCase):
    """checked_rescue: what is read back in the rescue, and the one more write after a bad one."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = d.name
        self.images = {}
        for n in ('access', 'boot_b', 'payload', 'misc_b'):
            self.images[n] = os.path.join(d.name, n)
            with open(self.images[n], 'wb') as f:
                f.write(n.encode() * 1000)

    def run_it(self, rescues, serials=('G0SERIAL',)):
        """rescues: for each start, Restarting, a Fail, or the partitions found bad in the rescue."""
        loader = mock.Mock(serial='G0SERIAL')
        serials = iter(serials)
        console = mock.Mock(port='/dev/ttyACM0')

        def load(access, written=False):
            self.assertTrue(written)
            self.assertIsNone(console.port)  # looked for afresh: the preloader may have that name now
            got = next(serials)
            if isinstance(got, Exception):
                raise got
            loader.serial = got
        loader.load.side_effect = load
        waits = [None if isinstance(r, list) else r for r in rescues]
        notes = []
        with mock.patch.dict(sys.modules, self.firebreak()), \
                mock.patch.object(ib, 'wait_rescue', side_effect=waits) as wait, \
                mock.patch.object(il, 'bad_writes', side_effect=[r for r in rescues if isinstance(r, list)]), \
                mock.patch.object(il, 'note', side_effect=notes.append):
            try:
                il.checked_rescue(loader, self.images, console)
                error = None
            except techo5lib.Fail as e:
                error = str(e)
        self.assertTrue(all(callable(c.kwargs['pause']) for c in wait.call_args_list))
        return loader, notes, error

    def firebreak(self):
        stubs = stub_firebreak()
        stubs['firebreak.laser'].preloader = lambda: []
        return stubs

    def test_a_good_write_is_not_repeated(self):
        loader, notes, error = self.run_it([[]])
        self.assertIsNone(error)
        loader.load.assert_not_called()
        loader.flash.assert_not_called()
        self.assertIn('read back as written', notes[-1])

    def test_a_bad_write_is_written_again_once(self):
        for bad in (il.Restarting, ['boot_b'], ['boot_b', 'system_b']):
            loader, _, error = self.run_it([bad, []])
            self.assertIsNone(error)
            loader.load.assert_called_once_with(self.images['access'], written=True)
            self.assertEqual([c.args for c in loader.flash.call_args_list],
                             [('boot_b', self.images['boot_b']), ('system_b', self.images['payload']),
                              ('misc', self.images['misc_b'])])

    def test_a_second_bad_write_stops(self):
        for first, second in ((il.Restarting, il.Restarting), (['system_b'], il.Restarting), (il.Restarting, ['boot_b'])):
            loader, _, error = self.run_it([first, second])
            self.assertIn('also after writing it again', error)
            self.assertIn('--select-a', error)
            loader.load.assert_called_once()

    def test_another_echo_is_not_written(self):
        loader, _, error = self.run_it([il.Restarting], serials=('G0OTHER',))
        self.assertIn('another Echo', error)
        self.assertIn('--select-a', error)
        loader.flash.assert_not_called()

    def test_every_stop_names_the_way_back(self):
        gone = techo5lib.Fail('the Echo did not answer on USB')
        for rescues, serials in (([gone], ()), ([il.Restarting], (techo5lib.Fail('no fastboot came up'),))):
            _, _, error = self.run_it(rescues, serials)
            self.assertIn('misc selects slot B now', error)
            self.assertIn('--select-a', error)

    def unit(self, boot_b, system_b):
        """A console that runs the read-back in a shell, on a stand-in for the unit's sysfs and /dev."""
        sys_block, dev = os.path.join(self.tmp, 'block'), os.path.join(self.tmp, 'dev')
        os.makedirs(dev, exist_ok=True)
        # boot_b2: a name that only starts the same must not be read.
        for n, (name, data) in enumerate((('boot_a', b'a'), ('boot_b2', b'x'), ('boot_b', boot_b), ('system_b', system_b))):
            os.makedirs(os.path.join(sys_block, 'mmcblk0p%d' % n), exist_ok=True)
            with open(os.path.join(sys_block, 'mmcblk0p%d' % n, 'uevent'), 'w') as f:
                f.write('DEVTYPE=partition\nPARTNAME=%s\n' % name)
            with open(os.path.join(dev, 'mmcblk0p%d' % n), 'wb') as f:
                f.write(data)

        def run(command, wait):
            techo5lib.check_console_line(techo5lib.Console('G' * 16, techo5lib.CONSOLE_TECHO5)._guarded(command))
            command = command.replace('/bin/busybox.static ', '').replace('/sys/class/block', sys_block).replace('/dev/', dev + '/')
            return subprocess.run(['sh', '-c', command], capture_output=True, text=True).stdout
        console = mock.Mock()
        console.run.side_effect = run
        return console

    def test_what_is_read_back(self):
        boot, payload = b'boot_b' * 1000, b'payload' * 1000
        rest = b'the rest of the partition'
        self.assertEqual(il.bad_writes(self.unit(boot + rest, payload + rest), self.images), [])
        self.assertEqual(il.bad_writes(self.unit(boot[:-1] + b'x' + rest, payload + rest), self.images), ['boot_b'])
        self.assertEqual(il.bad_writes(self.unit(boot + rest, b'x' + payload[1:] + rest), self.images), ['system_b'])

    def test_no_hash_stops(self):
        for answer in (None, '', 'sh: head: not found', 'e3b0  -'):
            console = mock.Mock()
            console.run.return_value = answer
            with self.assertRaises(techo5lib.Fail) as e:
                il.on_unit_sha(console, 'boot_b', 10)
            self.assertIn('could not be read back', str(e.exception))
            self.assertEqual(console.run.call_count, 2)


class FetchOta(unittest.TestCase):
    def test_the_cache_folder_is_made_before_the_download(self):
        """On a computer where firebreak never ran, its cache folder is not there yet (#210)."""
        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, 'new', 'firebreak')
            ota = os.path.join(folder, 'ota.bin')

            def download(build, builds):
                with open(ota, 'wb'):  # fails without the folder, as firebreak's own does
                    return ota
            root, cache, updates = (types.ModuleType(n) for n in ('firebreak', 'firebreak.cache', 'firebreak.updates'))
            cache.make_cache = lambda: os.makedirs(folder, exist_ok=True)
            updates.download = download
            root.cache, root.updates = cache, updates
            device = SimpleNamespace(BUILDS={il.BUILD: SimpleNamespace(name='ota.bin')})
            with mock.patch.dict(sys.modules, {'firebreak': root, 'firebreak.cache': cache, 'firebreak.updates': updates}), \
                    mock.patch.object(il, 'firebreak_pins', return_value=(None, device)), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(il.fetch_ota(), ota)


if __name__ == '__main__':
    unittest.main()
