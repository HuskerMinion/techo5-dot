#!/usr/bin/env python3
"""From an Echo Dot 3rd gen, 2019 refresh (C78MP8, crumpet), as Amazon sold it, to TECHO5, one question at a time.

    python3 tools/setup-crumpet.py              everything; run it again and it goes on where it was
    python3 tools/setup-crumpet.py --prepare    only this computer's side: no Dot needed

It is for somebody who has not done this before. What a person has to do stays theirs: open the Dot, solder three
wires, hold a button when asked, and say yes before anything is written. docs/setup-crumpet.md has that part.

It writes nothing on the Dot itself. Two other programs do, and this one runs them in order:

  1. checks this computer, and gets what is missing: adb, and a Python folder of its own under build/
  2. gets echo-mt8167-installer (https://github.com/Devily0204/echo-mt8167-installer), the one version this script
     knows, checked by its sha256, and has it fetch the parts of Fire OS it needs from Amazon
  3. gets the TECHO5 release and checks that it is for this Dot, before the Dot is touched
  4. waits for the Dot in fastboot and starts the rescue system in its memory
  5. if it is not unlocked: runs that project's unlock, with its full backup first
  6. runs install-crumpet.py

Nothing is remembered between runs: each one asks the Dot how far it got.

The unlock runs without its blocker of Amazon's updates (--no-block-ota). The blocker goes in the slot that is not
running and switches to it, and slot B is where TECHO5 goes. So keep Fire OS off the network until TECHO5 is in.

Linux and macOS, Python 3.10 or newer: the unlock does not start with 3.9, whatever it says, and that is Apple's.
"""
import argparse
import contextlib
import glob
import importlib.util
import json
import os
import platform
import re
import shutil
import signal
import ssl
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from techo5lib import (IS_MACOS, IS_WINDOWS, adb_devices, default_dir, download_checked,  # noqa: E402
                       fail, Fail, fetch_json, hash_file, interactive, note, run_main, serial_access_problems, tool, wait_for)

_spec = importlib.util.spec_from_file_location('install_crumpet', os.path.join(HERE, 'install-crumpet.py'))
ic = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ic)

# The unlock, one version only: this answers its questions, so it has to know them.
UNLOCK_VERSION = '1.0.3'
UNLOCK_URL = ('https://github.com/Devily0204/echo-mt8167-installer/releases/download/v%s/echo-mt8167-installer.zip'
              % UNLOCK_VERSION)
UNLOCK_SHA256 = 'b2db66150f107bfcbbd8d3f60871a516fb8a10c233f959eeb6a2b59cd798d39b'
WIZARD_SHA256 = '22c09377dce223e6dd2f5326943cc14d296c0157ccd43234b391c3cd42b0a84e'
UNLOCK_ISSUES = 'https://github.com/Devily0204/echo-mt8167-installer/issues'

# Google's adb, for a computer that has none, with the sha1 its own list of packages gives
# (https://dl.google.com/android/repository/repository2-3.xml).
ADB_URL = 'https://dl.google.com/android/repository/platform-tools_r37.0.3-%s.zip'
ADB_SHA1 = {'darwin': 'd48920e2650321710b4d15d3acd9e277d59cd55b', 'linux': 'e1579b288a7ae4e9bc28dedec6a154d78b3c04ed'}
ADB_TERMS = 'https://developer.android.com/studio/terms'

# The Python packages the unlock uses, and a libusb for a Mac without one. Every file pip may take is named.
PACKAGES = '''\
pyusb==1.3.1 \\
    --hash=sha256:bf9b754557af4717fe80c2b07cc2b923a9151f5c08d17bdb5345dac09d6a0430
libusb-package==1.0.30.1 \\
    --hash=sha256:7ee86d9e1092f22239be28ae45e12cd47d65f4fa19f71e83f1f1036b97295cdc \\
    --hash=sha256:46c7ca9931c46cd63ff89ce17c947653c3c5dec46a441c6bc103f1fda86d52df \\
    --hash=sha256:97392640556d696daee071f3f77b3d7778d937fd37d2cb0b900d23090be0624c \\
    --hash=sha256:7fed1daa6fa8666fc0391ce3be2b1a5c61a9874017bc199dd328ea1a26a80549
'''
KEYSTONE = '''\
keystone-engine==0.9.2 \\
    --hash=sha256:dafcc3d9450c239cbc54148855b79c4b387777099c6d054005c835768cf955f2 \\
    --hash=sha256:5a5316a34323620b1bba31dcfe9e4b4ca6f0c030e82fc7a151da7c8fbe81a379
'''
# keystone comes ready made for Intel and AMD only. Elsewhere pip says it installed it and leaves its library out, so on a
# Mac with an Apple chip or an ARM Linux the package is unpacked here and gets the library Homebrew builds.
KEYSTONE_WHEEL = ('https://files.pythonhosted.org/packages/1c/ad/a609493a534049cae43660689b2c5908117746e238f12dc76619d68a223a/keystone_engine-0.9.2-py2.py3-none-macosx_10_14_x86_64.whl',
                  'dafcc3d9450c239cbc54148855b79c4b387777099c6d054005c835768cf955f2')
