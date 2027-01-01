#!/usr/bin/env python3
"""Choose what an Echo Dot 5th gen, with or without a clock (cheesecake, cannoli), boots when no button is held: TECHO5 or Fire OS.

    python3 tools/cannoli-boot-default.py --serial <serial> probe            # RAM test, writes nothing
    python3 tools/cannoli-boot-default.py --serial <serial> techo5           # TECHO5 by default
    python3 tools/cannoli-boot-default.py --serial <serial> probe-only       # RAM test of techo5-only
    python3 tools/cannoli-boot-default.py --serial <serial> techo5-only      # TECHO5 whatever the button says
    python3 tools/cannoli-boot-default.py --serial <serial> fireos           # back to Fire OS by default
    python3 tools/cannoli-boot-default.py --serial <serial> --ssh root@<address> fireos   # the same, from TECHO5

The unit keeps one boot selection, slot A, and slot A's U-Boot (firebreak's root-a) reads the CPLD's
Volume-Up twice at power-on. As installed by firebreak it loads boot_b (TECHO5) when Volume-Up is held
on both reads and goes the stock way (Fire OS) otherwise. `techo5` writes the same U-Boot with that
decision turned around: boot_b unless Volume-Up is held on both reads. A failed CPLD read and U-Boot's
own boot request still go the stock way. Nothing else changes: misc's slot record stays on A, and the
code that boots boot_b is the code Volume-Up runs today.

The image is made here from firebreak's root-a uboot_a.img (from firebreak's cache, the unit's
m0/ backup, or --uboot-a): two branch instructions in the U-Boot payload and the payload's hash in the
FIT, which the signature does not cover (firebreak's CVE-2026-46728 route). Input and output are pinned
by sha256, so only firebreak's root-a goes in.

  probe   loads a test U-Boot into RAM through BL2 (firebreak's listener; the USB pads soldered) that
          only reports the decision: fastboot's product reads cannoli-keys-<read1>-<read2>-<U|N>, U for
          TECHO5, N for Fire OS. Run it once without a button and once with Volume-Up held.
  techo5  from rooted Fire OS (or TWRP) over adb, or from TECHO5 over SSH (--ssh): checks uboot_a holds
  fireos  a known image, pushes the new one, checks it on the unit, writes it (ubiupdatevol; on TECHO5,
          ubiblock update) and reads it back. A readback that differs puts the previous image back before
          anything reboots. The write runs on the unit in a session of its own, so a USB cable or Wi-Fi
          that drops does not cut it short, and Ctrl-C is ignored until it is written and read back.

  techo5-only  boot_b whatever the button says, and on a failed CPLD read too (ONLY_PATCH): for a unit
          whose Fire OS is gone. probe-only tests it in RAM: both power-ons should say U.

Once TECHO5 is the default, Fire OS is Volume-Up at power-on; a reboot from Fire OS lands in TECHO5. On a
unit whose Volume-Up does not work, `--ssh root@<address> fireos` from TECHO5 is the way back.

The Echo Dot 5th gen with clock (cheesecake) has a root-a of its own, and `techo5` puts a whole hook in it
in place of two branches (CHEESECAKE_HOOK). It has `techo5` and `fireos` only: the probe did not answer on
the one unit it was tried on, and nobody has run a techo5-only image there.
docs/install-cannoli.md has the details.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from techo5lib import (CONSOLE_TECHO5, Adb, confirm, default_dir, fail, folder_name, interactive, is_serial, list_consoles,  # noqa: E402
                       note, run_main, step, tool, wait_for)


def _image_tool():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'linux', 'build-cannoli-image.py')
    spec = importlib.util.spec_from_file_location('cannoli_image', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# The Fire OS builds TECHO5 takes (8349, 8888), from build-cannoli-image.py: a bundle names one of them.
FIRE_OS_BUILDS = _image_tool().FIRE_OS_BUILDS

# firebreak's root-a uboot_a, as cannoli-os-builder builds it (bundle.json's uboot_a; the same for every
# unit), and the U-Boot payload inside it. firebreak makes it from the stock U-Boot with a fixed patch
# (its assets/cannoli/root-a.json pins the stock payload and the patched one) and no new signature, and
# every build from 8149 on, 8349 and 8888 among them, ships the same stock U-Boot (sha256 1cb2c2ee...):
# so root-a is the same image on an 8349 and an 8888 unit.
ROOT_A_SHA256 = '05881ce6e338b1726c62c5665a4dfcb35a6c63bd513883acb190bc28cb0a2631'
IMAGE_SIZE = 1032192
PAYLOAD_AT = 0xCC
PAYLOAD_LEN = 988520
PAYLOAD_SHA256 = '2c33960c9970b143de7238fb8dff78aaadde95fdf8571ed1010ed600e73b6d43'
# The payload's /images/kernel-1/hash-1 value: what U-Boot checks the payload against.
HASH_AT = 0xF16BC

# What each image hashes to once made from ROOT_A (checked after making it).
TECHO5_SHA256 = 'f6103b5d95a6c885762795593411d77497c9e67a2823e79d426128644a03a246'
PROBE_SHA256 = '6ee1c9ff0db842973a2ccb02638385b3468d6b60e7514cd0c257c73b76daa2bf'
ONLY_SHA256 = 'e46093154a55433f10a93ad6ec45ffa4def019bc679cd0cc8e2a445efe3eed9a'
PROBE_ONLY_SHA256 = 'e6d821f4b84109e1c4cb2f6d75eba33a2ecb3f513b420f3f57d981f2c1f27999'

NOP = '1f2003d5'
# (payload offset, the stock-hook instruction there, the new one), little-endian AArch64.
# cannoli-os-builder's cannoli_os/uboot_buttons.S is the hook's source; its two "b.ne done" after the
# pressed test (bits 0x0c == 0x08) become "first read not pressed -> set boot_b" and "second read
# pressed too -> done", so only Volume-Up held on both reads leaves the stock (Fire OS) path.
TECHO5_PATCH = (
    (0xD5634, '01020054', 'a1000054'),  # b.ne done      -> b.ne set_boot_b (0xd5648)
    (0xD5644, '81010054', '80010054'),  # b.ne done      -> b.eq done (0xd5674)
)
# TECHO5 only: boot_b whatever the button says. The first read's branch is TECHO5_PATCH's; the second
# read's "pressed too -> done" is gone, and the four ways out on a failed CPLD lookup or read go to
# set_boot_b too, since with Fire OS gone the stock path has nothing to boot. U-Boot's own boot request
# (the priority check at 0xd55ac: fastboot, recovery) still goes the stock way.
ONLY_PATCH = (
    (0xD55C8, '60050035', '00040035'),  # cbnz w0, done   -> cbnz w0, set_boot_b (no CPLD device)
    (0xD55D0, '200500b4', 'c00300b4'),  # cbz x0, done    -> cbz x0, set_boot_b
    (0xD55E4, '80040035', '20030035'),  # cbnz w0, done   -> cbnz w0, set_boot_b (first read failed)
    (0xD5614, '00030035', 'a0010035'),  # cbnz w0, done   -> cbnz w0, set_boot_b (second read failed)
    TECHO5_PATCH[0],                    # b.ne done       -> b.ne set_boot_b
    (0xD5644, '81010054', NOP),         # b.ne done       -> fall through to set_boot_b
)
# The probe on top: as uboot_buttons.S with PROBE=1 (no priority check, no env_set or recovery flags),
# and fastboot's getvar product answers with the hook's marker (product_hook at 0xd56c0).
PROBE_EXTRA = (
    (0xD55A8, '607640b9', NOP),  # ldr w0, [x19, #116]
    (0xD55AC, 'e0060035', NOP),  # cbnz w0, priority
    (0xD5650, 'e0040030', NOP),  # adr x0, boot_variable
    (0xD5654, '01050050', NOP),  # adr x1, recovery_command
    (0xD5658, '693cfd97', NOP),  # bl stock_env_set
    (0xD565C, 'c0010035', NOP),  # cbnz w0, env_failure
    (0xD5660, '34008052', NOP),  # mov w20, #1
    (0xD5664, '20008052', NOP),  # mov w0, #1
    (0xD5668, '607a00b9', NOP),  # str w0, [x19, #120]
    (0xD566C, '21ef1d10', NOP),  # adr x1, stock_recovery_cache
    (0xD5670, '20000039', NOP),  # strb w0, [x1]
    (0x3F2E4, 'fd7bbea9', 'f7580214'),  # getvar product handler -> b product_hook
)
PROBE_PATCH = TECHO5_PATCH + PROBE_EXTRA
PROBE_ONLY_PATCH = ONLY_PATCH + PROBE_EXTRA

# The Echo Dot 5th gen with clock (cheesecake): firebreak's hook with the decision turned around, assembled
# from graetzu's change to firebreak's assets/cheesecake/uboot_buttons.S (techo5-cheesecake,
# tools/cheesecake-boot-default.py; see NOTICE). It takes the place of root-a's hook, which is 4 bytes
# shorter with zeros after it. These bytes booted TECHO5 with no button on one unit (2026-12-28).
CHEESECAKE_HOOK = (
    'fd7bbca9f35301a9f55b02a9f3031daafd0300912daffc97f403002ab50a0050a0088052a0020039607640b900070035'
    '800080520101805222008052e3c300917f0000f938c4fd9780050035e01b40f9400500b4011e8052e2e3009123008052'
    '0fc3fd97a0040035f6e34039e003162ae10700102c00009400c489d26ff6fe97e01b40f9011e8052e2e3009123008052'
    '03c3fd9720030035e0e340398106007021000094a00a8052a0020039c0061e121f20007101010054e0e3403900041e12'
    '1f20007181000054c0098052a00200390a0000140005001021050030a43bfd97c00100353400805220008052607a00b9'
    '81e11d1020000039e003142af35341a9f55b42a9fd7bc4a8c0035fd6000a8052a0020039f9ffff17a0088052a0020039'
    'f6ffff1743010010021c04536268623822000039020c00126268623822040039c0035fd6c0000010c4a5fd1730313233'
    '34353637383961626364656663686565736563616b652d6b6579732d3f3f2d3f3f2d3f006d746b5f626f6f74006d772e'
    '6c20247b6c6f6164616464727d203020313b756269207265616420247b6c6f6164616464727d20626f6f745f623b626f'
    '6f746d20247b6c6f6164616464727d3b726573657400'
)


class Board:
    """One model's root-a and what is made from it: patches and pins (sha256) by image name."""

    def __init__(self, name, root_a, payload_len, payload_sha256, hash_at, patches, pins):
        self.name, self.root_a, self.payload_len, self.payload_sha256 = name, root_a, payload_len, payload_sha256
        self.hash_at, self.patches, self.pins = hash_at, patches, pins