KEYSTONE_LIBRARY = 'https://ghcr.io/v2/homebrew/core/keystone/blobs/sha256:'
KEYSTONE_LIBRARIES = {'darwin': '93f04ae45bc858856ae22ed8dcffa6cb8c946b24a134458a3f4e983cb076ca42',  # macOS 15 and newer
                      'linux': 'f9d4e84a59e2d4923efccbf64fdc082963917c8e5789c3ee946974d50fdc9278'}

MAC_CERTIFICATES = '/etc/ssl/cert.pem'

# What the unlock asks on the way this takes, and nothing else gets an answer from here.
ASK_BACKUP = 'Back up to the PC before installation? Enter/Y = Yes, N = No: '
ASK_BACKUP_FOLDER = 'New backup directory on the PC: '
ASK_GO = 'Type YES to install bootchain support, or anything else to cancel: '
ASK_LOST = ('Press Enter to check again, or Q to quit: ',
            'Press Enter to check Fastboot, R to check RAM recovery instead, or Q to quit: ')

# What it prints once every part is written and read back.
DONE = '"event": "install-complete"'

BUTTON = ('   1. Unplug the power from the Dot.\n'
          '   2. Hold down its Action button, the one with the dot on it.\n'
          '   3. Keep holding it and plug the power back in.\n'
          '   4. Let go when the ring stays green.')
OFF_WIFI = ('If this Dot has ever been on your Wi-Fi, turn that Wi-Fi off until TECHO5 is in: an update of Amazon\'s can take\n'
            '   the unlock off again.')


# ------------------------------------------------------------------------------------------ talking

def stage(n, what):
    print('\n=== Step %d of 6: %s' % (n, what), flush=True)


def yes(question, default=None):
    """A yes or no from the person. Enter counts only where there is a default."""
    while True:
        try:
            said = input('   %s %s ' % (question, {None: '[y/n]', True: '[Y/n]', False: '[y/N]'}[default])).strip().lower()
        except EOFError:
            fail('nobody is at the terminal to answer')
        if said in ('y', 'yes'):
            return True
        if said in ('n', 'no'):
            return False
        if not said and default is not None:
            return default
        print('   Please type y or n.')


def keep_awake(pid):
    """Keeps this computer from falling asleep for as long as that process runs."""
    if IS_MACOS:
        cmd = ['caffeinate', '-ims', '-w', str(pid)]
    else:
        cmd = ['systemd-inhibit', '--what=sleep:idle', '--why=Writing to an Echo Dot', 'tail', '--pid=%d' % pid,
               '-f', '/dev/null']
    if shutil.which(cmd[0]):
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)


# ------------------------------------------------------------------------------------------ this computer

NEW_ENOUGH = 'import sys, venv, ensurepip; sys.exit(sys.version_info < (3, 10))'


def newer_python():
    """Another Python in this computer that is new enough, or None."""
    folders = os.environ.get('PATH', '').split(os.pathsep) + ['/opt/homebrew/bin', '/usr/local/bin'] + sorted(
        glob.glob('/Library/Frameworks/Python.framework/Versions/3.*/bin'), reverse=True)
    for name in ['python3.%d' % n for n in range(14, 9, -1)] + ['python3']:
        for path in (os.path.join(f, name) for f in folders if f):
            if os.path.exists(path) and works(path, NEW_ENOUGH):
                return path
    return None


def right_python():
    """Starts this again with a newer Python when this one is too old for the unlock."""
    if sys.version_info >= (3, 10):
        return
    other = newer_python()
    if not other:
        fail('this needs Python 3.10 or newer, and this computer has %s. %s, and run this again' % (
            platform.python_version(), 'Get it from https://www.python.org/downloads/ (the big yellow button), open what '
            'arrives, say yes to everything' if IS_MACOS else 'Install python3.10 or newer, or use a newer Linux'))
    os.execv(other, [other, os.path.abspath(__file__)] + sys.argv[1:])


def find_certificates():
    """The Python from python.org trusts no web site until its owner runs a command of its own. macOS keeps the usual
    certificates in a file, and that is where this and what it runs look then."""
    paths = ssl.get_default_verify_paths()
    if IS_MACOS and not paths.cafile and not (paths.capath and os.listdir(paths.capath)) and os.path.exists(MAC_CERTIFICATES):
        os.environ['SSL_CERT_FILE'] = MAC_CERTIFICATES


def check_computer(a):
    if IS_WINDOWS:
        fail('this does not run on Windows yet: use a Mac or a computer with Linux')
    right_python()
    find_certificates()
    os.makedirs(a.work, exist_ok=True)
    os.makedirs(a.backups, mode=0o700, exist_ok=True)
    for folder in (a.work, a.backups):
        free = shutil.disk_usage(folder).free
        if free < 2 * 10 ** 9:
            fail('there is only %.1f GB free in %s: make room for 2 GB, mostly for the copy of the Dot' % (free / 1e9, folder))
    note('%s, Python %s, enough room on the disk' % ('macOS' if IS_MACOS else 'Linux', platform.python_version()))


def get_adb(a):
    """The adb to use: the one given, this computer's, or Google's in the work folder."""
    if a.adb:
        if not a.adb.endswith('.py') and not shutil.which(a.adb):
            fail('there is no adb at %s' % a.adb)
        return a.adb
    folder = os.path.join(a.work, 'platform-tools')
    ours = os.path.join(folder, 'adb')
    found = shutil.which('adb') or (ours if os.path.exists(ours) else None)
    if found:
        note('adb: ' + found)
        return found
    system = 'darwin' if IS_MACOS else 'linux'
    if not IS_MACOS and platform.machine() not in ('x86_64', 'AMD64'):
        fail('adb is missing, and Google has none for this computer. Install it with:  sudo apt install adb')
    print('   adb is missing: Google\'s program for talking to Android devices over USB. I can get it from dl.google.com\n'
          '   (17 MB). Getting it means accepting Google\'s terms: ' + ADB_TERMS)
    if not yes('Do you accept them and want it?'):
        fail('adb is needed. You can install it yourself (%s) and run this again'
             % ('brew install android-platform-tools' if IS_MACOS else 'sudo apt install adb'))
    path = os.path.join(a.work, os.path.basename(ADB_URL % system))
    download_checked(ADB_URL % system, path, ADB_SHA1[system], 'sha1')
    unzip(path, folder, inside='platform-tools')
    os.chmod(ours, 0o755)
    return ours


def unzip(path, folder, inside=''):
    """Unpacks into folder, which appears only once it is whole."""
    part = folder + '.partial'
    shutil.rmtree(part, ignore_errors=True)
    shutil.rmtree(folder, ignore_errors=True)
    with zipfile.ZipFile(path) as z:
        z.extractall(part)
    os.replace(os.path.join(part, inside) if inside else part, folder)
    shutil.rmtree(part, ignore_errors=True)


def quiet(cmd, what, env=None, cwd=None):
    """Runs something whose output matters only when it fails."""
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, cwd=cwd)
    if r.returncode:
        fail('%s:\n%s' % (what, r.stdout.decode('utf-8', 'replace').strip()[-1500:]))
    return r.stdout.decode('utf-8', 'replace')


def works(python, code):
    try:
        return subprocess.run([python, '-c', code], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, env=ic.usb_env()).returncode == 0
    except OSError:
        return False


HAS_KEYSTONE = 'import keystone'
HAS_USB = 'import sys, usb.core, usb.backend.libusb1 as b; sys.exit(b.get_backend() is None)'


def keystone_for_arm(a, folder):
    """keystone's Python files from its package, with Homebrew's library for this computer in them."""
    system = 'darwin' if IS_MACOS else 'linux'
    digest = KEYSTONE_LIBRARIES[system]
    wheel, bottle = (os.path.join(a.work, n) for n in ('keystone-engine.whl', 'keystone-library-%s.tar.gz' % system))
    download_checked(KEYSTONE_WHEEL[0], wheel, KEYSTONE_WHEEL[1])
    if not os.path.exists(bottle) or hash_file(bottle) != digest:
        # GitHub hands these out to anybody, but to a request with a token, which it gives to anybody too.
        token = fetch_json('https://ghcr.io/token?service=ghcr.io&scope=repository:homebrew/core/keystone:pull')['token']
        ask = urllib.request.Request(KEYSTONE_LIBRARY + digest)
        ask.add_unredirected_header('Authorization', 'Bearer ' + token)
        with urllib.request.urlopen(ask, timeout=60) as r, open(bottle, 'wb') as f:
            shutil.copyfileobj(r, f)
        if hash_file(bottle) != digest:
            os.remove(bottle)
            fail('the library of keystone did not arrive whole; run this again')
    unzip(wheel, folder, inside='keystone')
    ending = '.dylib' if IS_MACOS else '.so'
    with tarfile.open(bottle) as t:
        library = max((m for m in t.getmembers() if m.isfile() and 'libkeystone' in m.name and ending in m.name), key=lambda m: m.size)
        with open(os.path.join(folder, 'libkeystone' + ending), 'wb') as f:
            shutil.copyfileobj(t.extractfile(library), f)