CANNOLI = Board('cannoli', ROOT_A_SHA256, PAYLOAD_LEN, PAYLOAD_SHA256, HASH_AT,
                {'techo5': TECHO5_PATCH, 'probe': PROBE_PATCH, 'techo5-only': ONLY_PATCH,
                 'probe-only': PROBE_ONLY_PATCH},
                {'techo5': TECHO5_SHA256, 'probe': PROBE_SHA256, 'techo5-only': ONLY_SHA256,
                 'probe-only': PROBE_ONLY_SHA256})
# No stock bytes to compare for the hook (None): root-a's own pin covers them.
CHEESECAKE = Board('cheesecake', '9bd2ac782d1ff2885a7ec70ae136e754e721d1bb6b5a491af147c0ee5f538f20', 990008,
                   '66cbb37738935ee27a63aee0216b1c3f76c0029d868ce075db8e1bdb80478310', 0xF1C8C,
                   {'techo5': ((0xD5890, None, CHEESECAKE_HOOK),)},
                   {'techo5': '6e836583f4d824795d14f04fd8162fe2147549c7b181999d03c800d9a30405a1'})
BOARDS = (CANNOLI, CHEESECAKE)

STAGE = '/data/local/tmp/techo5-uboot_a.img'
# On TECHO5: in memory (/ and /data share one nearly full ubifs), in the root-only /run/techo5.
TECHO5_STAGE = '/run/techo5/uboot_a.img'
TECHO5_WRITER = '/run/techo5/ubiblock-update'
END = 'T5-END'


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def sha1(data):
    return hashlib.sha1(data).hexdigest()


def make(root, patch, pinned=True, board=CANNOLI):
    """The root-a image with these payload instructions changed and its hash-1 value made to match.
    pinned=False skips the sha256 pins (the tests' made-up images)."""
    data = bytearray(root)
    if len(data) != IMAGE_SIZE:
        fail('uboot_a is %d bytes, not %d' % (len(data), IMAGE_SIZE))
    if pinned and sha256(data) != board.root_a:
        fail("uboot_a is not firebreak's root-a (sha256 %s); this only changes that one" % sha256(data))
    end, hash_at = PAYLOAD_AT + board.payload_len, board.hash_at
    payload = bytes(data[PAYLOAD_AT:end])
    if data[hash_at:hash_at + 32] != hashlib.sha256(payload).digest():
        fail("uboot_a's payload does not match its hash-1 value at 0x%x" % hash_at)
    if pinned and sha256(payload) != board.payload_sha256:
        fail("uboot_a's U-Boot payload is not root-a's")
    for offset, old, new in patch:
        new = bytes.fromhex(new)
        at = PAYLOAD_AT + offset
        if old is not None and data[at:at + len(new)] != bytes.fromhex(old):
            fail('the U-Boot payload differs at 0x%x (%s, expected %s)' % (offset, data[at:at + len(new)].hex(), old))
        data[at:at + len(new)] = new
    data[hash_at:hash_at + 32] = hashlib.sha256(data[PAYLOAD_AT:end]).digest()
    return bytes(data)