def get_python(a, folder):
    """A Python with what the unlock needs, in the unlock's own .venv, which is where it looks too."""
    if a.python:
        if not works(a.python, HAS_KEYSTONE) or not works(a.python, HAS_USB):
            fail('%s does not have keystone-engine and a pyusb that finds libusb' % a.python)
        return a.python
    venv = os.path.join(folder, '.venv')
    python = os.path.join(venv, 'bin', 'python')
    old = not works(python, 'import pip') or not works(python, NEW_ENOUGH)
    if not old and works(python, HAS_KEYSTONE) and works(python, HAS_USB):
        note('the Python packages are there')
        return python
    if old:
        shutil.rmtree(venv, ignore_errors=True)
        try:
            quiet([sys.executable, '-m', 'venv', venv], 'Python cannot make a folder of its own')
        except Fail as e:
            fail('%s\n   On Debian, Ubuntu or Raspberry Pi OS:  sudo apt install python3-venv' % e)

    def pip(text):
        listed = os.path.join(venv, 'packages.txt')
        with open(listed, 'w') as f:
            f.write(text)
        quiet([python, '-m', 'pip', 'install', '--disable-pip-version-check', '--no-deps', '--only-binary', ':all:',
               '--require-hashes', '-r', listed], 'a Python package does not install')

    packages = quiet([python, '-c', 'import sysconfig; print(sysconfig.get_paths()["purelib"])'],
                     'Python does not say where its packages are').strip()
    if not works(python, HAS_USB):
        note('getting the Python packages for USB (150 KB)')
        pip(PACKAGES)
        if IS_MACOS:
            # pyusb asks Python where libusb is, and Python looks in the folders of this variable. macOS takes it out of
            # the environment of its own Python, so it is set from inside, at each start.
            with open(os.path.join(packages, 'techo5-libusb.pth'), 'w') as f:
                f.write("import os; os.environ['DYLD_FALLBACK_LIBRARY_PATH'] = %r + os.environ.get("
                        "'DYLD_FALLBACK_LIBRARY_PATH', '')\n" % (os.path.join(packages, 'libusb_package') + ':'))
        if not works(python, HAS_USB):
            fail('Python does not find libusb on this computer' + (
                '' if IS_MACOS else '. On Debian, Ubuntu or Raspberry Pi OS:  sudo apt install libusb-1.0-0'))
    if not works(python, HAS_KEYSTONE):
        note('getting keystone, which the unlock uses (3 to 6 MB)')
        if platform.machine() in ('x86_64', 'AMD64'):
            pip(KEYSTONE)
        elif platform.machine() in ('arm64', 'aarch64'):
            keystone_for_arm(a, os.path.join(packages, 'keystone'))
        if not works(python, HAS_KEYSTONE):
            fail('keystone does not start on this computer (%s, %s)%s' % (
                platform.platform(), platform.machine(), '. It needs macOS 15 or newer' if IS_MACOS else ''))
    note('the Python packages are ready')
    return python


def get_unlock(a):
    """The unlock project's folder: the one given, or the version this knows, downloaded."""
    folder = a.mt8167 or os.path.join(a.work, 'echo-mt8167-installer-' + UNLOCK_VERSION)
    folder = os.path.abspath(os.path.expanduser(folder))
    wizard = os.path.join(folder, 'tools', 'install_echo.py')
    if not a.mt8167 and not os.path.exists(wizard):
        note('getting echo-mt8167-installer %s, by Devily0204 (5 MB)' % UNLOCK_VERSION)
        path = folder + '.zip'
        download_checked(UNLOCK_URL, path, UNLOCK_SHA256)
        unzip(path, folder)
    if not os.path.exists(wizard):
        fail('%s is not echo-mt8167-installer: it has no tools/install_echo.py' % folder)
    if hash_file(wizard) != WIZARD_SHA256:
        fail('%s is not version %s of echo-mt8167-installer, the one this script knows%s'
             % (folder, UNLOCK_VERSION, '' if a.mt8167 else ': delete that folder and run this again'))
    note('echo-mt8167-installer ' + UNLOCK_VERSION)
    return folder


def prepare_unlock(folder, python):
    """Has the unlock get now what it would otherwise get with the Dot waiting."""
    env, tools = ic.usb_env(), os.path.join(folder, 'tools')
    donor, cache = os.path.join(tools, 'donor_ota.py'), os.path.join(folder, 'donor-cache')
    for what, size, only in (('the parts of Fire OS the unlock puts in', 2, []),
                             ("the kernel of the rescue system", 7, ['--kernel-only'])):
        if subprocess.run([python, donor, '--check', cache] + only, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, env=env).returncode:
            note('getting %s from Amazon (%d MB)' % (what, size))
            quiet([python, donor, '--download', '--out', cache] + only, 'that download failed; run this again', env)
    quiet([python, '-c', 'import argparse, sys; sys.path.insert(0, sys.argv[1]); import install_echo\n'
           'install_echo.ensure_recovery_bundle(sys.executable, argparse.Namespace(donor_dir=None, donor_ota=None, '
           'recovery_ota=None), "crumpet")', tools], 'the rescue system could not be put together', env)
    note('the rescue system is ready')


def get_techo5(a):
    """Gets the release before the Dot is touched. Its tag: the install must not find another one later."""
    try:
        version = ic.get_release(a)[2]
    except Fail as e:
        fail('%s.\n   Your Dot has not been touched. If the release is older than the support for this Dot, wait for the '
             'next one' % str(e).rstrip('.'))
    return 'dot-' + version if version else None


# ------------------------------------------------------------------------------------------ the Dot

UDEV = ('Linux does not let you use the Dot. Paste these three lines in another terminal, once, and this goes on by itself:\n'
        "     printf 'SUBSYSTEM==\"usb\", ATTR{idVendor}==\"%s\", MODE=\"0666\"\\n' 0bb4 18d1 | sudo tee "
        '/etc/udev/rules.d/51-echo-dot.rules\n'
        '     sudo udevadm control --reload-rules\n'
        '     sudo udevadm trigger')
WIRING = ('The Dot has not shown up yet. The usual reasons, likeliest first:\n'
          '     - the button was let go too early: unplug, hold it, plug in, and wait for a ring that stays green\n'
          '     - a green ring and still nothing here: the green and white wires are the wrong way round, or one is loose.\n'
          '       Green goes to TM5, white to TM4, black to TM1\n'
          '     - the USB cable only charges, or this USB port does not get on with the Dot: try another cable, or a USB\n'
          '       2.0 hub between the Dot and the computer')


class Board:
    """What the unlock's own check says is in fastboot. Only reads."""

    def __init__(self, folder, python, u):
        self.cmd, self.u = [python, os.path.join(folder, 'tools', 'run_echo_fastboot.py'), '--detect-board'], u
        self.strange, self.blocked = '', False

    def ready(self):
        if self.u.up():
            return True
        r = subprocess.run(self.cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=ic.usb_env())
        said = r.stdout.decode('utf-8', 'replace')
        board = re.search(r'"board": "(\w+)"', said)
        if r.returncode == 0 and board:
            if board[1] == ic.BOARD:
                return True
            fail('this is an Echo Dot 3 with a clock in its front, another model, and TECHO5 is not made for it. Nothing was '
                 'written: unplug it, plug it in again, and it is as before')
        detail = re.search(r'"detail": "((?:[^"\\]|\\.)*)"', said)
        detail = detail[1] if detail else ''
        if re.search(r'Access denied|insufficient permissions|Errno 13', detail):
            self.blocked = True
        elif re.search(r'Unsupported Fastboot product|Unexpected \w+ LK build', detail):
            if self.strange == detail:  # twice the same: not a reply that got lost
                fail('the unlock does not know this Dot, or the version of Fire OS in it. Nothing was written: unplug it, plug '
                     'it in again, and it is as before.\n   What it said: %s\n   You can ask at %s' % (detail, UNLOCK_ISSUES))
            self.strange = detail
        return False

    def hint(self):
        return UDEV if self.blocked else WIRING