def firebreak_cache():
    """Where firebreak caches <device>-made/uboot_a.img (firebreak/cache.py cache_dir)."""
    if os.name == 'nt':
        base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    else:
        base = os.environ.get('XDG_CACHE_HOME') or os.path.join(os.path.expanduser('~'), '.cache')
    return os.path.join(base, 'firebreak')


def file_sha256(path):
    with open(path, 'rb') as f:
        return sha256(f.read())


def find_root_as(a, unit):
    """Paths to firebreak's root-a uboot_a.img: --uboot-a, or an explicit or existing bundle/, alone; else one
    for each model found in firebreak's <device>-made/ cache or as a uboot_a backup in backups/<serial>/m0/.
    write() takes the one the unit holds, so a computer that has unlocked both models needs no choice here."""
    if a.uboot_a:
        if not os.path.exists(a.uboot_a):
            fail('no uboot_a image at %s' % a.uboot_a)
        return [a.uboot_a]
    bundle = a.bundle or os.path.join(unit, 'bundle')
    if a.bundle or os.path.exists(os.path.join(bundle, 'bundle.json')):
        check_bundle(bundle, a.serial)
        return [os.path.join(bundle, 'uboot_a.img')]
    here = [os.path.join(bundle, 'uboot_a.img')]
    here += [os.path.join(firebreak_cache(), b.name + '-made', 'uboot_a.img') for b in BOARDS]
    here = [p for p in here if os.path.exists(p)]
    m0 = os.path.join(a.backups, folder_name(a.serial), 'm0')
    saved = []
    if os.path.isdir(m0):
        saved = [os.path.join(m0, n) for n in sorted(os.listdir(m0)) if re.fullmatch(r'u_\d+(-[0-9-]+)?\.bin', n)]
        saved = [p for p in saved if os.path.getsize(p) == IMAGE_SIZE]
    by_hash = {}
    for p in here + saved:
        by_hash.setdefault(file_sha256(p), p)
    found = [by_hash[b.root_a] for b in BOARDS if b.root_a in by_hash]
    if found:
        return found
    if here:
        return here[:1]  # not a known one: images_from() says what it is
    fail("no firebreak root-a uboot_a.img found (looked in %s and %s). Run `uv run firebreak unlock --device cannoli` "
         "(cheesecake for the one with a clock) or `install-cannoli.py` on this computer first, or pass --uboot-a <path>."
         % (', '.join(os.path.join(firebreak_cache(), b.name + '-made') for b in BOARDS), m0))


def images_from(path):
    """{name: bytes} for root-a (Fire OS by default) and what its model has made from it (techo5, and on
    cannoli probe, techo5-only and probe-only), each checked against its pin."""
    if not os.path.exists(path):
        fail('no %s' % path)
    with open(path, 'rb') as f:
        root = f.read()
    board = next((b for b in BOARDS if b.root_a == sha256(root)), None)
    if not board:
        fail("%s is not firebreak's root-a for an Echo Dot 5th gen, with or without a clock (sha256 %s); this only "
             'changes those' % (path, sha256(root)))
    out = {'fireos': root}
    for name, patch in board.patches.items():
        out[name] = make(root, patch, board=board)
        if sha256(out[name]) != board.pins[name]:
            fail('the %s image came out as %s, not %s' % (name, sha256(out[name]), board.pins[name]))
    return out



def check_bundle(bundle, serial):
    path = os.path.join(bundle, 'bundle.json')
    if not os.path.exists(path):
        fail('no firebreak bundle at %s (--bundle, or --unit with a bundle/ in it)' % bundle)
    with open(path) as f:
        m = json.load(f)
    names = [v[0] for _, v in sorted(FIRE_OS_BUILDS.items())]
    if m.get('product') != 'cannoli' or m.get('serial') != serial or m.get('build') not in names:
        fail('%s is for %s %s on %s, not this cannoli %s on %s'
             % (path, m.get('product'), m.get('serial'), m.get('build'), serial, ' or '.join(names)))
    if m.get('images', {}).get('uboot_a', {}).get('sha256') != ROOT_A_SHA256:
        fail("%s's uboot_a is not firebreak's root-a" % path)


def decision(product):
    """What a probe's fastboot product says the hook would boot."""
    m = re.fullmatch(r'cannoli-keys-([0-9a-f?]{2})-([0-9a-f?]{2})-(.)', product or '')
    if not m:
        return None
    return {'U': 'TECHO5 (boot_b)', 'N': 'Fire OS (Volume-Up held)', 'E': 'Fire OS (the CPLD read failed)',
            '?': 'Fire OS (the hook did not run)'}.get(m[3], 'unknown state ' + m[3])