def restart_adb(adb):
    for verb in ('kill-server', 'start-server'):
        subprocess.run(tool(adb) + [verb], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def to_rescue(a, u, folder, python):
    """The Dot in the rescue system, from wherever it is. Nothing is written on the way."""
    if not u.up():
        print(BUTTON)
        board = Board(folder, python, u)
        wait_for('the Dot', 3600, board.ready, 2, board.hint)
    image, _, enter = ic.unlock_tools(folder)
    try:
        ic.enter_rescue(a, u, image, enter, python)
    except Fail:
        # Seen on a Mac: the rescue was running, and an adb that had been up for days did not see it.
        restart_adb(a.adb)
        for _ in range(10):
            if u.up():
                break
            time.sleep(2)
        else:
            raise
        ic.enter_rescue(a, u, image, enter, python)


def only_the_dot(a):
    """The unlock stops when adb sees anything besides the Dot."""
    def others():
        return [d for d in adb_devices(a.adb) if d[0] != ic.RESCUE_SERIAL]
    while others():
        print('   Something else that speaks adb is connected: %s.' % ', '.join(d[2] or d[0] for d in others()))
        for d in others():
            if ':' in d[0]:
                subprocess.run(tool(a.adb) + ['disconnect', d[0]], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
        if others():
            input('   Unplug it (a phone or a tablet, most likely), leave the Dot, and press Enter. ')


class Wizard:
    """The unlock, run with its answers given. Its output goes to a file that this follows: if this script or its
    window dies, the unlock keeps going and does not lose its output halfway through a write."""

    def __init__(self, cmd, log, pid, answers):
        self.cmd, self.log, self.pid, self.answers = cmd, log, pid, dict(answers)
        self.text, self.shown = '', 0

    def show(self, end=False):
        """Says how the whole lines there are go, in this script's words. The rest of them are for the file: some tell the
        person to do what is not next here, such as starting the Dot with no button held."""
        while '\n' in self.text[self.shown:] or end and self.text[self.shown:]:
            line, _, _ = self.text[self.shown:].partition('\n')
            self.shown += len(line) + 1
            m = re.match(r'Backing up (\S+): (\d+) bytes', line)
            event = re.match(r'\{"event": "([\w-]+)"(?:, "region": "([^"]+)")?', line)
            if m:
                note('copying %s (%d MB)' % (m[1], int(m[2]) // 10 ** 6 or 1))
            elif event:
                if event[1] in ('write', 'verified', 'rollback-verified'):
                    note('%s %s' % ({'write': 'writing', 'verified': 'checked', 'rollback-verified': 'put back'}[event[1]], event[2]))

    def writing(self):
        """Whether it is past the copy, which comes first and can be stopped. Read from the file: what was shown may be
        behind."""
        with open(self.log, 'rb') as f:
            said = f.read()
        return b'Partition backup completed' in said or b'"event"' in said

    def run(self):
        """Its exit code."""
        with open(self.log, 'wb') as out:
            # The umask is for its copy of the Dot, which has passwords in it: only this user gets to read it.
            p = subprocess.Popen(self.cmd, stdin=subprocess.PIPE, stdout=out, stderr=subprocess.STDOUT, umask=0o077,
                                 env=dict(ic.usb_env(), PYTHONUNBUFFERED='1'), start_new_session=True)
        keep_awake(p.pid)  # it can outlive this script
        with open(self.pid, 'w') as f:
            f.write(str(p.pid))
        still = time.time()

        def stop(*_):
            if self.writing():
                print('\n   Not now: the Dot would not start again if this stopped halfway. It ends by itself.', flush=True)
            else:
                raise KeyboardInterrupt
        before = signal.signal(signal.SIGINT, stop)
        try:
            with open(self.log, encoding='utf-8', errors='replace', newline='') as f:
                while True:
                    over = p.poll() is not None
                    new = f.read()
                    if new:
                        self.text, still = self.text + new.replace('\r', ''), time.time()
                        self.show()
                        self.answer(p)
                    elif over:
                        break
                    elif time.time() - still > 10 and re.search(r'[:?] $', self.text) and len(self.text) > self.shown:
                        # A question this script does not know: the person has the last word.
                        print('   The unlock asks something that this script does not know. Its last words were:\n')
                        said = self.text.splitlines()
                        for line in said[-6:-1]:
                            note('| ' + line)
                        self.reply(p, input('   | ' + said[-1]))
                        still = time.time()
                    else:
                        time.sleep(0.1)
            self.show(end=True)
        except KeyboardInterrupt:
            os.killpg(p.pid, signal.SIGTERM)
            p.wait()
            raise
        finally:
            signal.signal(signal.SIGINT, before)
            with contextlib.suppress(OSError):
                p.stdin.close()
        os.remove(self.pid)
        return p.returncode

    def reply(self, p, text):
        self.shown = len(self.text)
        p.stdin.write(text.encode('utf-8') + b'\n')
        p.stdin.flush()

    def answer(self, p):
        asked = self.text[self.shown:]
        for question, answer in self.answers.items():
            if asked.endswith(question):
                self.reply(p, answer)
                return


def unlock_pid(a):
    return os.path.join(a.work, 'crumpet-unlock.pid')


def wait_for_an_unlock(a):
    """An unlock whose window was closed goes on without it. Two at once must not be."""
    def running():
        try:
            with open(unlock_pid(a)) as f:
                pid = f.read().strip()
        except OSError:
            return False
        r = subprocess.run(['ps', '-p', pid, '-o', 'command='], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        return b'install_echo.py' in r.stdout
    if running():
        note('an unlock that was started before is still at it. DO NOT UNPLUG THE DOT; this goes on when that ends')
        wait_for('that unlock', 3600, lambda: not running())


def half_changed(said):
    """Whether an unlock that said this may have left the Dot's start half changed. It names each part before writing it, up
    to seven of them, and again once it is put back and read: every one that was written needs that."""
    if DONE in said:
        return False
    open_, events = set(), re.findall(r'"event": "(write|rollback-verified)"(?:, "region": "([^"\n]+)")?', said)
    for event, region in events:
        if event == 'write':
            open_.add(region)
        elif region:
            open_.discard(region)
    return 'ROLLBACK FAILED' in said or bool(open_)


def check_last_unlock(a):
    """Stops when the last unlock ended halfway and the Dot has had power since. The unlock itself would only say that it
    does not know this firmware, which sounds as if nothing had been written."""
    logs = sorted(glob.glob(os.path.join(glob.escape(a.work), 'crumpet-unlock-*.log')))
    if not logs:
        return
    with open(logs[-1], encoding='utf-8', errors='replace') as f:
        if not half_changed(f.read()):
            return
    print('   The last unlock from this computer stopped halfway, and may have left a Dot that does not start again.')
    if not yes('Has that Dot been unplugged since then, or is this another one?'):
        fail('DO NOT UNPLUG THE DOT, or this computer. While it has power it can still be saved.\n'
             '   Ask for help at %s\n   and attach %s (it can have the Dot\'s serial number).' % (UNLOCK_ISSUES, logs[-1]))


def unlock(a, folder, python):
    backup = os.path.join(a.backups, time.strftime('crumpet-full-%Y%m%d-%H%M%S'))
    print('   This Dot is not unlocked: it starts only what Amazon signed. Next, echo-mt8167-installer\n'
          '     - copies all of the Dot\'s memory to %s (about 500 MB)\n'
          '     - changes the part that starts the Dot, checks it, and turns the Dot off\n\n'
          '   Read this first:\n'
          '     - If the power goes while it writes, the Dot can be dead for good. Nobody can bring it back, and there is no\n'
          '       guarantee from anybody. Use the Dot\'s own power adapter, and touch neither it nor the wires.\n'
          '     - Keep the computer plugged in too, and do not close its lid.\n'
          '     - The copy has the Wi-Fi passwords and the Amazon account that are in the Dot. Do not share it.\n\n'
          '   It takes about five minutes, most of them for the copy.' % backup)
    if input('\n   Type UNLOCK to go on, or anything else to stop: ').strip() != 'UNLOCK':
        fail('stopped; nothing was changed on the Dot. Unplug it, plug it in again, and it is as before')
    only_the_dot(a)
    log = os.path.join(a.work, time.strftime('crumpet-unlock-%Y%m%d-%H%M%S.log'))
    # Not --python: given its own .venv there, it follows the link to the Python behind it, which has no packages.
    w = Wizard([python, os.path.join(folder, 'tools', 'install_echo.py'), '--bootchain-only', '--no-block-ota',
                '--adb', shutil.which(a.adb) or a.adb], log, unlock_pid(a),
               [(ASK_BACKUP, 'y'), (ASK_BACKUP_FOLDER, backup), (ASK_GO, 'YES')] + [(q, 'q') for q in ASK_LOST])
    code = w.run()
    if code:
        why_not(w.text, log)
    if not whole_backup(backup):
        note('WARNING: the copy in %s is not whole. The unlock says it is done; look at %s' % (backup, log))
    else:
        note('the copy of the Dot is whole: %s. Keep it, and keep it to yourself' % backup)
    print('\n   Unlocked, and the Dot has turned itself off.')


def whole_backup(folder):
    try:
        with open(os.path.join(folder, 'manifest.json')) as f:
            about = json.load(f)
        return (about.get('state') == 'complete' and bool(about['partitions'])
                and all(os.path.getsize(os.path.join(folder, p['file'])) == p['size'] for p in about['partitions']))
    except (OSError, ValueError, KeyError, TypeError):
        return False


def why_not(said, log):
    """Says what state a failed unlock left the Dot in, which is what decides what to do next."""
    last = '\n   '.join(said.strip().splitlines()[-3:])[-900:] or 'nothing'
    if 'ROLLBACK FAILED' in said:
        fail('the unlock failed, and so did putting the Dot back as it was.\n\n'
             '   DO NOT UNPLUG THE DOT, or this computer. While it has power it can still be saved.\n'
             '   Ask for help at %s\n   and attach %s (it has no passwords in it, but it can have the Dot\'s serial number).'
             % (UNLOCK_ISSUES, log))
    if 'Bootchain patch succeeded' in said or DONE in said:
        fail('the Dot is unlocked, but it did not turn itself off. Wait a minute, unplug it, and run this again: it goes on '
             'from there.\n   ' + last)
    if '"event": "write"' not in said:
        fail('the unlock stopped before writing anything. Unplug the Dot, plug it in again, and it is as before.\n'
             '   What it said: %s\n   All of it is in %s' % (last, log))
    if not half_changed(said):
        fail('the unlock failed, and put the Dot back as it was. You can unplug it and run this again.\n'
             '   What it said: %s\n   All of it is in %s' % (last, log))
    fail('the unlock stopped halfway, and it is not clear what it left. DO NOT UNPLUG THE DOT. Ask for help at %s\n'
         '   What it said: %s\n   All of it is in %s' % (UNLOCK_ISSUES, last, log))


def start_from_a(a, u, flash, folder, python):
    """Fire OS runs from slot B, where TECHO5 goes. Moves it to slot A, and has the person see that it starts there."""
    if flash.slots[0] >> 4 == 0:
        fail('Fire OS runs from slot B on this Dot, and slot A is marked as one that does not start. TECHO5 would leave no '
             'way back, so nothing more was written')
    print('   This Dot keeps two copies of Fire OS and uses the second one, which is where TECHO5 goes. So it has to start\n'
          '   from the first one, and somebody has to see that it does. Its settings stay.\n   ' + OFF_WIFI)
    if not yes('Shall I switch it to the first copy?'):
        fail('stopped; the Dot is unlocked, and starts Fire OS as before')
    flash.select('a')
    print('   Done. Now unplug the Dot and plug it in again WITHOUT holding any button.')
    wait_for('the Dot to be unplugged', 3600, lambda: not u.up(), 2)
    print('   Give it three minutes. Fire OS works if the ring turns blue and then orange, or Alexa says something.')
    started = yes('Did Fire OS start?')
    print('   %s Now the green ring again:' % ('Good.' if started else 'Then I put it back as it was.'))
    to_rescue(a, u, folder, python)
    flash.survey()
    if not started:
        flash.select('b')
        fail('the first copy of Fire OS does not start on this Dot, so TECHO5 cannot go in: there would be no way back. The '
             'Dot starts from the second copy again: unplug it and plug it in')


def install(a, folder, python, tag):
    """install-crumpet.py, with this script's answers. It asks the rest itself."""
    args = ['--mt8167', folder, '--python', python, '--adb', a.adb, '--work', a.work, '--backups', a.backups]
    for name in ('name', 'wifi', 'wifi_passphrase_file', 'rootfs', 'inputs'):
        if getattr(a, name):
            args += ['--' + name.replace('_', '-'), getattr(a, name)]
    args += ['--release', tag or a.release] + ['--any-packages'] * a.any_packages
    args += ['--let-home-assistant-add'] * bool(a.let_home_assistant_add)
    argv, sys.argv = sys.argv, [os.path.join(HERE, 'install-crumpet.py')] + args
    try:
        ic.main()
    finally:
        sys.argv = argv


# ------------------------------------------------------------------------------------------ main

def welcome():
    print('''
TECHO5 on an Echo Dot 3rd gen of 2019 (C78MP8), from the start.

You need, before going on:
  - the Dot open, with three wires from a USB cable soldered to its board, and the cable in this computer
    (docs/setup-crumpet.md shows where: green TM5, white TM4, black TM1, and the red one to nothing)
  - the Dot's own power adapter
  - Home Assistant, running at home, and your Wi-Fi's name and passphrase
  - about an hour, most of it waiting

Alexa goes away: the Dot becomes a speaker and microphone of your Home Assistant. Fire OS stays in it, so
there is a way back. The step that unlocks the Dot has a real risk of killing it, and asks you before it starts.
''')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--prepare', action='store_true', help="do this computer's side and stop: downloads and checks, no Dot")
    ap.add_argument('--mt8167', metavar='FOLDER', help='an echo-mt8167-installer %s you have already' % UNLOCK_VERSION)
    ap.add_argument('--name', help='the name Home Assistant shows (asked for when missing)')
    ap.add_argument('--wifi', metavar='NAME', help='the Wi-Fi network to join (asked for when missing)')
    ap.add_argument('--wifi-passphrase-file', help='a file holding its passphrase')
    ap.add_argument('--release', default='latest', help='a release tag (dot-vX.Y.Z), or latest')
    ap.add_argument('--rootfs', help='a root filesystem you built, instead of the release (install-crumpet.py --help)')
    ap.add_argument('--inputs', help='with --rootfs: your own inputs folder')
    ap.add_argument('--any-packages', action='store_true', help='with --inputs: take its packages as they are')
    ap.add_argument('--python', help='a Python with pyusb and keystone-engine, instead of making one')
    ap.add_argument('--backups', default=default_dir('TECHO5_BACKUPS', 'backups'))
    ap.add_argument('--work', default=default_dir('TECHO5_WORK', 'build'))
    ap.add_argument('--adb', help="the adb to use (default: this computer's, or Google's, downloaded)")
    a = ap.parse_args()
    a.let_home_assistant_add = False
    if not interactive() and not a.prepare:
        fail('this asks questions and needs a person at a terminal. For a script: install-crumpet.py')

    if not IS_WINDOWS:
        right_python()  # first, so that nothing is asked twice
    if not a.prepare:
        welcome()
        if not yes('Do you have all that?'):
            print('   Nothing was done. Run this again when you do, or with --prepare to get the downloads out of the way.')
            return

    stage(1, 'this computer')
    check_computer(a)
    keep_awake(os.getpid())
    a.adb = get_adb(a)
    folder = get_unlock(a)
    python = get_python(a, folder)
    prepare_unlock(folder, python)
    for p in serial_access_problems():
        note('to see how the first start goes, at the very end: ' + p)

    stage(2, 'TECHO5')
    tag = get_techo5(a)
    if a.prepare:
        print('\nThis computer is ready. Run this again without --prepare, with the Dot.')
        return

    stage(3, 'connecting to the Dot')
    wait_for_an_unlock(a)
    check_last_unlock(a)
    tools = ic.unlock_tools(folder)[1]
    u = ic.Rescue(a.adb)
    flash = ic.Flash(u, tools)
    to_rescue(a, u, folder, python)

    stage(4, 'unlocking')
    flash.find_partitions()
    if flash.missing_unlock():
        unlock(a, folder, python)
        print('   ' + OFF_WIFI + '\n   Now the green ring again:')
        for _ in range(30):
            if not u.up():
                break
            time.sleep(1)
        to_rescue(a, u, folder, python)
        flash.find_partitions()
        flash.check_unlock()
    else:
        note('this Dot is unlocked already')

    stage(5, 'making room for TECHO5')
    flash.survey()
    if flash.inside_b == ic.SQUASHFS and flash.chosen(flash.slots) != 'a':
        start_from_a(a, u, flash, folder, python)
    else:
        note('nothing to do')

    stage(6, 'installing TECHO5')
    print('   Home Assistant can add the Dot by itself, with nothing to type, in the 30 minutes after its first start.\n'
          '   Otherwise you type a key that I show you at the end.')
    a.let_home_assistant_add = yes('Let Home Assistant add it by itself?', True)
    install(a, folder, python, tag)
    print('''
Before you close the Dot:
  - see that it is in Home Assistant, answers its wake word and is heard well
  - unplug it, plug it in again, and see that it comes back by itself
Then the wires can go. Keep the folder %s: it is the way back, if the wires are ever on again.''' % a.backups)


if __name__ == '__main__':
    run_main(main)