# ---------------------------------------------------------------------------------------------- probe

PROBE_LOADER = r'''
import sys
from firebreak.mediatek import bl2
data = open(sys.argv[1], 'rb').read()
print('listening for BL2: plug the power in now', flush=True)
heard = bl2.listen(float(sys.argv[2]))
# A newer firebreak returns Heard(port, after), an older one the port itself (whose .port is its name).
with heard.port if hasattr(heard, 'after') else heard as port:
    bl2.upload(port, data)
print('uploaded', flush=True)
'''


def probe(a, image):
    if not a.firebreak or not os.path.isdir(a.firebreak):
        fail('the probe uses firebreak\'s BL2 listener: pass its checkout with --firebreak')
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, 'probe.img')
        with open(path, 'wb') as f:
            f.write(image)
        if interactive():
            input('   Unplug the Dot\'s power, then press Enter: ')
        note('then plug it back in within %d s: without a button for TECHO5, or holding Volume-Up about 5 s'
             % a.wait)
        r = subprocess.run(['uv', 'run', '--project', a.firebreak, 'python', '-c', PROBE_LOADER, path, str(a.wait)])
        if r.returncode != 0:
            fail('the BL2 upload did not go through (exit %d); nothing was written' % r.returncode)
    product = ['']

    def answered():
        try:
            r = subprocess.run([a.fastboot, '-s', a.serial, 'getvar', 'product'], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, timeout=10)
        except subprocess.TimeoutExpired:
            return False
        m = re.search(r'product:\s*(\S+)', r.stdout.decode('utf-8', 'replace'))
        product[0] = m[1] if m else ''
        return bool(product[0])

    wait_for('the probe on fastboot', 60, answered, 2)
    said = decision(product[0])
    if not said:
        fail('fastboot answered %r, not the probe\'s marker: this is not the probe U-Boot' % product[0])
    print('   %s: would boot %s' % (product[0], said))
    note('nothing was written; unplug the power to leave the RAM fastboot')


# ---------------------------------------------------------------------------------------------- write

def uninterrupted(unit):
    """install-cannoli.py's uninterrupted(): SIGINT ignored, and adb or ssh started with no terminal and,
    on Windows, in a process group of its own, out of the console's Ctrl-C, until the block ends."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'install-cannoli.py')
    spec = importlib.util.spec_from_file_location('install_cannoli', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.uninterrupted(unit)


class Ssh:
    """TECHO5 on the unit over SSH (root@<address>, with the key install-cannoli.py set up), shaped like
    techo5lib's Adb where write() uses it: sh, push, state, root, reboot, and the stdin and spawn that
    uninterrupted() sets. A connection that is gone answers '', as adb's does."""

    def __init__(self, host, key=None, exe='ssh'):
        self.cmd = tool(exe) + ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=5',
                                '-o', 'ServerAliveCountMax=3'] + (['-i', key] if key else []) + [host]
        self.stdin, self.spawn = None, {}

    def run(self, command, stdin=None, timeout=60):
        try:
            return subprocess.run(self.cmd + [command], stdin=stdin or self.stdin or subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, **self.spawn)
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(self.cmd, 255, b'', b'no answer in %d s' % timeout)

    def sh(self, command):
        r = self.run(command)
        # 255 is ssh's own failure (no connection), not the command's exit code.
        return '' if r.returncode == 255 else r.stdout.decode('utf-8', 'replace').replace('\r\n', '\n').strip()

    def state(self):
        return 'techo5' if self.sh('echo up') == 'up' else ''

    def root(self):
        pass

    def push(self, local, remote, **_):
        with open(local, 'rb') as f:
            r = self.run('umask 077; cat > %s' % remote, stdin=f, timeout=300)
        if r.returncode != 0:
            fail('copying %s to the unit over SSH failed: %s'
                 % (os.path.basename(local), r.stderr.decode('utf-8', 'replace').strip()))

    def reboot(self, target=None):
        self.run('reboot', timeout=20)


def checked(adb, command, what):
    out = adb.sh('%s; echo %s' % (command, END))
    if not out.endswith(END):
        fail('no complete answer from the unit for %s (%r)' % (what, out[-200:]))
    return out[:-len(END)].strip()


def volume_sha1(adb, node):
    out = checked(adb, 'dd if=%s bs=4096 count=%d 2>/dev/null | sha1sum' % (node, IMAGE_SIZE // 4096), 'uboot_a')
    h = out.split()[0] if out else ''
    if not re.fullmatch(r'[0-9a-f]{40}', h):
        fail('no sha1 of uboot_a from the unit (%r)' % out)
    return h


def detached(unit, command, done, seconds=180, every=1):
    """Runs command on the unit in a session of its own (setsid, HUP ignored) and waits for the exit code
    it leaves in done. A USB cable or Wi-Fi that drops ends adb's or ssh's shell, and must not end a
    uboot_a write with it: the write goes on, and this waits for the unit to answer again. None when no
    exit code came in that time."""
    if "'" in command:
        raise ValueError('a detached command is quoted with single quotes: %r' % command)
    # HUP is ignored before the fork, not only in the new session: the shell's session ends as soon as it
    # has started the job, and on TECHO5 its SIGHUP otherwise reached the job before setsid had run. An
    # ignored signal stays ignored through fork and exec. The command runs in a subshell of its own, so
    # nothing in it can skip the line that records its exit code.
    unit.sh("rm -f {d} {d}.tmp {d}.log; (trap '' HUP INT TERM PIPE; S=$(command -v setsid); $S sh -c '"
            "({c}) </dev/null >{d}.log 2>&1; echo rc=$? >{d}.tmp; mv {d}.tmp {d}' </dev/null >/dev/null 2>&1 &)"
            .format(d=done, c=command))
    start, away = time.time(), False
    while time.time() - start < seconds:
        out = unit.sh('cat %s 2>/dev/null; echo %s' % (done, END))
        if out.endswith(END):
            m = re.match(r'rc=(\d+)', out)
            if m:
                return int(m[1])
            if away:
                note('the unit answers again; the write is still going')
                away = False
        elif not away:
            note('no answer from the unit: waiting for it (the write goes on without this connection)')
            away = True
        time.sleep(every)
    return None


def write(a, sets, target):
    """Writes target to uboot_a. sets has one images_from() for each model whose root-a is on this computer."""
    if a.ssh:
        unit, stage = Ssh(a.ssh, a.ssh_key, a.ssh_exe), TECHO5_STAGE
        if unit.state() != 'techo5':
            fail('no answer over SSH from %s: is TECHO5 up, and is this its key (--ssh-key)?' % a.ssh)
        if unit.sh('id -u') != '0':
            fail('SSH on the unit is not root (%s): pass root@<address>' % a.ssh)
    else:
        unit, stage = Adb(a.serial, a.adb), STAGE
        state = unit.state()
        if state not in ('device', 'recovery'):
            away = ('the unit is not on adb (%r): boot Fire OS (no button, or Volume-Up held if TECHO5 is already '
                    'the default) or TWRP; from TECHO5, pass --ssh root@<address>' % state)
            if any(is_serial(s, a.serial) for _, s in list_consoles(CONSOLE_TECHO5)):
                fail(away.replace('(%r)' % state, '(it runs TECHO5)'))
            # Fire OS takes about a minute from power-on to adb: a run started as the unit is plugged in waits.
            note('waiting for the unit on adb: Fire OS takes about a minute after power-on')
            wait_for('the unit on adb', 180, lambda: unit.state() in ('device', 'recovery'), 3, hint=lambda: away)
            state = unit.state()
        if unit.sh('id -u') != '0':
            unit.root()
            if unit.sh('id -u') != '0':
                fail('adb on the unit is not root: this needs firebreak\'s rooted slot A or TWRP')
        if state == 'device' and unit.sh('getprop ro.boot.slot_suffix') != '_a':
            fail('Fire OS is not running from slot A')
    found = checked(unit, 'for d in /sys/class/ubi/ubi0_*; do [ "$(cat $d/name 2>/dev/null)" = uboot_a ] && '
                          'echo "${d##*/} $(cat $d/data_bytes)"; done', 'the uboot_a volume').split()
    if len(found) != 2 or int(found[1]) != IMAGE_SIZE:
        fail('no uboot_a volume of %d bytes on the unit (%r)' % (IMAGE_SIZE, found))
    node = '/dev/' + found[0]

    now = volume_sha1(unit, node)
    for imgs in sets:
        known = {sha1(data): name for name, data in imgs.items() if not name.startswith('probe')}
        if now in known:
            break
    else:
        fail('uboot_a on the unit (sha1 %s) is neither root-a nor TECHO5\'s: not touching it. (Only the models whose '
             'root-a is on this computer are known here; --uboot-a <path> names another.)' % now)
    if target not in imgs:
        fail('there is no %s image for this model, the Echo Dot 5th gen with clock: it has techo5 and fireos. '
             'Nothing was written.' % target)
    said = {'techo5': 'TECHO5 by default', 'techo5-only': 'TECHO5 only', 'fireos': 'Fire OS by default'}
    if known[now] == target:
        print('   uboot_a already boots %s; nothing to do' % said[target])
        return
    previous, image = imgs[known[now]], imgs[target]
    writer = techo5_writer(a, unit) if a.ssh else fireos_writer(unit)

    step('Writing uboot_a (%s, %s)' % (node, said[target]))
    lines = ['This rewrites slot A\'s U-Boot, which starts every boot of the unit.',
             'If it ever fails to start, only firebreak\'s BL2 route over the soldered USB pads gets it back.']
    if target == 'techo5':
        lines += ['Afterwards a power-on without a button boots TECHO5; Fire OS is Volume-Up held at power-on.']
    if target == 'techo5-only':
        lines += ['Afterwards every power-on boots TECHO5, Volume-Up or not: no button reaches Fire OS.',
                  'Going back is `fireos` or `techo5` from TECHO5 over SSH, or firebreak over the pads.']
    confirm(a.force, lines, word='WRITE')
    note('Ctrl-C is ignored until uboot_a is written and read back')
    try:
        with uninterrupted(unit):
            put(unit, node, image, 'the new uboot_a', stage, writer, previous=previous)
    finally:
        if writer.startswith(TECHO5_WRITER):
            unit.sh('rm -f ' + TECHO5_WRITER)
    print('   uboot_a written and read back (sha1 %s)' % sha1(image))
    if a.reboot:
        reboot(a, unit, target)
    else:
        note('the change takes effect at the next boot')


def fireos_writer(adb):
    if checked(adb, 'command -v ubiupdatevol', 'ubiupdatevol') == '':
        fail('the unit has no ubiupdatevol')
    return 'ubiupdatevol'


def techo5_writer(a, unit):
    """What writes uboot_a on TECHO5: its own ubiblock (cmd/ubiblock) once that has `update`, else the one
    built here (--ubiblock), copied into memory for this run."""
    def has_update(exe):
        return checked(unit, '%s 2>&1 | grep -c "ubiblock update"' % exe, 'ubiblock') not in ('', '0')
    # By its full path first: an SSH session's PATH leaves /usr/local/bin out (#246).
    for exe in ('/usr/local/bin/ubiblock', 'ubiblock'):
        if has_update(exe):
            return exe + ' update'
    if not a.ubiblock or not os.path.exists(a.ubiblock):
        fail("this TECHO5's ubiblock has no `update` yet, and there is no %s to copy over: build it (GOOS=linux "
             'GOARCH=arm GOARM=7 CGO_ENABLED=0 go build -o bin/ubiblock ./cmd/ubiblock) or pass --ubiblock'
             % a.ubiblock)
    unit.push(a.ubiblock, TECHO5_WRITER)
    unit.sh('chmod 700 ' + TECHO5_WRITER)
    if not has_update(TECHO5_WRITER):
        unit.sh('rm -f ' + TECHO5_WRITER)
        fail('%s has no `update`: is it cmd/ubiblock built for the unit (GOARCH=arm)?' % a.ubiblock)
    return TECHO5_WRITER + ' update'


def put(unit, node, image, what, stage, writer, previous=None):
    """Writes image to uboot_a and reads it back; write() calls it inside uninterrupted(). previous, when
    given, is what was there: a readback that differs puts it back (checked the same way) before failing."""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, 'uboot_a.img')
        with open(path, 'wb') as f:
            f.write(image)
        unit.push(path, stage)
    staged = checked(unit, 'sha1sum %s' % stage, 'the staged image').split()[:1]
    if staged != [sha1(image)]:
        unit.sh('rm -f ' + stage)
        fail('the image pushed to the unit differs from %s; uboot_a was not touched' % what)
    done = stage + '.rc'
    rc = detached(unit, '%s %s %s' % (writer, node, stage), done)
    if rc is None:
        fail('no word from the unit for 3 minutes while it wrote %s. Do not power it off or reboot it: once it '
             "answers again, run this again. If uboot_a then reads as neither image, write firebreak's root-a "
             'uboot_a.img back by hand first (%s %s <it>).' % (what, writer, node))
    log = checked(unit, 'cat %s.log 2>/dev/null; rm -f %s %s %s.log' % (done, stage, done, done), "the write's output")
    back = volume_sha1(unit, node)
    if rc == 0 and back == sha1(image):
        return
    if previous is None:
        fail('uboot_a differs from %s after writing it (sha1 %s). Do not reboot: write firebreak\'s root-a '
             'uboot_a.img back by hand now (%s %s <it>).' % (what, back, writer, node))
    note('the readback differs (rc=%d, sha1 %s, %s): putting the previous uboot_a back'
         % (rc, back, log or 'no output'))
    put(unit, node, previous, 'the previous uboot_a', stage, writer)
    fail('writing uboot_a did not read back; the previous one is back in place and checked')


def reboot(a, unit, target):
    # From TECHO5 the unit may be on Wi-Fi only. Over USB it shows as TECHO5's console, not on adb: with
    # no console here, Fire OS will not show on adb either.
    cabled = not a.ssh or any(is_serial(s, a.serial) for _, s in list_consoles(CONSOLE_TECHO5))
    unit.reboot()
    if target in ('techo5', 'techo5-only'):
        if a.ssh:
            time.sleep(15)  # TECHO5 still answers SSH for a moment after the reboot was asked for
        # Run from TWRP, slot B may still hold TWRP: it coming back on adb is slot B booting by default too.
        # TWRP stays on adb for a moment after the reboot was asked for: wait for it to go first.
        gone = time.time() + 60
        while not a.ssh and unit.state() == 'recovery' and time.time() < gone:
            time.sleep(2)

        def up():
            if a.ssh:
                return unit.state() == 'techo5'
            return any(is_serial(s, a.serial) for _, s in list_consoles(CONSOLE_TECHO5)) or unit.state() == 'recovery'
        # uboot_a was read back before this: only the restart is not seen.
        away = ('uboot_a is written and checked; this only watches for the unit to come back, %s. If the Dot is up '
                'on TECHO5 (its ring, or Home Assistant), it worked.'
                % ('over SSH' if a.ssh else 'as a USB serial port of this computer'))
        wait_for('TECHO5 with no button held', 180, up, hint=lambda: away)
        print('   slot B (%s) booted by default' % ('TWRP' if not a.ssh and unit.state() == 'recovery' else 'TECHO5'))
    else:
        adb = Adb(a.serial, a.adb)
        if not cabled:
            note('rebooting into Fire OS; the unit has no USB console on this computer, so not waiting for it')
            return
        wait_for('Fire OS on adb', 240, lambda: adb.state() == 'device')
        print('   Fire OS booted by default')


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    p.add_argument('action', choices=('probe', 'probe-only', 'techo5', 'techo5-only', 'fireos'))
    p.add_argument('--serial', required=True)
    p.add_argument('--unit', help='the unit\'s folder (default ../cannoli-<serial>)')
    p.add_argument('--uboot-a', help="firebreak's root-a uboot_a.img (default: firebreak's cache or backups/<serial>/m0/)")
    p.add_argument('--bundle', help='legacy cannoli-os-builder bundle folder, if used')
    p.add_argument('--backups', default=default_dir('TECHO5_BACKUPS', 'backups'))
    p.add_argument('--firebreak', default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                       '..', 'firebreak'), help='firebreak checkout, for probe')
    p.add_argument('--adb', default='adb')
    p.add_argument('--ssh', help='root@<address>: write from TECHO5 over SSH instead of from Fire OS over adb')
    p.add_argument('--ssh-key', help="the SSH key TECHO5 takes (default: ssh's own)")
    p.add_argument('--ssh-exe', default='ssh')
    p.add_argument('--ubiblock', default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                      'bin', 'ubiblock'),
                   help="cmd/ubiblock built for the unit, copied over with --ssh when TECHO5's own has no update")
    p.add_argument('--fastboot', default='fastboot')
    p.add_argument('--wait', type=int, default=90, help='seconds the probe listens for BL2')
    p.add_argument('--reboot', action='store_true', help='reboot afterwards and wait for the default to come up')
    p.add_argument('--force', action='store_true', help='do not ask before writing')
    p.add_argument('--out', help='also save the made image here')
    a = p.parse_args()
    unit = a.unit or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '..',
                                  'cannoli-' + folder_name(a.serial))
    sets = [images_from(path) for path in find_root_as(a, unit)]
    having = [s for s in sets if a.action in s]
    if not having:
        fail('there is no %s image for the Echo Dot 5th gen with clock: it has techo5 and fireos' % a.action)
    imgs = having[0]
    if a.out:
        if len(having) > 1:
            fail('root-a for both models is on this computer: say which one --out is for with --uboot-a <path>')
        with open(a.out, 'wb') as f:
            f.write(imgs[a.action])
        note('%s image saved to %s' % (a.action, a.out))
    if a.action in ('probe', 'probe-only'):
        step('RAM probe of the %s decision (writes nothing)'
             % ('TECHO5-only' if a.action == 'probe-only' else 'TECHO5-default'))
        probe(a, imgs[a.action])
    else:
        write(a, sets, a.action)


if __name__ == '__main__':
    run_main(main)
